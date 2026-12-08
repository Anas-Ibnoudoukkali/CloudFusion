import { Link } from 'react-router'
import type { Evaluation } from '../../api/contracts'
import { ProviderList, Status, Table } from '../../components/ui/primitives'
import { dateLabel, duration, shortId } from '../../utils/format'
import { isActiveEvaluation } from '../../utils/operations'

export function EvaluationTarget({ evaluation }: { evaluation: Evaluation }) {
  if (evaluation.execution_mode === 'LOCAL') return <span>Local Kind</span>
  return <><ProviderList values={evaluation.providers} />
    {evaluation.execution_mode == null && <small className="cell-secondary">Historical</small>}</>
}

export function EvaluationTable({ rows, history = false }: { rows: Evaluation[]; history?: boolean }) {
  const headers = [...(history ? [] : ['Application']), 'Evaluation', 'Targets', 'Status', 'Created', 'Duration', 'Report']
  return <Table label={history ? 'Application evaluation history' : 'Evaluations'} headers={headers}>
    {rows.map(row => <tr key={row.id}>
      {!history && <td><Link className="table-link" to={`/applications/${row.application_id}`}>{row.configuration_snapshot.name}</Link></td>}
      <td><Link className="table-link font-mono" to={`/evaluations/${row.id}`} title={row.id}>{shortId(row.id)}</Link></td>
      <td><EvaluationTarget evaluation={row} /></td>
      <td><Status value={row.status} /></td>
      <td className="font-mono">{dateLabel(row.created_at)}</td>
      <td className="font-mono">{duration(row.started_at, row.completed_at)}</td>
      <td>{isActiveEvaluation(row.status)
        ? <span className="text-muted">{row.status === 'PENDING' ? 'Awaiting execution' : 'In progress'}</span>
        : <Link className="text-link" to={`/${row.execution_mode === 'LOCAL' ? 'evaluations' : 'reports'}/${row.id}`}>
          {row.status === 'FAILED' ? 'View outcome' : 'View results'}</Link>}
      </td>
    </tr>)}
  </Table>
}
