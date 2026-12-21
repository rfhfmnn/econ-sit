"""Incremental caching and aggregation service for BCRA indicadorescambiarios/v1.

Coordinates ExchangeBalanceClient, SQLite/PostgreSQL persistence via get_upsert_stmt,
bounded concurrent multi-month synchronization, sector slicing, and executive KPI calculations.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from backend.app.clients.balance_client import (
    BalanceClientResult,
    ExchangeBalanceClient,
    resolve_sector_name,
)
from backend.app.database import FxBalanceCatalog, FxBalanceSnapshot, get_upsert_stmt

logger = logging.getLogger(__name__)

VALID_DATASETS: tuple[str, ...] = ("balance", "mercado", "sectores")
MIN_YEAR = 2003
MIN_PERIODO = "200301"
RECENT_MONTHS_WINDOW = 2
CACHE_TTL_HOURS = 24
DEFAULT_MAX_WORKERS = 4
MAX_ALLOWED_WORKERS = 6
LATEST_PROBE_MONTHS = 12
LATEST_MEMORY_CACHE_MINUTES = 5

SUMMARY_KPI_SPECS: tuple[dict[str, Any], ...] = (
    {
        "codigo": 1013,
        "dataset": "balance",
        "default_descripcion": "Cuenta corriente cambiaria",
    },
    {
        "codigo": 1014,
        "dataset": "balance",
        "default_descripcion": "Bienes",
    },
    {
        "codigo": 1017,
        "dataset": "balance",
        "default_descripcion": "Servicios",
    },
    {
        "codigo": 3014,
        "dataset": "balance",
        "default_descripcion": "Cuenta financiera cambiaria",
    },
    {
        "codigo": 4002,
        "dataset": "balance",
        "default_descripcion": "Variación de reservas por transacciones",
    },
    {
        "codigo": 5000,
        "dataset": "mercado",
        "default_descripcion": "Resultado mercado de cambios",
    },
)

_PERIODO_RE = re.compile(r"^(\d{4})-?(\d{2})$")


def _utc_now_naive() -> datetime:
    """Return current UTC timestamp as naive datetime for SQLite and PostgreSQL compatibility."""
    return datetime.now(UTC).replace(tzinfo=None)


def _as_naive_utc(dt: datetime) -> datetime:
    """Normalize a datetime to naive UTC for safe comparisons."""
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def normalize_periodo(periodo: str) -> str:
    """Validate and normalize YYYY-MM or YYYYMM into canonical YYYYMM format."""
    cleaned = periodo.strip() if isinstance(periodo, str) else ""
    match = _PERIODO_RE.match(cleaned)
    if not match:
        raise ValueError(
            "Período inválido. Use formato YYYYMM o YYYY-MM con año desde 2003 y mes entre 01 y 12."
        )
    year = int(match.group(1))
    month = int(match.group(2))
    if year < MIN_YEAR or not (1 <= month <= 12):
        raise ValueError(
            "Período fuera de rango. El año debe ser >= 2003 y el mes debe estar entre 01 y 12."
        )
    return f"{year:04d}{month:02d}"


def periodo_to_iso_date(periodo: str) -> str:
    """Convert canonical YYYYMM period string to ISO YYYY-MM-01 date."""
    clean = normalize_periodo(periodo)
    return f"{clean[:4]}-{clean[4:6]}-01"


def shift_periodo(periodo: str, delta_months: int) -> str:
    """Shift a YYYYMM period by delta_months (positive or negative)."""
    clean = str(periodo).replace("-", "").strip()
    year = int(clean[:4])
    month = int(clean[4:6])
    total = (year * 12 + (month - 1)) + delta_months
    new_year = total // 12
    new_month = (total % 12) + 1
    return f"{new_year:04d}{new_month:02d}"


def generate_periodo_range(end_periodo: str, months: int) -> list[str]:
    """Generate chronological list of up to `months` YYYYMM periods ending at `end_periodo`."""
    clean_end = normalize_periodo(end_periodo)
    if months <= 0:
        return []
    result: list[str] = []
    for offset in range(months - 1, -1, -1):
        candidate = shift_periodo(clean_end, -offset)
        if candidate >= MIN_PERIODO:
            result.append(candidate)
    return result


def get_previous_calendar_month(reference_date: date | None = None) -> str:
    """Return YYYYMM for the calendar month strictly preceding reference_date."""
    ref = reference_date or datetime.now(UTC).date()
    current_periodo = f"{ref.year:04d}{ref.month:02d}"
    return shift_periodo(current_periodo, -1)


def is_periodo_historical(periodo: str, reference_date: date | None = None) -> bool:
    """Return True if periodo is strictly older than 2 calendar months relative to reference_date."""
    ref = reference_date or datetime.now(UTC).date()
    clean = str(periodo).replace("-", "").strip()
    year = int(clean[:4])
    month = int(clean[4:6])
    now_idx = ref.year * 12 + (ref.month - 1)
    p_idx = year * 12 + (month - 1)
    return (now_idx - p_idx) > RECENT_MONTHS_WINDOW


def find_concept_node(
    nodes: list[dict[str, Any]], codigo_concepto: int
) -> dict[str, Any] | None:
    """Recursively locate the first node matching codigo_concepto in a normalized rubro tree."""
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if node.get("codigo") == codigo_concepto:
            return node
        children = node.get("hijos")
        if isinstance(children, list) and children:
            found = find_concept_node(children, codigo_concepto)
            if found is not None:
                return found
    return None


def _extract_concept_value(
    snapshots: dict[str, dict[str, Any]],
    periodo: str,
    codigo: int,
) -> tuple[float | None, str | None]:
    """Extract numeric amount and description for a concept in a single period snapshot."""
    snap = snapshots.get(periodo)
    if not snap:
        return None, None
    node = find_concept_node(snap.get("rubros", []), codigo)
    if node is None:
        return None, None
    return float(node.get("monto", 0.0)), str(node.get("descripcion") or "").strip() or None


def _has_nonzero_monto(nodes: Any) -> bool:
    """Return True if at least one node in the recursive tree has a non-zero numeric monto."""
    if not isinstance(nodes, list):
        return False
    for node in nodes:
        if not isinstance(node, dict):
            continue
        raw_monto = node.get("monto")
        if raw_monto is not None and not isinstance(raw_monto, bool):
            try:
                if abs(float(raw_monto)) > 1e-9:
                    return True
            except (TypeError, ValueError):
                pass
        if _has_nonzero_monto(node.get("hijos")):
            return True
    return False


def _is_valid_snapshot_payload(payload: Any) -> bool:
    """Return True only when payload has non-empty rubros with at least one non-zero monto.

    BCRA returns HTTP 200 with a full tree of 0.0 montos for recent unpublished months;
    treating all-zero trees as unpublished prevents zeroed KPIs and trailing zero series.
    """
    if not isinstance(payload, dict):
        return False
    rubros = payload.get("rubros")
    return isinstance(rubros, list) and len(rubros) > 0 and _has_nonzero_monto(rubros)


def _is_persistable_snapshot(result: BalanceClientResult) -> bool:
    """Return True only for live, cacheable, non-empty, non-zero snapshot results."""
    if not result.cacheable or result.is_mock or result.is_not_found:
        return False
    if result.source != "live":
        return False
    return _is_valid_snapshot_payload(result.data)


def _is_persistable_catalog(result: BalanceClientResult) -> bool:
    """Return True only for live, cacheable, non-empty catalog results."""
    if not result.cacheable or result.is_mock or result.is_not_found:
        return False
    if result.source != "live":
        return False
    return bool(result.data)


def _classify_dataset_label(label: Any) -> str | None:
    """Map raw BCRA catalog group/dataset text to canonical dataset key."""
    if not label:
        return None
    text = str(label).strip().lower()
    if "sector" in text:
        return "sectores"
    if "mercado" in text or "mc " in text or text == "mc":
        return "mercado"
    if "balance" in text:
        return "balance"
    return None


def organize_conceptos_by_dataset(raw_conceptos: Any) -> dict[str, list[dict[str, Any]]]:
    """Organize heterogeneous /concepto payloads into balance, mercado, and sectores buckets."""
    grouped: dict[str, list[dict[str, Any]]] = {
        "balance": [],
        "mercado": [],
        "sectores": [],
    }
    seen: dict[str, set[int]] = {ds: set() for ds in VALID_DATASETS}

    def _add_item(dataset: str, item: dict[str, Any]) -> None:
        codigo = item.get("codigo")
        if codigo is None or isinstance(codigo, bool):
            return
        try:
            codigo_int = int(codigo)
        except (TypeError, ValueError):
            return
        if codigo_int in seen[dataset]:
            return
        seen[dataset].add(codigo_int)
        desc = str(item.get("descripcion") or "").strip()
        grouped[dataset].append({"codigo": codigo_int, "descripcion": desc})

    def _walk_items(items: list[Any], default_ds: str | None = None) -> None:
        for entry in items:
            if not isinstance(entry, dict):
                continue
            ds = (
                _classify_dataset_label(
                    entry.get("dataset")
                    or entry.get("tipo")
                    or entry.get("grupo")
                    or entry.get("modulo")
                    or entry.get("origen")
                )
                or default_ds
            )
            nested = entry.get("conceptos") or entry.get("rubros")
            if isinstance(nested, list):
                group_ds = ds or _classify_dataset_label(
                    entry.get("descripcion") or entry.get("nombre")
                )
                _walk_items(nested, default_ds=group_ds)
                continue
            target_ds = ds or "balance"
            _add_item(target_ds, entry)
            children = entry.get("hijos")
            if isinstance(children, list) and children:
                _walk_items(children, default_ds=target_ds)

    if isinstance(raw_conceptos, dict):
        for key, value in raw_conceptos.items():
            ds = _classify_dataset_label(key)
            if ds and isinstance(value, list):
                _walk_items(value, default_ds=ds)
    elif isinstance(raw_conceptos, list):
        _walk_items(raw_conceptos)

    return grouped


class BalanceService:
    """Service layer managing incremental caching, concurrency, and aggregation for exchange balance data."""

    def __init__(
        self,
        client: ExchangeBalanceClient | None = None,
        max_workers: int = DEFAULT_MAX_WORKERS,
    ) -> None:
        self.client = client or ExchangeBalanceClient()
        self.max_workers = max(1, min(MAX_ALLOWED_WORKERS, max_workers))
        self._latest_periodo_cache: tuple[str, datetime] | None = None

    def _today(self) -> date:
        """Return current UTC date (isolated for deterministic testing)."""
        return datetime.now(UTC).date()

    def _now(self) -> datetime:
        """Return current naive UTC datetime (isolated for deterministic testing)."""
        return _utc_now_naive()

    def _is_snapshot_fresh(
        self,
        snapshot: FxBalanceSnapshot,
        *,
        force_refresh: bool = False,
    ) -> bool:
        """Enforce cache freshness policy for a stored monthly snapshot."""
        if force_refresh:
            return False
        if is_periodo_historical(snapshot.periodo, reference_date=self._today()):
            return True
        if snapshot.fetched_at is None:
            return False
        age = self._now() - _as_naive_utc(snapshot.fetched_at)
        return age < timedelta(hours=CACHE_TTL_HOURS)

    def _is_catalog_fresh(
        self,
        catalog_row: FxBalanceCatalog,
        *,
        force_refresh: bool = False,
    ) -> bool:
        """Enforce 24-hour TTL policy for stored catalogs."""
        if force_refresh or catalog_row.fetched_at is None:
            return False
        age = self._now() - _as_naive_utc(catalog_row.fetched_at)
        return age < timedelta(hours=CACHE_TTL_HOURS)

    def _save_snapshot(
        self,
        db: Session,
        *,
        dataset: str,
        periodo: str,
        payload: dict[str, Any],
    ) -> None:
        """Upsert a live normalized monthly snapshot into fx_balance_snapshots."""
        now_dt = self._now()
        stmt = get_upsert_stmt(FxBalanceSnapshot, db).values(
            dataset=dataset,
            periodo=periodo,
            payload_json=payload,
            fetched_at=now_dt,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["dataset", "periodo"],
            set_={
                "payload_json": stmt.excluded.payload_json,
                "fetched_at": stmt.excluded.fetched_at,
            },
        )
        db.execute(stmt)
        db.commit()

    def _save_catalog(
        self,
        db: Session,
        *,
        catalog_type: str,
        payload: Any,
    ) -> None:
        """Upsert a live catalog payload into fx_balance_catalog."""
        now_dt = self._now()
        stmt = get_upsert_stmt(FxBalanceCatalog, db).values(
            catalog_type=catalog_type,
            payload_json=payload,
            fetched_at=now_dt,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["catalog_type"],
            set_={
                "payload_json": stmt.excluded.payload_json,
                "fetched_at": stmt.excluded.fetched_at,
            },
        )
        db.execute(stmt)
        db.commit()

    def _get_cached_sector_map(self, db: Session) -> dict[int, str]:
        """Read cached official sector names from DB without making network calls."""
        row = (
            db.query(FxBalanceCatalog)
            .filter(FxBalanceCatalog.catalog_type == "sectores")
            .first()
        )
        if not row or not isinstance(row.payload_json, list):
            return {}
        sector_map: dict[int, str] = {}
        for item in row.payload_json:
            if isinstance(item, dict) and item.get("codigo") is not None:
                try:
                    sector_map[int(item["codigo"])] = str(item.get("descripcion") or "").strip()
                except (TypeError, ValueError):
                    continue
        return sector_map

    def _fetch_single_remote(
        self,
        dataset: str,
        periodo: str,
        *,
        fallback_on_error: bool,
    ) -> BalanceClientResult:
        """Fetch a single monthly dataset snapshot from ExchangeBalanceClient."""
        if dataset == "balance":
            return self.client.get_balance(periodo, fallback_on_error=fallback_on_error)
        if dataset == "mercado":
            return self.client.get_mercado(periodo, fallback_on_error=fallback_on_error)
        if dataset == "sectores":
            # Always fetch complete multi-sector monthly payload without codigo_sector filter
            return self.client.get_sectores(
                periodo,
                codigo_sector=None,
                codigo_concepto=None,
                fallback_on_error=fallback_on_error,
            )
        raise ValueError(f"Dataset inválido: '{dataset}'.")

    def detect_latest_periodo(
        self,
        db: Session,
        *,
        force_refresh: bool = False,
    ) -> tuple[str, bool]:
        """Detect latest published YYYYMM period by walking backward up to 12 months.

        Returns:
            Tuple of (periodo, is_mock).
        """
        start_periodo = get_previous_calendar_month(self._today())

        if self.client.force_mock:
            return start_periodo, True

        if not force_refresh and self._latest_periodo_cache is not None:
            cached_periodo, cached_at = self._latest_periodo_cache
            if (self._now() - cached_at) < timedelta(minutes=LATEST_MEMORY_CACHE_MINUTES):
                row = (
                    db.query(FxBalanceSnapshot)
                    .filter(
                        FxBalanceSnapshot.dataset == "balance",
                        FxBalanceSnapshot.periodo == cached_periodo,
                    )
                    .first()
                )
                if (
                    row is not None
                    and self._is_snapshot_fresh(row, force_refresh=False)
                    and _is_valid_snapshot_payload(row.payload_json)
                ):
                    return cached_periodo, False

        candidates = [
            shift_periodo(start_periodo, -offset)
            for offset in range(LATEST_PROBE_MONTHS)
        ]
        cached_rows = (
            db.query(FxBalanceSnapshot)
            .filter(
                FxBalanceSnapshot.dataset == "balance",
                FxBalanceSnapshot.periodo.in_(candidates),
            )
            .all()
        )
        cached_by_periodo = {row.periodo: row for row in cached_rows}

        for candidate in candidates:
            if candidate < MIN_PERIODO:
                break

            cached_row = cached_by_periodo.get(candidate)
            if (
                cached_row is not None
                and self._is_snapshot_fresh(cached_row, force_refresh=force_refresh)
                and _is_valid_snapshot_payload(cached_row.payload_json)
            ):
                self._latest_periodo_cache = (candidate, self._now())
                return candidate, False

            result = self.client.get_balance(candidate, fallback_on_error=False)
            if _is_persistable_snapshot(result):
                self._save_snapshot(
                    db,
                    dataset="balance",
                    periodo=candidate,
                    payload=result.data,
                )
                self._latest_periodo_cache = (candidate, self._now())
                return candidate, False

        # Fallback cleanly to synthetic mock for previous calendar month if all probes failed/empty
        return start_periodo, True

    def _fetch_periodos_batch(
        self,
        db: Session,
        dataset: str,
        periodos: list[str],
        *,
        force_refresh: bool = False,
        allow_mock_fallback: bool = True,
        force_mock_override: bool = False,
        already_refreshed: set[str] | None = None,
    ) -> tuple[dict[str, dict[str, Any]], list[str], bool, bool]:
        """Load cached snapshots and concurrently fetch only missing or stale periods.

        Returns:
            Tuple of (snapshots_by_periodo, missing_periodos, is_partial, is_mock).
        """
        if not periodos:
            return {}, [], False, False

        if self.client.force_mock or force_mock_override:
            mock_snapshots: dict[str, dict[str, Any]] = {}
            for p in periodos:
                res = self._fetch_single_remote(dataset, p, fallback_on_error=True)
                if isinstance(res.data, dict):
                    mock_snapshots[p] = res.data
            return mock_snapshots, [], False, True

        cached_rows = (
            db.query(FxBalanceSnapshot)
            .filter(
                FxBalanceSnapshot.dataset == dataset,
                FxBalanceSnapshot.periodo.in_(periodos),
            )
            .all()
        )
        cached_by_periodo = {row.periodo: row for row in cached_rows}

        snapshots: dict[str, dict[str, Any]] = {}
        to_fetch: list[str] = []

        for p in periodos:
            row = cached_by_periodo.get(p)
            effective_force_refresh = force_refresh and (
                already_refreshed is None or p not in already_refreshed
            )
            if (
                row is not None
                and self._is_snapshot_fresh(row, force_refresh=effective_force_refresh)
                and _is_valid_snapshot_payload(row.payload_json)
            ):
                snapshots[p] = row.payload_json
            else:
                to_fetch.append(p)

        missing_periodos: list[str] = []
        remote_error_count = 0

        if to_fetch:
            worker_count = min(self.max_workers, len(to_fetch))
            remote_results: dict[str, BalanceClientResult] = {}

            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                future_map = {
                    executor.submit(
                        self._fetch_single_remote,
                        dataset,
                        p,
                        fallback_on_error=False,
                    ): p
                    for p in to_fetch
                }
                for future in as_completed(future_map):
                    p = future_map[future]
                    try:
                        remote_results[p] = future.result()
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "Unexpected error fetching %s for %s: %s",
                            dataset,
                            p,
                            exc,
                        )
                        remote_results[p] = BalanceClientResult(
                            data={"periodo": p, "rubros": []},
                            source="error",
                            is_mock=False,
                            is_not_found=False,
                            cacheable=False,
                            error=str(exc),
                        )

            for p in to_fetch:
                res = remote_results[p]
                if _is_persistable_snapshot(res):
                    self._save_snapshot(
                        db,
                        dataset=dataset,
                        periodo=p,
                        payload=res.data,
                    )
                    snapshots[p] = res.data
                else:
                    missing_periodos.append(p)
                    if res.source == "error":
                        remote_error_count += 1

        # Activate synthetic mock fallback ONLY when 100% of remote calls failed and no cached data exists
        if (
            allow_mock_fallback
            and not snapshots
            and to_fetch
            and remote_error_count == len(to_fetch)
        ):
            mock_snapshots = {}
            for p in periodos:
                res = self._fetch_single_remote(dataset, p, fallback_on_error=True)
                if isinstance(res.data, dict):
                    mock_snapshots[p] = res.data
            return mock_snapshots, [], False, True

        missing_sorted = sorted(missing_periodos)
        is_partial = len(missing_sorted) > 0
        return snapshots, missing_sorted, is_partial, False

    def get_summary(
        self,
        db: Session,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Build 6-KPI executive summary in millions of USD with MoM/YoY absolute deltas and 12m sparklines."""
        latest_periodo, latest_is_mock = self.detect_latest_periodo(
            db, force_refresh=force_refresh
        )
        # 13 months: [P-12, P-11, ..., P-1, P] so YoY (P-12), MoM (P-1), and 12m sparkline (P-11..P) are covered
        periodos_13 = generate_periodo_range(latest_periodo, 13)
        sparkline_periodos = periodos_13[-12:]
        mom_periodo = shift_periodo(latest_periodo, -1)
        yoy_periodo = shift_periodo(latest_periodo, -12)

        # detect_latest_periodo already fetched and persisted latest_periodo for balance
        already_refreshed = {latest_periodo} if force_refresh and not latest_is_mock else None
        balance_snapshots, balance_missing, balance_partial, balance_mock = (
            self._fetch_periodos_batch(
                db,
                "balance",
                periodos_13,
                force_refresh=force_refresh,
                allow_mock_fallback=True,
                force_mock_override=latest_is_mock,
                already_refreshed=already_refreshed,
            )
        )

        # Never mix mock data into mercado if balance already has real data
        allow_mercado_mock = latest_is_mock or balance_mock
        mercado_snapshots, mercado_missing, mercado_partial, mercado_mock = (
            self._fetch_periodos_batch(
                db,
                "mercado",
                periodos_13,
                force_refresh=force_refresh,
                allow_mock_fallback=allow_mercado_mock,
                force_mock_override=latest_is_mock or balance_mock,
            )
        )

        snapshots_by_dataset = {
            "balance": balance_snapshots,
            "mercado": mercado_snapshots,
        }

        kpis: list[dict[str, Any]] = []
        for spec in SUMMARY_KPI_SPECS:
            codigo = spec["codigo"]
            dataset = spec["dataset"]
            ds_snapshots = snapshots_by_dataset[dataset]

            current_val, current_desc = _extract_concept_value(
                ds_snapshots, latest_periodo, codigo
            )
            mom_val, _ = _extract_concept_value(ds_snapshots, mom_periodo, codigo)
            yoy_val, _ = _extract_concept_value(ds_snapshots, yoy_periodo, codigo)

            delta_mom = (
                round(current_val - mom_val, 2)
                if current_val is not None and mom_val is not None
                else None
            )
            delta_yoy = (
                round(current_val - yoy_val, 2)
                if current_val is not None and yoy_val is not None
                else None
            )

            sparkline: list[dict[str, Any]] = []
            resolved_desc = current_desc
            for p in sparkline_periodos:
                val, desc = _extract_concept_value(ds_snapshots, p, codigo)
                if val is not None:
                    sparkline.append(
                        {
                            "fecha": periodo_to_iso_date(p),
                            "valor": round(val, 2),
                        }
                    )
                    if not resolved_desc and desc:
                        resolved_desc = desc

            kpis.append(
                {
                    "codigo": codigo,
                    "dataset": dataset,
                    "descripcion": resolved_desc or spec["default_descripcion"],
                    "valor": round(current_val, 2) if current_val is not None else None,
                    "delta_mom": delta_mom,
                    "delta_yoy": delta_yoy,
                    "sparkline": sparkline,
                }
            )

        is_mock = latest_is_mock or balance_mock or mercado_mock
        missing_combined = sorted(set(balance_missing) | set(mercado_missing))
        is_partial = (balance_partial or mercado_partial) and not is_mock

        return {
            "periodo": latest_periodo,
            "unit": "Mill. USD",
            "is_partial": is_partial,
            "is_mock": is_mock,
            "missing_periodos": missing_combined,
            "kpis": kpis,
        }

    def get_catalog(
        self,
        db: Session,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Return concepts grouped by dataset and sector catalog with 24-hour DB caching."""
        is_mock = False

        # 1. Conceptos catalog
        cached_conceptos = (
            db.query(FxBalanceCatalog)
            .filter(FxBalanceCatalog.catalog_type == "conceptos")
            .first()
        )
        if (
            not self.client.force_mock
            and cached_conceptos is not None
            and self._is_catalog_fresh(cached_conceptos, force_refresh=force_refresh)
            and cached_conceptos.payload_json
        ):
            raw_conceptos = cached_conceptos.payload_json
        else:
            conceptos_res = self.client.get_conceptos(fallback_on_error=False)
            if _is_persistable_catalog(conceptos_res):
                self._save_catalog(
                    db,
                    catalog_type="conceptos",
                    payload=conceptos_res.data,
                )
                raw_conceptos = conceptos_res.data
            elif cached_conceptos is not None and cached_conceptos.payload_json and not self.client.force_mock:
                raw_conceptos = cached_conceptos.payload_json
            else:
                fallback_res = self.client.get_conceptos(fallback_on_error=True)
                raw_conceptos = fallback_res.data
                is_mock = is_mock or fallback_res.is_mock

        conceptos_by_dataset = organize_conceptos_by_dataset(raw_conceptos)

        # 2. Sectores maestro catalog
        cached_sectores = (
            db.query(FxBalanceCatalog)
            .filter(FxBalanceCatalog.catalog_type == "sectores")
            .first()
        )
        official_sector_names_available = False

        if (
            not self.client.force_mock
            and cached_sectores is not None
            and self._is_catalog_fresh(cached_sectores, force_refresh=force_refresh)
            and isinstance(cached_sectores.payload_json, list)
            and len(cached_sectores.payload_json) > 0
        ):
            sectores_list = cached_sectores.payload_json
            official_sector_names_available = True
        else:
            sectores_res = self.client.get_sectores_maestro()
            if _is_persistable_catalog(sectores_res) and sectores_res.official_names_available:
                self._save_catalog(
                    db,
                    catalog_type="sectores",
                    payload=sectores_res.data,
                )
                sectores_list = sectores_res.data
                official_sector_names_available = True
            elif (
                not self.client.force_mock
                and cached_sectores is not None
                and isinstance(cached_sectores.payload_json, list)
                and len(cached_sectores.payload_json) > 0
            ):
                # Preserve previously cached live sectores catalog when /sectores/maestro fails
                sectores_list = cached_sectores.payload_json
                official_sector_names_available = True
            else:
                raw_sectores = sectores_res.data if isinstance(sectores_res.data, list) else []
                sectores_list = []
                for item in raw_sectores:
                    if isinstance(item, dict) and item.get("codigo") is not None:
                        try:
                            sid = int(item["codigo"])
                        except (TypeError, ValueError):
                            continue
                        desc = str(item.get("descripcion") or "").strip() or resolve_sector_name(sid)
                        sectores_list.append({"codigo": sid, "descripcion": desc})
                if not any(item["codigo"] == 0 for item in sectores_list):
                    sectores_list.insert(0, {"codigo": 0, "descripcion": resolve_sector_name(0)})
                official_sector_names_available = False
                if sectores_res.is_mock:
                    is_mock = True

        return {
            "conceptos": conceptos_by_dataset,
            "sectores": sectores_list,
            "official_sector_names_available": official_sector_names_available,
            "is_mock": is_mock,
        }

    def get_snapshot(
        self,
        db: Session,
        *,
        dataset: str,
        periodo: str,
        codigo_sector: int | None = None,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Return normalized monthly rubro tree for dataset and periodo in millions of USD."""
        if dataset not in VALID_DATASETS:
            raise ValueError(
                f"Dataset inválido: '{dataset}'. Valores permitidos: balance, mercado, sectores."
            )
        clean_periodo = normalize_periodo(periodo)
        effective_sector = (0 if codigo_sector is None else codigo_sector) if dataset == "sectores" else None

        is_mock = False
        is_partial = False
        payload: dict[str, Any] | None = None

        if self.client.force_mock:
            res = self._fetch_single_remote(dataset, clean_periodo, fallback_on_error=True)
            payload = res.data if isinstance(res.data, dict) else {"periodo": clean_periodo, "rubros": []}
            is_mock = True
        else:
            cached_row = (
                db.query(FxBalanceSnapshot)
                .filter(
                    FxBalanceSnapshot.dataset == dataset,
                    FxBalanceSnapshot.periodo == clean_periodo,
                )
                .first()
            )
            if (
                cached_row is not None
                and self._is_snapshot_fresh(cached_row, force_refresh=force_refresh)
                and isinstance(cached_row.payload_json, dict)
            ):
                payload = cached_row.payload_json
            else:
                res = self._fetch_single_remote(dataset, clean_periodo, fallback_on_error=False)
                if _is_persistable_snapshot(res):
                    self._save_snapshot(
                        db,
                        dataset=dataset,
                        periodo=clean_periodo,
                        payload=res.data,
                    )
                    payload = res.data
                elif res.is_not_found:
                    payload = {"periodo": clean_periodo, "rubros": []}
                elif cached_row is not None and isinstance(cached_row.payload_json, dict):
                    payload = cached_row.payload_json
                    is_partial = True
                else:
                    # 100% failure with no cached data available -> synthetic mock fallback (not persisted)
                    fallback_res = self._fetch_single_remote(
                        dataset, clean_periodo, fallback_on_error=True
                    )
                    payload = (
                        fallback_res.data
                        if isinstance(fallback_res.data, dict)
                        else {"periodo": clean_periodo, "rubros": []}
                    )
                    is_mock = fallback_res.is_mock

        full_rubros = payload.get("rubros", []) if isinstance(payload, dict) else []
        available_sectores: list[dict[str, Any]] = []

        if dataset == "sectores":
            sector_ids = sorted(
                {
                    int(node["sector"])
                    for node in full_rubros
                    if isinstance(node, dict) and node.get("sector") is not None
                }
            )
            sector_map = self._get_cached_sector_map(db)
            available_sectores = [
                {
                    "codigo": sid,
                    "descripcion": resolve_sector_name(sid, sector_map),
                }
                for sid in sector_ids
            ]
            rubros = [
                node
                for node in full_rubros
                if isinstance(node, dict) and node.get("sector") == effective_sector
            ]
        else:
            rubros = full_rubros

        return {
            "dataset": dataset,
            "periodo": clean_periodo,
            "codigo_sector": effective_sector,
            "rubros": rubros,
            "available_sectores": available_sectores,
            "is_mock": is_mock,
            "is_partial": is_partial,
            "is_empty": len(rubros) == 0,
        }

    def get_series(
        self,
        db: Session,
        *,
        dataset: str,
        codigo_concepto: int,
        codigo_sector: int | None = None,
        months: int = 24,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Extract chronological monthly time-series for codigo_concepto across the requested window."""
        if dataset not in VALID_DATASETS:
            raise ValueError(
                f"Dataset inválido: '{dataset}'. Valores permitidos: balance, mercado, sectores."
            )
        if not (1 <= months <= 240):
            raise ValueError("El parámetro months debe estar entre 1 y 240.")

        effective_sector = (0 if codigo_sector is None else codigo_sector) if dataset == "sectores" else None

        latest_periodo, latest_is_mock = self.detect_latest_periodo(
            db, force_refresh=False
        )
        periodos = generate_periodo_range(latest_periodo, months)

        snapshots, missing_periodos, is_partial, is_mock = self._fetch_periodos_batch(
            db,
            dataset,
            periodos,
            force_refresh=force_refresh,
            allow_mock_fallback=True,
            force_mock_override=latest_is_mock,
        )

        points: list[dict[str, Any]] = []
        descripcion = ""

        for p in periodos:
            snap = snapshots.get(p)
            if not snap:
                continue
            rubros = snap.get("rubros", [])
            if dataset == "sectores":
                rubros = [
                    node
                    for node in rubros
                    if isinstance(node, dict) and node.get("sector") == effective_sector
                ]
            node = find_concept_node(rubros, codigo_concepto)
            if node is not None:
                points.append(
                    {
                        "fecha": periodo_to_iso_date(p),
                        "valor": round(float(node.get("monto", 0.0)), 6),
                    }
                )
                if not descripcion and node.get("descripcion"):
                    descripcion = str(node["descripcion"]).strip()

        if not descripcion:
            descripcion = f"Concepto {codigo_concepto}"

        return {
            "dataset": dataset,
            "codigo_concepto": codigo_concepto,
            "descripcion": descripcion,
            "codigo_sector": effective_sector,
            "unit": "Mill. USD",
            "is_partial": is_partial,
            "is_mock": is_mock,
            "missing_periodos": missing_periodos,
            "points": points,
        }
