import { Boxes, FlaskConical, GitBranch, Pencil, Plus, Trash2 } from 'lucide-react'
import { useCallback, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { api } from '../../api/client'
import { providers, type Application, type Evaluation, type Provider } from '../../api/contracts'
import { ConfirmDialog } from '../../components/ui/ConfirmDialog'
import { SearchField, SelectField } from '../../components/ui/inputs'
import {
  Button, ButtonLink, CodeViewer, EmptyState, ErrorNotice, PageHeader, Panel, ProviderList,
  RefreshButton, ResourceView, Status, Table,
} from '../../components/ui/primitives'
import { Tabs } from '../../components/ui/Tabs'
import { useAction } from '../../hooks/useAction'
import { useResource } from '../../hooks/useResource'
import { dateLabel, repositoryName } from '../../utils/format'
import { evaluationBlock, hasActiveEvaluations, hasChangingDeployments, isActiveDeployment } from '../../utils/operations'
import { DeploymentTable } from '../deployments/DeploymentTable'
import { EvaluationTable } from '../evaluations/EvaluationTable'
import { ConfigSummary } from './ConfigSummary'

export function ApplicationsPage() {
  const applications = useResource('applications', api.applications)
  const evaluations = useResource('application-list-evaluations', api.evaluations, { interval: 15_000, shouldPoll: hasActiveEvaluations })
  const deployments = useResource('application-list-deployments', api.deployments, { interval: 15_000, shouldPoll: hasChangingDeployments })
  const [search, setSearch] = useState('')
  const [provider, setProvider] = useState<Provider | ''>('')
  const refresh = () => {
    applications.refresh()
    evaluations.refresh()
    deployments.refresh()
  }

  return <div className="page-stack">
    <PageHeader title="Applications" description="Manage the repositories and runtime configuration in this workspace."
      actions={<><RefreshButton refresh={refresh} pending={applications.pending} />
        <ButtonLink to="/applications/new" variant="primary"><Plus size={16} /> Register application</ButtonLink></>} />
    <ResourceView resource={applications} label="Loading applications">{rows => {
      const term = search.trim().toLowerCase()
      const filtered = rows.filter(row => (
        (!provider || row.target_providers.includes(provider))
        && [row.name, row.repository_url, row.branch].some(value => value.toLowerCase().includes(term))
      ))
      const latest = new Map<string, Evaluation>()
      for (const evaluation of evaluations.data ?? []) {
        if (!latest.has(evaluation.application_id)) latest.set(evaluation.application_id, evaluation)
      }

      return <Panel title="Registered applications" action={<span className="panel-count font-mono">{filtered.length} of {rows.length}</span>}>
        {(Boolean(evaluations.error) || Boolean(deployments.error)) && <ErrorNotice
          error={evaluations.error ?? deployments.error}
          stale={Boolean(evaluations.error && evaluations.data || deployments.error && deployments.data)}
          retry={refresh}
        />}
        {rows.length === 0 ? <EmptyState icon={<Boxes size={22} />} title="No applications registered"
          action={<ButtonLink to="/applications/new" variant="primary"><Plus size={16} /> Register application</ButtonLink>}>
          Register a GitHub repository to configure its first multi-cloud evaluation.
        </EmptyState> : <>
          <div className="filters">
            <SearchField label="Search applications" value={search} onChange={setSearch} />
            <SelectField label="Filter by provider" value={provider} onChange={event => setProvider(event.target.value as Provider | '')}>
              <option value="">All providers</option>
              {providers.map(value => <option key={value}>{value}</option>)}
            </SelectField>
          </div>
          {filtered.length ? <Table label="Registered applications"
            headers={['Application', 'Branch', 'Port', 'Providers', 'Latest evaluation', 'Active deployment', 'Registered', 'Actions']}>
            {filtered.map(row => {
              const evaluation = latest.get(row.id)
              const deployment = deployments.data?.find(value => value.application_id === row.id && isActiveDeployment(value.status))
              return <tr key={row.id}>
                <td><Link className="table-link" to={`/applications/${row.id}`}>{row.name}</Link>
                  <a className="cell-secondary font-mono text-link" href={row.repository_url} target="_blank" rel="noreferrer">{repositoryName(row.repository_url)}</a></td>
                <td><span className="inline-icon font-mono"><GitBranch size={14} />{row.branch}</span></td>
                <td className="font-mono">{row.port}</td><td><ProviderList values={row.target_providers} /></td>
                <td>{evaluation ? <Link to={`/evaluations/${evaluation.id}`}><Status value={evaluation.status} /></Link>
                  : <span className="text-muted">{evaluations.data ? '—' : 'Unavailable'}</span>}</td>
                <td>{deployment ? <Link to={`/deployments/${deployment.id}`}><Status value={deployment.status} /></Link>
                  : <span className="text-muted">{deployments.data ? '—' : 'Unavailable'}</span>}</td>
                <td className="font-mono">{dateLabel(row.created_at)}</td>
                <td><Link className="text-link" to={`/applications/${row.id}/edit`} aria-label={`Edit ${row.name}`}>Edit</Link></td>
              </tr>
            })}
          </Table> : <EmptyState title="No applications match your filters"
            action={<Button onClick={() => { setSearch(''); setProvider('') }}>Clear filters</Button>} />}
        </>}
      </Panel>
    }}</ResourceView>
  </div>
}

const detailsTabs = [
  { id: 'config', label: 'Configuration' },
  { id: 'evaluations', label: 'Evaluations' },
  { id: 'deployments', label: 'Deployments' },
  { id: 'yaml', label: 'YAML export' },
] as const
type DetailTab = (typeof detailsTabs)[number]['id']

function ApplicationDetails({ application }: { application: Application }) {
  const [tab, setTab] = useState<DetailTab>('config')
  const [confirm, setConfirm] = useState(false)
  const navigate = useNavigate()
  const action = useAction()
  const { id } = application
  const evaluations = useResource('application-evaluations', api.evaluations, { interval: 15_000, shouldPoll: hasActiveEvaluations })
  const deployments = useResource('application-deployments', api.deployments, { interval: 15_000, shouldPoll: hasChangingDeployments })
  const loadYaml = useCallback((signal: AbortSignal) => api.applicationConfig(id, signal), [id])
  const yaml = useResource(id, loadYaml, { enabled: tab === 'yaml' })
  const ready = evaluations.data !== undefined && deployments.data !== undefined && !evaluations.error && !deployments.error
  const evaluationReason = ready && evaluations.data && deployments.data
    ? evaluationBlock({ evaluations: evaluations.data, deployments: deployments.data }, id)
    : 'Application activity must be available to verify eligibility.'
  const hasHistory = evaluations.data?.some(row => row.application_id === id) || deployments.data?.some(row => row.application_id === id)
  const deleteReason = hasHistory ? 'Applications with evaluation or deployment history can’t be deleted.'
    : !ready ? 'Evaluation and deployment history must be available before deletion.' : null

  async function deleteApplication() {
    if (deleteReason) return
    const deleted = await action.run(async () => {
      await api.deleteApplication(id)
      return true
    })
    if (deleted) navigate('/applications')
    else {
      evaluations.refresh()
      deployments.refresh()
    }
  }

  return <>
    <PageHeader title={application.name} description={repositoryName(application.repository_url)}
      label={<span className="font-mono">Application</span>}
      actions={<><ButtonLink to={`/applications/${id}/edit`}><Pencil size={15} /> Edit configuration</ButtonLink>
        {evaluationReason ? <Button disabled title={evaluationReason}><FlaskConical size={16} /> New evaluation</Button>
          : <ButtonLink to={`/evaluations/new?application=${id}`} variant="primary"><FlaskConical size={16} /> New evaluation</ButtonLink>}</>} />
    <div className="detail-meta">
      <ProviderList values={application.target_providers} />
      <span className="inline-icon font-mono"><GitBranch size={14} /> {application.branch}</span>
      <span>Registered <time className="font-mono" dateTime={application.created_at}>{dateLabel(application.created_at)}</time></span>
      <span>Updated <time className="font-mono" dateTime={application.updated_at}>{dateLabel(application.updated_at)}</time></span>
    </div>
    <Tabs options={detailsTabs} value={tab} onChange={setTab}>
      {tab === 'config' && <div className="page-stack">
        <ConfigSummary config={application} />
        <Panel title="Delete application" description={deleteReason ?? 'Permanently remove this application and its saved configuration.'}
          action={<Button variant="danger" disabled={Boolean(deleteReason)} onClick={() => { action.clearError(); setConfirm(true) }}>
            <Trash2 size={15} /> Delete application
          </Button>}>
          {!ready && (Boolean(evaluations.error) || Boolean(deployments.error)) && <ErrorNotice
            error={evaluations.error ?? deployments.error} retry={() => { evaluations.refresh(); deployments.refresh() }} />}
        </Panel>
      </div>}
      {tab === 'evaluations' && <Panel title="Evaluation history" action={<RefreshButton refresh={evaluations.refresh} pending={evaluations.pending} />}>
        <ResourceView resource={evaluations}>{data => {
          const rows = data.filter(row => row.application_id === id)
          return rows.length ? <EvaluationTable rows={rows} history /> : <EmptyState title="No evaluations for this application" />
        }}</ResourceView>
      </Panel>}
      {tab === 'deployments' && <Panel title="Deployment history" action={<RefreshButton refresh={deployments.refresh} pending={deployments.pending} />}>
        <ResourceView resource={deployments}>{data => {
          const rows = data.filter(row => row.application_id === id)
          return rows.length ? <DeploymentTable rows={rows} history /> : <EmptyState title="No deployments for this application" />
        }}</ResourceView>
      </Panel>}
      {tab === 'yaml' && <ResourceView resource={yaml} label="Loading YAML configuration">
        {code => <CodeViewer code={code} filename="cloudfusion.yaml" />}
      </ResourceView>}
    </Tabs>
    <ConfirmDialog open={confirm} blocked={Boolean(deleteReason)} onClose={() => setConfirm(false)} onConfirm={() => void deleteApplication()}
      title="Delete application?" confirmLabel="Delete application" pending={action.pending} error={action.error} danger>
      <p><strong>{application.name}</strong> and its saved configuration will be permanently removed.</p>
    </ConfirmDialog>
  </>
}

export function ApplicationDetailPage() {
  const { id = '' } = useParams()
  const load = useCallback((signal: AbortSignal) => api.application(id, signal), [id])
  const app = useResource(id, load)
  return <div className="page-stack">
    <ResourceView resource={app} label="Loading application">{application => <ApplicationDetails key={id} application={application} />}</ResourceView>
  </div>
}
