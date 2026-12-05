import { Check, GitFork, Layers3, Boxes, Gauge, ClipboardList } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { useNavigate, useParams } from 'react-router'
import { api, ApiError } from '../../api/client'
import type { Application, ApplicationConfig } from '../../api/contracts'
import { Field, ProviderFields } from '../../components/ui/inputs'
import { Button, ButtonLink, ErrorNotice, PageHeader, ResourceView } from '../../components/ui/primitives'
import { useAction } from '../../hooks/useAction'
import { useResource } from '../../hooks/useResource'
import { ConfigSummary } from './ConfigSummary'
import { defaultConfig, formSteps, hasStepErrors, makeDraft, toConfiguration, validateDraft, type Draft, type FieldErrors } from './formModel'

const stepIcons = [GitFork, Boxes, Layers3, Gauge, ClipboardList]
const reviewStep = formSteps.length - 1

function ApplicationForm({ application }: { application?: Application }) {
  const [draft, setDraft] = useState(() => makeDraft(application ?? defaultConfig))
  const [step, setStep] = useState(0)
  const [visited, setVisited] = useState(0)
  const [errors, setErrors] = useState<FieldErrors>({})
  const heading = useRef<HTMLHeadingElement>(null)
  const previousStep = useRef(step)
  const action = useAction()
  const navigate = useNavigate()
  const current = formSteps[step]

  useEffect(() => {
    if (previousStep.current !== step) {
      heading.current?.focus()
      previousStep.current = step
    }
  }, [step])

  function update<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft(current => ({ ...current, [key]: value }))
    setErrors(current => ({ ...current, [key]: undefined, resources: undefined }))
    action.clearError()
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    const validation = validateDraft(draft)
    setErrors(validation)
    if (step < reviewStep) {
      if (hasStepErrors(validation, step)) return
      setStep(step + 1)
      setVisited(value => Math.max(value, step + 1))
      return
    }
    const invalidStep = formSteps.findIndex((_, index) => hasStepErrors(validation, index))
    if (invalidStep >= 0) {
      setStep(invalidStep)
      return
    }
    const config: ApplicationConfig = toConfiguration(draft)
    const saved = await action.run(async () => {
      try {
        if (application) return await api.updateApplication(application.id, config)
        return await api.createApplication(config)
      } catch (error) {
        if (error instanceof ApiError && error.issues.length) {
          const fields: FieldErrors = {}
          for (const issue of error.issues) {
            const field = issue.loc.at(-1)
            if (typeof field === 'string' && (field in draft || field === 'resources')) {
              fields[field as keyof FieldErrors] = issue.msg.replace(/^Value error, /, '')
            }
          }
          setErrors(fields)
          const first = formSteps.findIndex((_, index) => hasStepErrors(fields, index))
          if (first >= 0) setStep(first)
        }
        throw error
      }
    })
    if (saved) navigate(`/applications/${saved.id}`)
  }

  return <div className="page-stack">
    <PageHeader title={application ? 'Edit application' : 'Register application'}
      description={application ? application.name : 'Add a repository and define how CloudFusion should evaluate it.'}
      actions={<ButtonLink to={application ? `/applications/${application.id}` : '/applications'}>Cancel</ButtonLink>} />
    <div className="form-layout">
      <nav className="form-steps" aria-label="Configuration steps"><ol>
        {formSteps.map(({ title }, index) => {
          const Icon = stepIcons[index]
          return <li key={title}><button type="button" aria-current={step === index ? 'step' : undefined}
            disabled={index > visited || action.pending}
            onClick={() => setStep(index)}>
            <span className="step-icon">{index < step && !hasStepErrors(errors, index) ? <Check size={16} /> : <Icon size={16} />}</span>
            {title}
          </button></li>
        })}
      </ol></nav>
      <form className="panel wizard-form" noValidate onSubmit={event => void submit(event)}>
        <div className="wizard-body">
          <h2 tabIndex={-1} ref={heading}>{current.title}</h2>
          <p className="wizard-description">{current.description}</p>
          {Boolean(action.error) && <ErrorNotice error={action.error} />}
          {step === 2 && errors.resources && <p className="field-error" role="alert">{errors.resources}</p>}
          {step === reviewStep ? <ConfigSummary config={toConfiguration(draft)} /> : <div className="form-grid">
            {current.fields.map(field => <div key={field.key} className={field.wide ? 'form-wide' : undefined}>
              <Field label={field.label} hint={field.hint} error={errors[field.key]} name={field.key}
                type={field.type ?? 'text'} step={field.type === 'number' ? 'any' : undefined} required
                value={draft[field.key]} autoComplete="off" onChange={event => update(field.key, event.target.value)} />
            </div>)}
            {step === 1 && <div className="form-wide"><ProviderFields value={draft.target_providers}
              onChange={value => update('target_providers', value)} error={errors.target_providers} /></div>}
          </div>}
        </div>
        <div className="wizard-footer">
          <span className="font-mono text-muted">Step {step + 1} / {formSteps.length}</span>
          <div className="actions">
            {step > 0 && <Button onClick={() => setStep(step - 1)} disabled={action.pending}>Back</Button>}
            <Button type="submit" variant="primary" disabled={action.pending}>
              {action.pending ? 'Saving…' : step < reviewStep ? 'Continue' : application ? 'Save configuration' : 'Register application'}
            </Button>
          </div>
        </div>
      </form>
    </div>
  </div>
}

export function NewApplicationPage() {
  return <ApplicationForm />
}

export function EditApplicationPage() {
  const { id = '' } = useParams()
  const load = useCallback((signal: AbortSignal) => api.application(id, signal), [id])
  const application = useResource(id, load)
  return <ResourceView resource={application} label="Loading application configuration">
    {data => <ApplicationForm key={data.id} application={data} />}
  </ResourceView>
}
