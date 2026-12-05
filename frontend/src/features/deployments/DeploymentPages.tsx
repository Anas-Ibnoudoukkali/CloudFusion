import { CloudUpload } from 'lucide-react'
import { useCallback, useState } from 'react'
import { Link, useParams } from 'react-router'
import { api } from '../../api/client'
import { deploymentStatuses, providers, type Deployment, type DeploymentStatus, type Provider } from '../../api/contracts'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { SearchField, SelectField } from '../../components/ui/inputs'
import {
  Button, ButtonLink, CopyButton, DataList, EmptyState, ErrorNotice, InfoNotice, PageHeader,
  Panel, ProviderMark, RefreshButton, ResourceView, Status,
} from '../../components/ui/primitives'
import { RunTable } from '../../components/ui/RunTable'
import { useAction } from '../../hooks/useAction'
import { useResource } from '../../hooks/useResource'
import { dateLabel, humanize, safeHttpUrl, shortId } from '../../utils/format'
import { hasChangingDeployments, isActiveDeployment, undeploymentBlock } from '../../utils/operations'
import { DeploymentTable } from './DeploymentTable'

export function DeploymentsPage() {
  const deployments = useResource('deployments', api.deployments, { interval: 12_000, shouldPoll: hasChangingDeployments })
  const applications = useResource('deployment-applications', api.applications)
  const [search, setSearch] = useState('')
  const [provider, setProvider] = useState<Provider | ''>('')
  const [status, setStatus] = useState<DeploymentStatus | ''>('')
  const refresh = () => { deployments.refresh(); applications.refresh() }
  const names = new Map(applications.data?.map(row => [row.id, row.name]))

  return <div className="page-stack">
    <PageHeader title="Deployments" description="Inspect deployment and undeployment requests and their recorded lifecycle."
      actions={<><RefreshButton refresh={refresh} pending={deployments.pending} /><ButtonLink to="/reports">Compare reports</ButtonLink></>} />
    <ResourceView resource={deployments} label="Loading deployments">{data => {
      const query = search.trim().toLowerCase()
      const rows = data.filter(row => (!provider || row.provider === provider) && (!status || row.status === status)
        && [row.id, row.application_id, names.get(row.application_id), row.image_digest].some(value => value?.toLowerCase().includes(query)))
      return <Panel title="Deployment history" action={<span className="panel-count font-mono">{rows.length} of {data.length}</span>}>
        {Boolean(applications.error) && <ErrorNotice error={applications.error} retry={applications.refresh} stale={Boolean(applications.data)} />}
        {!data.length ? <EmptyState icon={<CloudUpload size={22} />} title="No deployment requests"
          action={<ButtonLink to="/reports" variant="primary">View comparison reports</ButtonLink>}>
          Choose a provider from an eligible evaluation report to request a deployment.
        </EmptyState> : <>
          <div className="filters">
            <SearchField label="Search application or deployment" value={search} onChange={setSearch} />
            <SelectField label="Filter by provider" value={provider} onChange={event => setProvider(event.target.value as Provider | '')}>
              <option value="">All providers</option>
              {providers.map(value => <option key={value}>{value}</option>)}
            </SelectField>
            <SelectField label="Filter by status" value={status} onChange={event => setStatus(event.target.value as DeploymentStatus | '')}>
              <option value="">All statuses</option>
              {deploymentStatuses.map(value => <option value={value} key={value}>{humanize(value)}</option>)}
            </SelectField>
          </div>
          {rows.length ? <DeploymentTable rows={rows} names={names} /> : <EmptyState title="No deployments match your filters"
            action={<Button onClick={() => { setSearch(''); setProvider(''); setStatus('') }}>Clear filters</Button>} />}
        </>}
      </Panel>
    }}</ResourceView>
  </div>
}

const changingDeployment = (row: Deployment) => isActiveDeployment(row.status) && row.status !== 'DEPLOYED'
const statusContext: Partial<Record<DeploymentStatus, string>> = {
  PENDING: 'The deployment request is saved and waiting for pipeline execution. The application will start after a successful execution.',
  DEPLOYING: 'The pipeline reports deployment in progress. A running endpoint has yet to be confirmed.',
  UNDEPLOYMENT_REQUESTED: 'The undeployment request is saved and waiting for pipeline execution. Infrastructure removal has yet to be confirmed.',
  UNDEPLOYING: 'The pipeline reports infrastructure removal in progress.',
  UNDEPLOYED: 'The API records this deployment as undeployed.',
  FAILED: 'The API records this deployment as failed. Check the recorded pipeline runs for execution details.',
}

function DeploymentDetails({ deployment, refresh, pending, stale }: {
  deployment: Deployment; refresh: () => void; pending: boolean; stale: boolean
}) {
  const { id, application_id: applicationId } = deployment
  const loadApplication = useCallback((signal: AbortSignal) => api.application(applicationId, signal), [applicationId])
  const loadRuns = useCallback(async (signal: AbortSignal) => (await api.pipelineRuns(signal)).filter(run => run.deployment_id === id), [id])
  const loadHistory = useCallback(async (signal: AbortSignal) => (await api.deployments(signal)).filter(row => (
    row.application_id === applicationId && row.id !== id
  )), [applicationId, id])
  const application = useResource(applicationId, loadApplication)
  const runs = useResource(id, loadRuns, { interval: changingDeployment(deployment) ? 10_000 : undefined })
  const history = useResource(id, loadHistory)
  const evaluations = useResource('undeployment-evaluations', api.evaluations, {
    enabled: ['PENDING', 'DEPLOYING', 'DEPLOYED'].includes(deployment.status), interval: 12_000,
  })
  const [confirm, setConfirm] = useState(false)
  const action = useAction()
  const blocked = stale ? 'Refresh the deployment record to verify eligibility.'
    : undeploymentBlock(deployment, evaluations.error ? undefined : evaluations.data)
  const endpoint = deployment.endpoint_url
  const liveLink = deployment.status === 'DEPLOYED' && endpoint && safeHttpUrl(endpoint)

  function refreshAll() {
    refresh()
    runs.refresh()
    history.refresh()
    evaluations.refresh()
    application.refresh()
  }

  async function undeploy() {
    if (blocked) return
    const response = await action.run(() => api.requestUndeployment(id))
    if (response) setConfirm(false)
    refreshAll()
  }

  return <>
    <PageHeader title={application.data ? `${application.data.name} deployment` : 'Deployment details'}
      description="Deployment record, image, endpoint and pipeline execution."
      label={<span className="font-mono">Deployment / {shortId(id)}</span>}
      actions={<><RefreshButton refresh={refreshAll} pending={pending} />
        <ButtonLink to={`/reports/${deployment.evaluation_id}`}>Open evaluation report</ButtonLink></>} />
    {statusContext[deployment.status] && <InfoNotice>{statusContext[deployment.status]}</InfoNotice>}
    <div className="two-column">
      <Panel title="Deployment record" action={<Status value={deployment.status} />}>
        <DataList items={[
          ['Application', <Link className="text-link" to={`/applications/${applicationId}`}>{application.data?.name ?? shortId(applicationId)}</Link>],
          ['Deployment ID', id], ['Provider', <ProviderMark provider={deployment.provider} />],
          ['Created', dateLabel(deployment.created_at)], ['Updated', dateLabel(deployment.updated_at)],
        ]} />
        {Boolean(application.error) && <ErrorNotice error={application.error} retry={application.refresh} stale={Boolean(application.data)} />}
      </Panel>
      <Panel title="Image & endpoint">
        <DataList items={[
          ['Image digest', <div className="artifact-value"><code>{deployment.image_digest}</code>
            <CopyButton value={deployment.image_digest} label="Copy image digest" /></div>],
          ['Application endpoint', endpoint ? <div className="artifact-value">
            {liveLink ? <a className="text-link" href={liveLink} target="_blank" rel="noreferrer">{endpoint}</a> : <code>{endpoint}</code>}
            <CopyButton value={endpoint} label="Copy endpoint" />
            {deployment.status !== 'DEPLOYED' && <small className="text-muted">Last recorded endpoint</small>}
          </div> : 'No endpoint recorded'],
        ]} />
      </Panel>
    </div>
    <Panel title="Pipeline runs">
      <ResourceView resource={runs} label="Loading deployment pipelines">{rows => <RunTable runs={rows} />}</ResourceView>
    </Panel>
    <Panel title="Other deployments for this application">
      <ResourceView resource={history}>{rows => rows.length ? <DeploymentTable rows={rows} history />
        : <EmptyState title="No other deployment records" />}</ResourceView>
    </Panel>
    <Panel title="Undeploy application" description={blocked ?? 'Submit a request to remove this deployment from its cloud provider.'}
      action={<Button variant="danger" disabled={Boolean(blocked) || action.pending} onClick={() => { action.clearError(); setConfirm(true) }}>
        Request undeployment
      </Button>}>
      {Boolean(evaluations.error) && <ErrorNotice error={evaluations.error} retry={evaluations.refresh} />}
    </Panel>
    <ConfirmDialog open={confirm} title="Request undeployment?" confirmLabel="Request undeployment" danger
      pending={action.pending} error={action.error} blocked={Boolean(blocked)}
      onClose={() => setConfirm(false)} onConfirm={() => void undeploy()}>
      <p>Submit an undeployment request for <strong>{application.data?.name ?? shortId(applicationId)}</strong> on <strong>{deployment.provider}</strong>.</p>
      <p>{blocked ?? 'CloudFusion records the request and waits for the pipeline to remove any provisioned resources.'}</p>
    </ConfirmDialog>
  </>
}

export function DeploymentDetailPage() {
  const { id = '' } = useParams()
  const load = useCallback((signal: AbortSignal) => api.deployment(id, signal), [id])
  const deployment = useResource(id, load, { interval: 8_000, shouldPoll: changingDeployment })
  return <div className="page-stack">
    {!deployment.data && <PageHeader title="Deployment details" />}
    <ResourceView resource={deployment} label="Loading deployment details">{data => (
      <DeploymentDetails key={id} deployment={data} refresh={deployment.refresh} pending={deployment.pending} stale={Boolean(deployment.error)} />
    )}</ResourceView>
  </div>
}
