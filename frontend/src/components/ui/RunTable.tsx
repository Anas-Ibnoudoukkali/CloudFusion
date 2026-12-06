import { Workflow } from 'lucide-react'
import { Link } from 'react-router'
import type { PipelineRun } from '../../api/contracts'
import { dateLabel, humanize, shortId } from '../../utils/format'
import { EmptyState, Status, Table } from './primitives'

export function RunTable({ runs, compact = false }: { runs: PipelineRun[]; compact?: boolean }) {
  if (!runs.length) return <EmptyState icon={<Workflow size={20} />} title="No pipeline activity">
    Pipeline requests appear here when an evaluation, deployment or undeployment is submitted.
  </EmptyState>
  return <Table label="Pipeline runs" headers={compact ? ['Run', 'Status', 'Created'] : ['Run', 'Type', 'Status', 'Jenkins build', 'Created']} compact={compact}>
    {runs.map(run => <tr key={run.id}>
      <td>
        <Link className="table-link" to={`/pipeline-runs/${run.id}`}>{compact ? humanize(run.jenkins_phase ?? run.pipeline_type) : shortId(run.id)}</Link>
        {compact && <small className="cell-secondary font-mono">{shortId(run.id)}</small>}
      </td>
      {!compact && <td>{humanize(run.jenkins_phase ?? run.pipeline_type)}</td>}
      <td><Status value={run.status} />{run.detail && !compact && <small className="cell-secondary">{run.detail}</small>}</td>
      {!compact && <td className="font-mono">{run.jenkins_build_number == null ? '—' : `#${run.jenkins_build_number}`}</td>}
      <td className="font-mono tabular-nums">{dateLabel(run.created_at)}</td>
    </tr>)}
  </Table>
}
