import { ChartNoAxesCombined, CloudUpload } from 'lucide-react'
import { lazy, Suspense, useCallback, useId, useState, type FormEvent } from 'react'
import { Link, Navigate, useNavigate, useParams } from 'react-router'
import { api } from '../../api/client'
import { providers, type EvaluationReport, type Provider } from '../../api/contracts'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import {
  Button, ButtonLink, DataList, EmptyState, ErrorNotice, InfoNotice, PageHeader, Panel, ProviderList,
  ProviderMark, RefreshButton, ResourceView, Skeleton, Status, Table,
} from '../../components/ui/primitives'
import { useAction } from '../../hooks/useAction'
import { useResource } from '../../hooks/useResource'
import { dateLabel, shortId } from '../../utils/format'
import { deploymentBlock, hasActiveEvaluations, isActiveEvaluation } from '../../utils/operations'

const Benchmark = lazy(() => import('./Benchmark'))

export function ReportsPage() {
  const evaluations = useResource('reports', api.evaluations, { interval: 12_000, shouldPoll: hasActiveEvaluations })
  return <div className="page-stack">
    <PageHeader title="Comparison reports" description="Inspect provider compatibility, performance, resource use and estimated infrastructure costs."
      actions={<RefreshButton refresh={evaluations.refresh} pending={evaluations.pending} />} />
    <Panel title="Evaluation reports">
      <ResourceView resource={evaluations} label="Loading report index">{data => {
        const rows = data.filter(row => row.execution_mode !== 'LOCAL')
        return !rows.length
        ? <EmptyState icon={<ChartNoAxesCombined size={22} />} title="No reports yet"
          action={<ButtonLink to="/evaluations">View evaluations</ButtonLink>}>
          Provider results appear in comparison reports as evaluations produce measurements.
        </EmptyState>
        : <Table label="Evaluation reports" headers={['Application', 'Evaluation', 'Providers', 'Outcome', 'Created', 'Report']}>
          {rows.map(row => <tr key={row.id}>
            <td><Link className="table-link" to={`/applications/${row.application_id}`}>{row.configuration_snapshot.name}</Link></td>
            <td><Link className="table-link font-mono" to={`/evaluations/${row.id}`} title={row.id}>{shortId(row.id)}</Link></td>
            <td><ProviderList values={row.providers} />{row.execution_mode == null && <small className="cell-secondary">Historical</small>}</td><td><Status value={row.status} /></td>
            <td className="font-mono">{dateLabel(row.created_at)}</td>
            <td><Link className="text-link" to={`/reports/${row.id}`}>Open report</Link></td>
          </tr>)}
        </Table>
      }}</ResourceView>
    </Panel>
  </div>
}

function ProviderSelection({ report, stale }: { report: EvaluationReport; stale: boolean }) {
  const optionId = useId()
  const [provider, setProvider] = useState<Provider>()
  const [confirm, setConfirm] = useState(false)
  const action = useAction()
  const navigate = useNavigate()
  const final = report.status === 'COMPLETED' || report.status === 'PARTIAL'
  const evaluations = useResource('report-evaluations', api.evaluations, { enabled: final, interval: 12_000 })
  const deployments = useResource('report-deployments', api.deployments, { enabled: final, interval: 12_000 })
  const activityError = evaluations.error ?? deployments.error
  const activity = evaluations.data && deployments.data && !activityError
    ? { evaluations: evaluations.data, deployments: deployments.data } : undefined
  const reasonFor = (value: Provider) => stale ? 'Refresh this comparison report to verify eligibility.'
    : deploymentBlock(report, value, activity)
  const selectedReason = provider ? reasonFor(provider) : null

  function review(event: FormEvent) {
    event.preventDefault()
    if (provider && !selectedReason) {
      action.clearError()
      setConfirm(true)
    }
  }

  async function deploy() {
    if (!provider || selectedReason) return
    const saved = await action.run(() => api.createDeployment({
      application_id: report.application_id, evaluation_id: report.id, provider,
    }))
    if (saved) navigate(`/deployments/${saved.id}`)
    else {
      evaluations.refresh()
      deployments.refresh()
    }
  }

  return <Panel title="Deploy an evaluated image" description="Choose a provider that passed the mandatory checks.">
    <form className="selection-form" onSubmit={review}>
      {Boolean(activityError) && <ErrorNotice error={activityError} retry={() => { evaluations.refresh(); deployments.refresh() }} />}
      <fieldset className="deployment-options">
        <legend className="sr-only">Deployment provider</legend>
        {providers.map(value => {
          const eligibility = reasonFor(value)
          return <label className="deployment-option" key={value}>
            <input type="radio" name="deployment-provider" value={value} aria-label={value} aria-describedby={`${optionId}-${value}`}
              disabled={Boolean(eligibility)} checked={provider === value}
              onChange={() => setProvider(value)} />
            <span><ProviderMark provider={value} /><small id={`${optionId}-${value}`}>{eligibility ?? 'Eligible for deployment'}</small></span>
          </label>
        })}
      </fieldset>
      <div className="actions"><Button type="submit" variant="primary" disabled={!provider || Boolean(selectedReason) || action.pending}>
        <CloudUpload size={16} /> Request deployment
      </Button></div>
    </form>
    <ConfirmDialog open={confirm} title="Request deployment?" confirmLabel="Request deployment"
      pending={action.pending} error={action.error} blocked={Boolean(selectedReason)}
      onClose={() => setConfirm(false)} onConfirm={() => void deploy()}>
      <p>Submit a deployment request for <strong>{report.configuration_snapshot.name}</strong> on <strong>{provider}</strong>.</p>
      {report.image_digest && <p className="font-mono break-all">{report.image_digest}</p>}
      <p>{selectedReason ?? 'The deployment will remain pending until executed by the pipeline.'}</p>
    </ConfirmDialog>
  </Panel>
}

const pollReport = (report: EvaluationReport) => isActiveEvaluation(report.status)

export function ReportDetailPage() {
  const { id = '' } = useParams()
  const load = useCallback((signal: AbortSignal) => api.evaluationReport(id, signal), [id])
  const report = useResource(id, load, { interval: 10_000, shouldPoll: pollReport })
  if (report.data?.execution_mode === 'LOCAL') return <Navigate replace to={`/evaluations/${id}`} />
  return <div className="page-stack report-page">
    <PageHeader title={report.data ? `${report.data.configuration_snapshot.name} comparison` : 'Comparison report'}
      label={<span className="font-mono">Benchmark / {shortId(id)}</span>}
      description="Evaluation measurements and estimated infrastructure costs."
      actions={<><RefreshButton refresh={report.refresh} pending={report.pending} />
        <ButtonLink to={`/evaluations/${id}`}>Open evaluation</ButtonLink></>} />
    <ResourceView resource={report} label="Loading comparison report">{data => <>
      <section className="panel report-summary" aria-label="Evaluation details">
        <DataList items={[
          ['Evaluation ID', data.id], ['Evaluated application', data.configuration_snapshot.name],
          ['Requested', dateLabel(data.created_at)], ['Completed', dateLabel(data.completed_at)],
          ['Git commit', data.git_commit], ['Image digest', data.image_digest],
          ['Providers', <ProviderList values={data.providers} />], ['Outcome', <Status value={data.status} />],
        ]} />
      </section>
      {data.execution_mode == null && <InfoNotice>This historical comparison predates explicit cloud target verification.</InfoNotice>}
      {data.status === 'PENDING' && <InfoNotice>The request is waiting for Jenkins execution. Measurements will appear when the pipeline records them.</InfoNotice>}
      {data.status === 'FAILED' && <InfoNotice>The evaluation failed. The report includes any measurements and errors the API recorded.</InfoNotice>}
      {data.status === 'PARTIAL' && <InfoNotice>The evaluation completed with a partial outcome. Review each provider’s checks and available measurements.</InfoNotice>}
      <Suspense fallback={<Skeleton label="Loading benchmark measurements" />}><Benchmark report={data} /></Suspense>
      <ProviderSelection key={id} report={data} stale={Boolean(report.error)} />
    </>}</ResourceView>
  </div>
}
