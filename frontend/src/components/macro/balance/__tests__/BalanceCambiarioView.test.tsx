import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { BalanceCambiarioView } from '../BalanceCambiarioView'
import { api } from '../../../../services/api'
import type {
  BalanceCatalogResponse,
  BalanceSeriesResponse,
  BalanceSnapshotResponse,
  BalanceSummaryResponse,
} from '../../../../types'

const mockSummary: BalanceSummaryResponse = {
  periodo: '202601',
  unit: 'M USD',
  is_partial: false,
  is_mock: false,
  missing_periodos: [],
  kpis: [
    {
      codigo: 1013,
      dataset: 'balance',
      descripcion: 'Cuenta corriente cambiaria',
      valor: 1250.5,
      delta_mom: 240.5,
      delta_yoy: -310.2,
      sparkline: [
        { fecha: '2025-11-01', valor: 900 },
        { fecha: '2025-12-01', valor: 1010 },
        { fecha: '2026-01-01', valor: 1250.5 },
      ],
    },
    {
      codigo: 1014,
      dataset: 'balance',
      descripcion: 'Bienes (saldo comercial cambiario)',
      valor: 1850.0,
      delta_mom: 120.0,
      delta_yoy: 450.0,
      sparkline: [
        { fecha: '2025-12-01', valor: 1730 },
        { fecha: '2026-01-01', valor: 1850 },
      ],
    },
    {
      codigo: 1017,
      dataset: 'balance',
      descripcion: 'Servicios',
      valor: -420.3,
      delta_mom: -45.2,
      delta_yoy: -110.0,
      sparkline: [
        { fecha: '2025-12-01', valor: -375.1 },
        { fecha: '2026-01-01', valor: -420.3 },
      ],
    },
    {
      codigo: 3014,
      dataset: 'balance',
      descripcion: 'Cuenta financiera cambiaria',
      valor: -300.0,
      delta_mom: 80.0,
      delta_yoy: 150.0,
      sparkline: [
        { fecha: '2025-12-01', valor: -380 },
        { fecha: '2026-01-01', valor: -300 },
      ],
    },
    {
      codigo: 4002,
      dataset: 'balance',
      descripcion: 'Variación de reservas por transacciones',
      valor: 950.5,
      delta_mom: 320.5,
      delta_yoy: -160.2,
      sparkline: [
        { fecha: '2025-12-01', valor: 630 },
        { fecha: '2026-01-01', valor: 950.5 },
      ],
    },
    {
      codigo: 5000,
      dataset: 'mercado',
      descripcion: 'Resultado mercado de cambios',
      valor: null,
      delta_mom: null,
      delta_yoy: null,
      sparkline: [],
    },
  ],
}

const mockCatalog: BalanceCatalogResponse = {
  conceptos: {
    balance: [
      { codigo: 1013, descripcion: 'Cuenta corriente cambiaria' },
      { codigo: 1014, descripcion: 'Bienes (saldo comercial cambiario)' },
      { codigo: 1017, descripcion: 'Servicios' },
    ],
    mercado: [{ codigo: 5000, descripcion: 'Resultado mercado de cambios' }],
    sectores: [{ codigo: 6000, descripcion: 'Operaciones netas sectoriales' }],
  },
  sectores: [
    { codigo: 0, descripcion: 'Total sectores' },
    { codigo: 1, descripcion: 'Sector #1' },
  ],
  official_sector_names_available: false,
  is_mock: false,
}

const mockBalanceSnapshot: BalanceSnapshotResponse = {
  dataset: 'balance',
  periodo: '202601',
  codigo_sector: null,
  rubros: [
    {
      codigo: 1013,
      descripcion: 'Cuenta corriente cambiaria',
      monto: 1250.5,
      hijos: [
        {
          codigo: 1014,
          descripcion: 'Bienes',
          monto: 1850.0,
          hijos: [
            {
              codigo: 1015,
              descripcion: 'Cobros de exportaciones de bienes',
              monto: 5200.0,
              hijos: [],
            },
            {
              codigo: 1016,
              descripcion: 'Pagos de importaciones de bienes',
              monto: -3350.0,
              hijos: [],
            },
          ],
        },
        {
          codigo: 1017,
          descripcion: 'Servicios',
          monto: -420.3,
          hijos: [],
        },
      ],
    },
  ],
  available_sectores: [],
  is_mock: false,
  is_partial: false,
  is_empty: false,
}

const mockMercadoSnapshot: BalanceSnapshotResponse = {
  dataset: 'mercado',
  periodo: '202601',
  codigo_sector: null,
  rubros: [
    {
      codigo: 5000,
      descripcion: 'Resultado mercado de cambios',
      monto: 810.2,
      hijos: [],
    },
  ],
  available_sectores: [],
  is_mock: false,
  is_partial: false,
  is_empty: false,
}

const mockSectoresSnapshot: BalanceSnapshotResponse = {
  dataset: 'sectores',
  periodo: '202601',
  codigo_sector: 0,
  rubros: [
    {
      codigo: 6000,
      descripcion: 'Operaciones netas sectoriales',
      monto: 640.0,
      sector: 0,
      hijos: [],
    },
  ],
  available_sectores: [
    { codigo: 0, descripcion: 'Total sectores' },
    { codigo: 1, descripcion: 'Sector #1' },
  ],
  is_mock: false,
  is_partial: false,
  is_empty: false,
}

const makeMockSeries = (
  dataset: 'balance' | 'mercado' | 'sectores',
  codigo: number,
  sector: number | null,
  months: number
): BalanceSeriesResponse => ({
  dataset,
  codigo_concepto: codigo,
  descripcion:
    codigo === 5000
      ? 'Resultado mercado de cambios'
      : codigo === 1014
        ? 'Bienes (saldo comercial cambiario)'
        : 'Cuenta corriente cambiaria',
  codigo_sector: sector,
  unit: 'M USD',
  is_partial: false,
  is_mock: false,
  missing_periodos: [],
  points: Array.from({ length: Math.min(months, 6) }, (_, idx) => ({
    fecha: `2025-0${idx + 1}-01`,
    valor: 1000 + idx * 50,
  })),
})

describe('BalanceCambiarioView', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(api, 'getBalanceSummary').mockResolvedValue(mockSummary)
    vi.spyOn(api, 'getBalanceCatalog').mockResolvedValue(mockCatalog)
    vi.spyOn(api, 'getBalanceSnapshot').mockImplementation(async (dataset) => {
      if (dataset === 'mercado') return mockMercadoSnapshot
      if (dataset === 'sectores') return mockSectoresSnapshot
      return mockBalanceSnapshot
    })
    vi.spyOn(api, 'getBalanceSeries').mockImplementation(
      async (dataset, codigo, sector, months = 24) =>
        makeMockSeries(dataset, codigo, sector ?? null, months)
    )
  })

  it('renders 6 KPI cards with usd_millions deltas, null fallback, and header metadata', async () => {
    render(<BalanceCambiarioView />)

    expect(screen.getByTestId('balance-loading-skeleton')).toBeDefined()

    await waitFor(() => {
      expect(screen.getByTestId('balance-cambiario-view')).toBeDefined()
    })

    // Header title, period YYYY-MM, and unit
    expect(screen.getByText('Balance cambiario y mercado de cambios (BCRA)')).toBeDefined()
    expect(screen.getAllByText('2026-01').length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText('M USD').length).toBeGreaterThanOrEqual(6)

    // 6 KPI cards including usd_millions delta format and null '-' fallback
    expect(screen.getAllByText('Cuenta corriente cambiaria').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('Bienes (saldo comercial cambiario)')).toBeDefined()
    expect(screen.getAllByText('Servicios').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('Cuenta financiera cambiaria')).toBeDefined()
    expect(screen.getByText('Variación de reservas por transacciones')).toBeDefined()
    expect(screen.getByText('Resultado mercado de cambios')).toBeDefined()

    // usd_millions formatted deltas (+240,5 M USD MoM and (-310,2 M USD YoY))
    expect(screen.getByText(/\+240,5 M USD MoM/)).toBeDefined()
    expect(screen.getByText(/\(-310,2 M USD YoY\)/)).toBeDefined()
    // Null KPI renders '-'
    expect(screen.getByText('-')).toBeDefined()

    // Clicking a second KPI card focuses it on the primary axis
    const bienesCard = screen.getByText('Bienes (saldo comercial cambiario)').closest('[role="button"]')
    expect(bienesCard).not.toBeNull()
    fireEvent.click(bienesCard!)

    await waitFor(() => {
      expect(api.getBalanceSeries).toHaveBeenCalledWith('balance', 1014, null, 24, false)
    })
  })

  it('configures MacroChart with 1Y/2Y/5Y timeframes, hides deflation/Base 100, and fetches incrementally', async () => {
    render(<BalanceCambiarioView />)

    await waitFor(() => {
      expect(api.getBalanceSeries).toHaveBeenCalledWith('balance', 1013, null, 24, false)
    })

    // Only 1Y, 2Y, 5Y preset buttons exist; deflation & Base 100 controls are hidden
    expect(screen.getByRole('button', { name: '1Y' })).toBeDefined()
    expect(screen.getByRole('button', { name: '2Y' })).toBeDefined()
    expect(screen.getByRole('button', { name: '5Y' })).toBeDefined()
    expect(screen.queryByRole('button', { name: '1M' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Max' })).toBeNull()
    expect(screen.queryByText(/Base 100/i)).toBeNull()
    expect(screen.queryByText(/Real \(IPC\)/i)).toBeNull()

    // Switching to 1Y (12 months) does NOT trigger a new fetch since 24 months are cached
    const callsBefore1Y = vi.mocked(api.getBalanceSeries).mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: '1Y' }))
    expect(vi.mocked(api.getBalanceSeries).mock.calls.length).toBe(callsBefore1Y)

    // Switching to 5Y (60 months) triggers an incremental fetch with months=60
    fireEvent.click(screen.getByRole('button', { name: '5Y' }))
    await waitFor(() => {
      expect(api.getBalanceSeries).toHaveBeenCalledWith('balance', 1013, null, 60, false)
    })
  })

  it('supports BalanceTreeTable expand/collapse, Expandir/Colapsar todo, and live search with ancestor preservation', async () => {
    render(<BalanceCambiarioView />)

    await waitFor(() => {
      expect(screen.getByTestId('balance-row-1013')).toBeDefined()
    })

    // Depth 0 (1013) is expanded by default -> depth 1 (1014) is visible, depth 2 (1015) is collapsed
    expect(screen.getByTestId('balance-row-1014')).toBeDefined()
    expect(screen.queryByTestId('balance-row-1015')).toBeNull()

    // Expand depth 1 node (1014) -> depth 2 (1015) becomes visible
    fireEvent.click(screen.getByTestId('balance-toggle-1014'))
    expect(screen.getByTestId('balance-row-1015')).toBeDefined()
    expect(screen.getByTestId('balance-row-1016')).toBeDefined()

    // Colapsar todo hides all children
    fireEvent.click(screen.getByTestId('balance-collapse-all'))
    expect(screen.queryByTestId('balance-row-1014')).toBeNull()
    expect(screen.queryByTestId('balance-row-1015')).toBeNull()

    // Expandir todo reveals all levels
    fireEvent.click(screen.getByTestId('balance-expand-all'))
    expect(screen.getByTestId('balance-row-1015')).toBeDefined()

    // Collapse again and test live search matching a deep descendant keeps ancestors visible & auto-expanded
    fireEvent.click(screen.getByTestId('balance-collapse-all'))
    const searchInput = screen.getByTestId('balance-tree-search')
    fireEvent.change(searchInput, { target: { value: 'exportaciones' } })

    expect(screen.getByTestId('balance-row-1013')).toBeDefined()
    expect(screen.getByTestId('balance-row-1014')).toBeDefined()
    expect(screen.getByTestId('balance-row-1015')).toBeDefined()
    expect(screen.queryByTestId('balance-row-1017')).toBeNull()

    // Empty search results message
    fireEvent.change(searchInput, { target: { value: 'rubro inexistente xyz' } })
    expect(screen.getByTestId('balance-tree-no-results')).toBeDefined()
  })

  it('supports cross-dataset dual-axis plotting via Eje izq. / Eje der. without clearing plotted series', async () => {
    render(<BalanceCambiarioView />)

    await waitFor(() => {
      expect(screen.getByTestId('balance-series-pill-balance:all:1013')).toBeDefined()
    })

    // Switch explorer dataset to Mercado de cambios
    fireEvent.click(screen.getByTestId('balance-dataset-mercado'))
    await waitFor(() => {
      expect(screen.getByTestId('balance-row-5000')).toBeDefined()
    })

    // Original balance series remains plotted
    expect(screen.getByTestId('balance-series-pill-balance:all:1013')).toBeDefined()

    // Plot Mercado 5000 on right axis (Eje der.)
    fireEvent.click(screen.getByTestId('balance-plot-right-5000'))
    await waitFor(() => {
      expect(api.getBalanceSeries).toHaveBeenCalledWith('mercado', 5000, null, 24, false)
      expect(screen.getByTestId('balance-series-pill-mercado:all:5000')).toBeDefined()
    })

    // Remove right-axis pill
    fireEvent.click(screen.getByTestId('balance-remove-pill-mercado:all:5000'))
    expect(screen.queryByTestId('balance-series-pill-mercado:all:5000')).toBeNull()
    expect(screen.getByTestId('balance-series-pill-balance:all:1013')).toBeDefined()
  })

  it('shows Por sector selector and informational notices for sector names, partial, and mock data', async () => {
    vi.spyOn(api, 'getBalanceSummary').mockResolvedValue({
      ...mockSummary,
      is_partial: true,
      is_mock: true,
    })

    render(<BalanceCambiarioView />)

    await waitFor(() => {
      expect(screen.getByTestId('balance-partial-notice')).toBeDefined()
      expect(screen.getByTestId('balance-mock-notice')).toBeDefined()
    })

    // Sector selector and sector-names notice are hidden on default balance dataset
    expect(screen.queryByTestId('balance-sector-select')).toBeNull()
    expect(screen.queryByTestId('balance-sector-names-notice')).toBeNull()

    // Switch to Por sector
    fireEvent.click(screen.getByTestId('balance-dataset-sectores'))

    await waitFor(() => {
      expect(screen.getByTestId('balance-sector-select')).toBeDefined()
      expect(screen.getByTestId('balance-sector-names-notice')).toBeDefined()
      expect(api.getBalanceSnapshot).toHaveBeenCalledWith('sectores', '202601', 0, false)
    })

    // Change sector to 1
    fireEvent.change(screen.getByTestId('balance-sector-select'), { target: { value: '1' } })
    await waitFor(() => {
      expect(api.getBalanceSnapshot).toHaveBeenCalledWith('sectores', '202601', 1, false)
    })
  })

  it('renders clear empty state when snapshot is empty', async () => {
    vi.spyOn(api, 'getBalanceSnapshot').mockResolvedValue({
      dataset: 'balance',
      periodo: '202601',
      codigo_sector: null,
      rubros: [],
      available_sectores: [],
      is_mock: false,
      is_partial: false,
      is_empty: true,
    })

    render(<BalanceCambiarioView />)

    await waitFor(() => {
      expect(screen.getByTestId('balance-snapshot-empty')).toBeDefined()
      expect(
        screen.getByText(/No hay datos publicados para el período seleccionado/i)
      ).toBeDefined()
    })
  })

  it('displays error banner and recovers on retry button click', async () => {
    const summarySpy = vi
      .spyOn(api, 'getBalanceSummary')
      .mockRejectedValueOnce(new Error('Falla de red BCRA'))
      .mockResolvedValueOnce(mockSummary)

    render(<BalanceCambiarioView />)

    await waitFor(() => {
      expect(screen.getByTestId('balance-error-banner')).toBeDefined()
      expect(screen.getByText('Falla de red BCRA')).toBeDefined()
    })

    fireEvent.click(screen.getByTestId('balance-retry-button'))

    await waitFor(() => {
      expect(screen.getByTestId('balance-cambiario-view')).toBeDefined()
      expect(summarySpy).toHaveBeenCalledTimes(2)
    })
  })

  it('calls summary, catalog, snapshot, and active series with forceRefresh=true on refresh click', async () => {
    render(<BalanceCambiarioView />)

    await waitFor(() => {
      expect(screen.getByTestId('balance-refresh-button')).toBeDefined()
      expect(screen.getByTestId('balance-row-1013')).toBeDefined()
    })

    fireEvent.click(screen.getByTestId('balance-refresh-button'))

    await waitFor(() => {
      expect(api.getBalanceSummary).toHaveBeenCalledWith(true)
      expect(api.getBalanceCatalog).toHaveBeenCalledWith(true)
      expect(api.getBalanceSnapshot).toHaveBeenCalledWith('balance', '202601', null, true)
      expect(api.getBalanceSeries).toHaveBeenCalledWith('balance', 1013, null, 24, true)
    })
  })
})
