"""Unit tests for ArgentinaDatos REMClient with caching and mock fallback."""

import pytest
from datetime import datetime, timedelta
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.clients.rem_client import REMClient
from backend.app.database import Base, RemReport


@pytest.fixture
def test_db():
    """In-memory SQLite database for test isolation."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def test_normalize_period():
    """Test canonical period formatting."""
    assert REMClient.normalize_period("/finanzas/rem/2026/09") == "2026-09"
    assert REMClient.normalize_period("2026/09") == "2026-09"
    assert REMClient.normalize_period("2026-9") == "2026-09"
    assert REMClient.normalize_period("/finanzas/rem/ultimo") == "ultimo"
    assert REMClient.normalize_period("ultimo") == "ultimo"


def test_get_available_reports_mock_mode():
    """Test available reports in forced mock mode."""
    client = REMClient(force_mock=True)
    reports = client.get_available_reports()
    assert isinstance(reports, list)
    assert len(reports) > 0
    # Must be sorted in reverse chronological order
    assert reports[0] > reports[-1]
    assert "2026-09" in reports
    client.close()


def test_get_report_indicators_structure_mock():
    """Test that indicator items have all required statistical keys."""
    client = REMClient(force_mock=True)
    report = client.get_report("2026-09")
    assert isinstance(report, list)
    assert len(report) > 0

    first = report[0]
    required_keys = [
        "informe", "fecha", "muestra", "indicador", "periodo", "periodoTipo",
        "mediana", "promedio", "desvio", "minimo", "maximo",
        "percentil10", "percentil25", "percentil75", "percentil90", "participantes"
    ]
    for key in required_keys:
        assert key in first, f"Missing key '{key}' in indicator record"

    # Verify both cohorts exist
    muestras = {item["muestra"] for item in report}
    assert "todos" in muestras
    assert "top_10" in muestras

    # Check percentile monotonicity
    for item in report:
        if all(isinstance(item.get(k), (int, float)) for k in ("minimo", "percentil10", "percentil90", "maximo")):
            assert item["minimo"] <= item["percentil10"] <= item["percentil90"] <= item["maximo"]

    client.close()


def test_get_report_sqlite_caching(test_db):
    """Test that reports are properly stored and read from the SQLite cache."""
    client = REMClient(force_mock=True)

    # Initially cache should be empty
    assert test_db.query(RemReport).count() == 0

    # First fetch should persist into DB
    data1 = client.get_report("2026-09", db=test_db)
    assert len(data1) > 0
    assert test_db.query(RemReport).count() == 1

    cached_row = test_db.query(RemReport).filter(RemReport.period == "2026-09").first()
    assert cached_row is not None
    assert cached_row.period == "2026-09"

    # Inject dummy payload in DB to confirm second call hits cache
    dummy_payload = [{"indicador": "TEST_CACHE", "mediana": 999.0}]
    cached_row.raw_payload = dummy_payload
    test_db.commit()

    data2 = client.get_report("2026-09", db=test_db)
    assert data2 == dummy_payload
    assert data2[0]["indicador"] == "TEST_CACHE"

    client.close()


def test_cache_ttl_expiration(test_db):
    """Test that expired cache entries are re-fetched."""
    # Set TTL to 10 seconds
    client = REMClient(force_mock=True, cache_ttl_seconds=10)

    # Populate cache with old timestamp
    old_time = datetime.utcnow() - timedelta(seconds=20)
    stale_payload = [{"indicador": "STALE_DATA", "mediana": 1.0}]
    stale_entry = RemReport(period="2026-09", raw_payload=stale_payload, cached_at=old_time)
    test_db.add(stale_entry)
    test_db.commit()

    # Call get_report: because entry is older than TTL, it should refresh
    fresh_data = client.get_report("2026-09", db=test_db)
    assert fresh_data != stale_payload
    assert fresh_data[0]["indicador"] != "STALE_DATA"

    client.close()


def test_network_fallback_on_invalid_endpoint():
    """Test that non-existent/failing remote endpoint gracefully falls back to mock."""
    client = REMClient(base_url="https://invalid.domain.that.does.not.exist.xyz/api", force_mock=False, timeout=1.0)
    # Should not raise exception
    reports = client.get_available_reports()
    assert isinstance(reports, list)
    assert len(reports) > 0

    report = client.get_report("2026-09")
    assert isinstance(report, list)
    assert len(report) > 0
    client.close()


def test_get_indec_inflation_caching_and_fallback(test_db):
    """Test INDEC CPI inflation retrieval, SQLite caching, and mock fallback."""
    client = REMClient(force_mock=True, cache_ttl_seconds=60)
    data = client.get_indec_inflation(db=test_db)
    assert isinstance(data, list)
    assert len(data) > 0
    assert "fecha" in data[0]
    assert "valor" in data[0]

    # Verify SQLite cache populated
    cached_row = test_db.query(RemReport).filter(RemReport.period == "cpi_history").first()
    assert cached_row is not None
    assert len(cached_row.raw_payload) == len(data)

    # Calling again hits cache
    cached_data = client.get_indec_inflation(db=test_db)
    assert len(cached_data) == len(data)
    client.close()


def _build_sample_bcra_xlsx_bytes() -> bytes:
    """Create a minimal in-memory BCRA REM Excel workbook matching the official two-sheet layout."""
    import io
    import openpyxl

    wb = openpyxl.Workbook()

    # Sheet 1: Cuadros de resultados (Mediana before Promedio)
    ws_all = wb.active
    ws_all.title = "Cuadros de resultados"
    ws_all.append([None, "Relevamiento de Expectativas de Mercado (REM) - BCRA - Noviembre 2026"])
    ws_all.append([None, "Precios minoristas (IPC nivel general-Nacional; INDEC)"])
    ws_all.append([
        None, "Período", "Referencia", "Mediana", "Promedio", "Desvío",
        "Máximo", "Mínimo", "Percentil 90", "Percentil 75", "Percentil 25", "Percentil 10",
        "Cantidad de participantes",
    ])
    ws_all.append([
        None, datetime(2026, 11, 30), "var. % mensual", 1.8, 1.82, 0.15,
        2.2, 1.24, 1.95, 1.9, 1.78, 1.7, 45,
    ])
    ws_all.append([
        None, "próx. 12 meses", "var. % i.a.; nov-27", 23.5, 23.6, 2.74,
        30.79, 18.33, 26.7, 25.0, 21.4, 20.6, 41,
    ])
    ws_all.append([
        None, "2026", "var. % i.a.; dic-26", 31.08, 31.09, 0.4,
        31.81, 29.57, 31.53, 31.3, 31.0, 30.79, 45,
    ])
    ws_all.append([None, "Fuente: REM - BCRA (nov-26)"])

    # Sheet 2: Resultados TOP 10 (Promedio before Mediana — swapped just like official BCRA files)
    ws_top = wb.create_sheet("Resultados TOP 10")
    ws_top.append([None, "Relevamiento de Expectativas de Mercado (REM) Top 10 - BCRA - Noviembre 2026"])
    ws_top.append([None, "Precios minoristas (IPC nivel general-Nacional; INDEC)"])
    ws_top.append([
        None, "Período", "Referencia", "Promedio", "Mediana", "Desvío",
        "Máximo", "Mínimo", "Percentil 90", "Percentil 75", "Percentil 25", "Percentil 10",
        "Cantidad de participantes",
    ])
    ws_top.append([
        None, datetime(2026, 11, 30), "var. % mensual", 1.83, 1.8, 0.15,
        2.2, 1.7, 1.93, 1.89, 1.72, 1.7, 10,
    ])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_bcra_rem_xlsx_handles_both_sheets_and_swapped_columns():
    """Verify official BCRA XLSX parser maps swapped Promedio/Mediana columns and all period types."""
    xlsx_bytes = _build_sample_bcra_xlsx_bytes()
    records = REMClient.parse_bcra_rem_xlsx(
        xlsx_bytes,
        period="2026-11",
        xlsx_url="https://www.bcra.gob.ar/example/2026-11.xlsx",
    )

    assert len(records) == 4
    todos_nov = next(r for r in records if r["muestra"] == "todos" and r["periodoTipo"] == "mensual")
    assert todos_nov["informe"] == "2026-11"
    assert todos_nov["fecha"] == "2026-11-01"
    assert todos_nov["periodo"] == "Nov-26"
    assert todos_nov["mediana"] == 1.8
    assert todos_nov["promedio"] == 1.82
    assert todos_nov["participantes"] == 45
    assert todos_nov["minimo"] <= todos_nov["percentil10"] <= todos_nov["percentil25"] <= todos_nov["mediana"] <= todos_nov["percentil75"] <= todos_nov["percentil90"] <= todos_nov["maximo"]

    top10_nov = next(r for r in records if r["muestra"] == "top_10" and r["periodoTipo"] == "mensual")
    # Promedio (1.83) and Mediana (1.8) must NOT be swapped
    assert top10_nov["mediana"] == 1.8
    assert top10_nov["promedio"] == 1.83
    assert top10_nov["participantes"] == 10

    period_types = {r["periodoTipo"] for r in records}
    assert {"mensual", "proximos_12_meses", "anual"}.issubset(period_types)


def test_bcra_fallback_discovers_newer_report_and_invalidates_stale_ultimo(test_db, monkeypatch):
    """When ArgentinaDatos stops at 2026-10 but BCRA publishes 2026-11, client discovers and loads 2026-11."""
    import httpx

    xlsx_bytes = _build_sample_bcra_xlsx_bytes()
    client = REMClient(force_mock=False, enable_bcra_fallback=True, cache_ttl_seconds=86400)

    # Seed SQLite with a fresh-timestamped but outdated 'ultimo' pointing to 2026-10
    stale_ultimo = RemReport(
        period="ultimo",
        raw_payload=[{"informe": "2026-10", "fecha": "2026-10-01", "muestra": "todos", "indicador": "OLD", "mediana": 2.1}],
        cached_at=datetime.utcnow(),
    )
    test_db.add(stale_ultimo)
    test_db.commit()

    def fake_ad_get(url, *args, **kwargs):
        req = httpx.Request("GET", url)
        if url.endswith("/rem"):
            return httpx.Response(200, json=["/finanzas/rem/ultimo", "/finanzas/rem/2026/10", "/finanzas/rem/2026/09"], request=req)
        return httpx.Response(404, json={"detail": "Not found"}, request=req)

    def fake_bcra_head(url, *args, **kwargs):
        req = httpx.Request("HEAD", url)
        if "2026-11.xlsx" in url:
            return httpx.Response(200, request=req)
        return httpx.Response(404, request=req)

    def fake_bcra_get(url, *args, **kwargs):
        req = httpx.Request("GET", url)
        if "2026-11.xlsx" in url:
            return httpx.Response(200, content=xlsx_bytes, request=req)
        return httpx.Response(404, request=req)

    monkeypatch.setattr(client.client, "get", fake_ad_get)
    monkeypatch.setattr(client.bcra_client, "head", fake_bcra_head)
    monkeypatch.setattr(client.bcra_client, "get", fake_bcra_get)

    reports = client.get_available_reports(refresh=True)
    assert reports[0] == "2026-11"
    assert "2026-10" in reports

    latest = client.get_report("ultimo", db=test_db)
    assert len(latest) == 4
    assert latest[0]["informe"] == "2026-11"

    # Verify both 'ultimo' and '2026-11' were persisted in SQLite cache
    assert test_db.query(RemReport).filter(RemReport.period == "ultimo").first().raw_payload[0]["informe"] == "2026-11"
    assert test_db.query(RemReport).filter(RemReport.period == "2026-11").first().raw_payload[0]["informe"] == "2026-11"

    client.close()

