import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import { application, applicationId, config, renderApp, stubApi } from './fixtures'

it('validates each step and submits the exact application configuration', async () => {
  const user = userEvent.setup()
  let request: unknown
  stubApi({
    'POST /applications': (init?: RequestInit) => {
      request = JSON.parse(String(init?.body))
      return Response.json(application, { status: 201 })
    },
    [`/applications/${applicationId}`]: application,
  })
  renderApp('/applications/new')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(screen.getByLabelText('Application name')).toHaveAttribute('aria-invalid', 'true')
  await user.type(screen.getByLabelText('Application name'), config.name)
  await user.type(screen.getByLabelText('GitHub repository URL'), 'https://example.com/not-github')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(screen.getByText(/enter an HTTPS GitHub/i)).toBeVisible()
  await user.clear(screen.getByLabelText('GitHub repository URL'))
  await user.type(screen.getByLabelText('GitHub repository URL'), config.repository_url)
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(screen.getByLabelText('Application port')).toHaveValue(8080)
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(screen.getByLabelText('CPU request')).toHaveValue('100m')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(screen.getByLabelText('Maximum error rate')).toHaveValue(0.01)
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(screen.getByRole('heading', { name: 'Review' })).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Register application' }))
  expect(await screen.findByRole('heading', { name: application.name })).toBeVisible()
  expect(request).toEqual(config)
})

it('uses the YAML export and shows a conflicting deletion response in the dialog', async () => {
  const user = userEvent.setup()
  stubApi({
    [`/applications/${applicationId}`]: application,
    [`/applications/${applicationId}/config`]: () => new Response('kind: Application\nspec:\n  port: 8080\n'),
    [`DELETE /applications/${applicationId}`]: () => Response.json({ detail: 'Application has evaluation or deployment history' }, { status: 409 }),
  })
  renderApp(`/applications/${applicationId}`)
  await user.click(await screen.findByRole('tab', { name: 'YAML export' }))
  expect(await screen.findByLabelText('cloudfusion.yaml')).toHaveTextContent(/port:\s*8080/)
  await user.click(screen.getByRole('tab', { name: 'Configuration' }))
  await user.click(screen.getByRole('button', { name: 'Delete application' }))
  const dialog = screen.getByRole('dialog', { name: 'Delete application?' })
  await user.click(within(dialog).getByRole('button', { name: 'Delete application' }))
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Application has evaluation or deployment history')
})
