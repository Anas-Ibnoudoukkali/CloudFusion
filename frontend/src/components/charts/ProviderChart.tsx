import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Provider } from '../../api/contracts'
import { numberLabel } from '../../utils/format'
import { providerColor, type Measurement } from '../../features/reports/measurements'
import { ProviderMark } from '../ui/primitives'

export function ProviderChart({ metric, rows }: { metric: Measurement; rows: { provider: Provider; value: number }[] }) {
  const data = rows.map(row => ({ ...row, fill: providerColor[row.provider] }))
  return <figure className="provider-chart">
    <figcaption>{metric.label} <span className="font-mono">({metric.unit})</span></figcaption>
    <div className="chart-frame">
      <ResponsiveContainer width="100%" height={132}>
        <BarChart data={data} layout="vertical" margin={{ top: 6, right: 20, bottom: 0, left: 0 }} accessibilityLayer>
          <CartesianGrid horizontal={false} stroke="#2a2a32" strokeDasharray="3 4" />
          <XAxis type="number" domain={[0, 'auto']} allowDecimals tickFormatter={numberLabel}
            tick={{ fill: '#a1a1aa', fontSize: 12 }} axisLine={{ stroke: '#303039' }} tickLine={false} />
          <YAxis dataKey="provider" type="category" width={44}
            tick={{ fill: '#e4e4e7', fontSize: 12 }} axisLine={false} tickLine={false} />
          <Tooltip
            cursor={{ fill: '#22222b' }}
            contentStyle={{ background: '#18181f', color: '#f4f4f5', border: '1px solid #343440', borderRadius: 6 }}
            formatter={value => [typeof value === 'number' ? `${numberLabel(value)} ${metric.unit}` : value ?? '—', metric.label]}
          />
          <Bar dataKey="value" barSize={17} radius={[0, 3, 3, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
    <div className="chart-values" aria-label={`Measured ${metric.label.toLowerCase()}`}>
      {rows.map(({ provider, value }) => <span key={provider}><ProviderMark provider={provider} />
        <strong className="font-mono">{numberLabel(value)} {metric.unit}</strong></span>)}
    </div>
  </figure>
}
