"""Integration tests for BCRA exchange balance service and REST API routes."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

from backend.app.clients.balance_client import BalanceClientResult
from backend.app.clients.mock_data import (
    get_mock_balance_conceptos,
    get_mock_balance_snapshot,
    get_mock_mercado_snapshot,
    get_mock_sectores_snapshot,
)
from backend.app.database import Base, FxBalanceCatalog, FxBalanceSnapshot, get_db
from backend.app.main import app
from backend.app.routes import balance_routes
from backend.app.services.balance_service import BalanceService


class FakeBalanceClient:
    """Controllable mock of ExchangeBalanceClient for deterministic integration tests."""

    def __init__(
        self,
        *,
        force_mock: bool = False,
        fail_periodos: set[str] | None = None,
        not_found_periodos: set[str] | None = None,
        custom_balance: dict[str, dict[str, Any]] | None = None,
        custom_mercado: dict[str, dict[str, Any]] | None = None,
        custom_sectores: dict[str, dict[str, Any]] | None = None,
        fail_sectores_maestro: bool = False,
        fail_conceptos: bool = False,
        official_sectores: list[dict[str, Any]] | None = None,
    ) -> None:
        self.force_mock = force_mock
        self.fail_periodos = set(fail_periodos or set())
        self.not_found_periodos = set(not_found_periodos or set())
        self.custom_balance = dict(custom_balance or {})
        self.custom_mercado = dict(custom_mercado or {})
        self.custom_sectores = dict(custom_sectores or {})
        self.fail_sectores_maestro = fail_sectores_maestro
        self.fail_conceptos = fail_conceptos
        self.official_sectores = official_sectores or [
            {"codigo": 0, "descripcion": "Total sectores"},
            {"codigo": 1, "descripcion": "Oleaginosas y cereales"},
            {"codigo": 2, "descripcion": "Energía"},
        ]
        self.calls: list[tuple[str, str | None, dict[str, Any]]] = []

    def reset_calls(self) -> None:
        """Clear recorded external call log."""
        self.calls.clear()

    def get_conceptos(self, *, fallback_on_error: bool | None = None) -> BalanceClientResult:
        self.calls.append(("conceptos", None, {"fallback_on_error": fallback_on_error}))
        if self.force_mock:
            return BalanceClientResult(
                data=get_mock_balance_conceptos(),
                source="mock",
                is_mock=True,
                cacheable=False,
            )
        if self.fail_conceptos:
            if fallback_on_error:
                return BalanceClientResult(
                    data=get_mock_balance_conceptos(),
                    source="mock",
                    is_mock=True,
                    cacheable=False,
                    error="HTTP 500",
                    status_code=500,
                )
            return BalanceClientResult(
                data=[],
                source="error",
                is_mock=False,
                cacheable=False,
                error="HTTP 500",
                status_code=500,
            )
        return BalanceClientResult(
            data=get_mock_balance_conceptos(),
            source="live",
            is_mock=False,
            cacheable=True,
            status_code=200,
        )

    def get_sectores_maestro(self) -> BalanceClientResult:
        self.calls.append(("sectores_maestro", None, {}))
        if self.force_mock:
            return BalanceClientResult(
                data=[{"codigo": 0, "descripcion": "Total sectores"}],
                source="mock",
                is_mock=True,
                cacheable=False,
                official_names_available=False,
            )
        if self.fail_sectores_maestro:
            return BalanceClientResult(
                data=[{"codigo": 0, "descripcion": "Total sectores"}],
                source="fallback",
                is_mock=False,
                cacheable=False,
                official_names_available=False,
                error="HTTP 500 ERR002",
                status_code=500,
            )
        return BalanceClientResult(
            data=[dict(item) for item in self.official_sectores],
            source="live",
            is_mock=False,
            cacheable=True,
            official_names_available=True,
            status_code=200,
        )

    def _handle_snapshot(
        self,
        dataset: str,
        periodo: str,
        payload: dict[str, Any],
        *,
        fallback_on_error: bool | None = None,
        extra: dict[str, Any] | None = None,
    ) -> BalanceClientResult:
        self.calls.append((dataset, periodo, extra or {}))
        if self.force_mock:
            return BalanceClientResult(
                data=payload,
                source="mock",
                is_mock=True,
                is_not_found=False,
                cacheable=False,
            )
        if periodo in self.not_found_periodos:
            return BalanceClientResult(
                data={"periodo": periodo, "rubros": []},
                source="not_found",
                is_mock=False,
                is_not_found=True,
                cacheable=False,
                status_code=404,
            )
        if periodo in self.fail_periodos:
            if fallback_on_error:
                return BalanceClientResult(
                    data=payload,
                    source="mock",
                    is_mock=True,
                    is_not_found=False,
                    cacheable=False,
                    error="Simulated upstream error",
                    status_code=503,
                )
            return BalanceClientResult(
                data={"periodo": periodo, "rubros": []},
                source="error",
                is_mock=False,
                is_not_found=False,
                cacheable=False,
                error="Simulated upstream error",
                status_code=503,
            )
        return BalanceClientResult(
            data=payload,
            source="live",
            is_mock=False,
            is_not_found=False,
            cacheable=True,
            status_code=200,
        )

    def get_balance(
        self,
        periodo: str,
        codigo_concepto: int | None = None,
        *,
        fallback_on_error: bool | None = None,
    ) -> BalanceClientResult:
        payload = self.custom_balance.get(periodo) or get_mock_balance_snapshot(
            periodo, codigo_concepto=codigo_concepto
        )
        return self._handle_snapshot(
            "balance",
            periodo,
            payload,
            fallback_on_error=fallback_on_error,
            extra={"codigo_concepto": codigo_concepto},
        )

    def get_mercado(
        self,
        periodo: str,
        codigo_concepto: int | None = None,
        *,
        fallback_on_error: bool | None = None,
    ) -> BalanceClientResult:
        payload = self.custom_mercado.get(periodo) or get_mock_mercado_snapshot(
            periodo, codigo_concepto=codigo_concepto
        )
        return self._handle_snapshot(
            "mercado",
            periodo,
            payload,
            fallback_on_error=fallback_on_error,
            extra={"codigo_concepto": codigo_concepto},
        )

    def get_sectores(
        self,
        periodo: str,
        codigo_sector: int | None = None,
        codigo_concepto: int | None = None,
        *,
        fallback_on_error: bool | None = None,
    ) -> BalanceClientResult:
        payload = self.custom_sectores.get(periodo) or get_mock_sectores_snapshot(
            periodo,
            codigo_sector=codigo_sector,
            codigo_concepto=codigo_concepto,
        )
        return self._handle_snapshot(
            "sectores",
            periodo,
            payload,
            fallback_on_error=fallback_on_error,
            extra={
                "codigo_sector": codigo_sector,
                "codigo_concepto": codigo_concepto,
            },
        )


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite DB, TestClient, and helper to bind a FakeBalanceClient."""
    db_path = tmp_path / "test_balance.db"
    test_engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db

    fixed_today = date(2026, 12, 21)
    fixed_now = datetime(2026, 12, 21, 15, 0, 0)

    def _bind_client(
        fake_client: FakeBalanceClient,
        *,
        today_override: date = fixed_today,
        now_override: datetime = fixed_now,
    ) -> BalanceService:
        service = BalanceService(client=fake_client, max_workers=4)
        monkeypatch.setattr(service, "_today", lambda: today_override)
        monkeypatch.setattr(service, "_now", lambda: now_override)
        monkeypatch.setattr(balance_routes, "balance_service", service)
        return service

    test_client = TestClient(app)

    try:
        yield {
            "client": test_client,
            "session_factory": TestingSessionLocal,
            "bind_client": _bind_client,
            "today": fixed_today,
            "now": fixed_now,
        }
    finally:
        app.dependency_overrides.pop(get_db, None)
        test_engine.dispose()


def _make_balance_tree(
    periodo: str,
    *,
    cc: float,
    bienes: float,
    servicios: float,
    cf: float,
    reservas: float,
) -> dict[str, Any]:
    """Construct a deterministic /balance payload for KPI math verification."""
    return {
        "periodo": periodo,
        "rubros": [
            {
                "codigo": 1013,
                "descripcion": "Cuenta corriente cambiaria",
                "monto": cc,
                "hijos": [
                    {
                        "codigo": 1014,
                        "descripcion": "Bienes",
                        "monto": bienes,
                        "hijos": [],
                    },
                    {
                        "codigo": 1017,
                        "descripcion": "Servicios",
                        "monto": servicios,
                        "hijos": [],
                    },
                ],
            },
            {
                "codigo": 3014,
                "descripcion": "Cuenta financiera cambiaria",
                "monto": cf,
                "hijos": [],
            },
            {
                "codigo": 4002,
                "descripcion": "Variación de reservas por transacciones",
                "monto": reservas,
                "hijos": [],
            },
        ],
    }


def _make_mercado_tree(periodo: str, *, resultado: float) -> dict[str, Any]:
    """Construct a deterministic /mercado payload for KPI math verification."""
    return {
        "periodo": periodo,
        "rubros": [
            {
                "codigo": 5000,
                "descripcion": "Resultado mercado de cambios",
                "monto": resultado,
                "hijos": [],
            }
        ],
    }


def test_series_12m_second_request_is_full_cache_hit(isolated_env) -> None:
    """Requesting a 12-month /series a second time performs 0 external client calls."""
    fake_client = FakeBalanceClient()
    isolated_env["bind_client"](fake_client)
    http = isolated_env["client"]

    resp1 = http.get(
        "/api/macro/balance-cambiario/series",
        params={"dataset": "balance", "codigo_concepto": 1014, "months": 12},
    )
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["dataset"] == "balance"
    assert body1["codigo_concepto"] == 1014
    assert body1["descripcion"] == "Bienes"
    assert body1["unit"] == "Mill. USD"
    assert body1["is_mock"] is False
    assert body1["is_partial"] is False
    assert body1["missing_periodos"] == []
    assert len(body1["points"]) == 12
    # Verify chronological ordering and YYYY-MM-01 dates
    dates = [pt["fecha"] for pt in body1["points"]]
    assert dates == sorted(dates)
    assert dates[-1] == "2026-11-01"
    assert dates[0] == "2025-12-01"
    assert len(fake_client.calls) == 12

    # Second request must perform 0 external calls
    fake_client.reset_calls()
    resp2 = http.get(
        "/api/macro/balance-cambiario/series",
        params={"dataset": "balance", "codigo_concepto": 1014, "months": 12},
    )
    assert resp2.status_code == 200
    assert resp2.json() == body1
    assert len(fake_client.calls) == 0


def test_cache_protection_never_persists_errors_not_found_or_mocks(isolated_env) -> None:
    """Failed, not-found, and mock responses must never be written to DB cache tables."""
    # 1. Error & not-found snapshot responses
    fake_err = FakeBalanceClient(
        fail_periodos={"202609"},
        not_found_periodos={"202610"},
        fail_sectores_maestro=True,
        fail_conceptos=True,
    )
    isolated_env["bind_client"](fake_err)
    http = isolated_env["client"]

    r_nf = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "balance", "periodo": "2026-10"},
    )
    assert r_nf.status_code == 200
    assert r_nf.json()["is_empty"] is True
    assert r_nf.json()["rubros"] == []
    assert r_nf.json()["periodo"] == "202610"

    r_err = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "balance", "periodo": "202609"},
    )
    assert r_err.status_code == 200
    assert r_err.json()["is_mock"] is True

    r_cat = http.get("/api/macro/balance-cambiario/catalog")
    assert r_cat.status_code == 200
    assert r_cat.json()["official_sector_names_available"] is False

    # 2. force_mock responses
    fake_mock = FakeBalanceClient(force_mock=True)
    isolated_env["bind_client"](fake_mock)

    r_mock_snap = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "mercado", "periodo": "202611"},
    )
    assert r_mock_snap.status_code == 200
    assert r_mock_snap.json()["is_mock"] is True

    r_mock_cat = http.get("/api/macro/balance-cambiario/catalog")
    assert r_mock_cat.status_code == 200
    assert r_mock_cat.json()["is_mock"] is True

    # Verify DB tables remain completely empty
    db: Session = isolated_env["session_factory"]()
    try:
        assert db.query(FxBalanceSnapshot).count() == 0
        assert db.query(FxBalanceCatalog).count() == 0
    finally:
        db.close()


def test_ttl_policy_historical_vs_recent_and_force_refresh(isolated_env) -> None:
    """Historical (>2m) stays cached when >24h old; recent (<=2m) refreshes when stale or forced."""
    fake_client = FakeBalanceClient()
    isolated_env["bind_client"](
        fake_client,
        today_override=date(2026, 12, 21),
        now_override=datetime(2026, 12, 21, 15, 0, 0),
    )
    http = isolated_env["client"]

    # Seed historical (202608 -> 4 months old) and recent (202611 -> 1 month old) snapshots
    assert (
        http.get(
            "/api/macro/balance-cambiario/snapshot",
            params={"dataset": "balance", "periodo": "202608"},
        ).status_code
        == 200
    )
    assert (
        http.get(
            "/api/macro/balance-cambiario/snapshot",
            params={"dataset": "balance", "periodo": "202611"},
        ).status_code
        == 200
    )
    assert len(fake_client.calls) == 2

    # Age both rows to 48 hours ago
    db: Session = isolated_env["session_factory"]()
    try:
        stale_ts = datetime(2026, 12, 19, 10, 0, 0)
        db.query(FxBalanceSnapshot).update({"fetched_at": stale_ts})
        db.commit()
    finally:
        db.close()

    # Historical period 202608 must still be a cache hit (0 calls)
    fake_client.reset_calls()
    r_hist = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "balance", "periodo": "202608"},
    )
    assert r_hist.status_code == 200
    assert len(fake_client.calls) == 0

    # Historical period with force_refresh=true must fetch live (1 call)
    r_hist_force = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "balance", "periodo": "202608", "force_refresh": "true"},
    )
    assert r_hist_force.status_code == 200
    assert len(fake_client.calls) == 1

    # Recent period 202611 (>24h old) must refresh automatically (1 call)
    fake_client.reset_calls()
    r_recent = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "balance", "periodo": "202611"},
    )
    assert r_recent.status_code == 200
    assert len(fake_client.calls) == 1

    # Calling 202611 again immediately is fresh (<24h) -> 0 calls
    fake_client.reset_calls()
    r_recent_cached = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "balance", "periodo": "202611"},
    )
    assert r_recent_cached.status_code == 200
    assert len(fake_client.calls) == 0

    # Calling 202611 with force_refresh=true refreshes again -> 1 call
    r_recent_force = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "balance", "periodo": "202611", "force_refresh": "true"},
    )
    assert r_recent_force.status_code == 200
    assert len(fake_client.calls) == 1


def test_series_partial_failure_returns_real_points_and_skips_failed_cache(
    isolated_env,
) -> None:
    """Partial failures return available real points with is_partial=True and never cache failed months."""
    failed = {"202604", "202607"}
    fake_client = FakeBalanceClient(fail_periodos=failed)
    isolated_env["bind_client"](fake_client)
    http = isolated_env["client"]

    resp = http.get(
        "/api/macro/balance-cambiario/series",
        params={"dataset": "balance", "codigo_concepto": 1013, "months": 12},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_partial"] is True
    assert body["is_mock"] is False
    assert body["missing_periodos"] == ["202604", "202607"]
    assert len(body["points"]) == 10
    returned_dates = {pt["fecha"] for pt in body["points"]}
    assert "2026-04-01" not in returned_dates
    assert "2026-07-01" not in returned_dates

    # Verify failed months were NOT persisted to fx_balance_snapshots
    db: Session = isolated_env["session_factory"]()
    try:
        stored_periodos = {
            row.periodo
            for row in db.query(FxBalanceSnapshot)
            .filter(FxBalanceSnapshot.dataset == "balance")
            .all()
        }
        assert "202604" not in stored_periodos
        assert "202607" not in stored_periodos
        assert len(stored_periodos) == 10
    finally:
        db.close()


def test_sectores_snapshot_caches_full_payload_and_slices_in_memory(
    isolated_env,
) -> None:
    """Fetching dataset=sectores caches all sectors once and serves any codigo_sector from cache."""
    fake_client = FakeBalanceClient()
    isolated_env["bind_client"](fake_client)
    http = isolated_env["client"]

    # First call omits codigo_sector -> defaults to 0 ("Total sectores")
    resp_default = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "sectores", "periodo": "2026-10"},
    )
    assert resp_default.status_code == 200
    body_default = resp_default.json()
    assert body_default["dataset"] == "sectores"
    assert body_default["periodo"] == "202610"
    assert body_default["codigo_sector"] == 0
    assert body_default["is_empty"] is False
    assert len(body_default["rubros"]) == 1
    assert body_default["rubros"][0]["sector"] == 0
    assert len(body_default["available_sectores"]) >= 2

    # Ensure client was called once WITHOUT codigo_sector filter
    assert len(fake_client.calls) == 1
    assert fake_client.calls[0][0] == "sectores"
    assert fake_client.calls[0][2]["codigo_sector"] is None

    # Second call requests codigo_sector=2 -> must perform 0 additional external calls
    fake_client.reset_calls()
    resp_s2 = http.get(
        "/api/macro/balance-cambiario/snapshot",
        params={"dataset": "sectores", "periodo": "202610", "codigo_sector": 2},
    )
    assert resp_s2.status_code == 200
    body_s2 = resp_s2.json()
    assert body_s2["codigo_sector"] == 2
    assert len(body_s2["rubros"]) == 1
    assert body_s2["rubros"][0]["sector"] == 2
    assert body_s2["rubros"][0]["monto"] != body_default["rubros"][0]["monto"]
    assert len(fake_client.calls) == 0


def test_summary_six_kpis_absolute_deltas_sign_changes_and_sparkline(
    isolated_env,
) -> None:
    """Summary returns 6 KPIs, exact absolute MoM/YoY deltas (including sign flips), and 12m sparklines."""
    # Latest month is 202611 (previous month from 2026-12-21)
    # MoM compares 202611 vs 202610; YoY compares 202611 vs 202511
    custom_balance = {
        "202511": _make_balance_tree(
            "202511", cc=-500.0, bienes=1000.0, servicios=-400.0, cf=-100.0, reservas=-600.0
        ),
        "202610": _make_balance_tree(
            "202610", cc=-200.0, bienes=1200.0, servicios=-550.0, cf=300.0, reservas=100.0
        ),
        "202611": _make_balance_tree(
            "202611", cc=150.0, bienes=1500.0, servicios=-500.0, cf=-50.0, reservas=100.0
        ),
    }
    custom_mercado = {
        "202511": _make_mercado_tree("202511", resultado=-320.5),
        "202610": _make_mercado_tree("202610", resultado=-125.0),
        "202611": _make_mercado_tree("202611", resultado=275.0),
    }

    fake_client = FakeBalanceClient(
        custom_balance=custom_balance,
        custom_mercado=custom_mercado,
    )
    isolated_env["bind_client"](fake_client)
    http = isolated_env["client"]

    resp = http.get("/api/macro/balance-cambiario/summary")
    assert resp.status_code == 200
    body = resp.json()

    assert body["periodo"] == "202611"
    assert body["unit"] == "Mill. USD"
    assert body["is_mock"] is False
    assert body["is_partial"] is False
    assert len(body["kpis"]) == 6

    kpis_by_code = {item["codigo"]: item for item in body["kpis"]}
    assert set(kpis_by_code.keys()) == {1013, 1014, 1017, 3014, 4002, 5000}

    # Sign-change transition: -200.0 -> +150.0 yields delta_mom = +350.0; -500.0 -> +150.0 yields delta_yoy = +650.0
    cc_kpi = kpis_by_code[1013]
    assert cc_kpi["dataset"] == "balance"
    assert cc_kpi["valor"] == 150.0
    assert cc_kpi["delta_mom"] == 350.0
    assert cc_kpi["delta_yoy"] == 650.0
    assert len(cc_kpi["sparkline"]) == 12
    spark_dates = [pt["fecha"] for pt in cc_kpi["sparkline"]]
    assert spark_dates == sorted(spark_dates)
    assert spark_dates[0] == "2025-12-01"
    assert spark_dates[-1] == "2026-11-01"

    # Check mercado KPI (5000): -125.0 -> +275.0 yields +400.0 MoM; -320.5 -> +275.0 yields +595.5 YoY
    mc_kpi = kpis_by_code[5000]
    assert mc_kpi["dataset"] == "mercado"
    assert mc_kpi["valor"] == 275.0
    assert mc_kpi["delta_mom"] == 400.0
    assert mc_kpi["delta_yoy"] == 595.5
    assert len(mc_kpi["sparkline"]) == 12


def test_catalog_caching_and_sectores_maestro_resilience(isolated_env) -> None:
    """Catalog caches live conceptos and sectores and preserves cached sectores if maestro later fails."""
    fake_client = FakeBalanceClient()
    isolated_env["bind_client"](fake_client)
    http = isolated_env["client"]

    resp1 = http.get("/api/macro/balance-cambiario/catalog")
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["official_sector_names_available"] is True
    assert body1["is_mock"] is False
    assert set(body1["conceptos"].keys()) == {"balance", "mercado", "sectores"}
    assert len(body1["conceptos"]["balance"]) > 0
    assert len(body1["conceptos"]["mercado"]) > 0
    assert len(body1["conceptos"]["sectores"]) > 0
    assert any(s["descripcion"] == "Oleaginosas y cereales" for s in body1["sectores"])

    # Second call within 24h hits cache (0 external calls)
    fake_client.reset_calls()
    resp2 = http.get("/api/macro/balance-cambiario/catalog")
    assert resp2.status_code == 200
    assert resp2.json() == body1
    assert len(fake_client.calls) == 0

    # Expire cache and simulate /sectores/maestro 500 ERR002 -> must preserve previously cached live sectores
    db: Session = isolated_env["session_factory"]()
    try:
        db.query(FxBalanceCatalog).update(
            {"fetched_at": isolated_env["now"] - timedelta(hours=30)}
        )
        db.commit()
    finally:
        db.close()

    fake_client.fail_sectores_maestro = True
    resp3 = http.get("/api/macro/balance-cambiario/catalog")
    assert resp3.status_code == 200
    body3 = resp3.json()
    assert any(s["descripcion"] == "Oleaginosas y cereales" for s in body3["sectores"])


def test_latest_periodo_walks_backward_when_previous_month_not_published(
    isolated_env,
) -> None:
    """Latest period detection skips unpublished 404 months and finds the most recent available month."""
    fake_client = FakeBalanceClient(not_found_periodos={"202611", "202610"})
    isolated_env["bind_client"](fake_client)
    http = isolated_env["client"]

    resp = http.get("/api/macro/balance-cambiario/summary")
    assert resp.status_code == 200
    body = resp.json()
    assert body["periodo"] == "202609"
    assert body["is_mock"] is False


def test_latest_periodo_and_series_skip_unpublished_all_zero_placeholders(
    isolated_env,
) -> None:
    """Unpublished BCRA months returning 200 with all-zero montos are skipped and never cached."""
    zero_202611 = _make_balance_tree(
        "202611", cc=0.0, bienes=0.0, servicios=0.0, cf=0.0, reservas=0.0
    )
    zero_202610 = _make_balance_tree(
        "202610", cc=0.0, bienes=0.0, servicios=0.0, cf=0.0, reservas=0.0
    )
    fake_client = FakeBalanceClient(
        custom_balance={"202611": zero_202611, "202610": zero_202610}
    )
    isolated_env["bind_client"](fake_client)
    http = isolated_env["client"]

    # Seed a stale all-zero cached row for 202611 to ensure legacy bad cache entries are ignored too
    db: Session = isolated_env["session_factory"]()
    try:
        db.add(
            FxBalanceSnapshot(
                dataset="balance",
                periodo="202611",
                payload_json=zero_202611,
                fetched_at=isolated_env["now"],
            )
        )
        db.commit()
    finally:
        db.close()

    resp = http.get("/api/macro/balance-cambiario/summary")
    assert resp.status_code == 200
    body = resp.json()
    assert body["periodo"] == "202609"
    assert body["is_mock"] is False
    assert all(k["valor"] != 0.0 for k in body["kpis"])

    series_resp = http.get(
        "/api/macro/balance-cambiario/series",
        params={"dataset": "balance", "codigo_concepto": 1013, "months": 6},
    )
    assert series_resp.status_code == 200
    series_body = series_resp.json()
    dates = [pt["fecha"] for pt in series_body["points"]]
    assert dates[-1] == "2026-09-01"
    assert "2026-10-01" not in dates
    assert "2026-11-01" not in dates

    # Verify 202610 (all-zero) was NOT persisted to fx_balance_snapshots
    db = isolated_env["session_factory"]()
    try:
        stored_202610 = (
            db.query(FxBalanceSnapshot)
            .filter(
                FxBalanceSnapshot.dataset == "balance",
                FxBalanceSnapshot.periodo == "202610",
            )
            .first()
        )
        assert stored_202610 is None
    finally:
        db.close()


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/api/macro/balance-cambiario/snapshot", {"dataset": "unknown", "periodo": "202610"}),
        ("/api/macro/balance-cambiario/snapshot", {"dataset": "balance", "periodo": "202613"}),
        ("/api/macro/balance-cambiario/snapshot", {"dataset": "balance", "periodo": "abc"}),
        ("/api/macro/balance-cambiario/snapshot", {"dataset": "balance", "periodo": "200212"}),
        (
            "/api/macro/balance-cambiario/series",
            {"dataset": "invalid", "codigo_concepto": 1013, "months": 12},
        ),
        (
            "/api/macro/balance-cambiario/series",
            {"dataset": "balance", "codigo_concepto": 1013, "months": 0},
        ),
        (
            "/api/macro/balance-cambiario/series",
            {"dataset": "balance", "codigo_concepto": 1013, "months": 241},
        ),
    ],
)
def test_invalid_query_parameters_return_400_or_422(
    isolated_env, path: str, params: dict[str, Any]
) -> None:
    """Invalid dataset, malformed periodo, year < 2003, or out-of-range months return 400 or 422."""
    http = isolated_env["client"]
    resp = http.get(path, params=params)
    assert resp.status_code in (400, 422)
