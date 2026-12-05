import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import { application, applicationId, deployment, deploymentId, renderApp, stubApi } from './fixtures'

it('records an undeployment request without presenting it as infrastructure removal', async () => {
  const user = userEvent.setup()
  let current = deployment
  const fetch = stubApi({
    [`/applications/${applicationId}`]: application,
    [`/deployments/${deploymentId}`]: () => Response.json(current),
    [`DELETE /deployments/${deploymentId}`]: () => {
      current = { ...deployment, status: 'UNDEPLOYMENT_REQUESTED' }
      return Response.json(current, { status: 202 })
    },
  })
  renderApp(`/deployments/${deploymentId}`)
  const request = await screen.findByRole('button', { name: 'Request undeployment' })
  expect(await screen.findByText(/submit a request to remove this deployment/i)).toBeVisible()
  await user.click(request)
  const dialog = screen.getByRole('dialog', { name: 'Request undeployment?' })
  await user.click(within(dialog).getByRole('button', { name: 'Request undeployment' }))
  expect(await screen.findByText(/infrastructure removal has yet to be confirmed/i)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Request undeployment' })).toBeDisabled()
  expect(fetch.mock.calls.filter(([, init]) => init?.method === 'DELETE')).toHaveLength(1)
})
