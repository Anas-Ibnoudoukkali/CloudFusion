import { FlaskConical, Plus } from 'lucide-react'
import { useCallback, useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { api } from '../../api/client'
import { evaluationStages, evaluationStatuses, providers, type Evaluation, type EvaluationReport,
  type EvaluationStatus, type ExecutionMode, type PipelineRun, type Provider } from '../../api/contracts'
import { ProviderFields, SelectField } from '../../components/ui/inputs'
import {
  Button, ButtonLink, DataList, EmptyState, ErrorNotice, InfoNotice, PageHeader, Panel,
  ProviderMark, RefreshButton, ResourceView, Status,
} from '../../components/ui/primitives'
import { RunTable } from '../../components/ui/RunTable'
import { useAction } from '../../hooks/useAction'
import { useResource } from '../../hooks/useResource'
import { dateLabel, duration, humanize, numberLabel, shortId } from '../../utils/format'
import { evaluationBlock, hasActiveEvaluations, isActiveEvaluation } from '../../utils/operations'
import { EvaluationTable, EvaluationTarget } from './EvaluationTable'

export function EvaluationsPage() {
  const evaluations = useResource('evaluations', api.evaluations, { interval: 10_000, shouldPoll: hasActiveEvaluations })
  const [application, setApplication] = useState('')
  const [provider, setProvider] = useState<Provider | ''>('')
  const [status, setStatus] = useState<EvaluationStatus | ''>('')

  return <div className="page-stack">
    <PageHeader title="Evaluations" description="Track evaluation requests, pipeline stages and provider results."
      actions={<><RefreshButton refresh={evaluations.refresh} pending={evaluations.pending} />
        <ButtonLink to="/evaluations/new" variant="primary"><Plus size={16} /> New evaluation</ButtonLink></>} />
    <ResourceView resource={evaluations} label="Loading evaluations">{data => {
      const names = new Map<string, string>()
      for (const row of data) {
        if (!names.has(row.application_id)) names.set(row.application_id, row.configuration_snapshot.name)
      }
      const rows = data.filter(row => (!application || row.application_id === application)
        && (!provider || row.providers.includes(provider)) && (!status || row.status === status))
      return <Panel title="Evaluation activity" action={<span className="panel-count font-mono">{rows.length} of {data.length}</span>}>
        {!data.length ? <EmptyState icon={<FlaskConical size={22} />} title="No evaluations yet"
          action={<ButtonLink to="/evaluations/new" variant="primary">New evaluation</ButtonLink>}>
          Choose a registered application to run a local validation or a cloud evaluation.
        </EmptyState> : <>
          <div className="filters">
            <SelectField label="Filter by application" value={application} onChange={event => setApplication(event.target.value)}>
              <option value="">All applications</option>
              {Array.from(names, ([id, name]) => <option value={id} key={id}>{name} · {shortId(id)}</option>)}
            </SelectField>
            <SelectField label="Filter by provider" value={provider} onChange={event => setProvider(event.target.value as Provider | '')}>
              <option value="">All providers</option>
              {providers.map(value => <option key={value}>{value}</option>)}
            </SelectField>
            <SelectField label="Filter by status" value={status} onChange={event => setStatus(event.target.value as EvaluationStatus | '')}>
              <option value="">All statuses</option>
              {evaluationStatuses.map(value => <option value={value} key={value}>{humanize(value)}</option>)}
            </SelectField>
          </div>
          {rows.length ? <EvaluationTable rows={rows} /> : <EmptyState title="No evaluations match your filters"
            action={<Button onClick={() => { setApplication(''); setProvider(''); setStatus('') }}>Clear filters</Button>} />}
        </>}
      </Panel>
    }}</ResourceView>
  </div>
}

export function NewEvaluationPage() {
  const [params] = useSearchParams()
  const [applicationId, setApplication] = useState(params.get('application') ?? '')
  const [mode, setMode] = useState<ExecutionMode>('LOCAL')
  const [selected, setSelected] = useState<Provider[] | null>(null)
  const [providerError, setProviderError] = useState<string>()
  const applications = useResource('evaluation-form-applications', api.applications)
  const evaluations = useResource('evaluation-form-evaluations', api.evaluations, { interval: 10_000 })
  const deployments = useResource('evaluation-form-deployments', api.deployments, { interval: 10_000 })
  const action = useAction()
  const navigate = useNavigate()
  const application = applications.data?.find(row => row.id === applicationId)
  const selectedProviders = (selected ?? application?.target_providers ?? []).filter(provider => application?.target_providers.includes(provider))
  const activityError = evaluations.error ?? deployments.error
  const blocked = application && (evaluations.data && deployments.data && !activityError
    ? evaluationBlock({ evaluations: evaluations.data, deployments: deployments.data }, application.id)
    : 'Checking for active evaluations and deployments.')

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!application || blocked) return
    if (mode === 'CLOUD' && !selectedProviders.length) {
      setProviderError('Select at least one provider.')
      return
    }
    const saved = await action.run(() => api.createEvaluation({
      application_id: application.id, execution_mode: mode,
      ...(mode === 'CLOUD' ? { providers: selectedProviders } : {}),
    }))
    if (saved) navigate(`/evaluations/${saved.id}`)
    else {
      evaluations.refresh()
      deployments.refresh()
      applications.refresh()
    }
  }

  return <div className="page-stack">
    <PageHeader title="New evaluation" description="Choose local validation or cloud evaluation."
      actions={<ButtonLink to="/evaluations">Cancel</ButtonLink>} />
    <ResourceView resource={applications} label="Loading applications">{data => !data.length
      ? <Panel title="Choose an application"><EmptyState title="Register an application first"
        action={<ButtonLink to="/applications/new" variant="primary">Register application</ButtonLink>}>
        CloudFusion needs a repository and runtime configuration to accept an evaluation request.
      </EmptyState></Panel>
      : <form className="panel wizard-form short-form" onSubmit={event => void submit(event)}>
        <div className="wizard-body">
          <h2>Application & execution mode</h2>
          <div className="form-grid">
            <div className="form-wide"><SelectField label="Application" visibleLabel required disabled={action.pending} value={application?.id ?? ''}
              onChange={event => { setApplication(event.target.value); setSelected(null); setProviderError(undefined); action.clearError() }}>
              <option value="" disabled>Select a registered application</option>
              {data.map(row => <option key={row.id} value={row.id}>{row.name} · {shortId(row.id)}</option>)}
            </SelectField></div>
            <div className="form-wide"><SelectField label="Execution mode" visibleLabel disabled={action.pending} value={mode}
              onChange={event => { setMode(event.target.value as ExecutionMode); setProviderError(undefined); action.clearError() }}>
              <option value="LOCAL">Local validation</option><option value="CLOUD">Cloud evaluation</option>
            </SelectField></div>
            {mode === 'CLOUD' && application && <div className="form-wide"><ProviderFields disabled={action.pending} options={application.target_providers} value={selectedProviders}
              onChange={value => { setSelected(value); setProviderError(undefined); action.clearError() }} error={providerError} /></div>}
          </div>
          {blocked && !activityError && <InfoNotice>{blocked}</InfoNotice>}
          {Boolean(activityError) && <ErrorNotice error={activityError} retry={() => { evaluations.refresh(); deployments.refresh() }} />}
          {Boolean(action.error) && <ErrorNotice error={action.error} />}
        </div>
        <div className="wizard-footer justify-end">
          <Button type="submit" variant="primary" disabled={!application || Boolean(blocked) || action.pending}>
            <FlaskConical size={16} /> {action.pending ? 'Submitting…' : 'Request evaluation'}
          </Button>
        </div>
      </form>}</ResourceView>
  </div>
}

const pollEvaluation = (data: Evaluation) => isActiveEvaluation(data.status)

function EvaluationTimeline({ evaluation }: { evaluation: Evaluation }) {
  const outcome = !isActiveEvaluation(evaluation.status)
  return <Panel title="Execution timeline" description="Stage reported by the API. Earlier stage history is unavailable."
    action={<Status value={evaluation.status} />}>
    <ol className="timeline">
      {evaluationStages.map(stage => {
        const current = stage === evaluation.status
        return <li key={stage} aria-current={current ? 'step' : undefined}>
          <span className="timeline-node" aria-hidden="true" />
          <span>{humanize(stage)}</span>
          {current && <small>Current stage</small>}
        </li>
      })}
      <li aria-current={outcome ? 'step' : undefined}>
        <span className="timeline-node" aria-hidden="true" />
        <span>{outcome ? humanize(evaluation.status) : 'Final outcome'}</span>
        {outcome && <small>Recorded outcome</small>}
      </li>
    </ol>
  </Panel>
}

function LocalResult({ report, runs }: { report: EvaluationReport; runs: PipelineRun[] }) {
  const build = runs.find(run => run.jenkins_phase === 'BUILD')
  const deployment = runs.find(run => run.jenkins_phase === 'PREPARATION')
  const result = report.local_preparation
  return <Panel title="Local validation result" action={<Status value={report.status} />}>
    <DataList items={[
      ['Build status', build && <Status value={build.status} />],
      ['Image digest', report.image_digest],
      ['Local deployment', result ? humanize(result.status) : deployment && <Status value={deployment.status} />],
      ['Kubernetes readiness', result && humanize(result.readiness_status)],
      ['HTTP health', result && humanize(result.health_status)],
      ['Namespace', result?.namespace], ['Rollback', result && humanize(result.rollback_status)],
      ['Execution duration', duration(report.started_at, report.completed_at)],
      ['Failure stage', result?.failure_stage],
    ]} />
    {(deployment?.detail || build?.detail) && <InfoNotice>{deployment?.detail ?? build?.detail}</InfoNotice>}
  </Panel>
}

export function EvaluationDetailPage() {
  const { id = '' } = useParams()
  const loadEvaluation = useCallback((signal: AbortSignal) => api.evaluation(id, signal), [id])
  const loadReport = useCallback((signal: AbortSignal) => api.evaluationReport(id, signal), [id])
  const loadRuns = useCallback(async (signal: AbortSignal) => (await api.pipelineRuns(signal)).filter(row => row.evaluation_id === id), [id])
  const evaluation = useResource(id, loadEvaluation, { interval: 8_000, shouldPoll: pollEvaluation })
  const active = Boolean(evaluation.data && isActiveEvaluation(evaluation.data.status))
  const report = useResource(`${id}/${evaluation.data?.status ?? ''}`, loadReport, { enabled: Boolean(evaluation.data), interval: 8_000, shouldPoll: pollEvaluation })
  const runs = useResource(id, loadRuns, { enabled: Boolean(evaluation.data), interval: active ? 8_000 : undefined })
  const refresh = () => { evaluation.refresh(); report.refresh(); runs.refresh() }
  return <div className="page-stack">
    <PageHeader title={evaluation.data ? `${evaluation.data.configuration_snapshot.name} evaluation` : 'Evaluation details'}
      description="Pipeline execution and provider outcomes."
      label={<span className="font-mono">Evaluation / {shortId(id)}</span>}
      actions={<><RefreshButton refresh={refresh} pending={evaluation.pending} />
        {evaluation.data && evaluation.data.execution_mode !== 'LOCAL' && <ButtonLink to={`/reports/${id}`}>Open comparison report</ButtonLink>}</>} />
    <ResourceView resource={evaluation} label="Loading evaluation">{data => <>
      {data.status === 'PENDING' && <InfoNotice>
        This request is saved and waiting for execution.
      </InfoNotice>}
      {data.status === 'RECONCILIATION_REQUIRED' && <InfoNotice>
        Jenkins execution needs reconciliation. See the pipeline runs below for details.
      </InfoNotice>}
      {data.status === 'INFRASTRUCTURE_READY' && data.execution_mode === 'CLOUD' && <InfoNotice>
        The selected providers passed application readiness and HTTP health checks. Benchmark and cost results are pending.
      </InfoNotice>}
      <div className="two-column evaluation-layout">
        <EvaluationTimeline evaluation={data} />
        <Panel title="Evaluation record" action={<EvaluationTarget evaluation={data} />}>
          <DataList items={[
            ['Evaluation ID', data.id],
            ['Application', <Link className="text-link" to={`/applications/${data.application_id}`}>{data.configuration_snapshot.name}</Link>],
            ['Created', dateLabel(data.created_at)], ['Started', dateLabel(data.started_at)],
            [data.status === 'COMPLETED' ? 'Completed' : 'Recorded outcome', dateLabel(data.completed_at)],
            ['Duration', duration(data.started_at, data.completed_at)],
            ['Git commit', data.git_commit], ['Image digest', data.image_digest],
          ]} />
        </Panel>
      </div>
      <ResourceView resource={report} label="Loading evaluation results">{result => data.execution_mode === 'LOCAL'
        ? <LocalResult report={result} runs={runs.data ?? []} /> : <div className="two-column">
        {providers.map(provider => {
          const row = result.results.find(value => value.provider === provider)
          return <Panel title={<ProviderMark provider={provider} />} key={provider}
            action={row && <Status value={row.preparation?.status.toUpperCase() ?? row.compatibility_status} />}>
            {row ? <>
              <DataList items={[
                ['Namespace', row.preparation?.namespace],
                ['Worker architecture', row.preparation?.cpu_architecture],
                ['Readiness', row.preparation && humanize(row.preparation.readiness_status)],
                ['HTTP health', row.preparation && humanize(row.preparation.health_status)],
                ['Rollback', row.preparation && humanize(row.preparation.rollback_status)],
                ['Average response time', row.performance_metrics?.average_response_time_ms == null ? undefined : `${numberLabel(row.performance_metrics.average_response_time_ms)} ms`],
                ['p95 latency', row.performance_metrics?.p95_latency_ms == null ? undefined : `${numberLabel(row.performance_metrics.p95_latency_ms)} ms`],
                ['Result recorded', dateLabel(row.created_at)],
              ]} />
              {row.errors?.length ? <ul className="provider-errors">{row.errors.map((error, index) => <li key={index}>{error}</li>)}</ul>
                : row.compatibility_status === 'PENDING' && <p className="panel-copy">Waiting for provider measurements.</p>}
            </> : <p className="panel-copy">{data.providers.includes(provider) ? 'Provider result unavailable.' : 'Outside this evaluation’s provider scope.'}</p>}
          </Panel>
        })}
      </div>}</ResourceView>
      <Panel title="Pipeline runs"><ResourceView resource={runs}>{rows => <RunTable runs={rows} />}</ResourceView></Panel>
    </>}</ResourceView>
  </div>
}
