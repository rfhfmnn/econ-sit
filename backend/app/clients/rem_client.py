"""HTTP client for ArgentinaDatos REM (Relevamiento de Expectativas de Mercado) API with SQLite caching and mock fallback."""

import io
import logging
import os
import re
import warnings
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional
import httpx
import openpyxl
from sqlalchemy.orm import Session

from backend.app.clients.mock_data import get_mock_cpi, get_mock_rem_report, get_mock_rem_reports
from backend.app.database import RemReport

logger = logging.getLogger(__name__)

DEFAULT_REM_BASE_URL = "https://api.argentinadatos.com/v1/finanzas/rem"
DEFAULT_BCRA_XLSX_BASE_URL = "https://www.bcra.gob.ar/archivos/Pdfs/PublicacionesEstadisticas/informes"
_MONTH_ABBR_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _normalize_header(value: Any) -> str:
    """Normalize an Excel header cell to ASCII-like lowercase for robust column matching."""
    text = str(value or "").strip().lower()
    replacements = {
        "á": "a",
        "é": "e",
        "í": "i",
        "ó": "o",
        "ú": "u",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return re.sub(r"\s+", " ", text)


def _to_rounded_float(value: Any) -> Optional[float]:
    """Convert numeric Excel cell values to clean rounded floats."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    try:
        cleaned = str(value).strip().replace(",", ".")
        if not cleaned or cleaned in ("-", "n/d", "s/d", "na", "n/a"):
            return None
        return round(float(cleaned), 2)
    except (ValueError, TypeError):
        return None


def _to_int(value: Any, default: int) -> int:
    """Convert participant count cell to int with fallback."""
    num = _to_rounded_float(value)
    if num is None:
        return default
    return int(round(num))


class REMClient:
    """Resilient client for fetching market expectations from ArgentinaDatos API with official BCRA XLSX fallback."""

    def __init__(
        self,
        base_url: str = DEFAULT_REM_BASE_URL,
        timeout: float = 10.0,
        force_mock: Optional[bool] = None,
        cache_ttl_seconds: int = 86400,  # 24 hours
        bcra_xlsx_base_url: Optional[str] = None,
        enable_bcra_fallback: Optional[bool] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.cache_ttl_seconds = cache_ttl_seconds
        self.bcra_xlsx_base_url = (bcra_xlsx_base_url or DEFAULT_BCRA_XLSX_BASE_URL).rstrip("/")

        if enable_bcra_fallback is not None:
            self.enable_bcra_fallback = enable_bcra_fallback
        else:
            self.enable_bcra_fallback = (
                bcra_xlsx_base_url is not None or self.base_url == DEFAULT_REM_BASE_URL
            )

        if force_mock is not None:
            self.force_mock = force_mock
        else:
            self.force_mock = os.getenv("FORCE_MOCK", "false").lower() in ("true", "1")

        self.client = httpx.Client(
            timeout=self.timeout,
            headers={
                "User-Agent": "EconomicRiskDashboard/1.0",
                "Accept": "application/json",
            },
        )
        # BCRA hosts frequently require relaxed SSL verification for government cert chains
        self.bcra_client = httpx.Client(
            verify=False,
            follow_redirects=True,
            timeout=self.timeout,
            headers={
                "User-Agent": "EconomicRiskDashboard/1.0",
            },
        )
        self._cpi_cache: Optional[List[Dict[str, Any]]] = None
        self._cpi_cached_at: Optional[datetime] = None
        self._available_reports_cache: Optional[List[str]] = None
        self._available_reports_cached_at: Optional[datetime] = None

    @staticmethod
    def normalize_period(period_str: str) -> str:
        """Convert varied period representations (e.g., '/finanzas/rem/2026/09', '2026/09', 'ultimo') to canonical YYYY-MM or 'ultimo'."""
        clean = period_str.strip().lower()
        if "ultimo" in clean:
            return "ultimo"

        # Match year and month: YYYY/MM or YYYY-MM
        match = re.search(r"(\d{4})[/-](\d{1,2})", clean)
        if match:
            year, month = match.groups()
            return f"{year}-{int(month):02d}"

        return period_str

    def _bcra_xlsx_url(self, period: str) -> str:
        """Build the official BCRA REM tables Excel URL for a canonical YYYY-MM period."""
        return f"{self.bcra_xlsx_base_url}/relevamiento-expectativas-mercado-tablas-{period}.xlsx"

    @staticmethod
    def _candidate_newer_periods(latest_known: str, max_months: int = 6) -> List[str]:
        """Generate canonical YYYY-MM periods strictly after latest_known up to current UTC month."""
        match = re.match(r"^(\d{4})-(\d{2})$", latest_known)
        if not match:
            return []
        year, month = int(match.group(1)), int(match.group(2))
        now = datetime.now(timezone.utc)
        target_ym = (now.year, now.month)

        candidates: List[str] = []
        for _ in range(max_months):
            month += 1
            if month > 12:
                month = 1
                year += 1
            if (year, month) > target_ym:
                break
            candidates.append(f"{year:04d}-{month:02d}")
        return candidates

    def _discover_newer_bcra_reports(self, latest_known: str) -> List[str]:
        """Probe official BCRA REM XLSX URLs for reports published after ArgentinaDatos's latest period."""
        if not self.enable_bcra_fallback or self.force_mock:
            return []

        discovered: List[str] = []
        for period in self._candidate_newer_periods(latest_known):
            url = self._bcra_xlsx_url(period)
            try:
                response = self.bcra_client.head(url)
                if response.status_code == 200:
                    discovered.append(period)
                    logger.info("Discovered newer official BCRA REM report: %s (%s)", period, url)
            except Exception as exc:
                logger.debug("BCRA REM probe failed for %s: %s", period, exc)
        return discovered

    @staticmethod
    def parse_bcra_rem_xlsx(content: bytes, period: str, xlsx_url: str = "") -> List[Dict[str, Any]]:
        """Parse an official BCRA REM tables workbook into ArgentinaDatos-compatible indicator records."""
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)

        sheet_targets: List[tuple[str, str]] = []
        for name in wb.sheetnames:
            low = name.lower()
            if "top" in low:
                sheet_targets.append((name, "top_10"))
            elif "cuadros" in low or "resultados" in low:
                sheet_targets.append((name, "todos"))

        if not sheet_targets and wb.sheetnames:
            sheet_targets.append((wb.sheetnames[0], "todos"))

        records: List[Dict[str, Any]] = []
        fecha_iso = f"{period}-01"

        for sheet_name, muestra in sheet_targets:
            ws = wb[sheet_name]
            current_indicator: Optional[str] = None
            col_map: Optional[Dict[str, int]] = None

            for row in ws.iter_rows(values_only=True):
                non_empty = [(idx, val) for idx, val in enumerate(row) if val is not None and str(val).strip() != ""]
                if not non_empty:
                    continue

                # Detect header row ('Período', 'Referencia', ...)
                normalized_cells = {idx: _normalize_header(val) for idx, val in non_empty}
                if any(h == "periodo" for h in normalized_cells.values()):
                    col_map = {}
                    for idx, h in normalized_cells.items():
                        if h == "periodo":
                            col_map["periodo"] = idx
                        elif h == "referencia":
                            col_map["referencia"] = idx
                        elif h == "mediana":
                            col_map["mediana"] = idx
                        elif h == "promedio":
                            col_map["promedio"] = idx
                        elif h == "desvio":
                            col_map["desvio"] = idx
                        elif h == "maximo":
                            col_map["maximo"] = idx
                        elif h == "minimo":
                            col_map["minimo"] = idx
                        elif "percentil 90" in h:
                            col_map["percentil90"] = idx
                        elif "percentil 75" in h:
                            col_map["percentil75"] = idx
                        elif "percentil 25" in h:
                            col_map["percentil25"] = idx
                        elif "percentil 10" in h:
                            col_map["percentil10"] = idx
                        elif "participantes" in h:
                            col_map["participantes"] = idx
                    continue

                # Detect indicator title row (single text cell, not report header or footer)
                if len(non_empty) == 1 and isinstance(non_empty[0][1], str):
                    title = non_empty[0][1].strip()
                    title_low = title.lower()
                    if (
                        "relevamiento de expectativas" in title_low
                        or title_low.startswith("fuente:")
                        or title_low.startswith("nota")
                        or title_low.startswith("*")
                    ):
                        continue
                    current_indicator = title
                    col_map = None
                    continue

                if not current_indicator or not col_map or "periodo" not in col_map:
                    continue

                raw_period = row[col_map["periodo"]] if col_map["periodo"] < len(row) else None
                if raw_period is None or str(raw_period).strip() == "":
                    continue

                def _cell(key: str) -> Any:
                    idx = col_map.get(key)  # type: ignore[union-attr]
                    if idx is None or idx >= len(row):
                        return None
                    return row[idx]

                mediana = _to_rounded_float(_cell("mediana"))
                promedio = _to_rounded_float(_cell("promedio"))
                if mediana is None and promedio is None:
                    continue

                if mediana is None:
                    mediana = promedio
                if promedio is None:
                    promedio = mediana

                # Parse period and period type
                if isinstance(raw_period, (datetime, date)):
                    periodo_str = f"{_MONTH_ABBR_EN[raw_period.month - 1]}-{str(raw_period.year)[2:]}"
                    periodo_tipo = "mensual"
                else:
                    p_str = str(raw_period).strip()
                    p_low = p_str.lower()
                    periodo_str = p_str
                    if "12 meses" in p_low:
                        periodo_tipo = "proximos_12_meses"
                    elif "24 meses" in p_low:
                        periodo_tipo = "proximos_24_meses"
                    elif re.match(r"^\d{4}$", p_str):
                        periodo_tipo = "anual"
                    elif "trim" in p_low:
                        periodo_tipo = "trimestral"
                    else:
                        periodo_tipo = "otro"

                raw_ref = _cell("referencia")
                referencia = str(raw_ref).strip() if raw_ref is not None else ""
                unidad = referencia.split(";")[0].strip() if referencia else ""

                desvio = _to_rounded_float(_cell("desvio"))
                maximo = _to_rounded_float(_cell("maximo"))
                minimo = _to_rounded_float(_cell("minimo"))
                p90 = _to_rounded_float(_cell("percentil90"))
                p75 = _to_rounded_float(_cell("percentil75"))
                p25 = _to_rounded_float(_cell("percentil25"))
                p10 = _to_rounded_float(_cell("percentil10"))
                participantes = _to_int(_cell("participantes"), 10 if muestra == "top_10" else 38)

                records.append({
                    "informe": period,
                    "fecha": fecha_iso,
                    "muestra": muestra,
                    "indicador": current_indicator,
                    "periodo": periodo_str,
                    "periodoTipo": periodo_tipo,
                    "referencia": referencia,
                    "unidad": unidad,
                    "mediana": mediana,
                    "promedio": promedio,
                    "desvio": desvio if desvio is not None else 0.0,
                    "maximo": maximo if maximo is not None else mediana,
                    "minimo": minimo if minimo is not None else mediana,
                    "percentil90": p90 if p90 is not None else mediana,
                    "percentil75": p75 if p75 is not None else mediana,
                    "percentil25": p25 if p25 is not None else mediana,
                    "percentil10": p10 if p10 is not None else mediana,
                    "participantes": participantes,
                    "fuente": "BCRA REM",
                    "xlsxUrl": xlsx_url,
                })

        return records

    def _fetch_bcra_xlsx_report(self, period: str) -> List[Dict[str, Any]]:
        """Download and parse the official BCRA REM XLSX report for a YYYY-MM period."""
        if not self.enable_bcra_fallback or self.force_mock or not re.match(r"^\d{4}-\d{2}$", period):
            return []

        import time
        from backend.app.metrics import track_external_call

        url = self._bcra_xlsx_url(period)
        start_time = time.perf_counter()
        try:
            response = self.bcra_client.get(url)
            duration = time.perf_counter() - start_time
            response.raise_for_status()
            track_external_call("bcra_rem_xlsx", url, duration, success=True)
            records = self.parse_bcra_rem_xlsx(response.content, period=period, xlsx_url=url)
            if records:
                logger.info("Loaded %d REM records directly from official BCRA XLSX for period %s.", len(records), period)
            return records
        except Exception as exc:
            duration = time.perf_counter() - start_time
            track_external_call("bcra_rem_xlsx", url, duration, success=False, error_type=type(exc).__name__)
            logger.warning("Failed fetching official BCRA REM XLSX for %s (%s: %s).", period, type(exc).__name__, exc)
            return []

    def get_available_reports(self, refresh: bool = False) -> List[str]:
        """Fetch index of published REM reports and return canonical list of periods (e.g. ['2026-11', '2026-10', ...])."""
        if self.force_mock:
            raw_list = get_mock_rem_reports()
            return self._parse_available_reports(raw_list)

        now = datetime.now(timezone.utc)
        catalog_ttl = min(self.cache_ttl_seconds, 3600)
        if (
            not refresh
            and self._available_reports_cache is not None
            and self._available_reports_cached_at is not None
            and (now - self._available_reports_cached_at).total_seconds() < catalog_ttl
        ):
            return list(self._available_reports_cache)

        try:
            response = self.client.get(self.base_url)
            response.raise_for_status()
            data = response.json()
            if isinstance(data, list) and len(data) > 0:
                periods = self._parse_available_reports(data)
                if periods:
                    newer = self._discover_newer_bcra_reports(periods[0])
                    if newer:
                        periods = sorted(set(periods + newer), reverse=True)
                self._available_reports_cache = periods
                self._available_reports_cached_at = now
                return list(periods)
            return self._parse_available_reports(get_mock_rem_reports())
        except Exception as exc:
            logger.warning(
                "Failed to fetch available REM reports from %s (%s: %s). Falling back to mock catalog.",
                self.base_url,
                type(exc).__name__,
                exc,
            )
            return self._parse_available_reports(get_mock_rem_reports())

    def _parse_available_reports(self, raw_list: List[str]) -> List[str]:
        """Normalize and sort periods in reverse chronological order."""
        periods: set[str] = set()
        for item in raw_list:
            norm = self.normalize_period(item)
            if norm and norm != "ultimo" and re.match(r"^\d{4}-\d{2}$", norm):
                periods.add(norm)

        sorted_periods = sorted(list(periods), reverse=True)
        return sorted_periods

    def get_report(
        self,
        period: str = "ultimo",
        db: Optional[Session] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch granular REM indicators for a given period (canonical YYYY-MM or 'ultimo').

        Checks SQLite cache first if database session is provided.
        Falls back to synthetic mock data on network errors.
        """
        norm_period = self.normalize_period(period)
        import time
        from backend.app.metrics import track_cache_access, track_external_call, track_fallback_invocation

        # Resolve latest known period when requesting 'ultimo' so newer BCRA releases invalidate stale 'ultimo' cache
        resolved_latest: Optional[str] = None
        if norm_period == "ultimo" and not self.force_mock and self.enable_bcra_fallback:
            available = self.get_available_reports()
            if available:
                resolved_latest = available[0]

        # 1. Check local SQLite cache
        if db is not None:
            try:
                cached = (
                    db.query(RemReport)
                    .filter(RemReport.period == norm_period)
                    .first()
                )
                if cached and cached.cached_at:
                    now = datetime.now(timezone.utc)
                    # Handle both naive and aware cached_at
                    cached_time = cached.cached_at
                    if cached_time.tzinfo is None:
                        cached_time = cached_time.replace(tzinfo=timezone.utc)
                    age = (now - cached_time).total_seconds()
                    if age < self.cache_ttl_seconds and isinstance(cached.raw_payload, list) and len(cached.raw_payload) > 0:
                        cached_informe = cached.raw_payload[0].get("informe") if isinstance(cached.raw_payload[0], dict) else None
                        is_stale_ultimo = (
                            norm_period == "ultimo"
                            and resolved_latest is not None
                            and cached_informe is not None
                            and cached_informe < resolved_latest
                        )
                        if not is_stale_ultimo:
                            logger.debug("Serving REM report '%s' from SQLite cache (age: %ds).", norm_period, age)
                            track_cache_access(hit=True, cache_type="rem")
                            return cached.raw_payload
                track_cache_access(hit=False, cache_type="rem")
            except Exception as exc:
                logger.warning("Error reading REM cache from SQLite: %s", exc)

        # 2. Fetch from remote (ArgentinaDatos -> BCRA official XLSX fallback) or generate mock
        records: List[Dict[str, Any]] = []
        if self.force_mock:
            track_fallback_invocation(provider="rem", reason="force_mock")
            records = get_mock_rem_report(norm_period)
        else:
            effective_period = resolved_latest if (norm_period == "ultimo" and resolved_latest) else norm_period
            target_url = (
                f"{self.base_url}/ultimo"
                if effective_period == "ultimo"
                else f"{self.base_url}/{effective_period.split('-')[0]}/{effective_period.split('-')[1]}"
            )
            start_time = time.perf_counter()
            try:
                response = self.client.get(target_url)
                duration = time.perf_counter() - start_time
                response.raise_for_status()
                track_external_call("rem", target_url, duration, success=True)
                data = response.json()
                if isinstance(data, list) and len(data) > 0:
                    records = data
            except Exception as exc:
                duration = time.perf_counter() - start_time
                track_external_call("rem", target_url, duration, success=False, error_type=type(exc).__name__)
                logger.warning(
                    "REM request for period '%s' failed (%s: %s). Trying BCRA official XLSX fallback.",
                    effective_period,
                    type(exc).__name__,
                    exc,
                )

            if not records and effective_period != "ultimo":
                records = self._fetch_bcra_xlsx_report(effective_period)

            if not records:
                track_fallback_invocation(provider="rem", reason="network_or_api_error")
                logger.warning(
                    "All remote REM sources failed for period '%s'. Falling back to mock data.",
                    effective_period,
                )
                records = get_mock_rem_report(effective_period)

        # 3. Store in SQLite cache if session is available
        if db is not None and records:
            periods_to_cache = [norm_period]
            if norm_period == "ultimo" and resolved_latest and resolved_latest != norm_period:
                periods_to_cache.append(resolved_latest)
            try:
                now_utc = datetime.now(timezone.utc)
                for cache_key in periods_to_cache:
                    existing = (
                        db.query(RemReport)
                        .filter(RemReport.period == cache_key)
                        .first()
                    )
                    if existing:
                        existing.raw_payload = records
                        existing.cached_at = now_utc
                    else:
                        new_cache = RemReport(
                            period=cache_key,
                            raw_payload=records,
                            cached_at=now_utc,
                        )
                        db.add(new_cache)
                db.commit()
            except Exception as exc:
                logger.warning("Failed saving REM report to SQLite cache: %s", exc)
                db.rollback()

        return records

    def get_indec_inflation(
        self,
        db: Optional[Session] = None,
        refresh: bool = False,
    ) -> List[Dict[str, Any]]:
        """Fetch historical monthly INDEC inflation series from ArgentinaDatos with caching and mock fallback."""
        import time
        from backend.app.metrics import track_cache_access, track_external_call, track_fallback_invocation

        now = datetime.now(timezone.utc)

        # 1. Check in-memory cache
        if not refresh and self._cpi_cache is not None and self._cpi_cached_at is not None:
            age = (now - self._cpi_cached_at).total_seconds()
            if age < self.cache_ttl_seconds:
                logger.debug("Serving INDEC CPI from in-memory cache (age: %ds).", age)
                track_cache_access(hit=True, cache_type="cpi_memory")
                return [dict(item) for item in self._cpi_cache]

        # 2. Check SQLite cache
        if not refresh and db is not None:
            try:
                cached = (
                    db.query(RemReport)
                    .filter(RemReport.period == "cpi_history")
                    .first()
                )
                if cached and cached.cached_at:
                    cached_time = cached.cached_at
                    if cached_time.tzinfo is None:
                        cached_time = cached_time.replace(tzinfo=timezone.utc)
                    age = (now - cached_time).total_seconds()
                    if age < self.cache_ttl_seconds and isinstance(cached.raw_payload, list) and len(cached.raw_payload) > 0:
                        logger.debug("Serving INDEC CPI from SQLite cache (age: %ds).", age)
                        track_cache_access(hit=True, cache_type="cpi_sqlite")
                        self._cpi_cache = cached.raw_payload
                        self._cpi_cached_at = cached_time
                        return [dict(item) for item in cached.raw_payload]
                track_cache_access(hit=False, cache_type="cpi_sqlite")
            except Exception as exc:
                logger.warning("Error reading CPI cache from SQLite: %s", exc)

        # 3. Fetch from remote or generate mock
        records: List[Dict[str, Any]] = []
        if self.force_mock:
            track_fallback_invocation(provider="indec_cpi", reason="force_mock")
            records = get_mock_cpi()
        else:
            url = "https://api.argentinadatos.com/v1/finanzas/indices/inflacion"
            start_time = time.perf_counter()
            try:
                response = self.client.get(url)
                duration = time.perf_counter() - start_time
                response.raise_for_status()
                track_external_call("indec_cpi", url, duration, success=True)
                data = response.json()
                if isinstance(data, list) and len(data) > 0:
                    records = data
                else:
                    track_fallback_invocation(provider="indec_cpi", reason="empty_payload")
                    records = get_mock_cpi()
            except Exception as exc:
                duration = time.perf_counter() - start_time
                track_external_call("indec_cpi", url, duration, success=False, error_type=type(exc).__name__)
                track_fallback_invocation(provider="indec_cpi", reason="network_or_api_error")
                logger.warning("Error fetching INDEC inflation series: %s. Using mock fallback.", exc)
                records = get_mock_cpi()

        # Update in-memory cache
        self._cpi_cache = records
        self._cpi_cached_at = now

        # 4. Store into SQLite cache if db session is provided
        if db is not None and records:
            try:
                existing = (
                    db.query(RemReport)
                    .filter(RemReport.period == "cpi_history")
                    .first()
                )
                if existing:
                    existing.raw_payload = records
                    existing.cached_at = now
                else:
                    new_cache = RemReport(
                        period="cpi_history",
                        raw_payload=records,
                        cached_at=now,
                    )
                    db.add(new_cache)
                db.commit()
            except Exception as exc:
                logger.warning("Failed saving CPI history to SQLite cache: %s", exc)
                db.rollback()

        return [dict(item) for item in records]

    def _get_mock_inflation(self) -> List[Dict[str, Any]]:
        return get_mock_cpi()

    def close(self) -> None:
        """Close the HTTP connection pools."""
        self.client.close()
        self.bcra_client.close()
