import type { ApplicationConfig, Provider } from '../../api/contracts'

export const defaultConfig: ApplicationConfig = {
  name: '', repository_url: '', branch: 'main', dockerfile_path: 'Dockerfile',
  build_context: '.', port: 8080, replicas: 1,
  resources: { cpu_request: '100m', cpu_limit: '500m', memory_request: '64Mi', memory_limit: '256Mi' },
  health_check_endpoint: '/health', target_providers: ['AWS', 'OCI'],
  performance: { endpoint: '/', concurrent_users: 10, duration_seconds: 30, max_p95_latency_ms: 500, max_error_rate: 0.01 },
}

export function makeDraft(config: ApplicationConfig) {
  return {
    name: config.name,
    repository_url: config.repository_url,
    branch: config.branch,
    dockerfile_path: config.dockerfile_path,
    build_context: config.build_context,
    port: String(config.port),
    replicas: String(config.replicas),
    cpu_request: config.resources.cpu_request,
    cpu_limit: config.resources.cpu_limit,
    memory_request: config.resources.memory_request,
    memory_limit: config.resources.memory_limit,
    health_check_endpoint: config.health_check_endpoint,
    target_providers: [...config.target_providers],
    endpoint: config.performance.endpoint,
    concurrent_users: String(config.performance.concurrent_users),
    duration_seconds: String(config.performance.duration_seconds),
    max_p95_latency_ms: String(config.performance.max_p95_latency_ms),
    max_error_rate: String(config.performance.max_error_rate),
  }
}

export type Draft = ReturnType<typeof makeDraft>
export type FieldName = Exclude<keyof Draft, 'target_providers'>
export type FieldErrors = Partial<Record<keyof Draft | 'resources', string>>

interface FieldSpec { key: FieldName; label: string; hint?: string; type?: 'number' | 'url'; wide?: boolean }

export const formSteps: { title: string; description: string; fields: FieldSpec[] }[] = [
  {
    title: 'Repository',
    description: 'Identify the GitHub source CloudFusion should use for the application.',
    fields: [
      { key: 'name', label: 'Application name', hint: 'Use a name your workspace can recognize.' },
      { key: 'branch', label: 'Git branch', hint: 'Branch to evaluate.' },
      { key: 'repository_url', label: 'GitHub repository URL', type: 'url', hint: 'Use https://github.com/owner/repository.', wide: true },
    ],
  },
  {
    title: 'Runtime',
    description: 'Set the container build inputs, listening port and target clouds.',
    fields: [
      { key: 'dockerfile_path', label: 'Dockerfile path', hint: 'Path relative to the repository root.' },
      { key: 'build_context', label: 'Build context', hint: 'Use . to build with the repository root as context.' },
      { key: 'port', label: 'Application port', type: 'number' },
      { key: 'replicas', label: 'Replica count', type: 'number', hint: 'Between 1 and 10 replicas.' },
    ],
  },
  {
    title: 'Resources',
    description: 'Set Kubernetes resource requests and limits per replica.',
    fields: [
      { key: 'cpu_request', label: 'CPU request', hint: 'Examples include 100m and 1 whole core.' },
      { key: 'cpu_limit', label: 'CPU limit', hint: 'The limit can be up to 4 cores.' },
      { key: 'memory_request', label: 'Memory request', hint: 'Use Mi or Gi. The minimum is 16Mi.' },
      { key: 'memory_limit', label: 'Memory limit', hint: 'The limit can be up to 8Gi.' },
    ],
  },
  {
    title: 'Health & performance',
    description: 'Define the health check, load profile and acceptance thresholds for evaluation.',
    fields: [
      { key: 'health_check_endpoint', label: 'Health endpoint', hint: 'HTTP path for the health check, such as /health.' },
      { key: 'endpoint', label: 'Performance endpoint', hint: 'HTTP path to exercise during the load test.' },
      { key: 'concurrent_users', label: 'Concurrent test users', type: 'number' },
      { key: 'duration_seconds', label: 'Test duration (seconds)', type: 'number' },
      { key: 'max_p95_latency_ms', label: 'Maximum p95 latency (ms)', type: 'number' },
      { key: 'max_error_rate', label: 'Maximum error rate', type: 'number', hint: 'Enter a fraction from 0 to 1. For example, 0.01 means 1%.' },
    ],
  },
  { title: 'Review', description: 'Check the configuration before saving it to the workspace.', fields: [] },
]

export function toConfiguration(draft: Draft): ApplicationConfig {
  const { cpu_request, cpu_limit, memory_request, memory_limit, endpoint, concurrent_users, duration_seconds,
    max_p95_latency_ms, max_error_rate, port, replicas, ...rest } = draft
  return {
    ...rest,
    port: Number(port),
    replicas: Number(replicas),
    resources: { cpu_request, cpu_limit, memory_request, memory_limit },
    performance: {
      endpoint,
      concurrent_users: Number(concurrent_users),
      duration_seconds: Number(duration_seconds),
      max_p95_latency_ms: Number(max_p95_latency_ms),
      max_error_rate: Number(max_error_rate),
    },
  }
}

function safePath(path: string) {
  return path.split('/').every(part => /^[A-Za-z0-9_.-]+$/.test(part) && !['.', '..', '.git'].includes(part))
}
const endpointPath = (value: string) => value.length <= 256 && (
  value === '/' || (value.startsWith('/') && safePath(value.slice(1)))
)
const cpu = (value: string) => /^[1-9][0-9]{0,3}m?$/.test(value)
  ? value.endsWith('m') ? Number(value.slice(0, -1)) : Number(value) * 1000
  : NaN
const memory = (value: string) => /^[1-9][0-9]{0,3}(Mi|Gi)$/.test(value)
  ? Number(value.slice(0, -2)) * (value.endsWith('Gi') ? 1024 : 1)
  : NaN

export function validateDraft(draft: Draft): FieldErrors {
  const errors: FieldErrors = {}
  const integer = (name: FieldName, min: number, max: number) => {
    const value = Number(draft[name])
    if (!draft[name] || !Number.isInteger(value) || value < min || value > max) {
      errors[name] = `Enter a whole number between ${min} and ${max}.`
    }
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9 ._-]{0,99}$/.test(draft.name)) {
    errors.name = 'Enter 1–100 characters starting with a letter or number. Spaces, periods, underscores and hyphens are allowed.'
  }
  if (draft.repository_url.length > 255 || !/^https:\/\/github\.com\/[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(draft.repository_url)) {
    errors.repository_url = 'Enter an HTTPS GitHub repository URL in owner/repository format.'
  }
  if (!/^[A-Za-z0-9_][A-Za-z0-9_./-]{0,127}$/.test(draft.branch) || draft.branch.includes('..')
    || draft.branch.endsWith('.') || draft.branch.split('/').some(part => !part || part.startsWith('.') || part.endsWith('.lock'))) {
    errors.branch = 'Enter a valid Git branch name.'
  }
  if (draft.dockerfile_path.length > 256 || !safePath(draft.dockerfile_path)) {
    errors.dockerfile_path = 'Enter a repository-relative Dockerfile path without traversal.'
  }
  if (draft.build_context !== '.' && (draft.build_context.length > 256 || !safePath(draft.build_context))) {
    errors.build_context = 'Enter a repository-relative build context without traversal.'
  }
  integer('port', 1, 65535)
  integer('replicas', 1, 10)
  const validProviders: Provider[] = ['AWS', 'OCI']
  if (!draft.target_providers.length || draft.target_providers.some(provider => !validProviders.includes(provider))
    || new Set(draft.target_providers).size !== draft.target_providers.length) {
    errors.target_providers = 'Select at least one cloud provider.'
  }
  const requestCpu = cpu(draft.cpu_request)
  const limitCpu = cpu(draft.cpu_limit)
  if (!Number.isFinite(requestCpu) || requestCpu > 4000) errors.cpu_request = 'Enter a CPU quantity from 1m to 4 cores.'
  if (!Number.isFinite(limitCpu) || limitCpu > 4000) errors.cpu_limit = 'Enter a CPU quantity from 1m to 4 cores.'
  else if (limitCpu < requestCpu) errors.cpu_limit = 'The limit must be at least the CPU request.'
  const requestMemory = memory(draft.memory_request)
  const limitMemory = memory(draft.memory_limit)
  if (!Number.isFinite(requestMemory) || requestMemory < 16 || requestMemory > 8192) {
    errors.memory_request = 'Enter a memory quantity from 16Mi to 8Gi.'
  }
  if (!Number.isFinite(limitMemory) || limitMemory < 16 || limitMemory > 8192) {
    errors.memory_limit = 'Enter a memory quantity from 16Mi to 8Gi.'
  } else if (limitMemory < requestMemory) errors.memory_limit = 'The limit must be at least the memory request.'
  if (!endpointPath(draft.health_check_endpoint)) errors.health_check_endpoint = 'Enter an HTTP path beginning with /, without query parameters.'
  if (!endpointPath(draft.endpoint)) errors.endpoint = 'Enter an HTTP path beginning with /, without query parameters.'
  integer('concurrent_users', 1, 200)
  integer('duration_seconds', 1, 600)
  integer('max_p95_latency_ms', 1, 60_000)
  const errorRate = Number(draft.max_error_rate)
  if (!draft.max_error_rate || !Number.isFinite(errorRate) || errorRate < 0 || errorRate > 1) {
    errors.max_error_rate = 'Enter a fraction between 0 and 1.'
  }
  return errors
}

export function hasStepErrors(errors: FieldErrors, step: number) {
  return formSteps[step].fields.some(field => Boolean(errors[field.key]))
    || (step === 1 && Boolean(errors.target_providers)) || (step === 2 && Boolean(errors.resources))
}
