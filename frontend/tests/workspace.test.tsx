import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import type { EvaluationReport } from '../src/api/contracts'
import { application, applicationId, config, digest, evaluation, evaluationId, renderApp, stubApi } from './fixtures'

it('renders the empty dashboard and navigates through the workspace', async () => {
  const user = userEvent.setup()
  stubApi()
  renderApp()
  expect(await screen.findByText('No evaluations yet')).toBeVisible()
  expect(await screen.findByText('No pipeline activity')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Infrastructure topology' })).toBeVisible()
  expect(await screen.findByText('API reachable')).toBeVisible()

  const nav = within(screen.getByRole('navigation', { name: 'Main navigation' }))
  await user.click(nav.getByRole('link', { name: 'Applications' }))
  expect(await screen.findByText('No applications registered')).toBeVisible()
  expect(nav.getByRole('link', { name: 'Applications' })).toHaveAttribute('aria-current', 'page')

  await user.click(nav.getByRole('link', { name: 'Reports' }))
  expect(await screen.findByText('No reports yet')).toBeVisible()
  await user.click(nav.getByRole('link', { name: 'Deployments' }))
  expect(await screen.findByText('No deployment requests')).toBeVisible()
})

it('displays loading, a backend error, and the recovered empty state', async () => {
  let attempts = 0
  let finish!: (response: Response) => void
  const first = new Promise<Response>(resolve => { finish = resolve })
  stubApi({ '/applications': () => ++attempts === 1 ? first : Response.json([]) })
  renderApp('/applications')
  expect(screen.getByRole('status', { name: 'Loading applications' })).toBeVisible()
  finish(Response.json({ detail: 'Database unavailable' }, { status: 503 }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Database unavailable')
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('No applications registered')).toBeVisible()
})

it('renders the actual pending stage and leaves other stages unconfirmed', async () => {
  stubApi({
    [`/evaluations/${evaluationId}`]: evaluation,
    [`/evaluations/${evaluationId}/report`]: { ...evaluation, results: [] },
  })
  renderApp(`/evaluations/${evaluationId}`)
  expect(await screen.findByRole('heading', { name: `${config.name} evaluation` })).toBeVisible()
  expect(screen.getByText(/saved and waiting for execution/i)).toBeVisible()
  const current = screen.getByText('Current stage').closest('li')
  expect(current).toHaveAttribute('aria-current', 'step')
  expect(current).toHaveTextContent('Pending')
  expect(screen.getByText('Building').closest('li')).not.toHaveAttribute('aria-current')
  expect(screen.getByRole('link', { name: 'Open comparison report' })).toHaveAttribute('href', `/reports/${evaluationId}`)
})

it('loads both cloud preparation results from the backend report after refresh', async () => {
  const ready: EvaluationReport = {
    ...evaluation, status: 'INFRASTRUCTURE_READY', image_digest: digest, local_preparation: null,
    results: evaluation.providers.map(provider => ({
      provider, compatibility_status: 'PENDING', compatibility_details: null,
      performance_metrics: null, resource_metrics: null, infrastructure_details: null,
      estimated_cost: null, pricing_assumptions: null, errors: null, created_at: evaluation.created_at,
      preparation: {
        namespace: `cf-evaluation-${provider.toLowerCase()}-example`, status: 'succeeded',
        readiness_status: 'ready', health_status: 'healthy', rollback_status: 'not_needed', cpu_architecture: 'amd64',
        runtime_image_digests: [provider === 'AWS' ? digest : `sha256:${'b'.repeat(64)}`],
        started_at: evaluation.created_at, finished_at: evaluation.created_at,
      },
    })),
  }
  stubApi({
    [`/evaluations/${evaluationId}`]: ready,
    [`/evaluations/${evaluationId}/report`]: ready,
    '/pipeline-runs': [{ id: 'run-12345', evaluation_id: evaluationId, pipeline_type: 'EVALUATION',
      jenkins_phase: 'PREPARATION', status: 'COMPLETED', jenkins_build_number: 22, created_at: evaluation.created_at }],
  })
  const view = renderApp(`/evaluations/${evaluationId}`)
  expect(await screen.findByText('cf-evaluation-aws-example')).toBeVisible()
  expect(screen.getByText('cf-evaluation-oci-example')).toBeVisible()
  expect(screen.getAllByText('Healthy')).toHaveLength(2)
  expect(screen.getAllByText('amd64')).toHaveLength(2)
  expect(screen.getByText(/benchmark and cost results are pending/i)).toBeVisible()
  expect(await screen.findByText('#22')).toBeVisible()
  view.unmount()
  renderApp(`/evaluations/${evaluationId}`)
  expect(await screen.findByText('cf-evaluation-aws-example')).toBeVisible()
  expect(screen.getByText('cf-evaluation-oci-example')).toBeVisible()
})

it('submits local validation without sending configured cloud providers', async () => {
  let submitted: unknown
  stubApi({
    '/applications': [application],
    'POST /evaluations': (init?: RequestInit) => {
      submitted = JSON.parse(String(init?.body))
      return Response.json({ ...evaluation, execution_mode: 'LOCAL', providers: [] })
    },
  })
  const user = userEvent.setup()
  renderApp(`/evaluations/new?application=${applicationId}`)
  expect(await screen.findByLabelText('Execution mode')).toHaveValue('LOCAL')
  await user.selectOptions(screen.getByLabelText('Execution mode'), 'CLOUD')
  expect(screen.getByRole('checkbox', { name: 'AWS' })).toBeVisible()
  await user.selectOptions(screen.getByLabelText('Execution mode'), 'LOCAL')
  expect(screen.queryByRole('checkbox', { name: 'AWS' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Request evaluation' }))
  expect(submitted).toEqual({ application_id: applicationId, execution_mode: 'LOCAL' })
})

it('displays a single provider-neutral result for local validation', async () => {
  const local = { ...evaluation, execution_mode: 'LOCAL', status: 'LOCAL_VALIDATED', providers: [], image_digest: digest }
  stubApi({
    [`/evaluations/${evaluationId}`]: local,
    [`/evaluations/${evaluationId}/report`]: { ...local, results: [], local_preparation: {
      namespace: 'cf-evaluation-local-test', status: 'succeeded', readiness_status: 'ready',
      health_status: 'healthy', rollback_status: 'not_needed', failure_stage: null,
    } },
  })
  renderApp(`/evaluations/${evaluationId}`)
  expect(await screen.findByRole('heading', { name: 'Local validation result' })).toBeVisible()
  expect(screen.getByText('Healthy')).toBeVisible()
  expect(screen.getByText('cf-evaluation-local-test')).toBeVisible()
  expect(screen.queryByRole('heading', { name: /^(AWS|OCI)$/ })).toBeNull()
  expect(screen.queryByRole('link', { name: 'Open comparison report' })).toBeNull()
})
