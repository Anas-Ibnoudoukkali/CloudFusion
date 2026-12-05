import {
  Boxes, ChevronRight, CloudUpload, FlaskConical, LayoutDashboard, Menu, PanelLeftClose,
  PanelLeftOpen, ScanLine, X,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router'
import { api } from '../../api/client'
import { useResource } from '../../hooks/useResource'
import { shortId } from '../../utils/format'

const nav = [
  { to: '/', label: 'Overview', icon: LayoutDashboard },
  { to: '/applications', label: 'Applications', icon: Boxes },
  { to: '/evaluations', label: 'Evaluations', icon: FlaskConical },
  { to: '/reports', label: 'Reports', icon: ScanLine },
  { to: '/deployments', label: 'Deployments', icon: CloudUpload },
]

function useConnectivity() {
  const service = useResource('api-health', api.health, { interval: 30_000 })
  const database = useResource('database-health', api.databaseHealth, { interval: 30_000 })
  const apiFailed = Boolean(service.error || (service.data && service.data.status !== 'ok'))
  const databaseFailed = Boolean(database.error || (database.data && database.data.status !== 'ok'))
  const tone = apiFailed || databaseFailed ? 'offline'
    : service.data && database.data ? 'connected' : 'checking'
  const serviceLabel = apiFailed ? 'API unavailable' : service.data ? 'API reachable' : 'Checking API'
  const databaseLabel = databaseFailed ? 'Database unavailable' : database.data ? 'Database reachable' : 'Checking database'
  const shortLabel = apiFailed ? serviceLabel : databaseFailed ? databaseLabel
    : tone === 'connected' ? 'Connected' : 'Checking connection'
  return { tone, serviceLabel, databaseLabel, shortLabel }
}

function Breadcrumbs() {
  const location = useLocation()
  const [, section, item, mode] = location.pathname.split('/')
  const root = nav.find(entry => entry.to === (section ? `/${section}` : '/'))
  const subPage = item === 'new'
    ? section === 'applications' ? 'Register application' : 'New evaluation'
    : item ? shortId(item) : undefined
  const breadcrumbs = [
    { name: 'Workspace', to: '/' },
    { name: root?.label ?? (section === 'pipeline-runs' ? 'Pipeline runs' : 'Page'), to: root?.to },
    ...(subPage ? [{ name: subPage, to: `/${section}/${item}` }] : []),
    ...(mode === 'edit' ? [{ name: 'Edit configuration', to: undefined }] : []),
  ]
  return <nav className="breadcrumbs" aria-label="Breadcrumb">
    <ol>{breadcrumbs.map(({ name, to }, index) => {
      const current = index === breadcrumbs.length - 1
      return <li key={`${name}-${index}`}>
        {index > 0 && <ChevronRight size={13} aria-hidden="true" />}
        {current ? <span aria-current="page">{name}</span> : to ? <Link to={to}>{name}</Link> : <span>{name}</span>}
      </li>
    })}</ol>
  </nav>
}

export function Shell() {
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const mobileToggle = useRef<HTMLButtonElement>(null)
  const { pathname } = useLocation()
  const health = useConnectivity()
  const section = nav.find(entry => entry.to !== '/' && pathname.startsWith(entry.to))?.label
  useEffect(() => {
    document.title = `${section ?? (pathname === '/' ? 'Overview' : 'Workspace')} · CloudFusion`
    window.scrollTo({ top: 0 })
    document.getElementById('workspace-main')?.focus({ preventScroll: true })
  }, [pathname, section])

  return <div className={`app-shell ${collapsed ? 'sidebar-collapsed' : ''}`}>
    <a className="skip-link" href="#workspace-main">Skip to content</a>
    <aside className="sidebar" aria-label="Workspace sidebar">
      <Link className="brand" to="/" aria-label="CloudFusion overview">
        <img src="/cloudfusion.svg" width={33} height={33} alt="" />
        <span className="brand-wordmark">CloudFusion</span>
      </Link>
      <div className="nav-label">Workspace</div>
      <nav aria-label="Main navigation" className="nav-links">
        {nav.map(({ to, label, icon: Icon }) => <NavLink to={to} key={to} end={to === '/'} title={collapsed ? label : undefined} aria-label={label}>
          <Icon size={18} strokeWidth={1.75} aria-hidden="true" /><span>{label}</span>
        </NavLink>)}
      </nav>
      <div className="sidebar-bottom">
        <div className="system-indicator" title={`${health.serviceLabel} · ${health.databaseLabel}`}>
          <span className={`connection-dot connection-${health.tone}`} aria-hidden="true" />
          <span><strong>{health.tone === 'connected' ? 'Systems reachable' : health.tone === 'offline' ? 'Connection degraded' : 'Checking connection'}</strong>
            <small>API + PostgreSQL</small></span>
        </div>
        <button className="icon-button sidebar-toggle" type="button" aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          aria-expanded={!collapsed} onClick={() => setCollapsed(value => !value)}>
          {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
        </button>
      </div>
    </aside>
    <div className="workspace">
      <header className="workspace-header">
        <button ref={mobileToggle} className="icon-button mobile-toggle" type="button" aria-label={mobileOpen ? 'Close navigation' : 'Open navigation'}
          aria-expanded={mobileOpen} aria-controls="mobile-navigation" onClick={() => setMobileOpen(value => !value)}>
          {mobileOpen ? <X size={21} /> : <Menu size={21} />}
        </button>
        <Breadcrumbs />
        <span className="header-health" role="status" title={`${health.serviceLabel} · ${health.databaseLabel}`}>
          <span className={`connection-dot connection-${health.tone}`} aria-hidden="true" />
          <span className="health-full">{health.serviceLabel} <span className="health-database">· {health.databaseLabel}</span></span>
          <span className="health-short">{health.shortLabel}</span>
        </span>
        <nav id="mobile-navigation" hidden={!mobileOpen} aria-label="Mobile navigation" className="mobile-navigation"
          onKeyDown={event => {
            if (event.key === 'Escape') {
              setMobileOpen(false)
              mobileToggle.current?.focus()
            }
          }}>
          {nav.map(({ to, label, icon: Icon }) => <NavLink to={to} key={to} end={to === '/'} onClick={() => setMobileOpen(false)}>
            <Icon size={18} aria-hidden="true" />{label}
          </NavLink>)}
        </nav>
      </header>
      <main id="workspace-main" className="workspace-main" tabIndex={-1}><Outlet /></main>
    </div>
  </div>
}
