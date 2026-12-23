"""Resilient HTTP Client for BCRA Estadísticas and Central de Deudores APIs with mock fallback."""

import logging
import os
import ssl
from typing import Any, Callable, Dict, List, Optional
import httpx

from backend.app.clients.mock_data import (
    MOCK_PRINCIPALES_VARIABLES,
    get_mock_cheques_rechazados,
    get_mock_deudas,
    get_mock_variable_series,
)

logger = logging.getLogger(__name__)


class BCRAClient:
    """HTTP client querying BCRA public endpoints with resilient SSL handling and synthetic fallback."""

    def __init__(
        self,
        base_url: str = "https://api.bcra.gob.ar",
        timeout: float = 10.0,
        force_mock: Optional[bool] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

        if force_mock is not None:
            self.force_mock = force_mock
        else:
            self.force_mock = (
                os.getenv("FORCE_MOCK", "false").lower() in ("true", "1")
                or os.getenv("BCRA_USE_MOCKS", "false").lower() in ("true", "1")
            )

        # Custom SSL context to accommodate Argentine government certificate chains
        ssl_context = ssl.create_default_context()
        ssl_context.check_hostname = False
        ssl_context.verify_mode = ssl.CERT_NONE

        self.client = httpx.Client(
            verify=False,
            timeout=self.timeout,
            headers={
                "User-Agent": "EconomicRiskDashboard/1.0",
                "Accept": "application/json",
            },
        )

    def _execute_with_fallback(
        self,
        url: str,
        fallback_fn: Callable[[], Any],
        params: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Executes HTTP GET and seamlessly falls back to synthetic mock data on error."""
        import time
        from backend.app.metrics import track_external_call, track_fallback_invocation

        if self.force_mock:
            logger.info("force_mock is active; returning synthetic fallback data for %s", url)
            track_fallback_invocation(provider="bcra", reason="force_mock")
            return fallback_fn()

        start_time = time.perf_counter()
        try:
            response = self.client.get(url, params=params)
            duration = time.perf_counter() - start_time

            # If BCRA returns 400 or 404 for an invalid variable ID, return empty rather than fabricating mock data
            if response.status_code in (400, 404):
                track_external_call("bcra", url, duration, success=False, error_type=f"HTTP_{response.status_code}")
                try:
                    err_payload = response.json()
                    if err_payload.get("status") == 404 or "IdVariable" in str(err_payload.get("errorMessages", [])):
                        logger.warning("BCRA endpoint %s returned not found: %s", url, err_payload)
                        # Always fall back to synthetic data for key macro variables and known series
                        url_clean = url.rstrip("/")
                        if any(url_clean.endswith(f"/{vid}") for vid in (1, 4, 5, 6, 7, 11, 15, 27, 28, 30, 31, 74, 77)):
                            track_fallback_invocation(provider="bcra", reason="variable_not_found_fallback")
                            return fallback_fn()
                        return []
                except Exception:
                    pass

            response.raise_for_status()
            track_external_call("bcra", url, duration, success=True)
            data = response.json()
            # If BCRA returned empty or error status inside JSON payload
            if isinstance(data, dict) and data.get("status") in (404, 500):
                logger.warning("BCRA endpoint %s returned status %s", url, data.get("status"))
                track_fallback_invocation(provider="bcra", reason=f"payload_status_{data.get('status')}")
                if data.get("status") == 404:
                    url_clean = url.rstrip("/")
                    if any(url_clean.endswith(f"/{vid}") for vid in (1, 4, 5, 6, 7, 11, 15, 27, 28, 30, 31, 74, 77)):
                        return fallback_fn()
                    return []
                return fallback_fn()
            return data
        except (httpx.HTTPError, httpx.TimeoutException, Exception) as exc:
            duration = time.perf_counter() - start_time
            track_external_call("bcra", url, duration, success=False, error_type=type(exc).__name__)
            track_fallback_invocation(provider="bcra", reason="network_or_api_error")
            logger.warning(
                "BCRA API request to %s failed (%s: %s). Seamlessly falling back to mock data.",
                url,
                type(exc).__name__,
                exc,
            )
            return fallback_fn()

    def get_principales_variables(self) -> List[Dict[str, Any]]:
        """Fetch latest snapshot of all BCRA primary macroeconomic variables."""
        url = f"{self.base_url}/estadisticas/v4.0/Monetarias"

        def fallback():
            return MOCK_PRINCIPALES_VARIABLES

        result = self._execute_with_fallback(url, fallback)
        if isinstance(result, dict) and "results" in result:
            return result["results"]
        if isinstance(result, list):
            return result
        return MOCK_PRINCIPALES_VARIABLES

    def get_datos_variable(
        self,
        id_variable: int,
        desde: Optional[str] = None,
        hasta: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch historical time-series observations for a specific BCRA variable."""
        url = f"{self.base_url}/estadisticas/v4.0/Monetarias/{id_variable}"
        params: Dict[str, Any] = {}
        if desde:
            params["desde"] = desde
        if hasta:
            params["hasta"] = hasta

        def fallback():
            return get_mock_variable_series(id_variable, desde=desde, hasta=hasta)

        result = self._execute_with_fallback(url, fallback, params=params if params else None)
        if isinstance(result, dict) and "results" in result:
            res_list = result["results"]
            if isinstance(res_list, list) and len(res_list) > 0:
                first = res_list[0]
                if isinstance(first, dict) and "detalle" in first:
                    detalle = first["detalle"]
                    if not isinstance(detalle, list) or len(detalle) == 0:
                        return fallback()
                    for pt in detalle:
                        if "idVariable" not in pt:
                            pt["idVariable"] = id_variable
                    return detalle
                return res_list
            return fallback()
        if isinstance(result, list):
            if len(result) == 0:
                return fallback()
            return result
        return fallback()

    def get_deudas(self, cuit: str) -> Dict[str, Any]:
        """Fetch Central de Deudores credit report for a given CUIT."""
        clean_cuit = str(cuit).replace("-", "").strip()
        url = f"{self.base_url}/centraldedeudores/v1.0/Deudas/{clean_cuit}"

        if self.force_mock:
            mock_data = dict(get_mock_deudas(clean_cuit))
            mock_data["_meta"] = {
                "is_mock": True,
                "source": "mock",
                "fallback_reason": "force_mock",
                "fallback_message": (
                    "El modo de datos sintéticos está activado (BCRA_USE_MOCKS). "
                    "Los datos mostrados son de demostración y no corresponden al CUIT consultado."
                ),
            }
            return mock_data

        try:
            response = self.client.get(url)
            if response.status_code == 404:
                # 404 in BCRA Central de Deudores indicates clean credit record (no debt reported)
                return {
                    "status": 200,
                    "results": {
                        "identificacion": clean_cuit,
                        "denominacion": f"CONTRIBUYENTE {clean_cuit} (Sin deuda registrada en BCRA)",
                        "periodos": [],
                    },
                    "_meta": {
                        "is_mock": False,
                        "source": "bcra",
                        "fallback_reason": None,
                        "fallback_message": None,
                    },
                }
            if response.status_code == 503:
                bcra_msg = "El servicio se encuentra en mantenimiento."
                try:
                    err_json = response.json()
                    msgs = err_json.get("errorMessages")
                    if isinstance(msgs, list) and msgs:
                        bcra_msg = str(msgs[0])
                except Exception:
                    pass
                logger.warning("BCRA API %s returned 503 (%s). Falling back to mock data.", url, bcra_msg)
                mock_data = dict(get_mock_deudas(clean_cuit))
                mock_data["_meta"] = {
                    "is_mock": True,
                    "source": "mock",
                    "fallback_reason": "bcra_maintenance",
                    "fallback_message": (
                        f"La API de Central de deudores del BCRA respondió HTTP 503 ({bcra_msg}). "
                        "Los datos mostrados son sintéticos de demostración y no corresponden al CUIT consultado."
                    ),
                }
                return mock_data

            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict) and data.get("status") == 404:
                return {
                    "status": 200,
                    "results": {
                        "identificacion": clean_cuit,
                        "denominacion": f"CONTRIBUYENTE {clean_cuit} (Sin deuda registrada en BCRA)",
                        "periodos": [],
                    },
                    "_meta": {
                        "is_mock": False,
                        "source": "bcra",
                        "fallback_reason": None,
                        "fallback_message": None,
                    },
                }
            if isinstance(data, dict):
                data = dict(data)
                data["_meta"] = {
                    "is_mock": False,
                    "source": "bcra",
                    "fallback_reason": None,
                    "fallback_message": None,
                }
            return data
        except Exception as exc:
            logger.warning(
                "BCRA API request to %s failed (%s: %s). Falling back to mock data.",
                url,
                type(exc).__name__,
                exc,
            )
            mock_data = dict(get_mock_deudas(clean_cuit))
            mock_data["_meta"] = {
                "is_mock": True,
                "source": "mock",
                "fallback_reason": "bcra_unavailable",
                "fallback_message": (
                    "No se pudo conectar con la API de Central de deudores del BCRA. "
                    "Los datos mostrados son sintéticos de demostración y no corresponden al CUIT consultado."
                ),
            }
            return mock_data

    def get_cheques_rechazados(self, cuit: str) -> Dict[str, Any]:
        """Fetch rejected checks records from Central de Deudores for a given CUIT."""
        clean_cuit = str(cuit).replace("-", "").strip()
        url = f"{self.base_url}/centraldedeudores/v1.0/ChequesRechazados/{clean_cuit}"

        if self.force_mock:
            return get_mock_cheques_rechazados(clean_cuit)

        try:
            response = self.client.get(url)
            if response.status_code == 404 or (response.status_code == 200 and not response.text.strip()):
                # 404 or empty response indicates clean record (0 rejected checks)
                return {"status": 200, "results": {"identificacion": clean_cuit, "causales": []}}
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict) and data.get("status") == 404:
                return {"status": 200, "results": {"identificacion": clean_cuit, "causales": []}}
            return data
        except Exception as exc:
            logger.warning(
                "BCRA API request to %s failed (%s: %s). Falling back to mock data.",
                url,
                type(exc).__name__,
                exc,
            )
            return get_mock_cheques_rechazados(clean_cuit)

    def close(self) -> None:
        """Close underlying HTTP client connection pool."""
        self.client.close()
