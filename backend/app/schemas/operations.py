from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.status import (
    CompatibilityStatus, DeploymentStatus, EvaluationStatus, ExecutionMode, JenkinsPhase, PipelineStatus, PipelineType, Provider,
)
from app.schemas.applications import ApplicationConfig


class EvaluationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: UUID
    execution_mode: ExecutionMode = ExecutionMode.LOCAL
    providers: list[Provider] | None = Field(default=None, min_length=1, max_length=2)

    @model_validator(mode="after")
    def validate_local_scope(self):
        if self.execution_mode == ExecutionMode.LOCAL and self.providers is not None:
            raise ValueError("Provider selection is available only in CLOUD mode")
        return self

    @field_validator("providers")
    @classmethod
    def validate_providers(cls, value: list[Provider] | None) -> list[Provider] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("Cloud providers must be unique")
        return value


class EvaluationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    application_id: UUID
    status: EvaluationStatus
    execution_mode: ExecutionMode | None
    providers: list[Provider]
    configuration_snapshot: ApplicationConfig
    git_commit: str | None
    image_digest: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class CompatibilityDetails(BaseModel):
    model_config = ConfigDict(extra="allow")

    required_checks: dict[str, bool] | None = None


class PerformanceMetrics(BaseModel):
    cpu_architecture: Literal["amd64", "arm64"] | None = None
    average_response_time_ms: float | None = Field(None, ge=0)
    p95_latency_ms: float | None = Field(None, ge=0)
    requests_per_second: float | None = Field(None, ge=0)
    error_rate: float | None = Field(None, ge=0, le=1)


class ResourceMetrics(BaseModel):
    average_cpu_cores: float | None = Field(None, ge=0)
    peak_cpu_cores: float | None = Field(None, ge=0)
    average_memory_bytes: int | None = Field(None, ge=0)
    peak_memory_bytes: int | None = Field(None, ge=0)
    cpu_throttled_seconds: float | None = Field(None, ge=0)
    pod_restarts: int | None = Field(None, ge=0)


class InfrastructureDetails(BaseModel):
    model_config = ConfigDict(extra="allow")

    provisioning_seconds: float | None = Field(None, ge=0)


class PricingAssumptions(BaseModel):
    model_config = ConfigDict(extra="allow")

    region: str | None = None
    currency: str | None = None


class ProviderPreparation(BaseModel):
    namespace: str
    status: Literal["succeeded", "failed", "aborted", "not_run"]
    readiness_status: Literal["not_checked", "ready", "failed"]
    health_status: Literal["not_checked", "healthy", "failed"]
    rollback_status: str
    cpu_architecture: Literal["amd64", "arm64"] | None = None
    runtime_image_digests: list[str] | None = None
    started_at: datetime | None
    finished_at: datetime | None


class LocalPreparation(ProviderPreparation):
    failure_stage: str | None = None


class EvaluationResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: Provider
    compatibility_status: CompatibilityStatus
    compatibility_details: CompatibilityDetails | None
    performance_metrics: PerformanceMetrics | None
    resource_metrics: ResourceMetrics | None
    infrastructure_details: InfrastructureDetails | None
    preparation: ProviderPreparation | None
    estimated_cost: Decimal | None
    pricing_assumptions: PricingAssumptions | None
    errors: list[str] | None
    created_at: datetime


class EvaluationReport(EvaluationRead):
    results: list[EvaluationResultRead]
    local_preparation: LocalPreparation | None


class DeploymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: UUID
    evaluation_id: UUID
    provider: Provider


class DeploymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    application_id: UUID
    evaluation_id: UUID
    provider: Provider
    status: DeploymentStatus
    image_digest: str
    endpoint_url: str | None
    created_at: datetime
    updated_at: datetime


class JenkinsStageRead(BaseModel):
    name: str
    status: str


class PipelineRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    application_id: UUID
    evaluation_id: UUID | None
    deployment_id: UUID | None
    pipeline_type: PipelineType
    jenkins_phase: JenkinsPhase | None
    jenkins_job_name: str | None
    jenkins_queue_id: int | None
    jenkins_build_number: int | None
    jenkins_result: str | None
    jenkins_stages: list[JenkinsStageRead] | None
    git_commit: str | None
    image_digest: str | None
    image_reference: str | None
    detail: str | None
    status: PipelineStatus
    created_at: datetime
    queued_at: datetime | None
    last_synced_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None


class Counts(BaseModel):
    total: int


class StatusCounts(Counts):
    by_status: dict[str, int]


class Dashboard(BaseModel):
    applications: Counts
    evaluations: StatusCounts
    deployments: StatusCounts
