import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, expect, it, vi } from 'vitest'
import { deploymentBlock } from '../src/utils/operations'
import {
  application, applicationId, deployment, deploymentId, evaluation, evaluationId, renderApp, report, stubApi,
} from './fixtures'

beforeAll(async () => {
  await import('../src/features/reports/Benchmark')
}, 15_000)

it('renders measured bars and estimates and keeps an unrecorded value distinct from zero', async () => {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 480, 132))
  stubApi({ [`/evaluations/${evaluationId}/report`]: report })
  const { container } = renderApp(`/reports/${evaluationId}`)
  const table = await screen.findByRole('table', { name: 'Provider benchmark measurements' }, { timeout: 5000 })
  const row = within(table).getByRole('row', { name: /Error rate/i })
  const values = within(row).getAllByRole('cell')
  expect(values[0]).toHaveTextContent(/^0$/)
  expect(values[1]).toHaveTextContent('Provider failed')
  expect(screen.getByText('0.1250', { exact: false })).toBeVisible()
  expect(screen.getByText('us-east-1')).toBeVisible()
  expect(screen.getByText('Health check failed.')).toBeVisible()
  await waitFor(() => {
    expect(container.querySelectorAll('.recharts-bar path[fill="#ff9900"]')).toHaveLength(2)
    expect(container.querySelectorAll('.recharts-bar path[fill="#e5484d"]')).toHaveLength(0)
  })
}, 10_000)

it('allows deployment only for a provider that passed validation', async () => {
  const user = userEvent.setup()
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 480, 132))
  let request: unknown
  stubApi({
    [`/applications/${applicationId}`]: application,
    [`/evaluations/${evaluationId}/report`]: report,
    'POST /deployments': (init?: RequestInit) => {
      request = JSON.parse(String(init?.body))
      return Response.json(deployment, { status: 201 })
    },
    [`/deployments/${deploymentId}`]: deployment,
  })
  renderApp(`/reports/${evaluationId}`)
  const aws = await screen.findByRole('radio', { name: 'AWS' })
  const oci = screen.getByRole('radio', { name: 'OCI' })
  expect(oci).toBeDisabled()
  await screen.findByText('Eligible for deployment')
  expect(aws).toBeEnabled()
  await user.click(aws)
  await user.click(screen.getByRole('button', { name: 'Request deployment' }))
  const dialog = screen.getByRole('dialog', { name: 'Request deployment?' })
  await user.click(within(dialog).getByRole('button', { name: 'Request deployment' }))
  expect(await screen.findByText(/deployment request is saved and waiting/i)).toBeVisible()
  expect(request).toEqual({ application_id: applicationId, evaluation_id: evaluationId, provider: 'AWS' })
}, 10_000)

it('blocks deployment for pending evaluations, bad digests and conflicting activity', () => {
  const empty = { evaluations: [], deployments: [] }
  expect(deploymentBlock(report, 'AWS', empty)).toBeNull()
  expect(deploymentBlock(report, 'OCI', empty)).toMatch(/mandatory/)
  expect(deploymentBlock({ ...report, status: 'PENDING' }, 'AWS', empty)).toMatch(/completed or partial/)
  expect(deploymentBlock({ ...report, image_digest: 'latest' }, 'AWS', empty)).toMatch(/image digest/)
  expect(deploymentBlock(report, 'AWS', { ...empty, evaluations: [evaluation] })).toMatch(/active evaluation/)
  expect(deploymentBlock(report, 'AWS', { ...empty, deployments: [deployment] })).toMatch(/active deployment/)
})
