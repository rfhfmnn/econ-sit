import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, AlertTriangle, Info, Loader2, RefreshCw, X } from 'lucide-react'
import { api } from '../../../services/api'
import type {
  BalanceCatalogResponse,
  BalanceDataset,
  BalanceKpiItem,
  BalanceNode,
  BalanceSectorItem,
  BalanceSnapshotResponse,
  BalanceSummaryResponse,
  MacroSeriesPoint,
} from '../../../types'
import { MacroChart, type ChartSeries, type Timeframe } from '../MacroChart'
import { MetricCard } from '../MetricCard'
import { BalanceTreeTable, buildBalanceSeriesKey } from './BalanceTreeTable'

const PRIMARY_COLORS = ['#3b82f6', '#06b6d4', '#10b981', '#38bdf8', '#14b8a6']
const SECONDARY_COLORS = ['#8b5cf6', '#f59e0b', '#ec4899', '#a855f7', '#fb923c']

const BALANCE_TIMEFRAMES: Timeframe[] = ['1Y', '2Y', '5Y']
const TIMEFRAME_MONTHS: Record<string, number> = {
  '1Y': 12,
  '2Y': 24,
  '5Y': 60,
}

const DATASET_TABS: Array<{ id: BalanceDataset; label: string }> = [
  { id: 'balance', label: 'Balance cambiario' },
  { id: 'mercado', label: 'Mercado de cambios' },
  { id: 'sectores', label: 'Por sector' },
]

const DATASET_BADGE_LABELS: Record<BalanceDataset, string> = {
  balance: 'Balance',
  mercado: 'Mercado',
  sectores: 'Sectores',
}

interface CachedBalanceSeries {
  descripcion: string
  unit: string
  points: MacroSeriesPoint[]
  fetchedMonths: number
  isPartial: boolean
  isMock: boolean
}

interface ParsedSeriesKey {
  dataset: BalanceDataset
  codigoSector: number | null
  codigoConcepto: number
}

const parseSeriesKey = (key: string): ParsedSeriesKey | null => {
  const parts = key.split(':')
  if (parts.length !== 3) return null
  const dataset = parts[0] as BalanceDataset
  if (dataset !== 'balance' && dataset !== 'mercado' && dataset !== 'sectores') return null
  const codigoSector = parts[1] === 'all' ? null : Number(parts[1])
  const codigoConcepto = Number(parts[2])
  if (Number.isNaN(codigoConcepto)) return null
  return {
    dataset,
    codigoSector: codigoSector !== null && Number.isNaN(codigoSector) ? null : codigoSector,
    codigoConcepto,
  }
}

const formatPeriodoDisplay = (periodo: string): string => {
  const clean = periodo.replace(/[^0-9]/g, '')
  if (clean.length === 6) {
    return `${clean.slice(0, 4)}-${clean.slice(4, 6)}`
  }
  return periodo
}

const toApiPeriodo = (periodo: string): string => {
  return periodo.replace(/[^0-9]/g, '')
}

export const BalanceCambiarioView: React.FC = () => {
  const [summary, setSummary] = useState<BalanceSummaryResponse | null>(null)
  const [catalog, setCatalog] = useState<BalanceCatalogResponse | null>(null)
  const [snapshot, setSnapshot] = useState<BalanceSnapshotResponse | null>(null)

  // Explorer controls
  const [dataset, setDataset] = useState<BalanceDataset>('balance')
  const [selectedPeriodo, setSelectedPeriodo] = useState<string>('')
  const [selectedSector, setSelectedSector] = useState<number>(0)

  // Chart selection state using composite keys "{dataset}:{sector|'all'}:{codigo}"
  const [primaryKeys, setPrimaryKeys] = useState<string[]>([])
  const [secondaryKeys, setSecondaryKeys] = useState<string[]>([])
  const [timeframe, setTimeframe] = useState<Timeframe>('2Y')

  // In-memory cache for fetched series and display labels
  const [seriesCache, setSeriesCache] = useState<Record<string, CachedBalanceSeries>>({})
  const [labelOverrides, setLabelOverrides] = useState<Record<string, string>>({})

  // Loading & error states
  const [loading, setLoading] = useState<boolean>(true)
  const [refreshing, setRefreshing] = useState<boolean>(false)
  const [chartLoading, setChartLoading] = useState<boolean>(false)
  const [snapshotLoading, setSnapshotLoading] = useState<boolean>(false)
  const [error, setError] = useState<string | null>(null)

  const seriesCacheRef = useRef<Record<string, CachedBalanceSeries>>({})
  seriesCacheRef.current = seriesCache

  const skipNextSnapshotEffectRef = useRef<boolean>(false)

  // Initial load: summary + catalog
  const loadInitialData = useCallback(async () => {
    try {
      setLoading(true)
      setError(null)
      const [summaryRes, catalogRes] = await Promise.all([
        api.getBalanceSummary(false),
        api.getBalanceCatalog(false),
      ])

      setSummary(summaryRes)
      setCatalog(catalogRes)

      const initialPeriodo = formatPeriodoDisplay(summaryRes.periodo || '')
      setSelectedPeriodo(initialPeriodo)

      if (summaryRes.kpis && summaryRes.kpis.length > 0) {
        const firstKpi = summaryRes.kpis[0]
        const firstKey = buildBalanceSeriesKey(firstKpi.dataset, firstKpi.codigo, null)
        setPrimaryKeys((prev) => (prev.length > 0 ? prev : [firstKey]))
        setLabelOverrides((prev) => ({
          ...prev,
          [firstKey]: firstKpi.descripcion,
        }))
      }
    } catch (err: unknown) {
      const msg =
        err instanceof Error
          ? err.message
          : 'Error al conectar con los servicios de balance cambiario del BCRA.'
      setError(msg)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadInitialData()
  }, [loadInitialData])

  // Fetch snapshot whenever dataset, selectedPeriodo, or selectedSector changes
  useEffect(() => {
    if (!selectedPeriodo) return
    if (skipNextSnapshotEffectRef.current) {
      skipNextSnapshotEffectRef.current = false
      return
    }

    let isMounted = true
    const fetchSnapshot = async () => {
      try {
        setSnapshotLoading(true)
        const sectorArg = dataset === 'sectores' ? selectedSector : null
        const res = await api.getBalanceSnapshot(
          dataset,
          toApiPeriodo(selectedPeriodo),
          sectorArg,
          false
        )
        if (isMounted) {
          setSnapshot(res)
        }
      } catch (err) {
        console.error('Error fetching balance snapshot:', err)
        if (isMounted) {
          setSnapshot({
            dataset,
            periodo: toApiPeriodo(selectedPeriodo),
            codigo_sector: dataset === 'sectores' ? selectedSector : null,
            rubros: [],
            available_sectores: [],
            is_mock: false,
            is_partial: false,
            is_empty: true,
          })
        }
      } finally {
        if (isMounted) {
          setSnapshotLoading(false)
        }
      }
    }

    fetchSnapshot()
    return () => {
      isMounted = false
    }
  }, [dataset, selectedPeriodo, selectedSector])

  // Incremental series fetching based on active keys & timeframe months
  useEffect(() => {
    const allKeys = Array.from(new Set([...primaryKeys, ...secondaryKeys]))
    if (allKeys.length === 0) return

    const requestedMonths = TIMEFRAME_MONTHS[timeframe] ?? 24
    const keysToFetch = allKeys.filter((key) => {
      const cached = seriesCacheRef.current[key]
      return !cached || cached.fetchedMonths < requestedMonths
    })

    if (keysToFetch.length === 0) return

    let isMounted = true
    const fetchSeries = async () => {
      try {
        setChartLoading(true)
        const results = await Promise.all(
          keysToFetch.map(async (key) => {
            const parsed = parseSeriesKey(key)
            if (!parsed) return null
            try {
              const res = await api.getBalanceSeries(
                parsed.dataset,
                parsed.codigoConcepto,
                parsed.codigoSector,
                requestedMonths,
                false
              )
              return { key, res }
            } catch (err) {
              console.error(`Error fetching balance series ${key}:`, err)
              return null
            }
          })
        )

        if (!isMounted) return

        setSeriesCache((prev) => {
          const next = { ...prev }
          results.forEach((item) => {
            if (!item) return
            next[item.key] = {
              descripcion: item.res.descripcion,
              unit: item.res.unit || 'M USD',
              points: item.res.points || [],
              fetchedMonths: requestedMonths,
              isPartial: Boolean(item.res.is_partial),
              isMock: Boolean(item.res.is_mock),
            }
          })
          return next
        })
      } finally {
        if (isMounted) {
          setChartLoading(false)
        }
      }
    }

    fetchSeries()
    return () => {
      isMounted = false
    }
  }, [primaryKeys, secondaryKeys, timeframe])

  // Full manual refresh with forceRefresh = true across summary, catalog, snapshot, and active series
  const handleRefresh = async () => {
    try {
      setRefreshing(true)
      setError(null)

      const requestedMonths = TIMEFRAME_MONTHS[timeframe] ?? 24
      const activeKeys = Array.from(new Set([...primaryKeys, ...secondaryKeys]))
      const sectorArg = dataset === 'sectores' ? selectedSector : null

      const [summaryRes, catalogRes] = await Promise.all([
        api.getBalanceSummary(true),
        api.getBalanceCatalog(true),
      ])

      const effectivePeriodo = selectedPeriodo || formatPeriodoDisplay(summaryRes.periodo || '')

      const [snapshotRes, seriesResults] = await Promise.all([
        effectivePeriodo
          ? api.getBalanceSnapshot(dataset, toApiPeriodo(effectivePeriodo), sectorArg, true)
          : Promise.resolve(null),
        Promise.all(
          activeKeys.map(async (key) => {
            const parsed = parseSeriesKey(key)
            if (!parsed) return null
            try {
              const res = await api.getBalanceSeries(
                parsed.dataset,
                parsed.codigoConcepto,
                parsed.codigoSector,
                requestedMonths,
                true
              )
              return { key, res }
            } catch (err) {
              console.error(`Error refreshing balance series ${key}:`, err)
              return null
            }
          })
        ),
      ])

      setSummary(summaryRes)
      setCatalog(catalogRes)

      if (!selectedPeriodo && summaryRes.periodo) {
        skipNextSnapshotEffectRef.current = true
        setSelectedPeriodo(formatPeriodoDisplay(summaryRes.periodo))
      }

      if (snapshotRes) {
        setSnapshot(snapshotRes)
      }

      setSeriesCache((prev) => {
        const next = { ...prev }
        seriesResults.forEach((item) => {
          if (!item) return
          next[item.key] = {
            descripcion: item.res.descripcion,
            unit: item.res.unit || 'M USD',
            points: item.res.points || [],
            fetchedMonths: requestedMonths,
            isPartial: Boolean(item.res.is_partial),
            isMock: Boolean(item.res.is_mock),
          }
        })
        return next
      })
    } catch (err: unknown) {
      const msg =
        err instanceof Error
          ? err.message
          : 'Error al actualizar los datos de balance cambiario.'
      setError(msg)
    } finally {
      setRefreshing(false)
    }
  }

  // Available sectors for Por sector dropdown (catalog with fallback to snapshot)
  const availableSectores = useMemo<BalanceSectorItem[]>(() => {
    if (catalog?.sectores && catalog.sectores.length > 0) {
      return catalog.sectores
    }
    if (snapshot?.available_sectores && snapshot.available_sectores.length > 0) {
      return snapshot.available_sectores
    }
    return [{ codigo: 0, descripcion: 'Total sectores' }]
  }, [catalog, snapshot])

  const getSeriesTitle = useCallback(
    (key: string): string => {
      const cached = seriesCache[key]
      const parsed = parseSeriesKey(key)
      const baseName =
        cached?.descripcion ||
        labelOverrides[key] ||
        summary?.kpis.find((k) => `${k.dataset}:all:${k.codigo}` === key)?.descripcion ||
        (parsed
          ? catalog?.conceptos?.[parsed.dataset]?.find((c) => c.codigo === parsed.codigoConcepto)
              ?.descripcion
          : undefined) ||
        (parsed ? `Concepto #${parsed.codigoConcepto}` : key)

      if (parsed?.dataset === 'sectores' && parsed.codigoSector !== null) {
        const sectorItem = availableSectores.find((s) => s.codigo === parsed.codigoSector)
        const sectorLabel = sectorItem?.descripcion || `Sector #${parsed.codigoSector}`
        return `${baseName} (${sectorLabel})`
      }

      return baseName
    },
    [seriesCache, labelOverrides, summary, catalog, availableSectores]
  )

  // Build ChartSeries[] for MacroChart
  const chartSeries = useMemo<ChartSeries[]>(() => {
    const list: ChartSeries[] = []

    primaryKeys.forEach((key, idx) => {
      const cached = seriesCache[key]
      list.push({
        id: key,
        title: getSeriesTitle(key),
        unit: cached?.unit || summary?.unit || 'M USD',
        data: cached?.points || [],
        axis: 'left',
        color: PRIMARY_COLORS[idx % PRIMARY_COLORS.length],
      })
    })

    secondaryKeys.forEach((key, idx) => {
      const cached = seriesCache[key]
      list.push({
        id: key,
        title: getSeriesTitle(key),
        unit: cached?.unit || summary?.unit || 'M USD',
        data: cached?.points || [],
        axis: 'right',
        color: SECONDARY_COLORS[idx % SECONDARY_COLORS.length],
        strokeDasharray: '4 4',
      })
    })

    return list
  }, [primaryKeys, secondaryKeys, seriesCache, getSeriesTitle, summary])

  // Informational notice flags
  const activeSeriesKeys = useMemo(
    () => Array.from(new Set([...primaryKeys, ...secondaryKeys])),
    [primaryKeys, secondaryKeys]
  )

  const hasPartialData = useMemo(() => {
    if (summary?.is_partial || snapshot?.is_partial) return true
    return activeSeriesKeys.some((key) => seriesCache[key]?.isPartial)
  }, [summary, snapshot, activeSeriesKeys, seriesCache])

  const hasMockData = useMemo(() => {
    if (summary?.is_mock || catalog?.is_mock || snapshot?.is_mock) return true
    return activeSeriesKeys.some((key) => seriesCache[key]?.isMock)
  }, [summary, catalog, snapshot, activeSeriesKeys, seriesCache])

  const showSectorNamesNotice =
    dataset === 'sectores' && catalog?.official_sector_names_available === false

  // Handlers
  const handleSelectKpiCard = (kpi: BalanceKpiItem) => {
    const key = buildBalanceSeriesKey(kpi.dataset, kpi.codigo, null)
    setLabelOverrides((prev) => ({ ...prev, [key]: kpi.descripcion }))
    setPrimaryKeys([key])
    setSecondaryKeys((prev) => prev.filter((k) => k !== key))
  }

  const handleTogglePrimary = (node: BalanceNode, compositeKey: string) => {
    setLabelOverrides((prev) => ({ ...prev, [compositeKey]: node.descripcion }))
    setPrimaryKeys((prev) => {
      if (prev.includes(compositeKey)) {
        if (prev.length > 1) {
          return prev.filter((k) => k !== compositeKey)
        }
        return prev
      }
      return [...prev, compositeKey]
    })
    setSecondaryKeys((prev) => prev.filter((k) => k !== compositeKey))
  }

  const handleToggleSecondary = (node: BalanceNode, compositeKey: string) => {
    setLabelOverrides((prev) => ({ ...prev, [compositeKey]: node.descripcion }))
    setSecondaryKeys((prev) => {
      if (prev.includes(compositeKey)) {
        return prev.filter((k) => k !== compositeKey)
      }
      return [...prev, compositeKey]
    })
    setPrimaryKeys((prev) => {
      if (prev.includes(compositeKey) && prev.length > 1) {
        return prev.filter((k) => k !== compositeKey)
      }
      return prev
    })
  }

  const handleRemovePrimary = (key: string) => {
    setPrimaryKeys((prev) => (prev.length > 1 ? prev.filter((k) => k !== key) : prev))
  }

  const handleRemoveSecondary = (key: string) => {
    setSecondaryKeys((prev) => prev.filter((k) => k !== key))
  }

  const handleDatasetChange = (nextDataset: BalanceDataset) => {
    setDataset(nextDataset)
    if (nextDataset === 'sectores' && selectedSector === undefined) {
      setSelectedSector(0)
    }
  }

  const latestPeriodoDisplay = summary?.periodo ? formatPeriodoDisplay(summary.periodo) : ''
  const unitLabel = summary?.unit || 'M USD'

  // Initial loading skeleton
  if (loading) {
    return (
      <div className="space-y-6 animate-pulse" data-testid="balance-loading-skeleton">
        <div className="h-12 rounded-lg bg-slate-100 dark:bg-slate-900 border border-slate-200 dark:border-slate-800" />
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {[1, 2, 3, 4, 5, 6].map((i) => (
            <div
              key={i}
              className="h-28 rounded-lg bg-slate-100 dark:bg-slate-900 border border-slate-200 dark:border-slate-800"
            />
          ))}
        </div>
        <div className="h-96 rounded-lg bg-slate-100 dark:bg-slate-900 border border-slate-200 dark:border-slate-800" />
        <div className="h-80 rounded-lg bg-slate-100 dark:bg-slate-900 border border-slate-200 dark:border-slate-800" />
      </div>
    )
  }

  // Error banner
  if (error) {
    return (
      <div
        data-testid="balance-error-banner"
        className="rounded-lg border border-rose-200 dark:border-rose-900/50 bg-rose-50 dark:bg-rose-950/20 p-6 text-center space-y-3"
      >
        <AlertCircle className="w-8 h-8 text-rose-500 dark:text-rose-400 mx-auto" />
        <h3 className="text-base font-semibold text-rose-800 dark:text-rose-200">
          Error de conexión con balance cambiario
        </h3>
        <p className="text-xs text-rose-600 dark:text-rose-300 max-w-md mx-auto">{error}</p>
        <button
          type="button"
          data-testid="balance-retry-button"
          onClick={() => loadInitialData()}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-md bg-rose-600 hover:bg-rose-500 text-white text-xs font-medium transition-colors cursor-pointer"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          <span>Reintentar conexión</span>
        </button>
      </div>
    )
  }

  return (
    <div className="space-y-6" data-testid="balance-cambiario-view">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-base font-bold text-slate-900 dark:text-slate-100">
            Balance cambiario y mercado de cambios (BCRA)
          </h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 flex items-center gap-2 flex-wrap mt-0.5">
            {latestPeriodoDisplay && (
              <span>
                Último período publicado:{' '}
                <span className="font-mono tabular-nums font-medium text-slate-700 dark:text-slate-200">
                  {latestPeriodoDisplay}
                </span>
              </span>
            )}
            <span aria-hidden="true">•</span>
            <span>
              Unidad:{' '}
              <span className="font-mono tabular-nums font-medium text-slate-700 dark:text-slate-200">
                {unitLabel}
              </span>
            </span>
          </p>
        </div>

        <div className="flex items-center gap-3 self-end sm:self-auto">
          <button
            type="button"
            data-testid="balance-refresh-button"
            onClick={handleRefresh}
            disabled={refreshing || loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800/80 hover:bg-slate-100 dark:hover:bg-slate-700/80 text-slate-700 dark:text-slate-200 text-xs font-medium transition-all shadow-sm hover:border-slate-300 dark:hover:border-slate-600 disabled:opacity-50 cursor-pointer"
            title="Sincronizar últimos datos oficiales del balance cambiario con el BCRA"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${
                refreshing
                  ? 'animate-spin text-blue-500 dark:text-blue-400'
                  : 'text-slate-500 dark:text-slate-400'
              }`}
            />
            <span>{refreshing ? 'Sincronizando...' : 'Actualizar datos'}</span>
          </button>
        </div>
      </div>

      {/* Discreet informational notices */}
      {(hasPartialData || hasMockData || showSectorNamesNotice) && (
        <div className="space-y-2">
          {hasMockData && (
            <div
              data-testid="balance-mock-notice"
              className="flex items-center gap-2 px-3 py-2 rounded-lg border border-amber-200 dark:border-amber-800/60 bg-amber-50 dark:bg-amber-950/30 text-amber-800 dark:text-amber-300 text-xs"
            >
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>
                Modo offline / respaldo sintético activo: se muestran datos simulados porque la API
                del BCRA no respondió.
              </span>
            </div>
          )}

          {hasPartialData && (
            <div
              data-testid="balance-partial-notice"
              className="flex items-center gap-2 px-3 py-2 rounded-lg border border-amber-200 dark:border-amber-800/60 bg-amber-50 dark:bg-amber-950/30 text-amber-800 dark:text-amber-300 text-xs"
            >
              <Info className="w-4 h-4 shrink-0" />
              <span>
                Algunos períodos históricos no pudieron descargarse del BCRA; se muestran los datos
                parciales disponibles.
              </span>
            </div>
          )}

          {showSectorNamesNotice && (
            <div
              data-testid="balance-sector-names-notice"
              className="flex items-center gap-2 px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-900/70 text-slate-600 dark:text-slate-300 text-xs"
            >
              <Info className="w-4 h-4 shrink-0 text-blue-500 dark:text-blue-400" />
              <span>
                El maestro oficial de nombres de sectores del BCRA no está disponible en este
                momento; los sectores se identifican por su código numérico.
              </span>
            </div>
          )}
        </div>
      )}

      {/* Top 6 KPI grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        {Array.isArray(summary?.kpis) &&
          summary.kpis.map((kpi) => {
            const kpiKey = buildBalanceSeriesKey(kpi.dataset, kpi.codigo, null)
            const isActive = primaryKeys.includes(kpiKey)
            const recentPoints =
              kpi.sparkline && kpi.sparkline.length >= 2
                ? kpi.sparkline.map((pt) => pt.valor)
                : undefined

            return (
              <MetricCard
                key={kpiKey}
                title={kpi.descripcion}
                value={kpi.valor !== null ? kpi.valor : '-'}
                date={latestPeriodoDisplay || undefined}
                category={DATASET_BADGE_LABELS[kpi.dataset]}
                unit={unitLabel}
                deltaFormat="usd_millions"
                momDelta={kpi.delta_mom ?? undefined}
                yoyDelta={kpi.delta_yoy ?? undefined}
                recentPoints={recentPoints}
                active={isActive}
                onClick={() => handleSelectKpiCard(kpi)}
              />
            )
          })}
      </div>

      {/* Historical chart section */}
      <div className="space-y-3">
        {/* Active plotted series pills */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 bg-white dark:bg-slate-900/40 p-3 rounded-lg border border-slate-200 dark:border-slate-800">
          <div className="flex items-center gap-2 flex-wrap" data-testid="balance-active-series-pills">
            {chartSeries.length === 0 ? (
              <span className="text-xs text-slate-500 dark:text-slate-400">
                Seleccione al menos un rubro desde las tarjetas o la tabla para graficar su
                evolución.
              </span>
            ) : (
              chartSeries.map((s) => {
                const key = String(s.id)
                const isLeft = s.axis === 'left'
                const canRemove = isLeft ? primaryKeys.length > 1 : true
                return (
                  <span
                    key={key}
                    data-testid={`balance-series-pill-${key}`}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium border ${
                      isLeft
                        ? 'bg-blue-50 dark:bg-blue-950/50 text-blue-700 dark:text-blue-300 border-blue-200 dark:border-blue-800/70'
                        : 'bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-300 border-indigo-200 dark:border-indigo-800/70'
                    }`}
                  >
                    <span
                      className="w-2 h-2 rounded-full shrink-0"
                      style={{ backgroundColor: s.color }}
                    />
                    <span className="text-[10px] uppercase opacity-75">
                      {isLeft ? 'Izq.' : 'Der.'}
                    </span>
                    <span className="max-w-[220px] truncate">{s.title}</span>
                    {canRemove && (
                      <button
                        type="button"
                        onClick={() =>
                          isLeft ? handleRemovePrimary(key) : handleRemoveSecondary(key)
                        }
                        aria-label={`Quitar ${s.title}`}
                        data-testid={`balance-remove-pill-${key}`}
                        className="ml-0.5 rounded-full p-0.5 hover:bg-black/10 dark:hover:bg-white/10 transition-colors cursor-pointer"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    )}
                  </span>
                )
              })
            )}
          </div>

          <span className="text-[11px] font-sans tabular-nums text-slate-500 dark:text-slate-400 whitespace-nowrap">
            {chartSeries.length} serie{chartSeries.length === 1 ? '' : 's'} en gráfico
          </span>
        </div>

        <MacroChart
          series={chartSeries}
          timeframe={timeframe}
          onTimeframeChange={setTimeframe}
          loading={chartLoading}
          availableTimeframes={BALANCE_TIMEFRAMES}
          showDeflationToggle={false}
          showBase100Toggle={false}
        />
      </div>

      {/* Monthly hierarchical explorer */}
      <div className="space-y-4 rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900/40 p-4 sm:p-5">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              Explorador mensual de rubros
            </h3>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Desglose jerárquico en millones de USD con acceso directo al gráfico dual
            </p>
          </div>

          {/* Explorer toolbar: dataset tabs + period selector + sector selector */}
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="inline-flex items-center p-1 rounded-lg bg-slate-100 dark:bg-slate-950 border border-slate-200 dark:border-slate-800">
              {DATASET_TABS.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  data-testid={`balance-dataset-${tab.id}`}
                  onClick={() => handleDatasetChange(tab.id)}
                  className={`px-3 py-1.5 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                    dataset === tab.id
                      ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-white shadow-xs'
                      : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-400">
              <span>Período</span>
              <input
                type="month"
                min="2003-01"
                max={latestPeriodoDisplay || undefined}
                value={selectedPeriodo}
                onChange={(e) => {
                  if (e.target.value) {
                    setSelectedPeriodo(e.target.value)
                  }
                }}
                data-testid="balance-periodo-input"
                aria-label="Período"
                className="px-2.5 py-1.5 rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-800 dark:text-slate-200 font-mono tabular-nums text-xs focus:outline-none focus:ring-2 focus:ring-blue-500/40 focus:border-blue-500"
              />
            </label>

            {dataset === 'sectores' && (
              <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-400">
                <span>Sector</span>
                <select
                  value={selectedSector}
                  onChange={(e) => setSelectedSector(Number(e.target.value))}
                  data-testid="balance-sector-select"
                  aria-label="Sector"
                  className="px-2.5 py-1.5 rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-800 dark:text-slate-200 text-xs focus:outline-none focus:ring-2 focus:ring-blue-500/40 focus:border-blue-500"
                >
                  {availableSectores.map((sec) => (
                    <option key={sec.codigo} value={sec.codigo}>
                      {sec.descripcion}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {snapshotLoading && (
              <span
                data-testid="balance-snapshot-loading"
                className="inline-flex items-center gap-1.5 text-xs text-blue-600 dark:text-blue-400"
              >
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                <span>Cargando período...</span>
              </span>
            )}
          </div>
        </div>

        {/* Snapshot tree or empty state */}
        {!snapshotLoading &&
        (!snapshot || snapshot.is_empty || !snapshot.rubros || snapshot.rubros.length === 0) ? (
          <div
            data-testid="balance-snapshot-empty"
            className="rounded-lg border border-dashed border-slate-300 dark:border-slate-700 p-8 text-center text-xs text-slate-500 dark:text-slate-400"
          >
            No hay datos publicados para el período seleccionado.
          </div>
        ) : (
          <BalanceTreeTable
            nodes={snapshot?.rubros || []}
            dataset={dataset}
            codigoSector={dataset === 'sectores' ? selectedSector : null}
            primaryKeys={primaryKeys}
            secondaryKeys={secondaryKeys}
            onTogglePrimary={handleTogglePrimary}
            onToggleSecondary={handleToggleSecondary}
            loading={snapshotLoading}
          />
        )}
      </div>
    </div>
  )
}
