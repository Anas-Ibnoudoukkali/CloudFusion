import type {
  Application, ApplicationConfig, Dashboard, Deployment, DeploymentCreate,
  Evaluation, EvaluationCreate, EvaluationReport, Health, PipelineRun,
} from './contracts'

const defaultApiBase = import.meta.env.PROD ? '/api/v1' : 'http://localhost:8000/api/v1'
const apiBase = (import.meta.env.VITE_API_BASE_URL || defaultApiBase).replace(/\/+$/, '')

export interface ValidationIssue { loc: (string | number)[]; msg: string; type: string }

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly issues: ValidationIssue[] = [],
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

async function request<T>(
  path: string,
  { method = 'GET', body, signal, text = false }: {
    method?: 'GET' | 'POST' | 'PUT' | 'DELETE'
    body?: unknown
    signal?: AbortSignal
    text?: boolean
  } = {},
): Promise<T> {
  const controller = new AbortController()
  const abort = () => controller.abort(signal?.reason)
  if (signal?.aborted) abort()
  else signal?.addEventListener('abort', abort, { once: true })
  const timeout = window.setTimeout(() => controller.abort(), 15_000)

  try {
    const response = await fetch(`${apiBase}${path}`, {
      method,
      headers: {
        Accept: text ? 'application/yaml' : 'application/json',
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
      cache: 'no-store',
    })

    if (!response.ok) {
      const payload: { detail?: unknown } | null = await response.json().catch(() => null)
      const detail = payload?.detail
      const issues = Array.isArray(detail) ? detail.filter((issue): issue is ValidationIssue => (
        issue && Array.isArray(issue.loc) && typeof issue.msg === 'string'
      )) : []
      const message = typeof detail === 'string'
        ? detail
        : issues.length
          ? issues.map(issue => issue.msg.replace(/^Value error, /, '')).join(' · ')
          : `The API returned HTTP ${response.status}.`
      throw new ApiError(response.status, message, issues)
    }

    if (response.status === 204) return undefined as T
    return (text ? await response.text() : await response.json()) as T
  } catch (error) {
    if (signal?.aborted || error instanceof ApiError) throw error
    if (controller.signal.aborted) throw new ApiError(0, 'The CloudFusion API did not respond in time.')
    if (error instanceof SyntaxError) throw new ApiError(0, 'The CloudFusion API returned an unreadable response.')
    throw new ApiError(0, 'Could not reach the CloudFusion API. Check that FastAPI is available.')
  } finally {
    window.clearTimeout(timeout)
    signal?.removeEventListener('abort', abort)
  }
}

const byId = (path: string, id: string) => `${path}/${encodeURIComponent(id)}`

export const api = {
  health: (signal?: AbortSignal) => request<Health>('/health', { signal }),
  databaseHealth: (signal?: AbortSignal) => request<Health>('/health/db', { signal }),
  dashboard: (signal?: AbortSignal) => request<Dashboard>('/dashboard', { signal }),
  applications: (signal?: AbortSignal) => request<Application[]>('/applications', { signal }),
  application: (id: string, signal?: AbortSignal) => request<Application>(byId('/applications', id), { signal }),
  createApplication: (body: ApplicationConfig) => request<Application>('/applications', { method: 'POST', body }),
  updateApplication: (id: string, body: ApplicationConfig) => (
    request<Application>(byId('/applications', id), { method: 'PUT', body })
  ),
  deleteApplication: (id: string) => request<void>(byId('/applications', id), { method: 'DELETE' }),
  applicationConfig: (id: string, signal?: AbortSignal) => (
    request<string>(`${byId('/applications', id)}/config`, { text: true, signal })
  ),
  evaluations: (signal?: AbortSignal) => request<Evaluation[]>('/evaluations', { signal }),
  evaluation: (id: string, signal?: AbortSignal) => request<Evaluation>(byId('/evaluations', id), { signal }),
  evaluationReport: (id: string, signal?: AbortSignal) => (
    request<EvaluationReport>(`${byId('/evaluations', id)}/report`, { signal })
  ),
  createEvaluation: (body: EvaluationCreate) => request<Evaluation>('/evaluations', { method: 'POST', body }),
  deployments: (signal?: AbortSignal) => request<Deployment[]>('/deployments', { signal }),
  deployment: (id: string, signal?: AbortSignal) => request<Deployment>(byId('/deployments', id), { signal }),
  createDeployment: (body: DeploymentCreate) => request<Deployment>('/deployments', { method: 'POST', body }),
  requestUndeployment: (id: string) => (
    request<Deployment>(byId('/deployments', id), { method: 'DELETE' })
  ),
  pipelineRuns: (signal?: AbortSignal) => request<PipelineRun[]>('/pipeline-runs', { signal }),
  pipelineRun: (id: string, signal?: AbortSignal) => request<PipelineRun>(byId('/pipeline-runs', id), { signal }),
}

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'An unexpected error occurred.'
}
