# Documento de diseño: integración de la API de indicadores cambiarios (balance cambiario y mercado de cambios)

**Fecha:** 2026-12-21  
**Estado:** Aprobado (en ejecución)  
**Ubicación:** `_docs/specs/2026-12-21-balance-cambiario-design.md`

---

## 1. Contexto e intención

El **Monitor macroeconómico** (`MacroView.tsx`) actualmente integra tres sub-pestañas:
1. *Variables BCRA & mercado cambiario* (agregados monetarios, tasas, reservas y brechas FX).
2. *Expectativas de mercado (REM)*.
3. *Variables INDEC (economía real)*.

El BCRA lanzó la API pública **Indicadores Cambiarios v1** (`https://api.bcra.gob.ar/indicadorescambiarios/v1`), que expone series mensuales desde enero de 2003 del **Balance cambiario**, el **Mercado de cambios** y las operaciones desagregadas **por sector institucional**, sin requerir registro ni token de autenticación.

### Por qué implementarlo ahora
Para el análisis macroeconómico y de riesgo cambiario institucional, conocer el nivel de reservas o la brecha del dólar no alcanza: se necesita entender **el origen de los flujos de divisas** (qué explica la entrada o salida neta de dólares mes a mes, qué rubros de cuenta corriente o cuenta financiera traccionan, y qué sectores compran o venden divisas).

El usuario necesita dos capacidades integradas en una misma experiencia:
1. **Explorar el desglose mensual** de rubros y sectores para cualquier período disponible (`YYYY-MM`).
2. **Seguir la evolución histórica en gráficos** de cualquiera de esos rubros para detectar tendencias, estacionalidad y cambios de régimen.

---

## 2. Metas, no-metas y anti-metas

### Metas (en alcance)
- **Cliente HTTP resiliente (`ExchangeBalanceClient`):**
  - Consumo de los 5 endpoints de `https://api.bcra.gob.ar/indicadorescambiarios/v1`:
    - `GET /concepto` (maestro de conceptos agrupados en *Balance Cambiario*, *Mercado de Cambios* y *MC por Sector*).
    - `GET /sectores/maestro` (maestro de sectores institucionales).
    - `GET /balance?periodo=YYYYMM[&codigoConcepto=...]`
    - `GET /mercado?periodo=YYYYMM[&codigoConcepto=...]`
    - `GET /sectores?periodo=YYYYMM[&codigoSector=...&codigoConcepto=...]`
  - SSL tolerante a certificados de organismos argentinos, timeouts, reintentos y fallback sintético en `backend/app/clients/mock_data.py` cuando `FORCE_MOCK=true` o la API del BCRA no responde (en cumplimiento con `AGENTS.md` §4.1).
  - Normalización del campo JSON con tilde (`"descripción"` → `"descripcion"`) y de claves heterogéneas (`"Sectores"` en lista para `/sectores`).
  - **Normalización de unidades:** `/balance` y `/mercado` expresan montos en **millones de USD**, mientras que `/sectores` devuelve **USD absolutos**. El backend normalizará todos los montos a **millones de USD** (`monto / 1_000_000` en `/sectores`) para evitar errores de escala de 6 órdenes de magnitud.
  - Resiliencia ante fallos parciales de `/sectores/maestro` (observado devolviendo `500 ERR002` en pruebas en vivo): caché persistente en base de datos + diccionario de respaldo de sectores estándar del BCRA + fallback legible `"Sector #<id>"` si aparece un código desconocido.
- **Caché persistente en base de datos (SQLite / PostgreSQL):**
  - Nueva tabla `fx_balance_snapshots` indexada por `(dataset, periodo)` que almacena el árbol JSON normalizado por mes y dataset (`balance`, `mercado`, `sectores`), más tabla `fx_balance_catalog` para los maestros de conceptos y sectores.
  - Uso de `get_upsert_stmt` de `backend/app/database.py` para mantener compatibilidad con SQLite y PostgreSQL.
  - Política de refresco: períodos históricos (> 2 meses de antigüedad) se consideran inmutables en caché salvo `force_refresh=true`; los últimos 2 meses vencen tras 24 horas para capturar revisiones del BCRA.
- **Capa de servicio y API REST (`/api/macro/balance-cambiario/...`):**
  - `GET /api/macro/balance-cambiario/summary` — KPIs del último período publicado (detección automática caminando hacia atrás desde el mes anterior al actual hasta encontrar datos no vacíos) con variaciones mensuales (MoM) e interanuales (YoY) y sparklines de 12 meses.
  - `GET /api/macro/balance-cambiario/catalog` — conceptos disponibles por dataset (`balance`, `mercado`, `sectores`) y maestro de sectores.
  - `GET /api/macro/balance-cambiario/snapshot?dataset=balance|mercado|sectores&periodo=YYYYMM[&codigo_sector=...]` — árbol jerárquico normalizado para un mes específico.
  - `GET /api/macro/balance-cambiario/series?dataset=balance|mercado|sectores&codigo_concepto=<id>[&codigo_sector=<id>&months=24]` — serie histórica mensual armada desde caché (y completando solo los meses faltantes en la API con concurrencia controlada).
- **Frontend (`MacroView.tsx` + módulo `components/macro/balance/`):**
  - Cuarta sub-pestaña en `MacroView.tsx`: `"Balance cambiario"` (`subTab = 'balance_cambiario'`).
  - **Grilla superior de 6 tarjetas KPI** (en millones de USD) del último período disponible:
    1. *Cuenta corriente cambiaria* (`1013`)
    2. *Bienes (saldo comercial cambiario)* (`1014`)
    3. *Servicios* (`1017`)
    4. *Cuenta financiera cambiaria* (`3014`)
    5. *Variación de reservas por transacciones* (`4002`)
    6. *Resultado mercado de cambios* (`5000` de `/mercado`)
  - **Gráfico de evolución histórica:** reutiliza `MacroChart.tsx` (plazos `1Y`, `2Y`, `5Y`, eje dual, tooltips `es-AR`, soporte de múltiples rubros seleccionados).
  - **Explorador mensual jerárquico:**
    - Selector de período (`YYYY-MM`) + selector de vista (*Balance cambiario* / *Mercado de cambios* / *Por sector*, con selector de sector cuando aplica).
    - Tabla en árbol colapsable/expandible con indentación visual, monto en millones de USD con alineación tabular (`font-mono tabular-nums`), signo/color semántico (superávit/déficit), barra proporcional relativa y botón de acción rápida para agregar/quitar ese rubro del gráfico histórico superior.
    - Buscador instantáneo para filtrar rubros dentro del árbol.
- **Calidad y estándares:**
  - Tests unitarios e integración en backend (`pytest`) y frontend (`vitest`), linting limpio (`ruff`, `eslint`) y cumplimiento estricto de sentence case (`AGENTS.md` §4.7) y tokens de `_docs/design-system.md`.

### No-metas (fuera de alcance en esta iteración)
- Integración de las series de Balance cambiario dentro del **Workbench universal** (`workbench_service.py`) — se deja preparada la arquitectura de series para sumarlo fácilmente en una fase posterior si el usuario lo solicita.
- Exportación dedicada a PDF/Excel del balance cambiario (se puede incorporar luego reutilizando `export_service.py`).
- Backfill automático completo desde enero de 2003 al iniciar el servidor (se sincroniza bajo demanda según la ventana solicitada: 12, 24 o 60 meses, para evitar latencia o bloqueos de red en el arranque).

### Anti-metas
- **No bloquear la UI esperando decenas de requests secuenciales a la API del BCRA:** la sincronización de meses faltantes debe hacerse con concurrencia acotada (ej. `asyncio.Semaphore(4)` o `ThreadPoolExecutor(max_workers=4)`), cachearse inmediatamente en SQLite y responder rápido en visitas posteriores.
- **No mezclar escalas sin convertir:** nunca mostrar USD absolutos de `/sectores` junto a millones de USD de `/balance` o `/mercado`.
- **No introducir librerías gráficas nuevas:** usar exclusivamente Tailwind CSS, Lucide React y Recharts (reutilizando `MacroChart` y `MetricCard`).

---

## 3. Enfoques considerados y selección

| Enfoque | Descripción | Pros | Contras | Decisión |
|---|---|---|---|---|
| **Enfoque 1: sub-pestaña híbrida en `MacroView`** | Cuarta sub-pestaña con KPIs, gráfico histórico reutilizando `MacroChart` y árbol mensual interactivo conectado al gráfico. | Flujo completo en una sola pantalla; consistente con `REM` e `INDEC`; clic en cualquier rubro del árbol lo grafica al instante. | Requiere caché mensual incremental en SQLite y nuevo componente de tabla jerárquica. | **Seleccionado por el usuario** |
| **Enfoque 2: árbol mensual en `MacroView` + histórico en `Workbench`** | Dejar solo el árbol mensual en `MacroView` y delegar gráficos históricos al Workbench universal. | Menos UI en la sub-pestaña y cruces multi-fuente inmediatos. | Obliga a saltar entre dos pantallas para explorar un rubro y ver su historia. | Descartado |
| **Enfoque 3: módulo independiente en `Navbar`** | Crear una quinta pestaña de primer nivel ("Sector externo"). | Más espacio visual aislado. | Sobrecarga la barra principal y separa datos BCRA del resto del Monitor macroeconómico. | Descartado |

---

## 4. Restricciones técnicas y decisiones de arquitectura

### 4.1 Particularidades verificadas de la API del BCRA
1. **Consultas obligatoriamente por período (`periodo=YYYYMM`):** no existe endpoint de rango (`desde`/`hasta`). Para construir una serie de `N` meses, el backend calcula la lista de períodos `[YYYYMM_1, ..., YYYYMM_N]`, lee los que ya existen en `fx_balance_snapshots`, consulta en paralelo solo los faltantes contra `api.bcra.gob.ar` y persiste los resultados antes de extraer el `codigoConcepto` pedido.
2. **Estructura recursiva heterogénea:**
   - `/balance` y `/mercado` devuelven `{"periodo": "202601", "rubros": [Nodo, ...]}`.
   - `/sectores` devuelve una lista `[{"periodo": "202601", "Sectores": [NodoSector, ...]}]` donde cada nodo incluye `"sector": <int>` y montos en USD absolutos.
   - En todos los casos el campo de texto viene con tilde (`"descripción"`). El cliente normalizará todos los nodos a un esquema uniforme: `{codigo, descripcion, monto, sector?, hijos}`.
3. **Resiliencia de `/sectores/maestro`:** dado que este endpoint puede devolver `500 ERR002`, el cliente intentará consultarlo, actualizará `fx_balance_catalog` cuando responda `200`, y ante fallo devolverá el último maestro cacheado o un diccionario estático curado de respaldo (cubriendo códigos `0..29` del BCRA).

### 4.2 Diseño de base de datos (`backend/app/database.py`)
- `FxBalanceSnapshot` (`fx_balance_snapshots`):
  - `id` (PK), `dataset` (`String(32)`, `'balance' | 'mercado' | 'sectores'`), `periodo` (`String(6)`, `'YYYYMM'`), `payload_json` (`JSON`), `fetched_at` (`DateTime`).
  - `UniqueConstraint("dataset", "periodo", name="uq_fx_balance_dataset_periodo")` + índice compuesto.
- `FxBalanceCatalog` (`fx_balance_catalog`):
  - `catalog_type` (`String(32)`, PK: `'conceptos'` o `'sectores'`), `payload_json` (`JSON`), `fetched_at` (`DateTime`).

### 4.3 Contratos de API backend (`backend/app/routes/balance_routes.py`)
- `GET /api/macro/balance-cambiario/summary?force_refresh=false`
- `GET /api/macro/balance-cambiario/catalog?force_refresh=false`
- `GET /api/macro/balance-cambiario/snapshot?dataset=balance&periodo=202611[&codigo_sector=0&force_refresh=false]`
- `GET /api/macro/balance-cambiario/series?dataset=balance&codigo_concepto=1013[&codigo_sector=0&months=24]`
  - Retorna formato compatible con `MacroChart` (`[{fecha: "YYYY-MM-DD", valor: float}]` usando último día o día 01 del mes, consistente con `indec_service.py`).

### 4.4 Arquitectura frontend (`frontend/src/components/macro/balance/`)
- `BalanceCambiarioView.tsx`: contenedor principal (estado de período activo, dataset activo, sector seleccionado, rubros graficados en eje primario/secundario, timeframe `1Y | 2Y | 5Y`, botón de actualización).
- `BalanceTreeTable.tsx`: tabla jerárquica expandible/colapsable con filtro de búsqueda, formato numérico `es-AR` en millones de USD (`font-mono tabular-nums`), badge de signo/barra proporcional y botón `"Graficar"` que inyecta o quita el rubro en `MacroChart`.
- Integración en `MacroView.tsx` agregando `'balance_cambiario'` a `MacroSubTab` y al selector de sub-pestañas.
- Tipos en `frontend/src/types/index.ts` y métodos en `frontend/src/services/api.ts`.

### 4.5 Resoluciones técnicas (decisiones propuestas tras revisión)
1. **Granularidad y caché de `/sectores`:** en pruebas en vivo, `GET /sectores?periodo=YYYYMM` sin `codigoSector` devuelve todos los sectores (`0..29`) en un solo payload. Se almacenará el snapshot completo del mes bajo `(dataset='sectores', periodo)` y el backend filtrará por `codigo_sector` en memoria. Si `codigo_sector` se omite en `/snapshot` o `/series` con `dataset=sectores`, se usará por defecto `codigo_sector=0` (total consolidado de sectores, verificado igual al total de `/mercado`).
2. **Convención de deltas MoM / YoY en tarjetas KPI (`MetricCard.tsx`):** dado que los flujos cambiarios netos cambian de signo frecuentemente (superávit ↔ déficit), los deltas porcentuales son engañosos o indefinidos. Las 6 tarjetas KPI mostrarán **deltas absolutos en millones de USD** (ej. `+240,5 M USD MoM` / `-1.120,0 M USD YoY`). Para ello se agregará una prop opcional `deltaFormat?: 'percent' | 'usd_millions'` en `MetricCard.tsx` (default `'percent'`, manteniendo 100% compatibilidad con `MacroView` e `IndecView`).
3. **Reutilización de `MacroChart.tsx` y carga incremental por plazo:** se agregarán props opcionales a `MacroChart.tsx` (`availableTimeframes` con soporte para `'2Y'`, y `showDeflationToggle` / `showBase100Toggle` con default `true` para no alterar las demás pestañas). En `BalanceCambiarioView` se mostrarán los plazos `1Y`, `2Y`, `5Y` sin deflación ni Base 100 (inapropiados para flujos con signo), y cambiar de `1Y` a `2Y` o `5Y` disparará la consulta `/series?months=...` descargando únicamente los meses aún no cacheados en SQLite.
4. **Fallas parciales y protección de caché:** ante consultas multi-mes (ej. 13 meses para `/summary` o 60 para `5Y`), si fallan algunos meses pero otros responden, el backend devolverá los datos reales parciales con un flag `is_partial: true` (mostrando aviso discreto en UI) y **nunca persistirá meses fallidos ni datos mock en `fx_balance_snapshots`**. Solo se activará el fallback sintético completo cuando `FORCE_MOCK=true` o si falla el 100% de las llamadas remotas (modo offline).
5. **Identidad de series entre datasets y asignación de ejes:** las series graficadas usarán clave compuesta `"{dataset}:{codigo_sector|'all'}:{codigo_concepto}"`. Así, cambiar de vista en el árbol (*Balance* / *Mercado* / *Sectores*) no borra el gráfico y permite cruzar rubros de distintos datasets. Cada fila de `BalanceTreeTable.tsx` ofrecerá dos botones compactos (`Eje izq.` / `Eje der.`) para asignar o quitar el rubro directamente en el eje deseado.
6. **Maestro de sectores ante `500 ERR002`:** no se inventarán nombres oficiales de sectores sin fuente verificada. Se mapeará `sector=0` como `"Total sectores"` y, mientras `/sectores/maestro` no devuelva `200`, los códigos `1..29` se mostrarán como `"Sector #<id>"` (con un aviso informativo discreto); apenas el endpoint responda `200`, los nombres oficiales se persistirán automáticamente en `fx_balance_catalog`.

### 4.6 Decisiones dejadas al implementador
- Número exacto de workers concurrentes al descargar meses faltantes (recomendado: 4, nunca > 6 para no disparar rate limits del BCRA).
- Profundidad inicial expandida del árbol jerárquico (recomendado: nivel 1 expandido por defecto, niveles 2+ colapsados, con botones *"Expandir todo"* / *"Colapsar todo"*).
- Detalle exacto de los datos sintéticos en `mock_data.py` mientras respeten los códigos reales de `/balance`, `/mercado` y `/sectores` y permitan pasar todos los tests offline.

---

## 5. Criterios de verificación y aceptación (QA)

1. **Cliente y normalización:**
   - Normalización de `"descripción"` → `"descripcion"`, conversión de `/sectores` de USD a millones de USD y fallback limpio cuando `/sectores/maestro` responde `500` o hay error de red.
2. **Caché y rendimiento:**
   - Solicitar una serie de 12 meses una segunda vez no realiza llamadas HTTP externas (100% cache hit en `fx_balance_snapshots`).
3. **Endpoints REST:**
   - `/summary`, `/catalog`, `/snapshot` y `/series` devuelven `200` con esquemas válidos y validan parámetros inválidos (`periodo` mal formado o `dataset` desconocido → `400/422`).
4. **UI e interacción:**
   - Sub-pestaña `"Balance cambiario"` visible y navegable en `MacroView.tsx` sin afectar `bcra_fx`, `rem` ni `indec`.
   - 6 tarjetas KPI renderizadas en millones de USD con deltas MoM/YoY y alineación tabular.
   - Árbol jerárquico permite cambiar período (`YYYY-MM`), alternar entre *Balance cambiario*, *Mercado de cambios* y *Por sector*, expandir/colapsar nodos, filtrar por texto y enviar cualquier rubro al gráfico histórico.
   - Gráfico histórico soporta ejes duales y cambio de plazo (`1Y`, `2Y`, `5Y`).
5. **Calidad:**
   - `pytest backend/tests/ -v`, `ruff check backend/`, `npm --prefix frontend run test`, `npm --prefix frontend run lint` y `npm --prefix frontend run build` pasan sin errores.
   - Todo el texto visible en UI y documentación respeta estrictamente sentence case.
