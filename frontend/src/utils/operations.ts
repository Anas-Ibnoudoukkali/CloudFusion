import { activeDeploymentStatuses, finalEvaluationStatuses } from '../api/contracts'
import type { Deployment, DeploymentStatus, Evaluation, EvaluationReport, EvaluationStatus, Provider } from '../api/contracts'

const finalEvaluations = new Set<EvaluationStatus>(finalEvaluationStatuses)
const activeDeployments = new Set<DeploymentStatus>(activeDeploymentStatuses)

export const isActiveEvaluation = (status: EvaluationStatus) => !finalEvaluations.has(status)
export const isActiveDeployment = (status: DeploymentStatus) => activeDeployments.has(status)
export const hasActiveEvaluations = (rows: Evaluation[]) => rows.some(row => isActiveEvaluation(row.status))
export const hasChangingDeployments = (rows: Deployment[]) => rows.some(row => (
  row.status !== 'DEPLOYED' && isActiveDeployment(row.status)
))

export interface ApplicationActivity { evaluations: Evaluation[]; deployments: Deployment[] }

export function evaluationBlock(activity: ApplicationActivity, applicationId: string) {
  if (activity.evaluations.some(row => row.application_id === applicationId && isActiveEvaluation(row.status))) {
    return 'This application already has an active evaluation.'
  }
  if (activity.deployments.some(row => (
    row.application_id === applicationId && row.status !== 'DEPLOYED' && isActiveDeployment(row.status)
  ))) return 'This application has a deployment or undeployment in progress.'
  return null
}

export function deploymentBlock(report: EvaluationReport, provider: Provider, activity?: ApplicationActivity) {
  if (report.status !== 'COMPLETED' && report.status !== 'PARTIAL') {
    return 'Only completed or partial evaluations can be used for deployment.'
  }
  if (!report.providers.includes(provider)) return 'Outside this evaluation’s provider scope.'
  const result = report.results.find(row => row.provider === provider)
  const checks = result?.compatibility_details?.required_checks
  if (result?.compatibility_status !== 'PASSED' || (checks != null && Object.values(checks).some(passed => passed !== true))) {
    return 'The provider has not passed all mandatory compatibility checks.'
  }
  if (!report.image_digest || !/^sha256:[0-9a-f]{64}$/.test(report.image_digest)) {
    return 'This evaluation has no valid image digest.'
  }
  if (!activity) return 'Application activity must be available to verify eligibility.'
  if (activity.evaluations.some(row => row.application_id === report.application_id && isActiveEvaluation(row.status))) {
    return 'This application has an active evaluation.'
  }
  if (activity.deployments.some(row => row.application_id === report.application_id && isActiveDeployment(row.status))) {
    return 'This application already has an active deployment record.'
  }
  return null
}

export function undeploymentBlock(deployment: Deployment, evaluations?: Evaluation[]) {
  if (deployment.status === 'UNDEPLOYMENT_REQUESTED' || deployment.status === 'UNDEPLOYING') {
    return 'An undeployment request already exists.'
  }
  if (!isActiveDeployment(deployment.status)) return 'This deployment has no active undeployment target.'
  if (!evaluations) return 'Evaluation activity must be available to verify eligibility.'
  if (evaluations.some(row => row.application_id === deployment.application_id && isActiveEvaluation(row.status))) {
    return 'This application has an active evaluation.'
  }
  return null
}
