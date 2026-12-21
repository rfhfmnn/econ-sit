import React, { useEffect, useMemo, useState } from 'react'
import { ChevronDown, ChevronRight, Search, X } from 'lucide-react'
import type { BalanceDataset, BalanceNode } from '../../../types'

export const buildBalanceSeriesKey = (
  dataset: BalanceDataset,
  codigoConcepto: number,
  codigoSector?: number | null
): string => {
  const sectorPart = dataset === 'sectores' ? String(codigoSector ?? 0) : 'all'
  return `${dataset}:${sectorPart}:${codigoConcepto}`
}

export interface BalanceTreeTableProps {
  nodes: BalanceNode[]
  dataset: BalanceDataset
  codigoSector?: number | null
  primaryKeys: string[]
  secondaryKeys: string[]
  onTogglePrimary: (node: BalanceNode, compositeKey: string) => void
  onToggleSecondary: (node: BalanceNode, compositeKey: string) => void
  loading?: boolean
}

interface FilteredTreeNode {
  node: BalanceNode
  pathKey: string
  children: FilteredTreeNode[]
}

const collectAllExpandableKeys = (nodes: BalanceNode[], prefix = ''): string[] => {
  const keys: string[] = []
  nodes.forEach((node, idx) => {
    const pathKey = prefix ? `${prefix}/${node.codigo}-${idx}` : `${node.codigo}-${idx}`
    if (node.hijos && node.hijos.length > 0) {
      keys.push(pathKey)
      keys.push(...collectAllExpandableKeys(node.hijos, pathKey))
    }
  })
  return keys
}

const collectRootExpandableKeys = (nodes: BalanceNode[]): Set<string> => {
  const keys = new Set<string>()
  nodes.forEach((node, idx) => {
    const pathKey = `${node.codigo}-${idx}`
    if (node.hijos && node.hijos.length > 0) {
      keys.add(pathKey)
    }
  })
  return keys
}

const computeMaxAbsMonto = (nodes: BalanceNode[]): number => {
  let maxVal = 0
  const walk = (list: BalanceNode[]) => {
    for (const n of list) {
      const abs = Math.abs(n.monto || 0)
      if (abs > maxVal) maxVal = abs
      if (n.hijos && n.hijos.length > 0) {
        walk(n.hijos)
      }
    }
  }
  walk(nodes)
  return maxVal
}

const filterTree = (
  nodes: BalanceNode[],
  query: string,
  prefix = ''
): FilteredTreeNode[] => {
  const normalized = query.trim().toLowerCase()
  const result: FilteredTreeNode[] = []

  nodes.forEach((node, idx) => {
    const pathKey = prefix ? `${prefix}/${node.codigo}-${idx}` : `${node.codigo}-${idx}`
    const filteredChildren =
      node.hijos && node.hijos.length > 0 ? filterTree(node.hijos, normalized, pathKey) : []

    if (!normalized) {
      result.push({ node, pathKey, children: filteredChildren })
      return
    }

    const matchesSelf =
      node.descripcion.toLowerCase().includes(normalized) ||
      String(node.codigo).includes(normalized)

    if (matchesSelf || filteredChildren.length > 0) {
      result.push({ node, pathKey, children: filteredChildren })
    }
  })

  return result
}

const formatUsdMillions = (value: number): string => {
  const normalized = Math.abs(value) < 0.05 ? 0 : value
  return normalized.toLocaleString('es-AR', {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  })
}

export const BalanceTreeTable: React.FC<BalanceTreeTableProps> = ({
  nodes,
  dataset,
  codigoSector = null,
  primaryKeys,
  secondaryKeys,
  onTogglePrimary,
  onToggleSecondary,
  loading = false,
}) => {
  const [searchQuery, setSearchQuery] = useState<string>('')
  const [expandedKeys, setExpandedKeys] = useState<Set<string>>(() =>
    collectRootExpandableKeys(nodes)
  )

  // Reset expansion state to depth-0 expanded when underlying tree data changes
  useEffect(() => {
    setExpandedKeys(collectRootExpandableKeys(nodes))
  }, [nodes])

  const isSearching = searchQuery.trim().length > 0

  const filteredTree = useMemo(
    () => filterTree(nodes, searchQuery),
    [nodes, searchQuery]
  )

  const maxAbsMonto = useMemo(() => computeMaxAbsMonto(nodes), [nodes])

  const allExpandableKeys = useMemo(() => collectAllExpandableKeys(nodes), [nodes])

  const handleToggleExpand = (pathKey: string) => {
    setExpandedKeys((prev) => {
      const next = new Set(prev)
      if (next.has(pathKey)) {
        next.delete(pathKey)
      } else {
        next.add(pathKey)
      }
      return next
    })
  }

  const handleExpandAll = () => {
    setExpandedKeys(new Set(allExpandableKeys))
  }

  const handleCollapseAll = () => {
    setExpandedKeys(new Set())
  }

  const renderRows = (items: FilteredTreeNode[], depth: number): React.ReactNode[] => {
    const rows: React.ReactNode[] = []

    items.forEach(({ node, pathKey, children }) => {
      const hasChildren = children.length > 0
      const isExpanded = isSearching ? true : expandedKeys.has(pathKey)
      const compositeKey = buildBalanceSeriesKey(dataset, node.codigo, codigoSector)
      const isPrimary = primaryKeys.includes(compositeKey)
      const isSecondary = secondaryKeys.includes(compositeKey)

      const monto = node.monto ?? 0
      const normalizedSign = Math.abs(monto) < 0.05 ? 0 : monto
      const signColorClass =
        normalizedSign > 0
          ? 'text-emerald-600 dark:text-emerald-400'
          : normalizedSign < 0
            ? 'text-rose-600 dark:text-rose-400'
            : 'text-slate-500 dark:text-slate-400'

      const barColorClass =
        normalizedSign > 0
          ? 'bg-emerald-500/80 dark:bg-emerald-400/80'
          : normalizedSign < 0
            ? 'bg-rose-500/80 dark:bg-rose-400/80'
            : 'bg-slate-300 dark:bg-slate-700'

      const barWidthPct =
        maxAbsMonto > 0 ? Math.min(100, (Math.abs(monto) / maxAbsMonto) * 100) : 0

      rows.push(
        <tr
          key={pathKey}
          data-testid={`balance-row-${node.codigo}`}
          className={`border-b border-slate-100 dark:border-slate-800/80 transition-colors hover:bg-slate-50 dark:hover:bg-slate-800/50 ${
            depth === 0 ? 'bg-slate-50/60 dark:bg-slate-900/70 font-medium' : ''
          }`}
        >
          {/* Concepto / Rubro with depth-based indentation */}
          <td className="py-2.5 pr-3 text-sm text-slate-800 dark:text-slate-200">
            <div
              className="flex items-center gap-1.5"
              style={{ paddingLeft: `${depth * 20 + 12}px` }}
            >
              {hasChildren ? (
                <button
                  type="button"
                  onClick={() => handleToggleExpand(pathKey)}
                  aria-label={isExpanded ? `Colapsar ${node.descripcion}` : `Expandir ${node.descripcion}`}
                  aria-expanded={isExpanded}
                  data-testid={`balance-toggle-${node.codigo}`}
                  className="p-0.5 rounded text-slate-500 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100 hover:bg-slate-200/70 dark:hover:bg-slate-700/70 transition-colors shrink-0 cursor-pointer"
                >
                  {isExpanded ? (
                    <ChevronDown className="w-3.5 h-3.5" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5" />
                  )}
                </button>
              ) : (
                <span className="w-4.5 inline-block shrink-0" aria-hidden="true" />
              )}

              <span className="text-[11px] font-mono tabular-nums text-slate-400 dark:text-slate-500 shrink-0">
                {node.codigo}
              </span>
              <span className={depth === 0 ? 'font-semibold text-slate-900 dark:text-slate-100' : ''}>
                {node.descripcion}
              </span>
            </div>
          </td>

          {/* Monto in M USD */}
          <td
            className={`py-2.5 px-3 text-right font-mono tabular-nums text-sm font-medium whitespace-nowrap ${signColorClass}`}
          >
            {normalizedSign > 0 ? '+' : ''}
            {formatUsdMillions(monto)}
          </td>

          {/* Relative proportional bar */}
          <td className="py-2.5 px-3 w-32 hidden sm:table-cell">
            <div className="w-full h-2 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
              <div
                className={`h-full rounded-full transition-all duration-200 ${barColorClass}`}
                style={{ width: `${barWidthPct.toFixed(1)}%` }}
              />
            </div>
          </td>

          {/* Chart axis toggle buttons */}
          <td className="py-2.5 px-3 text-right whitespace-nowrap">
            <div className="inline-flex items-center gap-1.5">
              <button
                type="button"
                data-testid={`balance-plot-left-${node.codigo}`}
                aria-pressed={isPrimary}
                onClick={() => onTogglePrimary(node, compositeKey)}
                className={`px-2 py-1 rounded-md text-[11px] font-medium border transition-colors cursor-pointer ${
                  isPrimary
                    ? 'bg-blue-600 text-white border-blue-500 shadow-xs'
                    : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-blue-400 hover:text-blue-600 dark:hover:text-blue-400'
                }`}
              >
                Eje izq.
              </button>
              <button
                type="button"
                data-testid={`balance-plot-right-${node.codigo}`}
                aria-pressed={isSecondary}
                onClick={() => onToggleSecondary(node, compositeKey)}
                className={`px-2 py-1 rounded-md text-[11px] font-medium border transition-colors cursor-pointer ${
                  isSecondary
                    ? 'bg-indigo-600 text-white border-indigo-500 shadow-xs'
                    : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-indigo-400 hover:text-indigo-600 dark:hover:text-indigo-400'
                }`}
              >
                Eje der.
              </button>
            </div>
          </td>
        </tr>
      )

      if (hasChildren && isExpanded) {
        rows.push(...renderRows(children, depth + 1))
      }
    })

    return rows
  }

  return (
    <div className="space-y-3">
      {/* Search and expand/collapse controls */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5">
        <div className="relative flex-1 max-w-md">
          <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Buscar rubro por nombre o código..."
            aria-label="Buscar rubro por nombre o código"
            data-testid="balance-tree-search"
            className="w-full pl-8 pr-8 py-1.5 text-xs rounded-md border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-800 dark:text-slate-200 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500/40 focus:border-blue-500"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => setSearchQuery('')}
              aria-label="Limpiar búsqueda"
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            data-testid="balance-expand-all"
            onClick={handleExpandAll}
            disabled={allExpandableKeys.length === 0}
            className="px-2.5 py-1.5 rounded-md text-xs font-medium border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors disabled:opacity-50 cursor-pointer"
          >
            Expandir todo
          </button>
          <button
            type="button"
            data-testid="balance-collapse-all"
            onClick={handleCollapseAll}
            disabled={allExpandableKeys.length === 0}
            className="px-2.5 py-1.5 rounded-md text-xs font-medium border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors disabled:opacity-50 cursor-pointer"
          >
            Colapsar todo
          </button>
        </div>
      </div>

      {/* Tree table */}
      <div
        className={`overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900/60 transition-opacity ${
          loading ? 'opacity-60' : 'opacity-100'
        }`}
      >
        {filteredTree.length === 0 ? (
          <div
            data-testid="balance-tree-no-results"
            className="p-8 text-center text-xs text-slate-500 dark:text-slate-400"
          >
            No se encontraron rubros que coincidan con la búsqueda.
          </div>
        ) : (
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="bg-slate-50 dark:bg-slate-950/60 border-b border-slate-200 dark:border-slate-800 text-slate-500 dark:text-slate-400 text-xs font-medium uppercase tracking-wider">
                <th className="py-3 px-4">Rubro / concepto</th>
                <th className="py-3 px-3 text-right whitespace-nowrap">Monto (M USD)</th>
                <th className="py-3 px-3 hidden sm:table-cell">Proporción</th>
                <th className="py-3 px-3 text-right whitespace-nowrap">Gráfico</th>
              </tr>
            </thead>
            <tbody>{renderRows(filteredTree, 0)}</tbody>
          </table>
        )}
      </div>
    </div>
  )
}
