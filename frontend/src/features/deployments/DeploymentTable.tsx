import { Link } from 'react-router'
import type { Deployment } from '../../api/contracts'
import { ProviderMark, Status, Table } from '../../components/ui/primitives'
import { dateLabel, safeHttpUrl, shortId } from '../../utils/format'

export function DeploymentTable({ rows, names, history = false }:
  { rows: Deployment[]; names?: Map<string, string>; history?: boolean }) {
  const headers = [...(history ? [] : ['Application']), 'Deployment', 'Provider', 'Status', 'Image digest', 'Endpoint', 'Created', 'Updated']
  return <Table label={history ? 'Deployment history' : 'Deployments'} headers={headers}>
    {rows.map(row => {
      const endpoint = row.endpoint_url && row.status === 'DEPLOYED' ? safeHttpUrl(row.endpoint_url) : undefined
      return <tr key={row.id}>
        {!history && <td><Link className="table-link" to={`/applications/${row.application_id}`}>{names?.get(row.application_id) ?? shortId(row.application_id)}</Link></td>}
        <td><Link className="table-link font-mono" to={`/deployments/${row.id}`} title={row.id}>{shortId(row.id)}</Link></td>
        <td><ProviderMark provider={row.provider} /></td>
        <td><Status value={row.status} /></td>
        <td className="font-mono"><span title={row.image_digest}>{row.image_digest.slice(0, 19)}…</span></td>
        <td>{endpoint ? <a className="text-link" href={endpoint} target="_blank" rel="noreferrer">Open endpoint</a> : <span className="text-muted">—</span>}</td>
        <td className="font-mono">{dateLabel(row.created_at)}</td><td className="font-mono">{dateLabel(row.updated_at)}</td>
      </tr>
    })}
  </Table>
}
