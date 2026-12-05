import { expect, it } from 'vitest'
import { api, ApiError } from '../src/api/client'
import { applicationId, config, stubApi } from './fixtures'

it('decodes validation errors, YAML and empty delete responses', async () => {
  const issue = { loc: ['body', 'port'], msg: 'Input should be greater than 0', type: 'greater_than' }
  const fetch = stubApi({
    'POST /applications': () => Response.json({ detail: [issue] }, { status: 422 }),
    [`/applications/${applicationId}/config`]: () => new Response('port: 8080\n', { headers: { 'Content-Type': 'application/yaml' } }),
    [`DELETE /applications/${applicationId}`]: () => new Response(null, { status: 204 }),
  })
  const save = api.createApplication({ ...config, port: -1 })
  await expect(save).rejects.toBeInstanceOf(ApiError)
  await expect(save).rejects.toMatchObject({ status: 422, issues: [issue], message: issue.msg })
  expect(await api.applicationConfig(applicationId)).toBe('port: 8080\n')
  expect(await api.deleteApplication(applicationId)).toBeUndefined()
  expect(fetch.mock.calls[0][1]).toMatchObject({
    method: 'POST', headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
  })
})
