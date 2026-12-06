import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import { config, evaluation, evaluationId, renderApp, stubApi } from './fixtures'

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

it('loads persisted preparation outcomes and keeps benchmark results pending after refresh', async () => {
  const ready = { ...evaluation, status: 'INFRASTRUCTURE_READY', providers: ['AWS'] }
  stubApi({
    [`/evaluations/${evaluationId}`]: ready,
    [`/evaluations/${evaluationId}/report`]: { ...ready, results: [{
      provider: 'AWS', compatibility_status: 'PENDING', performance_metrics: null,
      preparation: { namespace: 'cf-evaluation-aws-example', status: 'succeeded', readiness_status: 'ready',
        health_status: 'healthy', rollback_status: 'not_needed' },
    }] },
    '/pipeline-runs': [{ id: 'run-12345', evaluation_id: evaluationId, pipeline_type: 'EVALUATION',
      jenkins_phase: 'PREPARATION', status: 'COMPLETED', jenkins_build_number: 22, created_at: evaluation.created_at }],
  })
  const view = renderApp(`/evaluations/${evaluationId}`)
  expect(await screen.findByText('cf-evaluation-aws-example')).toBeVisible()
  expect(screen.getByText('Healthy')).toBeVisible()
  expect(screen.getByText(/benchmark and cost results are pending/i)).toBeVisible()
  expect(await screen.findByText('#22')).toBeVisible()
  view.unmount()
  renderApp(`/evaluations/${evaluationId}`)
  expect(await screen.findByText('cf-evaluation-aws-example')).toBeVisible()
})
