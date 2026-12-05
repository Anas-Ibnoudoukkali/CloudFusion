import { useCallback } from 'react'
import { Link, useParams } from 'react-router'
import { api } from '../../api/client'
import type { PipelineRun } from '../../api/contracts'
import { DataList, InfoNotice, PageHeader, Panel, RefreshButton, ResourceView, Status } from '../../components/ui/primitives'
import { RunTable } from '../../components/ui/RunTable'
import { useResource } from '../../hooks/useResource'
import { dateLabel, duration, humanize, shortId } from '../../utils/format'

const isActiveRun = (run: PipelineRun) => ['PENDING', 'QUEUED', 'RUNNING'].includes(run.status)
const hasActiveRuns = (runs: PipelineRun[]) => runs.some(isActiveRun)

export function PipelineRunsPage() {
  const runs = useResource('pipeline-runs', api.pipelineRuns, { interval: 12_000, shouldPoll: hasActiveRuns })
  return <div className="page-stack">
    <PageHeader title="Pipeline runs" description="Recorded evaluation, deployment and undeployment requests."
      actions={<RefreshButton refresh={runs.refresh} pending={runs.pending} />} />
    <Panel title="Pipeline activity">
      <ResourceView resource={runs}>{data => <RunTable runs={data} />}</ResourceView>
    </Panel>
  </div>
}

export function PipelineDetailPage() {
  const { id = '' } = useParams()
  const load = useCallback((signal: AbortSignal) => api.pipelineRun(id, signal), [id])
  const run = useResource(id, load, { interval: 10_000, shouldPoll: isActiveRun })
  return <div className="page-stack">
    <PageHeader title={run.data ? `${humanize(run.data.pipeline_type)} pipeline` : 'Pipeline run'}
      label={<span className="font-mono">{shortId(id)}</span>}
      actions={<RefreshButton refresh={run.refresh} pending={run.pending} />} />
    <ResourceView resource={run}>{data => <>
      {data.status === 'PENDING' && data.jenkins_build_number === null && <InfoNotice>
        This request is waiting for execution. Jenkins integration is planned for a later phase.
      </InfoNotice>}
      <Panel title="Execution details" action={<Status value={data.status} />}>
        <DataList items={[
          ['Run ID', data.id], ['Jenkins build', data.jenkins_build_number == null ? '—' : `#${data.jenkins_build_number}`],
          ['Created', dateLabel(data.created_at)], ['Started', dateLabel(data.started_at)],
          ['Completed', dateLabel(data.completed_at)], ['Duration', duration(data.started_at, data.completed_at)],
          ['Git commit', data.git_commit], ['Image digest', data.image_digest],
          data.evaluation_id
            ? ['Evaluation', <Link className="text-link" to={`/evaluations/${data.evaluation_id}`}>{shortId(data.evaluation_id)}</Link>]
            : ['Deployment', data.deployment_id && <Link className="text-link" to={`/deployments/${data.deployment_id}`}>{shortId(data.deployment_id)}</Link>],
        ]} />
      </Panel>
    </>}</ResourceView>
  </div>
}
