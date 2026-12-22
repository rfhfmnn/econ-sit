import React, { useEffect, useMemo, useState } from 'react'
import { AlertCircle, BookOpen, ChevronDown, ChevronUp, RefreshCw, Search, X } from 'lucide-react'
import { api } from '../../../services/api'
import type { IndecComexNomenclaturasResponse } from '../../../types'

interface ComexNomenclaturasPanelProps {
  refreshVersion?: number
}

export const ComexNomenclaturasPanel: React.FC<ComexNomenclaturasPanelProps> = ({
  refreshVersion = 0,
}) => {
  const [expanded, setExpanded] = useState(false)
  const [data, setData] = useState<IndecComexNomenclaturasResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [selectedColumn, setSelectedColumn] = useState<string>('all')
  const [searchQuery, setSearchQuery] = useState<string>('')

  const fetchNomenclaturas = async (forceRefresh: boolean = false) => {
    try {
      setLoading(true)
      setError(null)
      const res = await api.getIndecComexNomenclaturas(undefined, undefined, forceRefresh)
      setData(res)
    } catch (err: any) {
      setError(err?.message || 'Error al cargar códigos y denominaciones de comercio exterior.')
    } finally {
      setLoading(false)
    }
  }

  // Lazy-load on first expand
  useEffect(() => {
    if (expanded && !data && !loading && !error) {
      fetchNomenclaturas(false)
    }
  }, [expanded])

  // Re-sync if parent triggered a manual refresh and panel has loaded data
  useEffect(() => {
    if (refreshVersion > 0 && expanded) {
      fetchNomenclaturas(true)
    } else if (refreshVersion > 0 && !expanded) {
      setData(null)
    }
  }, [refreshVersion])

  const columnLabelMap = useMemo(() => {
    const map: Record<string, string> = {}
    if (data?.columns) {
      for (const col of data.columns) {
        map[col.nombre_columna] = col.label
      }
    }
    return map
  }, [data])

  const filteredItems = useMemo(() => {
    if (!data?.items) return []
    const term = searchQuery.trim().toLowerCase()
    return data.items.filter((item) => {
      if (selectedColumn !== 'all' && item.nombre_columna !== selectedColumn) {
        return false
      }
      if (!term) return true
      return (
        item.codigo.toLowerCase().includes(term) ||
        item.codigo_descripcion.toLowerCase().includes(term) ||
        item.nombre_columna.toLowerCase().includes(term)
      )
    })
  }, [data, selectedColumn, searchQuery])

  return (
    <section
      data-testid="comex-nomenclaturas-panel"
      className="rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900/40 overflow-hidden"
    >
      <button
        type="button"
        data-testid="comex-nomenclaturas-toggle"
        onClick={() => setExpanded((prev) => !prev)}
        className="w-full flex items-center justify-between gap-3 px-4 py-3 text-left hover:bg-slate-50 dark:hover:bg-slate-800/50 transition-colors cursor-pointer"
        aria-expanded={expanded}
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="p-1.5 rounded-md bg-blue-50 dark:bg-blue-950/50 text-blue-600 dark:text-blue-400 shrink-0">
            <BookOpen className="w-4 h-4" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Códigos y denominaciones de comercio exterior
              </h3>
              {data && (
                <span className="text-[11px] font-mono tabular-nums px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                  {data.total.toLocaleString('es-AR')} códigos
                </span>
              )}
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400 truncate">
              Diccionario oficial INDEC de países, grandes rubros, subrubros, usos económicos y GCE
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1.5 text-xs font-medium text-slate-600 dark:text-slate-300 shrink-0">
          <span className="hidden sm:inline">
            {expanded ? 'Ocultar diccionario' : 'Ver diccionario'}
          </span>
          {expanded ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
        </div>
      </button>

      {expanded && (
        <div
          data-testid="comex-nomenclaturas-content"
          className="border-t border-slate-200 dark:border-slate-800 p-4 space-y-3"
        >
          {loading ? (
            <div
              data-testid="comex-nomenclaturas-loading"
              className="py-8 text-center text-xs text-slate-500 dark:text-slate-400 flex items-center justify-center gap-2"
            >
              <RefreshCw className="w-4 h-4 animate-spin text-blue-500" />
              <span>Cargando diccionario de comercio exterior INDEC...</span>
            </div>
          ) : error ? (
            <div
              data-testid="comex-nomenclaturas-error"
              className="rounded-md border border-rose-200 dark:border-rose-900/50 bg-rose-50 dark:bg-rose-950/20 p-4 flex flex-col sm:flex-row items-center justify-between gap-3"
            >
              <div className="flex items-center gap-2 text-xs text-rose-700 dark:text-rose-300">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{error}</span>
              </div>
              <button
                type="button"
                onClick={() => fetchNomenclaturas(true)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-rose-600 hover:bg-rose-500 text-white text-xs font-medium transition-colors cursor-pointer shrink-0"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                <span>Reintentar</span>
              </button>
            </div>
          ) : data ? (
            <>
              {/* Filter pills + Search bar */}
              <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    data-testid="comex-filter-all"
                    onClick={() => setSelectedColumn('all')}
                    className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                      selectedColumn === 'all'
                        ? 'bg-blue-600 text-white shadow-sm'
                        : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700'
                    }`}
                  >
                    Todos{' '}
                    <span className="font-mono tabular-nums opacity-80">({data.total})</span>
                  </button>
                  {data.columns.map((col) => (
                    <button
                      key={col.nombre_columna}
                      type="button"
                      data-testid={`comex-filter-${col.nombre_columna}`}
                      onClick={() => setSelectedColumn(col.nombre_columna)}
                      className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                        selectedColumn === col.nombre_columna
                          ? 'bg-blue-600 text-white shadow-sm'
                          : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700'
                      }`}
                    >
                      {col.label}{' '}
                      <span className="font-mono tabular-nums opacity-80">({col.count})</span>
                    </button>
                  ))}
                </div>

                <div className="relative w-full lg:w-72 shrink-0">
                  <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    type="text"
                    data-testid="comex-nomenclaturas-search"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Buscar por código o denominación..."
                    className="w-full pl-8 pr-7 py-1.5 text-xs rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
                  />
                  {searchQuery && (
                    <button
                      type="button"
                      aria-label="Limpiar búsqueda"
                      onClick={() => setSearchQuery('')}
                      className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 cursor-pointer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>

              {/* Results count */}
              <div className="flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400">
                <span className="tabular-nums">
                  Mostrando{' '}
                  <strong className="font-mono text-slate-700 dark:text-slate-200">
                    {filteredItems.length.toLocaleString('es-AR')}
                  </strong>{' '}
                  de{' '}
                  <span className="font-mono">{data.total.toLocaleString('es-AR')}</span>{' '}
                  registros
                </span>
                <span className="font-mono text-[10px] uppercase tracking-wide text-slate-400">
                  Fuente: api.indec.gob.ar/v1/comercio_exterior_nomenclaturas
                </span>
              </div>

              {/* Table */}
              <div className="max-h-80 overflow-y-auto rounded-md border border-slate-200 dark:border-slate-800">
                <table className="w-full text-left border-collapse text-xs">
                  <thead className="sticky top-0 bg-slate-50 dark:bg-slate-800/90 text-slate-600 dark:text-slate-300 border-b border-slate-200 dark:border-slate-700">
                    <tr>
                      <th className="py-2 px-3 font-semibold w-28">Código</th>
                      <th className="py-2 px-3 font-semibold">Denominación</th>
                      <th className="py-2 px-3 font-semibold w-56 hidden sm:table-cell">
                        Nomenclador
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                    {filteredItems.length === 0 ? (
                      <tr>
                        <td
                          colSpan={3}
                          className="py-8 text-center text-slate-500 dark:text-slate-400"
                        >
                          No se encontraron códigos para el filtro aplicado.
                        </td>
                      </tr>
                    ) : (
                      filteredItems.map((item) => (
                        <tr
                          key={`${item.nombre_columna}-${item.codigo}`}
                          className="hover:bg-slate-50 dark:hover:bg-slate-800/40 transition-colors"
                        >
                          <td className="py-1.5 px-3 font-mono tabular-nums font-medium text-blue-700 dark:text-blue-400 whitespace-nowrap">
                            {item.codigo}
                          </td>
                          <td className="py-1.5 px-3 text-slate-800 dark:text-slate-200">
                            {item.codigo_descripcion}
                          </td>
                          <td className="py-1.5 px-3 text-slate-500 dark:text-slate-400 hidden sm:table-cell">
                            <span className="inline-flex items-center px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-[11px]">
                              {columnLabelMap[item.nombre_columna] || item.nombre_columna}
                            </span>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </>
          ) : null}
        </div>
      )}
    </section>
  )
}
