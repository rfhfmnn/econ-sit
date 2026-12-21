import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MetricCard } from './MetricCard'

describe('MetricCard Component', () => {
  it('renders percent deltas by default when deltaFormat is omitted', () => {
    render(
      <MetricCard
        title="Reservas internacionales"
        value={28450}
        unit="USD M"
        date="2026-08-31"
        momDelta={2.4}
        yoyDelta={-5.1}
      />
    )

    expect(screen.getByText('2.4% MoM')).toBeDefined()
    expect(screen.getByText('(-5.1% YoY)')).toBeDefined()
    expect(screen.getByText('↑')).toBeDefined()
  })

  it('renders identical percent formatting when deltaFormat is explicitly percent', () => {
    render(
      <MetricCard
        title="Base monetaria total"
        value={15200}
        unit="ARS M"
        momDelta={-1.8}
        yoyDelta={12.3}
        deltaFormat="percent"
      />
    )

    expect(screen.getByText('1.8% MoM')).toBeDefined()
    expect(screen.getByText('(+12.3% YoY)')).toBeDefined()
    expect(screen.getByText('↓')).toBeDefined()
  })

  it('renders positive usd_millions deltas with es-AR formatting, emerald color, and tabular-nums', () => {
    render(
      <MetricCard
        title="Cuenta corriente cambiaria"
        value={1420.5}
        unit="M USD"
        date="2026-03"
        momDelta={240.5}
        yoyDelta={315.2}
        deltaFormat="usd_millions"
      />
    )

    const momValue = screen.getByText('+240,5 M USD MoM')
    expect(momValue).toBeDefined()
    expect(momValue.parentElement?.className).toContain('text-emerald-600')
    expect(momValue.parentElement?.className).toContain('tabular-nums')
    expect(screen.getByText('↑')).toBeDefined()

    const yoyValue = screen.getByText('(+315,2 M USD YoY)')
    expect(yoyValue).toBeDefined()
    expect(yoyValue.className).toContain('tabular-nums')
  })

  it('renders negative usd_millions deltas with thousands separator and rose color', () => {
    render(
      <MetricCard
        title="Servicios"
        value={-890.0}
        unit="M USD"
        momDelta={-1120}
        yoyDelta={-2450.5}
        deltaFormat="usd_millions"
      />
    )

    const momValue = screen.getByText('-1.120,0 M USD MoM')
    expect(momValue).toBeDefined()
    expect(momValue.parentElement?.className).toContain('text-rose-600')
    expect(screen.getByText('↓')).toBeDefined()

    expect(screen.getByText('(-2.450,5 M USD YoY)')).toBeDefined()
  })

  it('renders zero and negative zero usd_millions deltas as +0,0 without -0,0', () => {
    const { rerender } = render(
      <MetricCard
        title="Resultado mercado de cambios"
        value={0}
        unit="M USD"
        momDelta={0}
        yoyDelta={0}
        deltaFormat="usd_millions"
      />
    )

    const momZero = screen.getByText('+0,0 M USD MoM')
    expect(momZero).toBeDefined()
    expect(momZero.parentElement?.className).toContain('text-emerald-600')
    expect(screen.getByText('(+0,0 M USD YoY)')).toBeDefined()

    rerender(
      <MetricCard
        title="Resultado mercado de cambios"
        value={0}
        unit="M USD"
        momDelta={-0}
        yoyDelta={-0}
        deltaFormat="usd_millions"
      />
    )

    const momNegZero = screen.getByText('+0,0 M USD MoM')
    expect(momNegZero).toBeDefined()
    expect(momNegZero.parentElement?.className).toContain('text-emerald-600')
    expect(screen.getByText('(+0,0 M USD YoY)')).toBeDefined()
    expect(screen.queryByText(/-0,0/)).toBeNull()
  })

  it('omits MoM or YoY cleanly when undefined without rendering NaN', () => {
    const { container, rerender } = render(
      <MetricCard
        title="Bienes"
        value={1850}
        unit="M USD"
        momDelta={undefined}
        yoyDelta={125.4}
        deltaFormat="usd_millions"
      />
    )

    expect(screen.queryByText(/MoM/)).toBeNull()
    expect(screen.getByText('(+125,4 M USD YoY)')).toBeDefined()
    expect(container.textContent).not.toContain('NaN')

    rerender(
      <MetricCard
        title="Bienes"
        value={1850}
        unit="M USD"
        momDelta={-50.2}
        yoyDelta={undefined}
        deltaFormat="usd_millions"
      />
    )

    expect(screen.getByText('-50,2 M USD MoM')).toBeDefined()
    expect(screen.queryByText(/YoY/)).toBeNull()
    expect(container.textContent).not.toContain('NaN')
  })
})
