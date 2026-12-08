import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { vi } from 'vitest'
import { App } from '../src/App'
import type { Application, ApplicationConfig, Deployment, Evaluation, EvaluationReport } from '../src/api/contracts'
import { defaultConfig } from '../src/features/applications/formModel'

export const applicationId = 'b782f911-6907-489f-baca-675110486206'
export const evaluationId = '1938bba1-5192-47aa-be8c-0339495f7757'
export const deploymentId = '100f91a2-5ca8-4b11-9616-2d6d7bf94603'
export const timestamp = '2026-05-04T10:20:00Z'
export const digest = `sha256:${'a'.repeat(64)}`
export const config: ApplicationConfig = {
  ...defaultConfig, name: 'Test service', repository_url: 'https://github.com/example/test-service',
}
export const application: Application = { ...config, id: applicationId, created_at: timestamp, updated_at: timestamp }
export const evaluation: Evaluation = {
  id: evaluationId, application_id: applicationId, status: 'PENDING', execution_mode: 'CLOUD', providers: ['AWS', 'OCI'],
  configuration_snapshot: config, git_commit: null, image_digest: null,
  created_at: timestamp, started_at: null, completed_at: null,
}
export const deployment: Deployment = {
  id: deploymentId, application_id: applicationId, evaluation_id: evaluationId,
  provider: 'AWS', image_digest: digest, endpoint_url: null, status: 'PENDING', created_at: timestamp, updated_at: timestamp,
}
export const report: EvaluationReport = {
  ...evaluation,
  local_preparation: null,
  status: 'PARTIAL',
  started_at: timestamp,
  completed_at: '2026-05-04T10:21:00Z',
  git_commit: '1b3c7fd',
  image_digest: digest,
  results: [
    {
      provider: 'AWS', compatibility_status: 'PASSED', compatibility_details: { required_checks: { health_check: true } },
      performance_metrics: { average_response_time_ms: 21, p95_latency_ms: 35, requests_per_second: 200, error_rate: 0 },
      resource_metrics: null, infrastructure_details: { provisioning_seconds: 30 }, preparation: null,
      estimated_cost: '0.1250', pricing_assumptions: { region: 'us-east-1', period: 'hour', currency: 'USD' },
      errors: null, created_at: timestamp,
    },
    {
      provider: 'OCI', compatibility_status: 'FAILED', compatibility_details: { required_checks: { health_check: false } },
      performance_metrics: null, resource_metrics: null, infrastructure_details: null, preparation: null,
      estimated_cost: null, pricing_assumptions: null, errors: ['Health check failed.'], created_at: timestamp,
    },
  ],
}

type FixtureResponse = Response | Promise<Response>
type Fixtures = Record<string, unknown | ((init?: RequestInit) => FixtureResponse)>

export function stubApi(routes: Fixtures = {}) {
  const defaults: Fixtures = {
    '/health': { status: 'ok' },
    '/health/db': { status: 'ok' },
    '/dashboard': { applications: { total: 0 }, evaluations: { total: 0, by_status: {} }, deployments: { total: 0, by_status: {} } },
    '/applications': [],
    '/evaluations': [],
    '/deployments': [],
    '/pipeline-runs': [],
  }

  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input)).pathname.replace(/^\/api\/v1/, '')
    const method = init?.method ?? 'GET'
    const route = routes[`${method} ${path}`] ?? (method === 'GET' ? routes[path] ?? defaults[path] : undefined)
    if (route === undefined) return Response.json({ detail: `No test fixture for ${method} ${path}` }, { status: 404 })
    return typeof route === 'function' ? route(init) : Response.json(route)
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

export function renderApp(path = '/') {
  return render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>)
}
