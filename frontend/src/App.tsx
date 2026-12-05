import { Route, Routes } from 'react-router'
import { Shell } from './components/layout/Shell'
import { ButtonLink, EmptyState, PageHeader, Panel } from './components/ui/primitives'
import { EditApplicationPage, NewApplicationPage } from './features/applications/ApplicationForm'
import { ApplicationDetailPage, ApplicationsPage } from './features/applications/ApplicationPages'
import { DashboardPage } from './features/dashboard/DashboardPage'
import { DeploymentDetailPage, DeploymentsPage } from './features/deployments/DeploymentPages'
import { PipelineDetailPage, PipelineRunsPage } from './features/deployments/PipelinePages'
import { EvaluationDetailPage, EvaluationsPage, NewEvaluationPage } from './features/evaluations/EvaluationPages'
import { ReportDetailPage, ReportsPage } from './features/reports/ReportPages'

export function App() {
  return <Routes>
    <Route element={<Shell />}>
      <Route index element={<DashboardPage />} />
      <Route path="applications" element={<ApplicationsPage />} />
      <Route path="applications/new" element={<NewApplicationPage />} />
      <Route path="applications/:id" element={<ApplicationDetailPage />} />
      <Route path="applications/:id/edit" element={<EditApplicationPage />} />
      <Route path="evaluations" element={<EvaluationsPage />} />
      <Route path="evaluations/new" element={<NewEvaluationPage />} />
      <Route path="evaluations/:id" element={<EvaluationDetailPage />} />
      <Route path="reports" element={<ReportsPage />} />
      <Route path="reports/:id" element={<ReportDetailPage />} />
      <Route path="deployments" element={<DeploymentsPage />} />
      <Route path="deployments/:id" element={<DeploymentDetailPage />} />
      <Route path="pipeline-runs" element={<PipelineRunsPage />} />
      <Route path="pipeline-runs/:id" element={<PipelineDetailPage />} />
      <Route path="*" element={<div className="page-stack">
        <PageHeader title="Page not found" />
        <Panel title="Workspace navigation">
          <EmptyState title="This workspace route is unavailable" action={<ButtonLink to="/">Return to overview</ButtonLink>} />
        </Panel>
      </div>} />
    </Route>
  </Routes>
}
