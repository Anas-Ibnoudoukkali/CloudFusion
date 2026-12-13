import { providers, type EvaluationReport, type EvaluationResult, type Provider } from '../../api/contracts'
import { ProviderChart } from '../../components/charts/ProviderChart'
import { DataList, InfoNotice, Panel, ProviderMark, Status } from '../../components/ui/primitives'
import { numberLabel } from '../../utils/format'
import { errorRate, measurementGroups, measurementState, p95Latency, throughput } from './measurements'

type Results = Partial<Record<Provider, EvaluationResult>>

function RecordedMetrics({ report, records }: { report: EvaluationReport; records: Results }) {
  return <div className="table-scroll report-table" tabIndex={0} role="region" aria-label="Provider benchmark measurements">
    <table aria-label="Provider benchmark measurements">
      <thead><tr><th scope="col">Measurement</th>
        {providers.map(provider => <th key={provider} scope="col"><ProviderMark provider={provider} /></th>)}
      </tr></thead>
      <tbody><tr><th scope="row">Compatibility</th>
        {providers.map(provider => <td key={provider}>{records[provider]
          ? <Status value={records[provider].compatibility_status} />
          : <span className="missing-metric">{measurementState(report, provider)}</span>}</td>)}
      </tr>
      <tr><th scope="row">Benchmark CPU architecture</th>
        {providers.map(provider => <td key={provider}>
          {records[provider]?.performance_metrics?.cpu_architecture ?? '—'}
        </td>)}
      </tr></tbody>
      {measurementGroups.map(group => <tbody key={group.title}>
        <tr className="report-table-group"><th colSpan={3} scope="rowgroup">{group.title}</th></tr>
        {group.metrics.map(metric => <tr key={metric.label}>
          <th scope="row">{metric.label}{metric.unit && <small> {metric.unit}</small>}</th>
          {providers.map(provider => {
            const result = records[provider]
            const value = result && metric.read(result)
            return <td key={provider}>{value == null
              ? <span className="missing-metric">{measurementState(report, provider, result)}</span>
              : <span className="metric-number font-mono">{numberLabel(value)}</span>}</td>
          })}
        </tr>)}
      </tbody>)}
    </table>
  </div>
}

function Findings({ records }: { records: Results }) {
  const { AWS: aws, OCI: oci } = records
  if (!aws || !oci || aws.compatibility_status !== 'PASSED' || oci.compatibility_status !== 'PASSED'
    || aws.errors?.length || oci.errors?.length) return null

  const observations = [
    { metric: p95Latency, preferLow: true, differenceUnit: 'ms' },
    { metric: throughput, preferLow: false, differenceUnit: 'req/s' },
    { metric: errorRate, preferLow: true, differenceUnit: 'percentage points' },
  ].flatMap(({ metric, preferLow, differenceUnit }) => {
    const a = metric.read(aws)
    const b = metric.read(oci)
    if (a == null || b == null || a === b || Math.abs(a - b) < 0.001) return []
    const higher = a > b ? 'AWS' : 'OCI'
    const provider = preferLow ? higher === 'AWS' ? 'OCI' : 'AWS' : higher
    return [<li key={metric.label}><ProviderMark provider={provider} /> recorded {preferLow ? 'lower' : 'higher'} {metric.label.toLowerCase()} by{' '}
      <span className="font-mono">{numberLabel(Math.abs(a - b))} {differenceUnit}</span>.</li>]
  })

  return observations.length ? <Panel title="Observed differences" description="Differences measured under this evaluation’s load profile.">
    <ul className="findings">{observations}</ul>
  </Panel> : null
}

function valueLabel(value: unknown) {
  if (value == null) return '—'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function CostAnalysis({ report, records }: { report: EvaluationReport; records: Results }) {
  return <Panel title="Infrastructure cost" description="Estimated infrastructure charges. Actual billed amounts are unavailable.">
    <div className="cost-grid">
      {providers.map(provider => {
        const result = records[provider]
        const pricing = result?.pricing_assumptions
        const region = pricing?.region
        const currency = pricing?.currency
        const extraPricing = Object.entries(pricing ?? {}).filter(([key]) => key !== 'region' && key !== 'currency')
        const infrastructure = Object.entries(result?.infrastructure_details ?? {}).filter(([key]) => key !== 'provisioning_seconds')
        return <section key={provider} className="cost-provider">
          <h3><ProviderMark provider={provider} /></h3>
          {result?.estimated_cost != null ? <div className="cost-value font-mono">{result.estimated_cost}
            {currency && <small> {currency}</small>}</div>
            : <p className="missing-metric">{measurementState(report, provider, result)}</p>}
          {result && <DataList items={[
            ['Region', region ?? 'Unspecified'], ['Currency', currency ?? 'Unspecified'],
            ...extraPricing.map(([key, value]) => [key.replace(/_/g, ' '), valueLabel(value)] as const),
            ...infrastructure.map(([key, value]) => [`Infrastructure · ${key.replace(/_/g, ' ')}`, valueLabel(value)] as const),
          ]} />}
        </section>
      })}
    </div>
  </Panel>
}

export default function Benchmark({ report }: { report: EvaluationReport }) {
  const records: Results = {}
  for (const result of report.results) records[result.provider] = result
  const load = report.configuration_snapshot.performance
  const chartData = [p95Latency, throughput].flatMap(metric => {
    const rows = providers.flatMap(provider => {
      const result = records[provider]
      const value = result && metric.read(result)
      return value == null ? [] : [{ provider, value }]
    })
    return rows.length ? [{ metric, rows }] : []
  })

  return <>
    <Panel title="Provider comparison" description="Aggregated measurements for this evaluation.">
      {chartData.length > 0 && <div className="chart-grid">
        {chartData.map(({ metric, rows }) => <ProviderChart key={metric.label} metric={metric} rows={rows} />)}
      </div>}
      <RecordedMetrics report={report} records={records} />
    </Panel>
    <Findings records={records} />
    <CostAnalysis report={report} records={records} />
    <div className="two-column">
      <Panel title="Load test configuration"><DataList items={[
        ['Test endpoint', load.endpoint], ['Concurrent users', load.concurrent_users], ['Test duration', `${load.duration_seconds} s`],
        ['Maximum p95 latency', `${load.max_p95_latency_ms} ms`],
        ['Maximum error rate', `${numberLabel(load.max_error_rate * 100)}%`],
      ]} /></Panel>
      <Panel title="Compatibility checks">
        <div className="provider-checks">
          {providers.map(provider => {
            const result = records[provider]
            if (!report.providers.includes(provider)) return null
            const checks = Object.entries(result?.compatibility_details?.required_checks ?? {})
            return <section key={provider}>
              <h3><ProviderMark provider={provider} />{result && <Status value={result.compatibility_status} />}</h3>
              {checks.length ? <DataList items={checks.map(([name, passed]) => [name, <Status value={passed ? 'PASSED' : 'FAILED'} />])} />
                : <p className="missing-metric">No individual checks recorded.</p>}
              {!!result?.errors?.length && <ul className="provider-errors">{result.errors.map((error, index) => <li key={index}>{error}</li>)}</ul>}
            </section>
          })}
          {!report.providers.length && <InfoNotice>No providers were recorded for this evaluation.</InfoNotice>}
        </div>
      </Panel>
    </div>
  </>
}
