import { Boxes, CloudUpload, FlaskConical, Plus, Radio } from 'lucide-react'
import { Link } from 'react-router'
import { api } from '../../api/client'
import { activeDeploymentStatuses, providers } from '../../api/contracts'
import { useResource } from '../../hooks/useResource'
import { dateLabel, shortId } from '../../utils/format'
import { isActiveDeployment } from '../../utils/operations'
import {
  ButtonLink, EmptyState, Metric, PageHeader, Panel, ProviderMark, RefreshButton,
  ResourceView, Status, Table,
} from '../../components/ui/primitives'
import { RunTable } from '../../components/ui/RunTable'
import { EvaluationTarget } from '../evaluations/EvaluationTable'
import { Topology } from './Topology'

export function DashboardPage() {
  const dashboard = useResource('dashboard', api.dashboard, { interval: 20_000 })
  const evaluations = useResource('dashboard-evaluations', api.evaluations, { interval: 20_000 })
  const deployments = useResource('dashboard-deployments', api.deployments, { interval: 20_000 })
  const runs = useResource('dashboard-runs', api.pipelineRuns, { interval: 20_000 })
  const refresh = () => {
    dashboard.refresh()
    evaluations.refresh()
    deployments.refresh()
    runs.refresh()
  }

  return <div className="page-stack">
    <PageHeader title="Overview" description="Application, evaluation and deployment activity across your clouds."
      actions={<><RefreshButton refresh={refresh} pending={dashboard.pending} />
        <ButtonLink to="/applications/new"><Plus size={16} /> Register application</ButtonLink>
        <ButtonLink to="/evaluations/new" variant="primary"><FlaskConical size={16} /> New evaluation</ButtonLink></>} />
    <ResourceView resource={dashboard} label="Loading workspace counts">{data => {
      const { applications, evaluations, deployments } = data
      const active = activeDeploymentStatuses.reduce((count, status) => count + (deployments.by_status[status] ?? 0), 0)
      return <section className="metric-strip" aria-label="Workspace counts">
        <Metric icon={<Boxes size={17} />} label="Applications" value={applications.total}
          detail={<Link to="/applications">View registered applications</Link>} />
        <Metric icon={<FlaskConical size={17} />} label="Evaluations" value={evaluations.total}
          detail={<><span className="text-success">{evaluations.by_status.COMPLETED ?? 0} completed</span>
            <span aria-hidden="true"> / </span><span className="text-error">{evaluations.by_status.FAILED ?? 0} failed</span></>} />
        <Metric icon={<CloudUpload size={17} />} label="Active deployments" value={active}
          detail={`${deployments.by_status.DEPLOYED ?? 0} deployed · ${active - (deployments.by_status.DEPLOYED ?? 0)} in transition`} />
        <Metric icon={<Radio size={17} />} label="Pending evaluations" value={evaluations.by_status.PENDING ?? 0}
          detail={`${evaluations.by_status.PARTIAL ?? 0} partial outcomes`} />
      </section>
    }}</ResourceView>
    <div className="dashboard-middle">
      <Topology />
      <Panel title="Provider footprint" description="Distribution of active deployment records" className="footprint-panel">
        <ResourceView resource={deployments} label="Loading provider footprint">{data => {
          const active = data.filter(row => isActiveDeployment(row.status))
          return <div className="footprint">
            <div className="footprint-track" role="img" aria-label={providers.map(provider => (
              `${provider} ${active.filter(row => row.provider === provider).length}`
            )).join(', ')}>
              {providers.map(provider => {
                const count = active.filter(row => row.provider === provider).length
                return count > 0 && <span key={provider} className={`footprint-${provider.toLowerCase()}`} style={{ flex: count }} />
              })}
            </div>
            {providers.map(provider => {
              const count = active.filter(row => row.provider === provider).length
              const running = active.filter(row => row.provider === provider && row.status === 'DEPLOYED').length
              return <div className="footprint-row" key={provider}><ProviderMark provider={provider} />
                <span className="footprint-live">{running} deployed</span><strong>{count}</strong></div>
            })}
            {!active.length && <p className="footprint-empty">No active deployment records.</p>}
          </div>
        }}</ResourceView>
      </Panel>
    </div>
    <div className="dashboard-activity">
      <Panel title="Recent evaluations" action={<Link className="text-link" to="/evaluations">View evaluations</Link>}>
        <ResourceView resource={evaluations} label="Loading recent evaluations">{rows => rows.length ?
          <Table label="Recent evaluations" headers={['Application', 'Targets', 'Status', 'Created']} compact>
            {rows.slice(0, 5).map(row => <tr key={row.id}>
              <td><Link className="table-link" to={`/evaluations/${row.id}`}>{row.configuration_snapshot.name}</Link>
                <small className="cell-secondary font-mono">{shortId(row.id)}</small></td>
              <td><EvaluationTarget evaluation={row} /></td><td><Status value={row.status} /></td>
              <td className="font-mono">{dateLabel(row.created_at)}</td>
            </tr>)}
          </Table>
          : <EmptyState icon={<FlaskConical size={20} />} title="No evaluations yet">
            Submit an evaluation for a registered application to start tracking its pipeline.
          </EmptyState>}</ResourceView>
      </Panel>
      <Panel title="Pipeline activity" action={<Link className="text-link" to="/pipeline-runs">View pipeline runs</Link>}>
        <ResourceView resource={runs} label="Loading pipeline activity">{rows => <RunTable runs={rows.slice(0, 5)} compact />}</ResourceView>
      </Panel>
    </div>
  </div>
}
