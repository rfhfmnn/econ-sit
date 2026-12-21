"""Synthetic fallback data and mock response generators for BCRA and financial services."""

import math
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

MOCK_PRINCIPALES_VARIABLES: List[Dict[str, Any]] = [
    {
        "idVariable": 1,
        "cdSerie": 246,
        "descripcion": "Reservas internacionales del BCRA (en millones de USD)",
        "categoria": "Monetario",
        "unidad": "Millones de USD",
        "fecha": "2026-03-20",
        "valor": 28450.0,
    },
    {
        "idVariable": 4,
        "cdSerie": 272,
        "descripcion": "Tipo de cambio minorista ($ por USD)",
        "categoria": "Cambiario",
        "unidad": "ARS/USD",
        "fecha": "2026-03-20",
        "valor": 1085.50,
    },
    {
        "idVariable": 5,
        "cdSerie": 273,
        "descripcion": "Tipo de cambio mayorista Com. A 3500 ($ por USD)",
        "categoria": "Cambiario",
        "unidad": "ARS/USD",
        "fecha": "2026-03-20",
        "valor": 1055.25,
    },
    {
        "idVariable": 28,
        "cdSerie": 7936,
        "descripcion": "Inflación interanual",
        "categoria": "Precios",
        "unidad": "%",
        "fecha": "2026-03-20",
        "valor": 68.5,
    },
    {
        "idVariable": 7,
        "cdSerie": 7935,
        "descripcion": "BADLAR en pesos de bancos privados (TNA %)",
        "categoria": "Tasas",
        "unidad": "%",
        "fecha": "2026-03-20",
        "valor": 36.5,
    },
    {
        "idVariable": 27,
        "cdSerie": 250,
        "descripcion": "Inflación intermensual",
        "categoria": "Precios",
        "unidad": "%",
        "fecha": "2026-03-20",
        "valor": 2.4,
    },
    {
        "idVariable": 30,
        "cdSerie": 3538,
        "descripcion": "CER (Base 2.2.2002=1)",
        "categoria": "Precios",
        "unidad": "Índice",
        "fecha": "2026-03-20",
        "valor": 485.12,
    },
    {
        "idVariable": 31,
        "cdSerie": 7913,
        "descripcion": "Unidad de valor adquisitivo (UVA) (en pesos)",
        "categoria": "Precios",
        "unidad": "ARS",
        "fecha": "2026-03-20",
        "valor": 1240.35,
    },
]


def generate_mock_history(
    id_variable: int,
    base_value: float,
    days: int = 180,
    desde: Optional[str] = None,
    hasta: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Generates synthetic daily time series data ending at current date."""
    end_dt = datetime.strptime(hasta, "%Y-%m-%d") if hasta else datetime.now()
    start_dt = (
        datetime.strptime(desde, "%Y-%m-%d")
        if desde
        else end_dt - timedelta(days=days)
    )

    results: List[Dict[str, Any]] = []
    current = start_dt
    day_idx = 0

    while current <= end_dt:
        # Generate smooth realistic linear drift without periodic sawtooth artifacts
        factor = 1.0 + (day_idx * 0.0005)
        val = round(base_value * factor, 2)
        results.append(
            {
                "idVariable": id_variable,
                "fecha": current.strftime("%Y-%m-%d"),
                "valor": val,
            }
        )
        current += timedelta(days=1)
        day_idx += 1

    return results


def get_mock_variable_series(
    id_variable: int, desde: Optional[str] = None, hasta: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Returns mock historical series for any requested variable."""
    base_map = {
        1: 27500.0,
        4: 1010.0,
        5: 990.0,
        6: 35.0,
        7: 38.0,
        11: 32.0,
        15: 14500000.0,
        27: 2.5,
        28: 68.5,
        30: 450.0,
        31: 1150.0,
        74: 26000.0,
        77: 25.0,
    }
    base_val = base_map.get(id_variable, 100.0)
    return generate_mock_history(id_variable, base_val, days=365, desde=desde, hasta=hasta)


def generate_mock_fx_history(
    desde: Optional[str] = None,
    hasta: Optional[str] = None,
    days: int = 365,
) -> Dict[str, List[Dict[str, Any]]]:
    """Generates synthetic daily historical cotizaciones for Oficial, MEP, CCL and Blue."""
    end_dt = datetime.strptime(hasta, "%Y-%m-%d") if hasta else datetime.now()
    start_dt = (
        datetime.strptime(desde, "%Y-%m-%d")
        if desde
        else end_dt - timedelta(days=days)
    )

    base_rates = {
        "oficial": 1050.0,
        "mep": 1250.0,
        "ccl": 1290.0,
        "blue": 1300.0,
    }

    results: Dict[str, List[Dict[str, Any]]] = {
        "oficial": [],
        "mep": [],
        "ccl": [],
        "blue": [],
    }

    current = start_dt
    day_idx = 0

    while current <= end_dt:
        fecha_str = current.strftime("%Y-%m-%d")
        factor = 1.0 + (day_idx * 0.0006)
        for key, base in base_rates.items():
            var_offset = 1.0
            if key == "blue":
                var_offset = 1.0 + 0.01 * ((day_idx % 7) - 3) / 10.0
            elif key == "mep":
                var_offset = 1.0 + 0.005 * ((day_idx % 5) - 2) / 10.0
            elif key == "ccl":
                var_offset = 1.0 + 0.008 * ((day_idx % 6) - 2) / 10.0

            val = round(base * factor * var_offset, 2)
            results[key].append(
                {
                    "fecha": fecha_str,
                    "valor": val,
                    "compra": round(val * 0.98, 2),
                    "venta": val,
                }
            )
        current += timedelta(days=1)
        day_idx += 1

    return results


# Synthetic 24-month period generator helper
def _generate_24m_periods(
    base_situation: int,
    entities: List[Dict[str, Any]],
    degrade_recent: bool = False,
) -> List[Dict[str, Any]]:
    """Generates 24 historical periods (YYYYMM) for credit matrix."""
    periods: List[Dict[str, Any]] = []
    base_date = datetime(2026, 2, 1)

    for i in range(24):
        # Go backwards month by month
        year = base_date.year - ((base_date.month - 1 - i) // 12 * -1 if (base_date.month - 1 - i) < 0 else 0)
        # Proper month calculation:
        total_months = base_date.year * 12 + (base_date.month - 1) - i
        p_year = total_months // 12
        p_month = (total_months % 12) + 1
        period_str = f"{p_year}{p_month:02d}"

        period_entities = []
        for ent in entities:
            sit = base_situation
            # If degrade_recent is requested: recent 6 months have worse situation
            if degrade_recent and i < 6:
                sit = min(6, base_situation + 2)
            period_entities.append(
                {
                    "entidad": ent["entidad"],
                    "situacion": sit,
                    "monto": round(ent["monto"] * (1.0 - (i * 0.015)), 1),
                    "diasAtraso": 0 if sit == 1 else (sit * 30),
                    "refinanciaciones": ent.get("refinanciaciones", False),
                    "recategorizacionObligatoria": ent.get("recategorizacionObligatoria", False),
                    "situacionJuridica": ent.get("situacionJuridica", False),
                    "procesoJudicial": ent.get("procesoJudicial", False),
                }
            )

        periods.append({"periodo": period_str, "entidades": period_entities})

    return periods


# Normal corporate profile
_NORMAL_PROFILE = {
    "status": 200,
    "results": {
        "identificacion": "20301234563",
        "denominacion": "DISTRIBUIDORA DEL SUR S.A.",
        "periodos": _generate_24m_periods(
            base_situation=1,
            entities=[
                {"entidad": "BANCO DE GALICIA Y BUENOS AIRES S.A.U.", "monto": 45200.0},
                {"entidad": "BANCO SANTANDER ARGENTINA S.A.", "monto": 18500.0},
            ],
            degrade_recent=False,
        ),
    },
}

# High risk distressed profile
_DISTRESSED_PROFILE = {
    "status": 200,
    "results": {
        "identificacion": "30712345671",
        "denominacion": "LOGISTICA RIOPLATENSE S.R.L.",
        "periodos": _generate_24m_periods(
            base_situation=2,
            entities=[
                {"entidad": "BANCO MACRO S.A.", "monto": 12000.0},
                {"entidad": "FINTECH CREDITO AGIL S.A. (PSP)", "monto": 85000.0},
                {"entidad": "FIDEICOMISO FINANCIERO EXPRESS", "monto": 45000.0},
            ],
            degrade_recent=True,
        ),
    },
}

# Clean profile
_CLEAN_PROFILE = {
    "status": 200,
    "results": {
        "identificacion": "27409876549",
        "denominacion": "ALVAREZ LUCIA MARIANA",
        "periodos": [],
    },
}

MOCK_DEUDORES: Dict[str, Dict[str, Any]] = {
    "20301234563": _NORMAL_PROFILE,
    "20301234567": _NORMAL_PROFILE,
    "30712345671": _DISTRESSED_PROFILE,
    "30712345678": _DISTRESSED_PROFILE,
    "27409876549": _CLEAN_PROFILE,
    "27409876543": _CLEAN_PROFILE,
}

_MOCK_CHEQUES_RECORD = {
    "status": 200,
    "results": {
        "identificacion": "30712345671",
        "denominacion": "LOGISTICA RIOPLATENSE S.R.L.",
        "causales": [
            {
                "causal": "Sin fondos suficientes",
                "entidad": "BANCO MACRO S.A.",
                "numeroCheque": 98124501,
                "fechaRechazo": "2026-02-14",
                "monto": 4200000.0,
                "fechaPago": None,
                "fechaPagoMulta": None,
                "estadoMulta": "Impaga",
                "procesoJudicial": False,
            },
            {
                "causal": "Sin fondos suficientes",
                "entidad": "BANCO MACRO S.A.",
                "numeroCheque": 98124502,
                "fechaRechazo": "2026-02-28",
                "monto": 2750000.0,
                "fechaPago": None,
                "fechaPagoMulta": None,
                "estadoMulta": "Impaga",
                "procesoJudicial": False,
            },
        ],
    },
}

MOCK_CHEQUES: Dict[str, Dict[str, Any]] = {
    "30712345671": _MOCK_CHEQUES_RECORD,
    "30712345678": _MOCK_CHEQUES_RECORD,
}


def get_mock_deudas(cuit: str) -> Dict[str, Any]:
    """Return mock Central de Deudores response for any CUIT."""
    clean_cuit = str(cuit).replace("-", "").strip()
    if clean_cuit in MOCK_DEUDORES:
        profile = MOCK_DEUDORES[clean_cuit]
        results_copy = dict(profile["results"])
        results_copy["identificacion"] = clean_cuit
        return {
            "status": 200,
            "results": results_copy,
        }

    # Dynamic default profile for any other valid CUIT
    return {
        "status": 200,
        "results": {
            "identificacion": clean_cuit,
            "denominacion": f"CONTRIBUYENTE {clean_cuit}",
            "periodos": _generate_24m_periods(
                base_situation=1,
                entities=[
                    {"entidad": "BANCO DE LA NACION ARGENTINA", "monto": 35000.0},
                ],
                degrade_recent=False,
            ),
        },
    }


def get_mock_cheques_rechazados(cuit: str) -> Dict[str, Any]:
    """Return mock Cheques Rechazados response for any CUIT."""
    clean_cuit = str(cuit).replace("-", "").strip()
    if clean_cuit in MOCK_CHEQUES:
        return MOCK_CHEQUES[clean_cuit]

    return {
        "status": 200,
        "results": {
            "identificacion": clean_cuit,
            "denominacion": f"CONTRIBUYENTE {clean_cuit}",
            "causales": [],
        },
    }


MOCK_REM_AVAILABLE_REPORTS: List[str] = [
    "/finanzas/rem/ultimo",
    "/finanzas/rem/2026/09",
    "/finanzas/rem/2026/08",
    "/finanzas/rem/2026/07",
    "/finanzas/rem/2026/06",
    "/finanzas/rem/2026/05",
    "/finanzas/rem/2026/04",
    "/finanzas/rem/2026/03",
    "/finanzas/rem/2026/02",
    "/finanzas/rem/2026/01",
    "/finanzas/rem/2025/12",
    "/finanzas/rem/2025/11",
    "/finanzas/rem/2025/10",
]


def get_mock_rem_reports() -> List[str]:
    """Return mock index of available REM publication endpoints."""
    return list(MOCK_REM_AVAILABLE_REPORTS)


def get_mock_rem_report(period: str = "2026-09") -> List[Dict[str, Any]]:
    """Return realistic mock indicators for a given REM report publication period."""
    clean_period = str(period).replace("/", "-").strip()
    if clean_period.startswith("finanzas-rem-"):
        clean_period = clean_period.replace("finanzas-rem-", "")
    if clean_period == "ultimo":
        clean_period = "2026-09"

    # Default year and month parts
    parts = clean_period.split("-")
    year = int(parts[0]) if len(parts) > 0 and parts[0].isdigit() else 2026
    month = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 9
    report_tag = f"{year}-{month:02d}"
    pub_date = f"{year}-{month:02d}-01"

    results: List[Dict[str, Any]] = []

    # Helpers for date / period labels
    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    roman_quarters = ["I", "II", "III", "IV"]

    def _period_name(m_offset: int) -> str:
        target_m = (month - 1 + m_offset) % 12
        target_y = year + ((month - 1 + m_offset) // 12)
        return f"{month_names[target_m]}-{str(target_y)[2:]}"

    def _quarter_name(q_offset: int) -> str:
        curr_q = (month - 1) // 3
        target_q = (curr_q + q_offset) % 4
        target_y = year + ((curr_q + q_offset) // 4)
        return f"{roman_quarters[target_q]} Trim {str(target_y)[2:]}"

    # Month offset for historical revision variation
    hist_rev = (9 - month)

    indicators_config = [
        {
            "indicador": "Precios minoristas (IPC nivel general-Nacional; INDEC)",
            "unidad": "% mensual",
            "base_val": round(1.9 + (hist_rev * 0.15), 2),
            "monthly_decay": -0.05,
            "unit_12m": "% i.a.",
            "val_12m": round(21.1 + (hist_rev * 1.2), 2),
            "unit_annual": "% anual",
            "val_annual": round(28.0 + (hist_rev * 1.5), 2),
            "val_annual_next": round(15.0 + (hist_rev * 0.8), 2),
            "is_monthly": True,
            "is_quarterly": False,
        },
        {
            "indicador": "Precios minoristas (IPC núcleo-Nacional; INDEC)",
            "unidad": "% mensual",
            "base_val": round(1.8 + (hist_rev * 0.12), 2),
            "monthly_decay": -0.04,
            "unit_12m": "% i.a.",
            "val_12m": round(21.2 + (hist_rev * 1.0), 2),
            "unit_annual": "% anual",
            "val_annual": round(26.0 + (hist_rev * 1.4), 2),
            "val_annual_next": round(14.0 + (hist_rev * 0.7), 2),
            "is_monthly": True,
            "is_quarterly": False,
        },
        {
            "indicador": "Tipo de cambio nominal",
            "unidad": "$/USD",
            "base_val": round(1055.0 - (hist_rev * 18.0), 2),
            "monthly_decay": 21.0,  # crawling peg increment
            "unit_12m": "$/USD",
            "val_12m": round(1320.0 - (hist_rev * 20.0), 2),
            "unit_annual": "$/USD",
            "val_annual": round(1250.0 - (hist_rev * 22.0), 2),
            "val_annual_next": round(1580.0 - (hist_rev * 30.0), 2),
            "is_monthly": True,
            "is_quarterly": False,
        },
        {
            "indicador": "Tasa de interés (TAMAR)",
            "unidad": "% TNA",
            "base_val": round(35.0 + (hist_rev * 1.2), 2),
            "monthly_decay": -0.4,
            "unit_12m": "% TNA",
            "val_12m": round(28.5 + (hist_rev * 0.8), 2),
            "unit_annual": "% TNA",
            "val_annual": round(32.0 + (hist_rev * 1.0), 2),
            "val_annual_next": round(24.0 + (hist_rev * 0.5), 2),
            "is_monthly": True,
            "is_quarterly": False,
        },
        {
            "indicador": "PIB a precios constantes",
            "unidad": "Var. % anual",
            "base_val": round(3.5 - (hist_rev * 0.1), 2),
            "monthly_decay": 0.0,
            "quarterly_base": round(3.2 - (hist_rev * 0.1), 2),
            "quarterly_step": 0.3,
            "unit_quarterly": "Var. % i.a.",
            "unit_12m": "Var. % anual",
            "val_12m": round(4.0 - (hist_rev * 0.1), 2),
            "unit_annual": "Var. % anual",
            "val_annual": round(3.5 - (hist_rev * 0.1), 2),
            "val_annual_next": round(4.5 - (hist_rev * 0.1), 2),
            "is_monthly": False,
            "is_quarterly": True,
        },
        {
            "indicador": "Desocupación abierta",
            "unidad": "% de la PEA",
            "base_val": round(7.7 + (hist_rev * 0.1), 2),
            "monthly_decay": -0.1,
            "quarterly_base": round(7.7 + (hist_rev * 0.1), 2),
            "quarterly_step": -0.2,
            "unit_quarterly": "% de la PEA",
            "unit_12m": "% de la PEA",
            "val_12m": round(7.2 + (hist_rev * 0.1), 2),
            "unit_annual": "% de la PEA",
            "val_annual": round(7.7 + (hist_rev * 0.1), 2),
            "val_annual_next": round(7.0 + (hist_rev * 0.1), 2),
            "is_monthly": False,
            "is_quarterly": True,
        },
        {
            "indicador": "Resultado primario del SPNF",
            "unidad": "Billones $",
            "base_val": round(11.5 + (hist_rev * 0.3), 2),
            "monthly_decay": 0.0,
            "quarterly_base": round(2.85 + (hist_rev * 0.08), 2),
            "quarterly_step": 0.25,
            "unit_quarterly": "Billones $",
            "unit_12m": "Billones $",
            "val_12m": round(12.5 + (hist_rev * 0.4), 2),
            "unit_annual": "Billones $",
            "val_annual": round(11.5 + (hist_rev * 0.3), 2),
            "val_annual_next": round(14.8 + (hist_rev * 0.4), 2),
            "is_monthly": False,
            "is_quarterly": True,
        },
        {
            "indicador": "Exportaciones (FOB)",
            "unidad": "Mill. USD",
            "base_val": round(6830.0 + (hist_rev * 50.0), 2),
            "monthly_decay": 40.0,
            "quarterly_base": round(20500.0 + (hist_rev * 150.0), 2),
            "quarterly_step": 600.0,
            "unit_quarterly": "Mill. USD",
            "unit_12m": "Mill. USD",
            "val_12m": round(83500.0 + (hist_rev * 500.0), 2),
            "unit_annual": "Mill. USD",
            "val_annual": round(82500.0 + (hist_rev * 500.0), 2),
            "val_annual_next": round(87000.0 + (hist_rev * 600.0), 2),
            "is_monthly": True,
            "is_quarterly": True,
        },
        {
            "indicador": "Importaciones (CIF)",
            "unidad": "Mill. USD",
            "base_val": round(5500.0 + (hist_rev * 40.0), 2),
            "monthly_decay": 50.0,
            "quarterly_base": round(16500.0 + (hist_rev * 120.0), 2),
            "quarterly_step": 600.0,
            "unit_quarterly": "Mill. USD",
            "unit_12m": "Mill. USD",
            "val_12m": round(68000.0 + (hist_rev * 400.0), 2),
            "unit_annual": "Mill. USD",
            "val_annual": round(66500.0 + (hist_rev * 400.0), 2),
            "val_annual_next": round(72000.0 + (hist_rev * 500.0), 2),
            "is_monthly": True,
            "is_quarterly": True,
        },
    ]

    for cohort in ("todos", "top_10"):
        cohort_factor = 0.98 if cohort == "top_10" else 1.0
        participants = 10 if cohort == "top_10" else 38

        for item in indicators_config:
            ind_name = item["indicador"]
            unit = item["unidad"]
            base = item["base_val"] * cohort_factor
            decay = item.get("monthly_decay", 0.0)

            def _record(p_name: str, p_type: str, val: float, u: str, p_desde: str, p_hasta: str, ref: str) -> Dict[str, Any]:
                val_r = round(val, 2)
                p10 = round(val_r * 0.90, 2)
                p25 = round(val_r * 0.96, 2)
                p75 = round(val_r * 1.04, 2)
                p90 = round(val_r * 1.10, 2)
                vmin = round(val_r * 0.85, 2)
                vmax = round(val_r * 1.15, 2)
                # Ensure monotonicity for negative or zero values
                if vmin > vmax:
                    vmin, vmax = vmax, vmin
                if p10 > p90:
                    p10, p90 = p90, p10
                if p25 > p75:
                    p25, p75 = p75, p25
                return {
                    "informe": report_tag,
                    "fecha": pub_date,
                    "muestra": cohort,
                    "indicador": ind_name,
                    "periodo": p_name,
                    "periodoTipo": p_type,
                    "periodoDesde": p_desde,
                    "periodoHasta": p_hasta,
                    "referencia": ref,
                    "referenciaFecha": p_hasta,
                    "unidad": u,
                    "mediana": val_r,
                    "promedio": round(val_r * 1.01, 2),
                    "desvio": round(abs(val_r) * 0.08, 2),
                    "minimo": vmin,
                    "maximo": vmax,
                    "percentil10": p10,
                    "percentil25": p25,
                    "percentil75": p75,
                    "percentil90": p90,
                    "participantes": participants,
                    "fuente": "BCRA REM",
                    "publicacionUrl": "https://www.bcra.gob.ar/publicaciones/rem/",
                    "xlsxUrl": "https://www.bcra.gob.ar/archivos/rem.xlsx",
                }

            # 1. Monthly projections (if applicable)
            if item.get("is_monthly", False):
                for offset in range(7):
                    val = base + (offset * decay)
                    p_name = _period_name(offset)
                    results.append(_record(
                        p_name=p_name,
                        p_type="mensual",
                        val=val,
                        u=unit,
                        p_desde=pub_date,
                        p_hasta=pub_date,
                        ref=f"Periodo {p_name}"
                    ))

            # 2. Quarterly projections (if applicable)
            if item.get("is_quarterly", False):
                q_base = item.get("quarterly_base", base) * cohort_factor
                q_step = item.get("quarterly_step", 0.0)
                q_unit = item.get("unit_quarterly", unit)
                for q_offset in range(4):
                    val = q_base + (q_offset * q_step)
                    q_name = _quarter_name(q_offset)
                    results.append(_record(
                        p_name=q_name,
                        p_type="trimestral",
                        val=val,
                        u=q_unit,
                        p_desde=pub_date,
                        p_hasta=pub_date,
                        ref=f"Periodo {q_name}"
                    ))

            # 3. Proximos 12 meses
            if "val_12m" in item:
                val_12m = item["val_12m"] * cohort_factor
                results.append(_record(
                    p_name="próx. 12 meses",
                    p_type="proximos_12_meses",
                    val=val_12m,
                    u=item.get("unit_12m", unit),
                    p_desde=pub_date,
                    p_hasta=pub_date,
                    ref="Próximos 12 meses"
                ))

            # 4. Annual projection (Year current)
            val_ann = item["val_annual"] * cohort_factor
            results.append(_record(
                p_name=str(year),
                p_type="anual",
                val=val_ann,
                u=item.get("unit_annual", unit),
                p_desde=f"{year}-01-01",
                p_hasta=f"{year}-12-31",
                ref=f"Año {year}"
            ))

            # 5. Annual projection (Year + 1)
            if "val_annual_next" in item:
                val_ann_next = item["val_annual_next"] * cohort_factor
                next_y = year + 1
                results.append(_record(
                    p_name=str(next_y),
                    p_type="anual",
                    val=val_ann_next,
                    u=item.get("unit_annual", unit),
                    p_desde=f"{next_y}-01-01",
                    p_hasta=f"{next_y}-12-31",
                    ref=f"Año {next_y}"
                ))

    return results


MOCK_INDEC_INFLATION: List[Dict[str, Any]] = [
    {"fecha": "2024-01-31", "valor": 20.6},
    {"fecha": "2024-02-29", "valor": 13.2},
    {"fecha": "2024-03-31", "valor": 11.0},
    {"fecha": "2024-04-30", "valor": 8.8},
    {"fecha": "2024-05-31", "valor": 4.2},
    {"fecha": "2024-06-30", "valor": 4.6},
    {"fecha": "2024-07-31", "valor": 4.0},
    {"fecha": "2024-08-31", "valor": 4.2},
    {"fecha": "2024-09-30", "valor": 3.5},
    {"fecha": "2024-10-31", "valor": 2.7},
    {"fecha": "2024-11-30", "valor": 2.4},
    {"fecha": "2024-12-31", "valor": 2.7},
    {"fecha": "2025-01-31", "valor": 2.2},
    {"fecha": "2025-02-28", "valor": 2.4},
    {"fecha": "2025-03-31", "valor": 3.1},
    {"fecha": "2025-04-30", "valor": 2.8},
    {"fecha": "2025-05-31", "valor": 2.0},
    {"fecha": "2025-06-30", "valor": 1.9},
    {"fecha": "2025-07-31", "valor": 2.2},
    {"fecha": "2025-08-31", "valor": 1.8},
    {"fecha": "2025-09-30", "valor": 2.1},
    {"fecha": "2025-10-31", "valor": 2.3},
    {"fecha": "2025-11-30", "valor": 2.0},
    {"fecha": "2025-12-31", "valor": 2.5},
    {"fecha": "2026-01-31", "valor": 2.3},
    {"fecha": "2026-02-28", "valor": 2.2},
    {"fecha": "2026-03-31", "valor": 2.4},
    {"fecha": "2026-04-30", "valor": 2.1},
    {"fecha": "2026-05-31", "valor": 2.0},
    {"fecha": "2026-06-30", "valor": 1.8},
    {"fecha": "2026-07-31", "valor": 2.1},
    {"fecha": "2026-08-31", "valor": 1.7},
    {"fecha": "2026-09-30", "valor": 1.9},
]


def get_mock_cpi() -> List[Dict[str, Any]]:
    """Return synthetic monthly INDEC CPI inflation rate points."""
    return [dict(item) for item in MOCK_INDEC_INFLATION]


# ==============================================================================
# BCRA indicadorescambiarios/v1 synthetic mock generators
# ==============================================================================

MOCK_BALANCE_CONCEPTOS: list[dict[str, Any]] = [
    {"codigo": 1013, "descripcion": "Cuenta corriente cambiaria", "dataset": "balance"},
    {"codigo": 1014, "descripcion": "Bienes", "dataset": "balance"},
    {"codigo": 1015, "descripcion": "Cobros de exportaciones de bienes", "dataset": "balance"},
    {"codigo": 1016, "descripcion": "Pagos de importaciones de bienes", "dataset": "balance"},
    {"codigo": 1017, "descripcion": "Servicios", "dataset": "balance"},
    {"codigo": 1018, "descripcion": "Ingreso primario", "dataset": "balance"},
    {"codigo": 1019, "descripcion": "Ingreso secundario", "dataset": "balance"},
    {"codigo": 2001, "descripcion": "Cuenta capital cambiaria", "dataset": "balance"},
    {"codigo": 3014, "descripcion": "Cuenta financiera cambiaria", "dataset": "balance"},
    {"codigo": 3015, "descripcion": "Inversión extranjera directa", "dataset": "balance"},
    {"codigo": 3016, "descripcion": "Inversión de cartera", "dataset": "balance"},
    {"codigo": 3017, "descripcion": "Préstamos financieros y títulos de deuda", "dataset": "balance"},
    {"codigo": 3018, "descripcion": "Formación de activos externos", "dataset": "balance"},
    {"codigo": 4002, "descripcion": "Variación de reservas por transacciones", "dataset": "balance"},
    {"codigo": 5000, "descripcion": "Resultado mercado de cambios", "dataset": "mercado"},
    {"codigo": 5001, "descripcion": "Operaciones de clientes con entidades", "dataset": "mercado"},
    {"codigo": 5002, "descripcion": "Operaciones de entidades por cuenta propia", "dataset": "mercado"},
    {"codigo": 5003, "descripcion": "Intervención del BCRA", "dataset": "mercado"},
    {"codigo": 5000, "descripcion": "Resultado mercado de cambios", "dataset": "sectores"},
    {"codigo": 1014, "descripcion": "Bienes", "dataset": "sectores"},
    {"codigo": 1017, "descripcion": "Servicios", "dataset": "sectores"},
    {"codigo": 3014, "descripcion": "Cuenta financiera cambiaria", "dataset": "sectores"},
]

MOCK_BALANCE_SECTORES_MAESTRO: list[dict[str, Any]] = [
    {"codigo": 0, "descripcion": "Total sectores"},
    {"codigo": 1, "descripcion": "Sector #1"},
    {"codigo": 2, "descripcion": "Sector #2"},
    {"codigo": 3, "descripcion": "Sector #3"},
    {"codigo": 4, "descripcion": "Sector #4"},
    {"codigo": 5, "descripcion": "Sector #5"},
]


def _parse_balance_periodo(periodo: str) -> tuple[str, int, int]:
    """Parse YYYYMM period string into clean tag, year, and month."""
    clean = str(periodo).replace("-", "").strip()
    if len(clean) == 6 and clean.isdigit():
        year = int(clean[:4])
        month = max(1, min(12, int(clean[4:6])))
        return f"{year:04d}{month:02d}", year, month
    return "202601", 2026, 1


def _filter_nodes_by_concepto(
    nodes: list[dict[str, Any]], codigo_concepto: int | None
) -> list[dict[str, Any]]:
    """Filter a normalized node tree by concept code if specified."""
    if codigo_concepto is None:
        return nodes
    matches: list[dict[str, Any]] = []

    def _walk(items: list[dict[str, Any]]) -> None:
        for item in items:
            if item.get("codigo") == codigo_concepto:
                matches.append(item)
            elif item.get("hijos"):
                _walk(item["hijos"])

    _walk(nodes)
    return matches


def get_mock_balance_conceptos() -> list[dict[str, Any]]:
    """Return synthetic concept catalog for BCRA indicadorescambiarios/v1."""
    return [dict(item) for item in MOCK_BALANCE_CONCEPTOS]


def get_mock_balance_sectores_maestro() -> list[dict[str, Any]]:
    """Return synthetic sector catalog for BCRA indicadorescambiarios/v1."""
    return [dict(item) for item in MOCK_BALANCE_SECTORES_MAESTRO]


def get_mock_balance_snapshot(
    periodo: str, codigo_concepto: int | None = None
) -> dict[str, Any]:
    """Return deterministic synthetic /balance snapshot in millions of USD."""
    clean_periodo, year, month = _parse_balance_periodo(periodo)
    idx = (year - 2024) * 12 + (month - 1)
    seasonal = math.sin((month / 12.0) * 2.0 * math.pi)
    harmonic = math.cos((idx / 7.0) * math.pi)

    exports_bienes = round(6450.0 + (idx * 28.0) + (seasonal * 520.0) + (harmonic * 140.0), 2)
    imports_bienes = round(-(4820.0 + (idx * 22.0) - (seasonal * 240.0) + (harmonic * 110.0)), 2)
    bienes = round(exports_bienes + imports_bienes, 2)

    servicios = round(-(580.0 + (seasonal * 145.0) + (idx * 4.5)), 2)
    ingreso_primario = round(-(760.0 + (harmonic * 185.0) + ((month % 3) * 65.0)), 2)
    ingreso_secundario = round(38.5 + (seasonal * 12.0), 2)
    cuenta_corriente = round(bienes + servicios + ingreso_primario + ingreso_secundario, 2)

    cuenta_capital = round(14.0 + (harmonic * 6.5), 2)

    ied = round(165.0 + (seasonal * 45.0) + (idx * 2.2), 2)
    cartera = round(95.0 * harmonic - 20.0, 2)
    prestamos = round(210.0 + (idx * 6.0) - (seasonal * 80.0), 2)
    activos_externos = round(-(280.0 + (abs(seasonal) * 120.0) + (idx * 3.0)), 2)
    cuenta_financiera = round(ied + cartera + prestamos + activos_externos, 2)

    variacion_reservas = round(cuenta_corriente + cuenta_capital + cuenta_financiera, 2)

    rubros: list[dict[str, Any]] = [
        {
            "codigo": 1013,
            "descripcion": "Cuenta corriente cambiaria",
            "monto": cuenta_corriente,
            "hijos": [
                {
                    "codigo": 1014,
                    "descripcion": "Bienes",
                    "monto": bienes,
                    "hijos": [
                        {
                            "codigo": 1015,
                            "descripcion": "Cobros de exportaciones de bienes",
                            "monto": exports_bienes,
                            "hijos": [],
                        },
                        {
                            "codigo": 1016,
                            "descripcion": "Pagos de importaciones de bienes",
                            "monto": imports_bienes,
                            "hijos": [],
                        },
                    ],
                },
                {
                    "codigo": 1017,
                    "descripcion": "Servicios",
                    "monto": servicios,
                    "hijos": [],
                },
                {
                    "codigo": 1018,
                    "descripcion": "Ingreso primario",
                    "monto": ingreso_primario,
                    "hijos": [],
                },
                {
                    "codigo": 1019,
                    "descripcion": "Ingreso secundario",
                    "monto": ingreso_secundario,
                    "hijos": [],
                },
            ],
        },
        {
            "codigo": 2001,
            "descripcion": "Cuenta capital cambiaria",
            "monto": cuenta_capital,
            "hijos": [],
        },
        {
            "codigo": 3014,
            "descripcion": "Cuenta financiera cambiaria",
            "monto": cuenta_financiera,
            "hijos": [
                {
                    "codigo": 3015,
                    "descripcion": "Inversión extranjera directa",
                    "monto": ied,
                    "hijos": [],
                },
                {
                    "codigo": 3016,
                    "descripcion": "Inversión de cartera",
                    "monto": cartera,
                    "hijos": [],
                },
                {
                    "codigo": 3017,
                    "descripcion": "Préstamos financieros y títulos de deuda",
                    "monto": prestamos,
                    "hijos": [],
                },
                {
                    "codigo": 3018,
                    "descripcion": "Formación de activos externos",
                    "monto": activos_externos,
                    "hijos": [],
                },
            ],
        },
        {
            "codigo": 4002,
            "descripcion": "Variación de reservas por transacciones",
            "monto": variacion_reservas,
            "hijos": [],
        },
    ]

    return {
        "periodo": clean_periodo,
        "rubros": _filter_nodes_by_concepto(rubros, codigo_concepto),
    }


def get_mock_mercado_snapshot(
    periodo: str, codigo_concepto: int | None = None
) -> dict[str, Any]:
    """Return deterministic synthetic /mercado snapshot in millions of USD."""
    clean_periodo, year, month = _parse_balance_periodo(periodo)
    idx = (year - 2024) * 12 + (month - 1)
    seasonal = math.sin((month / 12.0) * 2.0 * math.pi)
    harmonic = math.cos((idx / 5.0) * math.pi)

    clientes = round(420.0 + (seasonal * 310.0) + (idx * 8.5), 2)
    entidades = round(-(85.0 + (harmonic * 60.0)), 2)
    intervencion = round(140.0 + (seasonal * 120.0) - (harmonic * 55.0), 2)
    resultado_mc = round(clientes + entidades + intervencion, 2)

    rubros: list[dict[str, Any]] = [
        {
            "codigo": 5000,
            "descripcion": "Resultado mercado de cambios",
            "monto": resultado_mc,
            "hijos": [
                {
                    "codigo": 5001,
                    "descripcion": "Operaciones de clientes con entidades",
                    "monto": clientes,
                    "hijos": [],
                },
                {
                    "codigo": 5002,
                    "descripcion": "Operaciones de entidades por cuenta propia",
                    "monto": entidades,
                    "hijos": [],
                },
                {
                    "codigo": 5003,
                    "descripcion": "Intervención del BCRA",
                    "monto": intervencion,
                    "hijos": [],
                },
            ],
        }
    ]

    return {
        "periodo": clean_periodo,
        "rubros": _filter_nodes_by_concepto(rubros, codigo_concepto),
    }


def get_mock_sectores_snapshot(
    periodo: str,
    codigo_sector: int | None = None,
    codigo_concepto: int | None = None,
) -> dict[str, Any]:
    """Return deterministic synthetic /sectores snapshot normalized to millions of USD."""
    clean_periodo, _year, _month = _parse_balance_periodo(periodo)
    mercado = get_mock_mercado_snapshot(clean_periodo)
    total_mc = mercado["rubros"][0]["monto"]
    balance = get_mock_balance_snapshot(clean_periodo)
    total_bienes = balance["rubros"][0]["hijos"][0]["monto"]
    total_servicios = balance["rubros"][0]["hijos"][1]["monto"]
    total_financiera = balance["rubros"][2]["monto"]

    # Deterministic weights for sample sectors 1..5 summing to 1.0
    sector_weights = {
        1: 0.42,
        2: 0.24,
        3: 0.16,
        4: 0.11,
        5: 0.07,
    }

    def _build_sector_node(sector_id: int, weight: float) -> dict[str, Any]:
        bienes_s = round(total_bienes * weight, 2)
        servicios_s = round(total_servicios * weight, 2)
        financiera_s = round(total_financiera * weight, 2)
        total_s = round(total_mc * weight, 2)
        return {
            "codigo": 5000,
            "descripcion": "Resultado mercado de cambios",
            "monto": total_s,
            "sector": sector_id,
            "hijos": [
                {
                    "codigo": 1014,
                    "descripcion": "Bienes",
                    "monto": bienes_s,
                    "sector": sector_id,
                    "hijos": [],
                },
                {
                    "codigo": 1017,
                    "descripcion": "Servicios",
                    "monto": servicios_s,
                    "sector": sector_id,
                    "hijos": [],
                },
                {
                    "codigo": 3014,
                    "descripcion": "Cuenta financiera cambiaria",
                    "monto": financiera_s,
                    "sector": sector_id,
                    "hijos": [],
                },
            ],
        }

    rubros: list[dict[str, Any]] = [_build_sector_node(0, 1.0)]
    for sid, weight in sector_weights.items():
        rubros.append(_build_sector_node(sid, weight))

    if codigo_sector is not None:
        rubros = [node for node in rubros if node.get("sector") == codigo_sector]

    if codigo_concepto is not None:
        rubros = _filter_nodes_by_concepto(rubros, codigo_concepto)

    return {
        "periodo": clean_periodo,
        "rubros": rubros,
    }


