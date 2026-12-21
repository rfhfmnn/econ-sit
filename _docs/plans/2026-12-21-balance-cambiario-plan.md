# Plan de implementación: integración de la API de indicadores cambiarios (balance cambiario y mercado de cambios)

**Fecha:** 2026-12-21  
**Especificación de referencia:** `_docs/specs/2026-12-21-balance-cambiario-design.md`  
**Estado:** Aprobado — listo para ejecución vía flujo del Orquestador

---

## Resumen ejecutivo

Este plan implementa la integración de la API pública del BCRA `indicadorescambiarios/v1` como una cuarta sub-pestaña (**Balance cambiario**) dentro de `MacroView.tsx`, combinando:
1. Infraestructura backend resiliente con normalización de esquemas/unidades y caché persistente por período (`YYYYMM`) en SQLite/PostgreSQL.
2. Endpoints REST normalizados (`/api/macro/balance-cambiario/summary`, `/catalog`, `/snapshot`, `/series`) con sincronización incremental de meses faltantes.
3. Extensiones retrocompatibles de `MetricCard.tsx` (deltas absolutos en millones de USD) y `MacroChart.tsx` (plazo `2Y`, control de timeframes y toggles opcionales).
4. Interfaz `BalanceCambiarioView.tsx` + `BalanceTreeTable.tsx` con 6 tarjetas KPI, gráfico histórico dual y explorador mensual jerárquico conectado al gráfico.

---

## Backlog de issues (orden estricto de ejecución)

### Issue 1 — Backend: modelos de caché, cliente HTTP `ExchangeBalanceClient` y datos mock
- **Agente asignado:** `backend-developer`
- **Archivos a crear/modificar:**
  - `backend/app/database.py`: modelos ORM `FxBalanceSnapshot` (`fx_balance_snapshots`) y `FxBalanceCatalog` (`fx_balance_catalog`) con índices y `UniqueConstraint`.
  - `backend/app/clients/mock_data.py`: datos sintéticos realistas para `/concepto`, `/sectores/maestro`, `/balance`, `/mercado` y `/sectores` con códigos oficiales del BCRA.
  - `backend/app/clients/balance_client.py`: clase `ExchangeBalanceClient` (SSL tolerante, timeouts, reintentos, telemetría con `metrics.py`, normalización de `"descripción"` → `"descripcion"`, conversión de `/sectores` de USD a millones de USD, manejo resiliente de `500 ERR002` en `/sectores/maestro`, fallback sintético ante `FORCE_MOCK` o falla total).
  - `backend/tests/test_balance_client.py`: pruebas unitarias de normalización, unidades, fallback y errores HTTP.

### Issue 2 — Backend: servicio de caché incremental, agregación histórica y rutas REST
- **Agente asignado:** `backend-developer`
- **Archivos a crear/modificar:**
  - `backend/app/services/balance_service.py`:
    - Detección automática del último período publicado.
    - Caché en `fx_balance_snapshots` y `fx_balance_catalog` usando `get_upsert_stmt`.
    - Política de refresco (históricos > 2 meses inmutables salvo `force_refresh`; últimos 2 meses TTL 24h; nunca cachear meses fallidos ni mocks).
    - Descarga concurrente acotada (`ThreadPoolExecutor(max_workers=4)`) solo para meses faltantes; flag `is_partial` ante fallos parciales.
    - Cálculo de `summary` (6 KPIs con deltas absolutos MoM/YoY y sparklines de 12 meses), `catalog`, `snapshot` (slicing por `codigo_sector`, default `0`) y `series` (`[{fecha, valor}]`).
  - `backend/app/routes/balance_routes.py`: router `/api/macro/balance-cambiario` con validación de parámetros (`periodo`, `dataset`, `months`).
  - `backend/app/main.py`: registrar `balance_router`.
  - `backend/tests/test_balance_routes.py`: pruebas de integración FastAPI (`TestClient`), validación de caché (0 llamadas externas en segunda lectura), fallas parciales y validaciones 400/422.

### Issue 3 — Frontend: tipos TypeScript, cliente API y extensiones retrocompatibles de `MetricCard` y `MacroChart`
- **Agente asignado:** `frontend-developer`
- **Archivos a crear/modificar:**
  - `frontend/src/types/index.ts`: interfaces para `BalanceNode`, `BalanceKpiItem`, `BalanceSummaryResponse`, `BalanceCatalogResponse`, `BalanceSnapshotResponse`, `BalanceSeriesResponse`, `BalanceDataset`.
  - `frontend/src/services/api.ts`: métodos `getBalanceSummary`, `getBalanceCatalog`, `getBalanceSnapshot`, `getBalanceSeries`.
  - `frontend/src/components/macro/MetricCard.tsx`: prop opcional `deltaFormat?: 'percent' | 'usd_millions'` (default `'percent'`).
  - `frontend/src/components/macro/MacroChart.tsx`: soporte para timeframe `'2Y'`, props opcionales `availableTimeframes`, `showDeflationToggle` (default `true`) y `showBase100Toggle` (default `true`).
  - Tests actualizados/nuevos en `frontend/src/components/macro/MacroChart.test.tsx` y `frontend/src/components/macro/MetricCard.test.tsx`.

### Issue 4 — Frontend: sub-pestaña `BalanceCambiarioView`, tabla jerárquica `BalanceTreeTable` e integración en `MacroView`
- **Agente asignado:** `frontend-developer`
- **Archivos a crear/modificar:**
  - `frontend/src/components/macro/balance/BalanceTreeTable.tsx`: tabla jerárquica colapsable/expandible con búsqueda en vivo, alineación tabular (`font-mono tabular-nums`), barra proporcional, indicador de signo y botones `Eje izq.` / `Eje der.` por fila.
  - `frontend/src/components/macro/balance/BalanceCambiarioView.tsx`: 6 tarjetas KPI, gráfico `MacroChart` con carga incremental por plazo (`1Y`, `2Y`, `5Y`) y claves compuestas `dataset:sector:codigo` (permitiendo cruces entre datasets), selector de período `YYYY-MM`, tabs *Balance cambiario* / *Mercado de cambios* / *Por sector*, selector de sector y avisos discretos ante `is_partial` o nombres de sectores pendientes.
  - `frontend/src/components/macro/MacroView.tsx`: agregar `'balance_cambiario'` a `MacroSubTab` y botón `"Balance cambiario"` en la barra de sub-tabs.
  - `frontend/src/components/macro/balance/__tests__/BalanceCambiarioView.test.tsx` y actualización de `frontend/src/components/macro/MacroView.test.tsx`.

---

## Verificación global (Definición de hecho)
- `pytest backend/tests/ -v` sin fallos.
- `ruff check backend/` sin advertencias.
- `npm --prefix frontend run test` sin fallos.
- `npm --prefix frontend run lint` sin advertencias.
- `npm --prefix frontend run build` compilación limpia de TypeScript + Vite.
- Todos los commits son locales (nunca `git push`) con mensajes convencionales y estricta regla de sentence case.
