import type { ApplicationConfig } from '../../api/contracts'
import { DataList, Panel, ProviderList } from '../../components/ui/primitives'
import { numberLabel } from '../../utils/format'

export function ConfigSummary({ config }: { config: ApplicationConfig }) {
  const { resources, performance } = config
  return <div className="two-column">
    <Panel title="Repository & runtime"><DataList items={[
      ['Application', config.name],
      ['Repository', <a className="text-link" href={config.repository_url} target="_blank" rel="noreferrer">{config.repository_url}</a>],
      ['Branch', config.branch], ['Dockerfile', config.dockerfile_path], ['Build context', config.build_context],
      ['Port', config.port], ['Replicas', config.replicas], ['Providers', <ProviderList values={config.target_providers} />],
    ]} /></Panel>
    <Panel title="Kubernetes resources"><DataList items={[
      ['CPU request', resources.cpu_request], ['CPU limit', resources.cpu_limit],
      ['Memory request', resources.memory_request], ['Memory limit', resources.memory_limit],
    ]} /></Panel>
    <Panel title="Health & performance"><DataList items={[
      ['Health endpoint', config.health_check_endpoint], ['Performance endpoint', performance.endpoint],
      ['Concurrent users', performance.concurrent_users], ['Test duration', `${performance.duration_seconds} s`],
      ['Maximum p95 latency', `${performance.max_p95_latency_ms} ms`],
      ['Maximum error rate', `${numberLabel(performance.max_error_rate * 100)}%`],
    ]} /></Panel>
  </div>
}
