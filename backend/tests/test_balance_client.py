"""Unit tests for ExchangeBalanceClient, balance cache ORM models, and mock data."""

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import httpx
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.app.clients.balance_client import (
    DEFAULT_BALANCE_BASE_URL,
    ExchangeBalanceClient,
    coerce_monto,
    normalize_node,
    normalize_snapshot_payload,
    resolve_sector_name,
)
from backend.app.clients.mock_data import (
    get_mock_balance_conceptos,
    get_mock_balance_sectores_maestro,
    get_mock_balance_snapshot,
    get_mock_mercado_snapshot,
    get_mock_sectores_snapshot,
)
from backend.app.database import (
    Base,
    FxBalanceCatalog,
    FxBalanceSnapshot,
    get_upsert_stmt,
    init_db,
)


@pytest.fixture
def balance_db_session():
    """Provide an isolated in-memory SQLite session with all tables initialized."""
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    init_db(bind_engine=engine)
    session = TestingSessionLocal()
    try:
        yield session, engine
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


# ==============================================================================
# 1. Database ORM models & upsert tests
# ==============================================================================


def test_fx_balance_tables_and_indexes_created(balance_db_session):
    """Verify fx_balance_snapshots and fx_balance_catalog tables and composite index exist."""
    _, engine = balance_db_session
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert "fx_balance_snapshots" in tables
    assert "fx_balance_catalog" in tables

    indexes = inspector.get_indexes("fx_balance_snapshots")
    assert any(
        idx["name"] == "ix_fx_balance_dataset_periodo"
        and idx["column_names"] == ["dataset", "periodo"]
        for idx in indexes
    )

    uniques = inspector.get_unique_constraints("fx_balance_snapshots")
    assert any(
        uq["name"] == "uq_fx_balance_dataset_periodo"
        and uq["column_names"] == ["dataset", "periodo"]
        for uq in uniques
    )


def test_fx_balance_snapshot_uniqueness_and_upsert(balance_db_session):
    """Verify uniqueness constraint and get_upsert_stmt behavior for FxBalanceSnapshot."""
    session, _ = balance_db_session
    now = datetime.now(UTC).replace(tzinfo=None)

    snap = FxBalanceSnapshot(
        dataset="balance",
        periodo="202601",
        payload_json={"periodo": "202601", "rubros": [{"codigo": 1013, "monto": 500.0}]},
        fetched_at=now,
    )
    session.add(snap)
    session.commit()

    # Duplicate (dataset, periodo) must raise IntegrityError
    dup = FxBalanceSnapshot(
        dataset="balance",
        periodo="202601",
        payload_json={"periodo": "202601", "rubros": []},
        fetched_at=now,
    )
    session.add(dup)
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    # Upsert with get_upsert_stmt must update existing row cleanly
    updated_payload = {"periodo": "202601", "rubros": [{"codigo": 1013, "monto": 750.5}]}
    stmt = get_upsert_stmt(FxBalanceSnapshot, session).values(
        dataset="balance",
        periodo="202601",
        payload_json=updated_payload,
        fetched_at=now,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["dataset", "periodo"],
        set_={
            "payload_json": stmt.excluded.payload_json,
            "fetched_at": stmt.excluded.fetched_at,
        },
    )
    session.execute(stmt)
    session.commit()

    rows = session.scalars(
        select(FxBalanceSnapshot).where(
            FxBalanceSnapshot.dataset == "balance",
            FxBalanceSnapshot.periodo == "202601",
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].payload_json == updated_payload


def test_fx_balance_catalog_upsert(balance_db_session):
    """Verify CRUD and get_upsert_stmt behavior for FxBalanceCatalog."""
    session, _ = balance_db_session
    now = datetime.now(UTC).replace(tzinfo=None)

    for catalog_type, payload in [
        ("conceptos", [{"codigo": 1013, "descripcion": "Cuenta corriente cambiaria"}]),
        ("sectores", [{"codigo": 0, "descripcion": "Total sectores"}]),
    ]:
        stmt = get_upsert_stmt(FxBalanceCatalog, session).values(
            catalog_type=catalog_type,
            payload_json=payload,
            fetched_at=now,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["catalog_type"],
            set_={
                "payload_json": stmt.excluded.payload_json,
                "fetched_at": stmt.excluded.fetched_at,
            },
        )
        session.execute(stmt)
    session.commit()

    # Update sectores catalog via upsert
    updated_sectores = [
        {"codigo": 0, "descripcion": "Total sectores"},
        {"codigo": 1, "descripcion": "Sector #1"},
    ]
    stmt = get_upsert_stmt(FxBalanceCatalog, session).values(
        catalog_type="sectores",
        payload_json=updated_sectores,
        fetched_at=now,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["catalog_type"],
        set_={
            "payload_json": stmt.excluded.payload_json,
            "fetched_at": stmt.excluded.fetched_at,
        },
    )
    session.execute(stmt)
    session.commit()

    stored = session.get(FxBalanceCatalog, "sectores")
    assert stored is not None
    assert stored.payload_json == updated_sectores
    assert stored.fetched_at is not None


# ==============================================================================
# 2. Normalization & unit conversion tests
# ==============================================================================


def test_recursive_descripcion_normalization_and_default_hijos():
    """Verify accented descripción -> descripcion recursively and default empty hijos."""
    raw = {
        "periodo": "202601",
        "rubros": [
            {
                "codigo": "1013",
                "descripción": "Cuenta corriente cambiaria",
                "monto": 1250.75,
                "hijos": [
                    {
                        "codigo": 1014,
                        "descripción": "Bienes",
                        "monto": "1800.5",
                        "hijos": [
                            {
                                "codigo": 1015,
                                "descripción": "Cobros de exportaciones",
                                "monto": 6200.0,
                                "hijos": None,
                            }
                        ],
                    },
                    {
                        "codigo": 1017,
                        "descripción": "Servicios",
                        "monto": -549.75,
                        # hijos omitted intentionally
                    },
                ],
            }
        ],
    }

    normalized = normalize_snapshot_payload(raw, periodo="202601", is_sectores=False)
    assert normalized["periodo"] == "202601"
    root = normalized["rubros"][0]
    assert root["codigo"] == 1013
    assert root["descripcion"] == "Cuenta corriente cambiaria"
    assert "descripción" not in root
    assert "sector" not in root
    assert root["monto"] == 1250.75

    bienes = root["hijos"][0]
    assert bienes["descripcion"] == "Bienes"
    assert bienes["monto"] == 1800.5
    assert bienes["hijos"][0]["descripcion"] == "Cobros de exportaciones"
    assert bienes["hijos"][0]["hijos"] == []

    servicios = root["hijos"][1]
    assert servicios["descripcion"] == "Servicios"
    assert servicios["monto"] == -549.75
    assert servicios["hijos"] == []


def test_sectores_unwrapping_and_usd_to_millions_conversion():
    """Verify /sectores list with Sectores key is unwrapped and divided by 1_000_000 recursively."""
    raw_sectores = [
        {
            "periodo": "202602",
            "Sectores": [
                {
                    "sector": 0,
                    "codigo": 5000,
                    "descripción": "Resultado mercado de cambios",
                    "monto": 1_500_000_000,
                    "hijos": [
                        {
                            "codigo": 1014,
                            "descripción": "Bienes",
                            "monto": "2250500000",
                            "hijos": [
                                {
                                    "codigo": 1015,
                                    "descripción": "Exportaciones",
                                    "monto": 6_400_000_000.0,
                                }
                            ],
                        },
                        {
                            "sector": 0,
                            "codigo": 1017,
                            "descripción": "Servicios",
                            "monto": -750_500_000,
                            "hijos": None,
                        },
                    ],
                }
            ],
        }
    ]

    normalized = normalize_snapshot_payload(raw_sectores, periodo="202602", is_sectores=True)
    assert normalized["periodo"] == "202602"
    assert len(normalized["rubros"]) == 1

    root = normalized["rubros"][0]
    assert root["sector"] == 0
    assert root["codigo"] == 5000
    assert root["descripcion"] == "Resultado mercado de cambios"
    assert root["monto"] == pytest.approx(1500.0)

    bienes = root["hijos"][0]
    assert bienes["sector"] == 0
    assert bienes["monto"] == pytest.approx(2250.5)
    assert bienes["hijos"][0]["monto"] == pytest.approx(6400.0)
    assert bienes["hijos"][0]["hijos"] == []

    servicios = root["hijos"][1]
    assert servicios["monto"] == pytest.approx(-750.5)
    assert servicios["hijos"] == []


def test_balance_and_mercado_are_not_scaled():
    """Verify /balance and /mercado amounts remain unconverted in millions of USD."""
    client = ExchangeBalanceClient(force_mock=False, retry_backoff=0.0)
    try:
        balance_resp = MagicMock()
        balance_resp.status_code = 200
        balance_resp.text = '{"periodo":"202601","rubros":[]}'
        balance_resp.json.return_value = {
            "periodo": "202601",
            "rubros": [{"codigo": 1013, "descripción": "Cuenta corriente", "monto": 1234.56}],
        }

        mercado_resp = MagicMock()
        mercado_resp.status_code = 200
        mercado_resp.text = '{"periodo":"202601","rubros":[]}'
        mercado_resp.json.return_value = {
            "periodo": "202601",
            "rubros": [{"codigo": 5000, "descripción": "Mercado de cambios", "monto": -450.25}],
        }

        with patch.object(client.client, "get", side_effect=[balance_resp, mercado_resp]):
            bal_res = client.get_balance("202601")
            mer_res = client.get_mercado("202601")

        assert bal_res.source == "live"
        assert bal_res.cacheable is True
        assert bal_res.is_mock is False
        assert bal_res.data["rubros"][0]["monto"] == pytest.approx(1234.56)

        assert mer_res.source == "live"
        assert mer_res.cacheable is True
        assert mer_res.data["rubros"][0]["monto"] == pytest.approx(-450.25)
    finally:
        client.close()


def test_coerce_monto_handles_missing_null_and_malformed_values():
    """Verify coerce_monto and normalize_node handle edge-case values without raising."""
    assert coerce_monto(None) == 0.0
    assert coerce_monto("") == 0.0
    assert coerce_monto("   ") == 0.0
    assert coerce_monto("not-a-number") == 0.0
    assert coerce_monto(True) == 0.0
    assert coerce_monto(float("nan")) == 0.0
    assert coerce_monto(float("inf")) == 0.0
    assert coerce_monto("1234.56") == pytest.approx(1234.56)
    assert coerce_monto("1234,56") == pytest.approx(1234.56)
    assert coerce_monto("-2500000", scale_to_millions=True) == pytest.approx(-2.5)

    node = normalize_node({"codigo": 1013, "descripción": "Test", "monto": None})
    assert node == {"codigo": 1013, "descripcion": "Test", "monto": 0.0, "hijos": []}


# ==============================================================================
# 3. Resilience, 500 ERR002, 404, retries, telemetry, and force_mock tests
# ==============================================================================


def test_sectores_maestro_500_err002_and_sector_name_resolution():
    """Verify /sectores/maestro 500 ERR002 does not crash and does not invent official names."""
    client = ExchangeBalanceClient(
        force_mock=False, max_retries=1, retry_backoff=0.0
    )
    try:
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = '{"error":"ERR002","message":"Error interno"}'

        with patch.object(client.client, "get", return_value=mock_resp) as mock_get:
            result = client.get_sectores_maestro()

        assert mock_get.call_count == 2  # 1 initial + 1 retry
        assert result.source == "fallback"
        assert result.cacheable is False
        assert result.official_names_available is False
        assert result.status_code == 500
        assert result.data == [{"codigo": 0, "descripcion": "Total sectores"}]

        sector_map = {item["codigo"]: item["descripcion"] for item in result.data}
        assert resolve_sector_name(0, sector_map) == "Total sectores"
        assert resolve_sector_name(7, sector_map) == "Sector #7"
        assert resolve_sector_name(29, sector_map) == "Sector #29"
    finally:
        client.close()


def test_404_and_empty_period_distinguished_from_mock():
    """Verify 404 or empty period returns is_not_found=True, cacheable=False, and no mock fabrication."""
    client = ExchangeBalanceClient(force_mock=False, retry_backoff=0.0)
    try:
        resp_404 = MagicMock()
        resp_404.status_code = 404
        resp_404.text = '{"status": 404}'

        resp_empty = MagicMock()
        resp_empty.status_code = 200
        resp_empty.text = '{"periodo":"202612","rubros":[]}'
        resp_empty.json.return_value = {"periodo": "202612", "rubros": []}

        with patch.object(client.client, "get", side_effect=[resp_404, resp_empty]):
            res_404 = client.get_balance("209912")
            res_empty = client.get_mercado("202612")

        assert res_404.source == "not_found"
        assert res_404.is_not_found is True
        assert res_404.is_mock is False
        assert res_404.cacheable is False
        assert res_404.data == {"periodo": "209912", "rubros": []}

        assert res_empty.source == "not_found"
        assert res_empty.is_not_found is True
        assert res_empty.is_mock is False
        assert res_empty.cacheable is False
        assert res_empty.data == {"periodo": "202612", "rubros": []}
    finally:
        client.close()


def test_network_timeout_retries_telemetry_and_fallback():
    """Verify bounded retries, metrics recording, and fallback flags on network timeout."""
    client = ExchangeBalanceClient(
        force_mock=False, max_retries=2, retry_backoff=0.0, fallback_on_error=True
    )
    try:
        with (
            patch.object(
                client.client,
                "get",
                side_effect=httpx.ConnectTimeout("connection timed out"),
            ) as mock_get,
            patch("backend.app.clients.balance_client.track_external_call") as mock_ext_metric,
            patch("backend.app.clients.balance_client.track_fallback_invocation") as mock_fb_metric,
        ):
            res_fallback = client.get_balance("202601")
            res_no_fallback = client.get_balance("202601", fallback_on_error=False)

        assert mock_get.call_count == 6  # 3 attempts per call
        assert mock_ext_metric.call_count == 6
        assert mock_fb_metric.call_count == 1

        assert res_fallback.source == "mock"
        assert res_fallback.is_mock is True
        assert res_fallback.cacheable is False
        assert len(res_fallback.data["rubros"]) > 0

        assert res_no_fallback.source == "error"
        assert res_no_fallback.is_mock is False
        assert res_no_fallback.cacheable is False
        assert res_no_fallback.error is not None
        assert res_no_fallback.data == {"periodo": "202601", "rubros": []}
    finally:
        client.close()


def test_force_mock_makes_zero_http_calls_across_all_endpoints(monkeypatch):
    """Verify force_mock=True and FORCE_MOCK/BCRA_USE_MOCKS env vars make zero HTTP calls."""
    with ExchangeBalanceClient(force_mock=True) as client:
        assert client.base_url == DEFAULT_BALANCE_BASE_URL
        with patch.object(client.client, "get") as mock_get:
            r_conceptos = client.get_conceptos()
            r_maestro = client.get_sectores_maestro()
            r_balance = client.get_balance("202601")
            r_mercado = client.get_mercado("202601")
            r_sectores = client.get_sectores("202601")

        mock_get.assert_not_called()
        for res in (r_conceptos, r_maestro, r_balance, r_mercado, r_sectores):
            assert res.is_mock is True
            assert res.cacheable is False

    # Verify env var activation
    monkeypatch.setenv("FORCE_MOCK", "true")
    with ExchangeBalanceClient() as env_client:
        assert env_client.force_mock is True
        with patch.object(env_client.client, "get") as mock_get:
            env_client.get_balance("202601")
        mock_get.assert_not_called()

    monkeypatch.delenv("FORCE_MOCK", raising=False)
    monkeypatch.setenv("BCRA_USE_MOCKS", "true")
    with ExchangeBalanceClient() as env_client2:
        assert env_client2.force_mock is True


# ==============================================================================
# 4. Synthetic mock data coverage & determinism tests
# ==============================================================================


def test_mock_generators_cover_official_codes_and_vary_by_periodo():
    """Verify mock payloads use official BCRA codes and vary deterministically by periodo."""
    conceptos = get_mock_balance_conceptos()
    concept_codes = {item["codigo"] for item in conceptos}
    assert {1013, 1014, 1017, 3014, 4002, 5000}.issubset(concept_codes)

    maestro = get_mock_balance_sectores_maestro()
    assert maestro[0] == {"codigo": 0, "descripcion": "Total sectores"}
    assert len(maestro) >= 5

    # Determinism: same periodo produces identical output
    bal_jan_a = get_mock_balance_snapshot("202601")
    bal_jan_b = get_mock_balance_snapshot("202601")
    assert bal_jan_a == bal_jan_b

    # Non-flat variation across months
    bal_feb = get_mock_balance_snapshot("202602")
    assert bal_jan_a["rubros"][0]["monto"] != bal_feb["rubros"][0]["monto"]

    mer_jan = get_mock_mercado_snapshot("202601")
    mer_feb = get_mock_mercado_snapshot("202602")
    assert mer_jan["rubros"][0]["codigo"] == 5000
    assert mer_jan["rubros"][0]["monto"] != mer_feb["rubros"][0]["monto"]

    sec_jan = get_mock_sectores_snapshot("202601")
    sector_ids = [node["sector"] for node in sec_jan["rubros"]]
    assert 0 in sector_ids
    assert len(sector_ids) >= 4
    # Sector 0 total matches /mercado in millions of USD
    sector_zero = next(n for n in sec_jan["rubros"] if n["sector"] == 0)
    assert sector_zero["monto"] == mer_jan["rubros"][0]["monto"]
