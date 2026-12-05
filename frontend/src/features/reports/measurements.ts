import type { EvaluationReport, EvaluationResult, Provider } from '../../api/contracts'
import { isActiveEvaluation } from '../../utils/operations'

export interface Measurement {
  label: string
  unit: string
  read: (result: EvaluationResult) => number | null | undefined
}
interface MeasurementGroup { title: string; metrics: Measurement[] }

export const averageResponse: Measurement = {
  label: 'Average response time', unit: 'ms', read: result => result.performance_metrics?.average_response_time_ms,
}
export const p95Latency: Measurement = {
  label: 'p95 latency', unit: 'ms', read: result => result.performance_metrics?.p95_latency_ms,
}
export const throughput: Measurement = {
  label: 'Request throughput', unit: 'req/s', read: result => result.performance_metrics?.requests_per_second,
}
export const errorRate: Measurement = {
  label: 'Error rate', unit: '%', read: result => {
    const value = result.performance_metrics?.error_rate
    return value == null ? value : value * 100
  },
}

export const measurementGroups: MeasurementGroup[] = [
  { title: 'Request performance', metrics: [averageResponse, p95Latency, throughput, errorRate] },
  { title: 'Resource consumption', metrics: [
    { label: 'Average CPU', unit: 'cores', read: result => result.resource_metrics?.average_cpu_cores },
    { label: 'Peak CPU', unit: 'cores', read: result => result.resource_metrics?.peak_cpu_cores },
    { label: 'Average memory', unit: 'MiB', read: result => toMiB(result.resource_metrics?.average_memory_bytes) },
    { label: 'Peak memory', unit: 'MiB', read: result => toMiB(result.resource_metrics?.peak_memory_bytes) },
    { label: 'CPU throttled time', unit: 's', read: result => result.resource_metrics?.cpu_throttled_seconds },
    { label: 'Pod restarts', unit: '', read: result => result.resource_metrics?.pod_restarts },
  ] },
  { title: 'Infrastructure', metrics: [
    { label: 'Provisioning time', unit: 's', read: result => result.infrastructure_details?.provisioning_seconds },
  ] },
]

function toMiB(bytes?: number | null) {
  return bytes == null ? bytes : bytes / 1_048_576
}

export function measurementState(report: EvaluationReport, provider: Provider, result?: EvaluationResult) {
  if (!report.providers.includes(provider)) return 'Out of scope'
  if (result?.compatibility_status === 'FAILED') return 'Provider failed'
  if (result?.errors?.length) return 'Unavailable'
  if (isActiveEvaluation(report.status)) return 'Awaiting results'
  return result ? 'No measurement' : 'Unavailable'
}

export const providerColor: Record<Provider, string> = { AWS: '#ff9900', OCI: '#e5484d' }
