"""REST API routes for BCRA exchange balance (indicadorescambiarios/v1)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.services.balance_service import BalanceService, normalize_periodo

BalanceDataset = Literal["balance", "mercado", "sectores"]
DbSession = Annotated[Session, Depends(get_db)]

router = APIRouter(prefix="/api/macro/balance-cambiario", tags=["balance-cambiario"])
balance_service = BalanceService()


@router.get("/summary")
def get_balance_summary(
    db: DbSession,
    force_refresh: Annotated[
        bool,
        Query(description="Forzar sincronización con BCRA omitiendo caché local"),
    ] = False,
) -> dict[str, Any]:
    """Get 6-KPI executive summary of the latest published exchange balance period."""
    return balance_service.get_summary(db=db, force_refresh=force_refresh)


@router.get("/catalog")
def get_balance_catalog(
    db: DbSession,
    force_refresh: Annotated[
        bool,
        Query(
            description="Forzar actualización de catálogos de conceptos y sectores desde BCRA"
        ),
    ] = False,
) -> dict[str, Any]:
    """Get concept catalog grouped by dataset and institutional sector catalog."""
    return balance_service.get_catalog(db=db, force_refresh=force_refresh)


@router.get("/snapshot")
def get_balance_snapshot(
    db: DbSession,
    dataset: Annotated[
        BalanceDataset,
        Query(description="Dataset a consultar: balance, mercado o sectores"),
    ],
    periodo: Annotated[
        str,
        Query(description="Período mensual en formato YYYYMM o YYYY-MM (año >= 2003)"),
    ],
    codigo_sector: Annotated[
        int | None,
        Query(
            ge=0,
            description="Código de sector institucional (por defecto 0 para dataset sectores)",
        ),
    ] = None,
    force_refresh: Annotated[
        bool,
        Query(description="Forzar recarga del período desde BCRA"),
    ] = False,
) -> dict[str, Any]:
    """Get normalized monthly rubro hierarchy for a dataset and period in millions of USD."""
    try:
        clean_periodo = normalize_periodo(periodo)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return balance_service.get_snapshot(
        db=db,
        dataset=dataset,
        periodo=clean_periodo,
        codigo_sector=codigo_sector,
        force_refresh=force_refresh,
    )


@router.get("/series")
def get_balance_series(
    db: DbSession,
    dataset: Annotated[
        BalanceDataset,
        Query(description="Dataset a consultar: balance, mercado o sectores"),
    ],
    codigo_concepto: Annotated[
        int,
        Query(description="Código numérico del concepto cambiario BCRA"),
    ],
    codigo_sector: Annotated[
        int | None,
        Query(
            ge=0,
            description="Código de sector institucional (por defecto 0 para dataset sectores)",
        ),
    ] = None,
    months: Annotated[
        int,
        Query(
            ge=1,
            le=240,
            description="Cantidad de meses históricos a recuperar (1 a 240)",
        ),
    ] = 24,
    force_refresh: Annotated[
        bool,
        Query(description="Forzar recarga desde BCRA omitiendo caché local"),
    ] = False,
) -> dict[str, Any]:
    """Get chronological monthly time-series for a concept in millions of USD."""
    try:
        return balance_service.get_series(
            db=db,
            dataset=dataset,
            codigo_concepto=codigo_concepto,
            codigo_sector=codigo_sector,
            months=months,
            force_refresh=force_refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
