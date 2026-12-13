export const providers = ['AWS', 'OCI'] as const
export type Provider = (typeof providers)[number]

export interface Resources {
  cpu_request: string
  cpu_limit: string
  memory_request: string
  memory_limit: string
}

export interface PerformanceTest {
  endpoint: string
  concurrent_users: number
  duration_seconds: number
  max_p95_latency_ms: number
  max_error_rate: number
}

export interface ApplicationConfig {
  name: string
  repository_url: string
  branch: string
  dockerfile_path: string
  build_context: string
  port: number
  replicas: number
  resources: Resources
  health_check_endpoint: string
  target_providers: Provider[]
  performance: PerformanceTest
}

export interface Application extends ApplicationConfig {
  id: string
  created_at: string
  updated_at: string
}

export const evaluationStages = [
  'PENDING', 'QUEUED', 'BUILDING', 'PROVISIONING', 'DEPLOYING', 'TESTING',
  'COLLECTING_METRICS', 'GENERATING_REPORT', 'CLEANING_UP', 'RECONCILIATION_REQUIRED',
] as const
export const finalEvaluationStatuses = ['COMPLETED', 'PARTIAL', 'FAILED', 'INFRASTRUCTURE_READY', 'LOCAL_VALIDATED'] as const
export const evaluationStatuses = [...evaluationStages, ...finalEvaluationStatuses] as const
export type EvaluationStatus = (typeof evaluationStatuses)[number]
export type ExecutionMode = 'LOCAL' | 'CLOUD'

export interface EvaluationCreate {
  application_id: string
  execution_mode: ExecutionMode
  providers?: Provider[] | null
}

export interface Evaluation {
  id: string
  application_id: string
  status: EvaluationStatus
  execution_mode: ExecutionMode | null
  providers: Provider[]
  configuration_snapshot: ApplicationConfig
  git_commit: string | null
  image_digest: string | null
  created_at: string
  started_at: string | null
  completed_at: string | null
}

export type CompatibilityStatus = 'PENDING' | 'PASSED' | 'FAILED'

export interface PerformanceMetrics {
  cpu_architecture?: 'amd64' | 'arm64' | null
  average_response_time_ms: number | null
  p95_latency_ms: number | null
  requests_per_second: number | null
  error_rate: number | null
}

export interface ResourceMetrics {
  average_cpu_cores: number | null
  peak_cpu_cores: number | null
  average_memory_bytes: number | null
  peak_memory_bytes: number | null
  cpu_throttled_seconds: number | null
  pod_restarts: number | null
}

export interface EvaluationResult {
  provider: Provider
  compatibility_status: CompatibilityStatus
  compatibility_details: ({ required_checks: Record<string, boolean> | null } & Record<string, unknown>) | null
  performance_metrics: PerformanceMetrics | null
  resource_metrics: ResourceMetrics | null
  infrastructure_details: ({ provisioning_seconds: number | null } & Record<string, unknown>) | null
  preparation: {
    namespace: string
    status: 'succeeded' | 'failed' | 'aborted' | 'not_run'
    readiness_status: 'not_checked' | 'ready' | 'failed'
    health_status: 'not_checked' | 'healthy' | 'failed'
    rollback_status: string
    cpu_architecture?: 'amd64' | 'arm64' | null
    runtime_image_digests?: string[] | null
    started_at: string | null
    finished_at: string | null
  } | null
  estimated_cost: string | null
  pricing_assumptions: ({ region: string | null; currency: string | null } & Record<string, unknown>) | null
  errors: string[] | null
  created_at: string
}

export interface EvaluationReport extends Evaluation {
  results: EvaluationResult[]
  local_preparation: (NonNullable<EvaluationResult['preparation']> & { failure_stage: string | null }) | null
}

export const activeDeploymentStatuses = [
  'PENDING', 'DEPLOYING', 'DEPLOYED', 'UNDEPLOYMENT_REQUESTED', 'UNDEPLOYING',
] as const
export const deploymentStatuses = [...activeDeploymentStatuses, 'UNDEPLOYED', 'FAILED'] as const
export type DeploymentStatus = (typeof deploymentStatuses)[number]

export interface DeploymentCreate {
  application_id: string
  evaluation_id: string
  provider: Provider
}

export interface Deployment extends DeploymentCreate {
  id: string
  status: DeploymentStatus
  image_digest: string
  endpoint_url: string | null
  created_at: string
  updated_at: string
}

export interface PipelineRun {
  id: string
  application_id: string
  evaluation_id: string | null
  deployment_id: string | null
  pipeline_type: 'EVALUATION' | 'DEPLOYMENT' | 'UNDEPLOYMENT'
  jenkins_phase: 'BUILD' | 'PREPARATION' | null
  jenkins_job_name: string | null
  jenkins_queue_id: number | null
  jenkins_build_number: number | null
  jenkins_result: string | null
  jenkins_stages: { name: string; status: string }[] | null
  git_commit: string | null
  image_digest: string | null
  image_reference: string | null
  detail: string | null
  status: 'PENDING' | 'DISPATCHING' | 'QUEUED' | 'RUNNING' | 'COMPLETED' | 'FAILED' | 'CANCELLED'
    | 'ABORTED' | 'TIMED_OUT' | 'RECONCILIATION_REQUIRED'
  created_at: string
  queued_at: string | null
  last_synced_at: string | null
  started_at: string | null
  completed_at: string | null
}

interface StatusCounts<T extends string> { total: number; by_status: Partial<Record<T, number>> }
export interface Dashboard {
  applications: { total: number }
  evaluations: StatusCounts<EvaluationStatus>
  deployments: StatusCounts<DeploymentStatus>
}

export interface Health { status: string }
