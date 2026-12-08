import { AlertCircle, Check, Clipboard, Info, RotateCw } from 'lucide-react'
import { useId, useState, type ButtonHTMLAttributes, type ReactNode } from 'react'
import { Link } from 'react-router'
import type { Provider } from '../../api/contracts'
import { errorMessage } from '../../api/client'
import { humanize } from '../../utils/format'

type Variant = 'primary' | 'secondary' | 'quiet' | 'danger'

export function Button({ variant = 'secondary', className = '', type = 'button', ...props }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return <button type={type} className={`button button-${variant} ${className}`} {...props} />
}

export function ButtonLink({ to, children, variant = 'secondary' }:
  { to: string; children: ReactNode; variant?: Variant }) {
  return <Link className={`button button-${variant}`} to={to}>{children}</Link>
}

export function RefreshButton({ refresh, pending = false }: { refresh: () => void; pending?: boolean }) {
  return <Button onClick={refresh} disabled={pending}><RotateCw size={15} /> Refresh</Button>
}

export function PageHeader({ title, description, actions, label }:
  { title: string; description?: string; actions?: ReactNode; label?: ReactNode }) {
  return <div className="page-heading">
    <div>
      {label && <div className="page-label">{label}</div>}
      <h1>{title}</h1>
      {description && <p>{description}</p>}
    </div>
    {actions && <div className="actions">{actions}</div>}
  </div>
}

export function Panel({ title, description, action, children, className = '' }:
  { title: ReactNode; description?: string; action?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`panel ${className}`}>
    <div className="panel-heading">
      <div><h2>{title}</h2>{description && <p>{description}</p>}</div>
      {action}
    </div>
    {children}
  </section>
}

const statusTones: Record<string, string> = {
  COMPLETED: 'success', PASSED: 'success', DEPLOYED: 'success', UNDEPLOYED: 'neutral',
  FAILED: 'error', PARTIAL: 'warning', UNDEPLOYMENT_REQUESTED: 'warning',
  CANCELLED: 'neutral', PENDING: 'warning',
  INFRASTRUCTURE_READY: 'success', LOCAL_VALIDATED: 'success', SUCCEEDED: 'success', ABORTED: 'warning', TIMED_OUT: 'error',
  RECONCILIATION_REQUIRED: 'warning', NOT_RUN: 'neutral',
}

export function Status({ value }: { value: string }) {
  return <span className={`status status-${statusTones[value] ?? 'active'}`}>
    <span aria-hidden="true" />{humanize(value)}
  </span>
}

export function ProviderMark({ provider }: { provider: Provider }) {
  return <span className={`provider provider-${provider.toLowerCase()}`}>
    <span aria-hidden="true" />{provider}
  </span>
}

export function ProviderList({ values }: { values: Provider[] }) {
  return <span className="provider-list">{values.map(provider => <ProviderMark key={provider} provider={provider} />)}</span>
}

export function Metric({ icon, label, value, detail }:
  { icon: ReactNode; label: string; value: ReactNode; detail: ReactNode }) {
  return <div className="metric">
    <div className="metric-label"><span className="metric-icon">{icon}</span>{label}</div>
    <strong>{value}</strong><div className="metric-detail">{detail}</div>
  </div>
}

export function EmptyState({ icon, title, children, action }:
  { icon?: ReactNode; title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="empty-state">
    {icon && <div className="empty-icon">{icon}</div>}
    <strong>{title}</strong>
    {children && <p>{children}</p>}
    {action && <div className="empty-action">{action}</div>}
  </div>
}

export function ErrorNotice({ error, retry, stale = false }:
  { error: unknown; retry?: () => void; stale?: boolean }) {
  return <div className="notice notice-error" role="alert">
    <AlertCircle size={17} aria-hidden="true" />
    <div>{stale && <strong>Refresh failed. Showing the last available data.</strong>}{errorMessage(error)}</div>
    {retry && <Button variant="quiet" onClick={retry}>Retry</Button>}
  </div>
}

export function InfoNotice({ children }: { children: ReactNode }) {
  return <div className="notice"><Info size={16} aria-hidden="true" /><div>{children}</div></div>
}

export function Skeleton({ label = 'Loading data', rows = 3 }: { label?: string; rows?: number }) {
  return <div className="skeleton" role="status" aria-label={label}>
    {Array.from({ length: rows }, (_, index) => <span key={index} aria-hidden="true" />)}
  </div>
}

export function ResourceView<T>({ resource, label, children }: {
  resource: { data?: T; error?: unknown; loading: boolean; refresh: () => void }
  label?: string
  children: (data: T) => ReactNode
}) {
  if (resource.loading) return <Skeleton label={label} />
  return <>
    {Boolean(resource.error) && <ErrorNotice error={resource.error} retry={resource.refresh} stale={resource.data !== undefined} />}
    {resource.data !== undefined && children(resource.data)}
  </>
}

export function Table({ label, headers, children, compact = false }:
  { label: string; headers: string[]; children: ReactNode; compact?: boolean }) {
  return <div className={`table-scroll ${compact ? 'table-compact' : ''}`} tabIndex={0} role="region" aria-label={`${label} table`}>
    <table aria-label={label}>
      <thead><tr>{headers.map(header => <th key={header} scope="col">{header}</th>)}</tr></thead>
      <tbody>{children}</tbody>
    </table>
  </div>
}

export function DataList({ items }: { items: readonly (readonly [string, ReactNode])[] }) {
  return <dl className="data-list">
    {items.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value ?? '—'}</dd></div>)}
  </dl>
}

export function Hint({ label, children }: { label: string; children: ReactNode }) {
  const id = useId()
  return <span className="hint">
    <button type="button" aria-label={label} aria-describedby={id}><Info size={15} /></button>
    <span role="tooltip" id={id}>{children}</span>
  </span>
}

export function CopyButton({ value, label = 'Copy' }: { value: string; label?: string }) {
  const [status, setStatus] = useState<'idle' | 'copied' | 'failed'>('idle')

  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setStatus('copied')
    } catch {
      setStatus('failed')
    }
  }

  return <span className="copy-control">
    <Button onClick={() => void copy()} variant="quiet">
      {status === 'copied' ? <Check size={14} /> : <Clipboard size={14} />} {label}
    </Button>
    <span aria-live="polite" className={status === 'failed' ? 'text-error' : 'sr-only'}>
      {status === 'copied' ? 'Copied to clipboard.' : status === 'failed' ? 'Clipboard unavailable.' : ''}
    </span>
  </span>
}

export function CodeViewer({ code, filename }: { code: string; filename: string }) {
  return <div className="code-viewer">
    <div className="code-heading"><span>{filename}</span><CopyButton value={code} label="Copy YAML" /></div>
    <pre tabIndex={0} aria-label={filename}><code>{code.split('\n').map((line, index) => {
      const field = /^(\s*)([\w.-]+)(:)(.*)$/.exec(line)
      return <span className="code-line" key={index}>
        {field ? <>{field[1]}<span className="code-key">{field[2]}</span>{field[3]}<span className="code-value">{field[4]}</span></> : line}
        {'\n'}
      </span>
    })}</code></pre>
  </div>
}
