import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { api } from './api'

describe('api - Balance Cambiario endpoints', () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    fetchMock.mockReset()
    fetchMock.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({}),
    })
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('getBalanceSummary omits force_refresh by default and appends it when true', async () => {
    await api.getBalanceSummary()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/macro/balance-cambiario/summary')

    await api.getBalanceSummary(true)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[1][0]).toBe('/api/macro/balance-cambiario/summary?force_refresh=true')
  })

  it('getBalanceCatalog omits force_refresh by default and appends it when true', async () => {
    await api.getBalanceCatalog()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/macro/balance-cambiario/catalog')

    await api.getBalanceCatalog(true)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[1][0]).toBe('/api/macro/balance-cambiario/catalog?force_refresh=true')
  })

  it('getBalanceSnapshot builds query params and preserves codigoSector = 0', async () => {
    await api.getBalanceSnapshot('balance', '202603')
    expect(fetchMock.mock.calls[0][0]).toBe(
      '/api/macro/balance-cambiario/snapshot?dataset=balance&periodo=202603'
    )

    await api.getBalanceSnapshot('sectores', '202603', 0, true)
    expect(fetchMock.mock.calls[1][0]).toBe(
      '/api/macro/balance-cambiario/snapshot?dataset=sectores&periodo=202603&codigo_sector=0&force_refresh=true'
    )

    await api.getBalanceSnapshot('mercado', '2026-03', null, false)
    expect(fetchMock.mock.calls[2][0]).toBe(
      '/api/macro/balance-cambiario/snapshot?dataset=mercado&periodo=2026-03'
    )
  })

  it('getBalanceSeries builds query params, defaults months=24, and preserves codigoSector = 0', async () => {
    await api.getBalanceSeries('balance', 1013)
    expect(fetchMock.mock.calls[0][0]).toBe(
      '/api/macro/balance-cambiario/series?dataset=balance&codigo_concepto=1013&months=24'
    )

    await api.getBalanceSeries('sectores', 5000, 0, 60, true)
    expect(fetchMock.mock.calls[1][0]).toBe(
      '/api/macro/balance-cambiario/series?dataset=sectores&codigo_concepto=5000&codigo_sector=0&months=60&force_refresh=true'
    )

    await api.getBalanceSeries('mercado', 5000, null, 12, false)
    expect(fetchMock.mock.calls[2][0]).toBe(
      '/api/macro/balance-cambiario/series?dataset=mercado&codigo_concepto=5000&months=12'
    )
  })
})
