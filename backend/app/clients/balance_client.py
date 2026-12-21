"""Resilient HTTP client for BCRA indicadorescambiarios/v1 API with schema and unit normalization."""

from __future__ import annotations

import logging
import math
import os
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Self

import httpx

from backend.app.clients.mock_data import (
    get_mock_balance_conceptos,
    get_mock_balance_sectores_maestro,
    get_mock_balance_snapshot,
    get_mock_mercado_snapshot,
    get_mock_sectores_snapshot,
)
from backend.app.metrics import track_external_call, track_fallback_invocation

logger = logging.getLogger(__name__)

DEFAULT_BALANCE_BASE_URL = "https://api.bcra.gob.ar/indicadorescambiarios/v1"
USD_TO_MILLIONS_DIVISOR = 1_000_000.0


@dataclass
class BalanceClientResult:
    """Structured response from ExchangeBalanceClient with provenance metadata."""

    data: Any
    source: str
    is_mock: bool = False
    is_not_found: bool = False
    cacheable: bool = False
    official_names_available: bool = True
    error: str | None = None
    status_code: int | None = None


def coerce_monto(value: Any, *, scale_to_millions: bool = False) -> float:
    """Coerce raw amount value safely to float and optionally scale USD to millions of USD."""
    if value is None or isinstance(value, bool):
        return 0.0

    numeric: float
    if isinstance(value, (int, float)):
        numeric = float(value)
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return 0.0
        try:
            numeric = float(cleaned)
        except ValueError:
            # Handle comma decimal separator when dot is absent (e.g. "1234,56")
            if "," in cleaned and "." not in cleaned:
                try:
                    numeric = float(cleaned.replace(",", "."))
                except ValueError:
                    return 0.0
            else:
                return 0.0
    else:
        return 0.0

    if not math.isfinite(numeric):
        return 0.0

    if scale_to_millions:
        return round(numeric / USD_TO_MILLIONS_DIVISOR, 6)
    return numeric


def _coerce_int(value: Any, default: int | None = None) -> int | None:
    """Coerce numeric value to int without raising."""
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return int(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned and (cleaned.isdigit() or (cleaned.startswith("-") and cleaned[1:].isdigit())):
            return int(cleaned)
    return default


def normalize_node(
    raw_node: dict[str, Any],
    *,
    scale_to_millions: bool = False,
    default_sector: int | None = None,
) -> dict[str, Any]:
    """Normalize a single BCRA exchange balance node recursively to uniform schema."""
    codigo_raw = raw_node.get("codigo")
    codigo_int = _coerce_int(codigo_raw)
    codigo: Any = codigo_int if codigo_int is not None else (codigo_raw if codigo_raw is not None else 0)

    desc_raw = (
        raw_node.get("descripcion")
        if raw_node.get("descripcion") is not None
        else raw_node.get("descripción")
    )
    if desc_raw is None:
        desc_raw = raw_node.get("Descripcion") or raw_node.get("Descripción")
    descripcion = str(desc_raw).strip() if desc_raw is not None else ""

    monto = coerce_monto(raw_node.get("monto"), scale_to_millions=scale_to_millions)

    sector_raw = raw_node.get("sector")
    if sector_raw is None:
        sector_raw = raw_node.get("codigoSector")
    sector = _coerce_int(sector_raw, default=default_sector)

    raw_hijos = raw_node.get("hijos")
    hijos: list[dict[str, Any]] = []
    if isinstance(raw_hijos, list):
        for child in raw_hijos:
            if isinstance(child, dict):
                hijos.append(
                    normalize_node(
                        child,
                        scale_to_millions=scale_to_millions,
                        default_sector=sector,
                    )
                )

    normalized: dict[str, Any] = {
        "codigo": codigo,
        "descripcion": descripcion,
        "monto": monto,
        "hijos": hijos,
    }
    if sector is not None:
        normalized["sector"] = sector
    return normalized


def normalize_snapshot_payload(
    raw_payload: Any,
    *,
    periodo: str,
    is_sectores: bool = False,
) -> dict[str, Any]:
    """Unwrap heterogeneous /balance, /mercado, and /sectores payloads into uniform tree format."""
    payload = raw_payload
    if isinstance(payload, dict) and "results" in payload:
        payload = payload["results"]

    resolved_periodo = str(periodo).replace("-", "").strip()
    raw_nodes: list[dict[str, Any]] = []

    if is_sectores:
        # /sectores typically returns [{"periodo": "YYYYMM", "Sectores": [...]}]
        if isinstance(payload, list):
            for entry in payload:
                if not isinstance(entry, dict):
                    continue
                if entry.get("periodo"):
                    resolved_periodo = str(entry["periodo"]).replace("-", "").strip()
                sector_list = (
                    entry.get("Sectores")
                    if "Sectores" in entry
                    else entry.get("sectores", entry.get("rubros"))
                )
                if isinstance(sector_list, list):
                    raw_nodes.extend(item for item in sector_list if isinstance(item, dict))
                elif "codigo" in entry or "monto" in entry:
                    raw_nodes.append(entry)
        elif isinstance(payload, dict):
            if payload.get("periodo"):
                resolved_periodo = str(payload["periodo"]).replace("-", "").strip()
            sector_list = (
                payload.get("Sectores")
                if "Sectores" in payload
                else payload.get("sectores", payload.get("rubros"))
            )
            if isinstance(sector_list, list):
                raw_nodes.extend(item for item in sector_list if isinstance(item, dict))
    else:
        # /balance and /mercado typically return {"periodo": "YYYYMM", "rubros": [...]}
        if isinstance(payload, dict):
            if payload.get("periodo"):
                resolved_periodo = str(payload["periodo"]).replace("-", "").strip()
            rubros_list = payload.get("rubros")
            if isinstance(rubros_list, list):
                raw_nodes.extend(item for item in rubros_list if isinstance(item, dict))
        elif isinstance(payload, list):
            for entry in payload:
                if not isinstance(entry, dict):
                    continue
                if "rubros" in entry and isinstance(entry["rubros"], list):
                    if entry.get("periodo"):
                        resolved_periodo = str(entry["periodo"]).replace("-", "").strip()
                    raw_nodes.extend(item for item in entry["rubros"] if isinstance(item, dict))
                elif "codigo" in entry or "monto" in entry:
                    raw_nodes.append(entry)

    normalized_nodes = [
        normalize_node(node, scale_to_millions=is_sectores) for node in raw_nodes
    ]
    return {
        "periodo": resolved_periodo,
        "rubros": normalized_nodes,
    }


def normalize_catalog_keys(raw_data: Any) -> Any:
    """Recursively normalize accented descripcion keys in catalog payloads."""
    if isinstance(raw_data, list):
        return [normalize_catalog_keys(item) for item in raw_data]
    if isinstance(raw_data, dict):
        normalized: dict[str, Any] = {}
        for key, value in raw_data.items():
            clean_key = "descripcion" if key in ("descripción", "Descripción", "Descripcion") else key
            normalized[clean_key] = normalize_catalog_keys(value)
        return normalized
    return raw_data


def resolve_sector_name(
    sector_id: int, sector_map: dict[int, str] | None = None
) -> str:
    """Resolve a sector display name without inventing unverified official names."""
    if sector_map and sector_id in sector_map and sector_map[sector_id]:
        return sector_map[sector_id]
    if sector_id == 0:
        return "Total sectores"
    return f"Sector #{sector_id}"


class ExchangeBalanceClient:
    """HTTP client for BCRA indicadorescambiarios/v1 with resilient SSL, retries, and fallback."""

    def __init__(
        self,
        base_url: str = DEFAULT_BALANCE_BASE_URL,
        timeout: float = 10.0,
        max_retries: int = 2,
        retry_backoff: float = 0.25,
        force_mock: bool | None = None,
        fallback_on_error: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.retry_backoff = max(0.0, retry_backoff)
        self.fallback_on_error = fallback_on_error

        if force_mock is not None:
            self.force_mock = force_mock
        else:
            self.force_mock = (
                os.getenv("FORCE_MOCK", "false").lower() in ("true", "1")
                or os.getenv("BCRA_USE_MOCKS", "false").lower() in ("true", "1")
            )

        # Custom SSL context tolerant of Argentine government certificate chains
        ssl_context = ssl.create_default_context()
        ssl_context.check_hostname = False
        ssl_context.verify_mode = ssl.CERT_NONE
        self._ssl_context = ssl_context

        self.client = httpx.Client(
            verify=False,
            timeout=self.timeout,
            headers={
                "User-Agent": "EconomicRiskDashboard/1.0",
                "Accept": "application/json",
            },
        )

    def _request_json(
        self,
        endpoint: str,
        params: dict[str, Any] | None = None,
    ) -> tuple[Any | None, int | None, str | None]:
        """Execute HTTP GET with bounded retries on transient network or 5xx errors."""
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        last_status: int | None = None
        last_error: str | None = None

        for attempt in range(self.max_retries + 1):
            start_time = time.perf_counter()
            try:
                response = self.client.get(url, params=params)
                duration = time.perf_counter() - start_time
                last_status = response.status_code

                if response.status_code == 404:
                    track_external_call(
                        "bcra_balance",
                        endpoint,
                        duration,
                        success=False,
                        error_type="HTTP_404",
                    )
                    return None, 404, None

                if response.status_code >= 500:
                    last_error = f"HTTP {response.status_code}: {response.text[:200].strip()}"
                    track_external_call(
                        "bcra_balance",
                        endpoint,
                        duration,
                        success=False,
                        error_type=f"HTTP_{response.status_code}",
                    )
                    if attempt < self.max_retries:
                        if self.retry_backoff > 0:
                            time.sleep(self.retry_backoff * (attempt + 1))
                        continue
                    return None, response.status_code, last_error

                if response.status_code >= 400:
                    last_error = f"HTTP {response.status_code}: {response.text[:200].strip()}"
                    track_external_call(
                        "bcra_balance",
                        endpoint,
                        duration,
                        success=False,
                        error_type=f"HTTP_{response.status_code}",
                    )
                    return None, response.status_code, last_error

                if not response.text.strip():
                    track_external_call("bcra_balance", endpoint, duration, success=True)
                    return None, response.status_code, None

                data = response.json()
                if isinstance(data, dict) and data.get("status") == 404:
                    track_external_call(
                        "bcra_balance",
                        endpoint,
                        duration,
                        success=False,
                        error_type="PAYLOAD_404",
                    )
                    return None, 404, None

                if isinstance(data, dict) and data.get("status") == 500:
                    last_error = f"BCRA payload status 500: {data}"
                    track_external_call(
                        "bcra_balance",
                        endpoint,
                        duration,
                        success=False,
                        error_type="PAYLOAD_500",
                    )
                    if attempt < self.max_retries:
                        if self.retry_backoff > 0:
                            time.sleep(self.retry_backoff * (attempt + 1))
                        continue
                    return None, 500, last_error

                track_external_call("bcra_balance", endpoint, duration, success=True)
                return data, response.status_code, None

            except (httpx.TimeoutException, httpx.TransportError) as exc:
                duration = time.perf_counter() - start_time
                last_error = f"{type(exc).__name__}: {exc}"
                track_external_call(
                    "bcra_balance",
                    endpoint,
                    duration,
                    success=False,
                    error_type=type(exc).__name__,
                )
                if attempt < self.max_retries:
                    if self.retry_backoff > 0:
                        time.sleep(self.retry_backoff * (attempt + 1))
                    continue
                return None, last_status, last_error
            except Exception as exc:  # noqa: BLE001
                duration = time.perf_counter() - start_time
                last_error = f"{type(exc).__name__}: {exc}"
                track_external_call(
                    "bcra_balance",
                    endpoint,
                    duration,
                    success=False,
                    error_type=type(exc).__name__,
                )
                return None, last_status, last_error

        return None, last_status, last_error

    def _fetch_snapshot(
        self,
        *,
        endpoint: str,
        periodo: str,
        params: dict[str, Any],
        is_sectores: bool,
        mock_fn: Callable[[], dict[str, Any]],
        fallback_on_error: bool | None = None,
    ) -> BalanceClientResult:
        """Fetch and normalize a monthly snapshot endpoint with provenance metadata."""
        clean_periodo = str(periodo).replace("-", "").strip()
        use_fallback = self.fallback_on_error if fallback_on_error is None else fallback_on_error

        if self.force_mock:
            logger.info("force_mock is active; returning synthetic data for %s", endpoint)
            track_fallback_invocation(provider="bcra_balance", reason="force_mock")
            return BalanceClientResult(
                data=mock_fn(),
                source="mock",
                is_mock=True,
                is_not_found=False,
                cacheable=False,
            )

        raw_data, status_code, error_msg = self._request_json(endpoint, params=params)

        if status_code == 404 or (error_msg is None and raw_data is None):
            return BalanceClientResult(
                data={"periodo": clean_periodo, "rubros": []},
                source="not_found",
                is_mock=False,
                is_not_found=True,
                cacheable=False,
                status_code=status_code or 404,
            )

        if error_msg is not None:
            logger.warning(
                "BCRA exchange balance request to %s failed (%s).",
                endpoint,
                error_msg,
            )
            if use_fallback:
                track_fallback_invocation(provider="bcra_balance", reason="network_or_api_error")
                return BalanceClientResult(
                    data=mock_fn(),
                    source="mock",
                    is_mock=True,
                    is_not_found=False,
                    cacheable=False,
                    error=error_msg,
                    status_code=status_code,
                )
            return BalanceClientResult(
                data={"periodo": clean_periodo, "rubros": []},
                source="error",
                is_mock=False,
                is_not_found=False,
                cacheable=False,
                error=error_msg,
                status_code=status_code,
            )

        normalized = normalize_snapshot_payload(
            raw_data,
            periodo=clean_periodo,
            is_sectores=is_sectores,
        )
        if not normalized["rubros"]:
            return BalanceClientResult(
                data=normalized,
                source="not_found",
                is_mock=False,
                is_not_found=True,
                cacheable=False,
                status_code=status_code or 200,
            )

        return BalanceClientResult(
            data=normalized,
            source="live",
            is_mock=False,
            is_not_found=False,
            cacheable=True,
            status_code=status_code or 200,
        )

    def get_conceptos(
        self, *, fallback_on_error: bool | None = None
    ) -> BalanceClientResult:
        """Fetch concept catalog from GET /concepto."""
        use_fallback = self.fallback_on_error if fallback_on_error is None else fallback_on_error

        if self.force_mock:
            track_fallback_invocation(provider="bcra_balance", reason="force_mock")
            return BalanceClientResult(
                data=get_mock_balance_conceptos(),
                source="mock",
                is_mock=True,
                cacheable=False,
            )

        raw_data, status_code, error_msg = self._request_json("/concepto")
        if error_msg is not None or raw_data is None:
            logger.warning("BCRA /concepto request failed (%s).", error_msg or "empty response")
            if use_fallback:
                track_fallback_invocation(provider="bcra_balance", reason="concepto_fallback")
                return BalanceClientResult(
                    data=get_mock_balance_conceptos(),
                    source="mock",
                    is_mock=True,
                    cacheable=False,
                    error=error_msg,
                    status_code=status_code,
                )
            return BalanceClientResult(
                data=[],
                source="error",
                is_mock=False,
                cacheable=False,
                error=error_msg,
                status_code=status_code,
            )

        unwrapped = raw_data["results"] if isinstance(raw_data, dict) and "results" in raw_data else raw_data
        return BalanceClientResult(
            data=normalize_catalog_keys(unwrapped),
            source="live",
            is_mock=False,
            cacheable=True,
            status_code=status_code or 200,
        )

    def get_sectores_maestro(self) -> BalanceClientResult:
        """Fetch institutional sector catalog from GET /sectores/maestro with resilient 500 ERR002 handling."""
        if self.force_mock:
            track_fallback_invocation(provider="bcra_balance", reason="force_mock")
            return BalanceClientResult(
                data=get_mock_balance_sectores_maestro(),
                source="mock",
                is_mock=True,
                cacheable=False,
                official_names_available=False,
            )

        raw_data, status_code, error_msg = self._request_json("/sectores/maestro")
        if error_msg is not None or raw_data is None:
            logger.warning(
                "BCRA /sectores/maestro unavailable (%s); falling back to minimal sector mapping.",
                error_msg or f"HTTP {status_code}",
            )
            track_fallback_invocation(provider="bcra_balance", reason="sectores_maestro_unavailable")
            return BalanceClientResult(
                data=[{"codigo": 0, "descripcion": "Total sectores"}],
                source="fallback",
                is_mock=False,
                cacheable=False,
                official_names_available=False,
                error=error_msg or f"HTTP {status_code}",
                status_code=status_code,
            )

        unwrapped = raw_data["results"] if isinstance(raw_data, dict) and "results" in raw_data else raw_data
        normalized_raw = normalize_catalog_keys(unwrapped)
        sectores: list[dict[str, Any]] = []
        if isinstance(normalized_raw, list):
            for item in normalized_raw:
                if not isinstance(item, dict):
                    continue
                code = _coerce_int(item.get("codigo", item.get("codigoSector", item.get("sector"))))
                if code is None:
                    continue
                desc = str(item.get("descripcion") or "").strip() or resolve_sector_name(code)
                sectores.append({"codigo": code, "descripcion": desc})

        if not sectores:
            track_fallback_invocation(provider="bcra_balance", reason="sectores_maestro_empty")
            return BalanceClientResult(
                data=[{"codigo": 0, "descripcion": "Total sectores"}],
                source="fallback",
                is_mock=False,
                cacheable=False,
                official_names_available=False,
                error="Empty sectores maestro response",
                status_code=status_code,
            )

        # Ensure sector 0 is always present
        if not any(item["codigo"] == 0 for item in sectores):
            sectores.insert(0, {"codigo": 0, "descripcion": "Total sectores"})

        return BalanceClientResult(
            data=sectores,
            source="live",
            is_mock=False,
            cacheable=True,
            official_names_available=True,
            status_code=status_code or 200,
        )

    def get_balance(
        self,
        periodo: str,
        codigo_concepto: int | None = None,
        *,
        fallback_on_error: bool | None = None,
    ) -> BalanceClientResult:
        """Fetch monthly exchange balance tree from GET /balance."""
        clean_periodo = str(periodo).replace("-", "").strip()
        params: dict[str, Any] = {"periodo": clean_periodo}
        if codigo_concepto is not None:
            params["codigoConcepto"] = codigo_concepto

        return self._fetch_snapshot(
            endpoint="/balance",
            periodo=clean_periodo,
            params=params,
            is_sectores=False,
            mock_fn=lambda: get_mock_balance_snapshot(
                clean_periodo, codigo_concepto=codigo_concepto
            ),
            fallback_on_error=fallback_on_error,
        )

    def get_mercado(
        self,
        periodo: str,
        codigo_concepto: int | None = None,
        *,
        fallback_on_error: bool | None = None,
    ) -> BalanceClientResult:
        """Fetch monthly FX market tree from GET /mercado."""
        clean_periodo = str(periodo).replace("-", "").strip()
        params: dict[str, Any] = {"periodo": clean_periodo}
        if codigo_concepto is not None:
            params["codigoConcepto"] = codigo_concepto

        return self._fetch_snapshot(
            endpoint="/mercado",
            periodo=clean_periodo,
            params=params,
            is_sectores=False,
            mock_fn=lambda: get_mock_mercado_snapshot(
                clean_periodo, codigo_concepto=codigo_concepto
            ),
            fallback_on_error=fallback_on_error,
        )

    def get_sectores(
        self,
        periodo: str,
        codigo_sector: int | None = None,
        codigo_concepto: int | None = None,
        *,
        fallback_on_error: bool | None = None,
    ) -> BalanceClientResult:
        """Fetch monthly FX market by institutional sector from GET /sectores (normalized to millions of USD)."""
        clean_periodo = str(periodo).replace("-", "").strip()
        params: dict[str, Any] = {"periodo": clean_periodo}
        if codigo_sector is not None:
            params["codigoSector"] = codigo_sector
        if codigo_concepto is not None:
            params["codigoConcepto"] = codigo_concepto

        return self._fetch_snapshot(
            endpoint="/sectores",
            periodo=clean_periodo,
            params=params,
            is_sectores=True,
            mock_fn=lambda: get_mock_sectores_snapshot(
                clean_periodo,
                codigo_sector=codigo_sector,
                codigo_concepto=codigo_concepto,
            ),
            fallback_on_error=fallback_on_error,
        )

    def close(self) -> None:
        """Close underlying HTTP client connection pool."""
        self.client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        self.close()
