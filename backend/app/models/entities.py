from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, Enum, ForeignKey, Index, Numeric,
    String, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.status import (
    ACTIVE_DEPLOYMENT_STATUSES, ACTIVE_EVALUATION_STATUSES, CompatibilityStatus,
    DeploymentStatus, EvaluationStatus, ExecutionMode, JenkinsPhase, PipelineStatus, PipelineType, Provider,
)


def status_column(enum_type, name):
    return Enum(enum_type, name=name, native_enum=False, create_constraint=True, validate_strings=True)


def active_statuses(statuses):
    values = ", ".join(f"'{status.value}'" for status in statuses)
    return text(f"status IN ({values})")


class CreatedAt:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UpdatedAt(CreatedAt):
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
    )


class RunTimestamps(CreatedAt):
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Application(UpdatedAt, Base):
    __tablename__ = "applications"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100))
    repository_url: Mapped[str] = mapped_column(String(255))
    branch: Mapped[str] = mapped_column(String(128))
    configuration: Mapped[dict] = mapped_column(JSONB)

    evaluations: Mapped[list["Evaluation"]] = relationship(
        back_populates="application", passive_deletes="all",
    )
    deployments: Mapped[list["Deployment"]] = relationship(
        back_populates="application", passive_deletes="all",
    )


class Evaluation(RunTimestamps, Base):
    __tablename__ = "evaluations"
    __table_args__ = (
        Index("ix_evaluations_status", "status"),
        Index(
            "uq_evaluations_active_application", "application_id",
            unique=True, postgresql_where=active_statuses(ACTIVE_EVALUATION_STATUSES),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    application_id: Mapped[UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="RESTRICT"), index=True,
    )
    status: Mapped[EvaluationStatus] = mapped_column(
        status_column(EvaluationStatus, "status"), server_default=EvaluationStatus.PENDING.value,
    )
    configuration_snapshot: Mapped[dict] = mapped_column(JSONB)
    execution_mode: Mapped[ExecutionMode | None] = mapped_column(status_column(ExecutionMode, "execution_mode"))
    local_preparation: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    git_commit: Mapped[str | None] = mapped_column(String(64))
    image_digest: Mapped[str | None] = mapped_column(String(71))

    application: Mapped[Application] = relationship(back_populates="evaluations")
    results: Mapped[list["EvaluationResult"]] = relationship(
        back_populates="evaluation", order_by="EvaluationResult.provider", passive_deletes="all",
    )
    deployments: Mapped[list["Deployment"]] = relationship(
        back_populates="evaluation", passive_deletes="all",
    )
    pipeline_runs: Mapped[list["PipelineRun"]] = relationship(
        back_populates="evaluation", passive_deletes="all",
    )

    @property
    def providers(self) -> list[Provider]:
        return [result.provider for result in self.results]


class EvaluationResult(CreatedAt, Base):
    __tablename__ = "evaluation_results"
    __table_args__ = (
        UniqueConstraint("evaluation_id", "provider"),
        CheckConstraint("estimated_cost >= 0", name="nonnegative_cost"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    evaluation_id: Mapped[UUID] = mapped_column(ForeignKey("evaluations.id", ondelete="RESTRICT"))
    provider: Mapped[Provider] = mapped_column(status_column(Provider, "provider"))
    compatibility_status: Mapped[CompatibilityStatus] = mapped_column(
        status_column(CompatibilityStatus, "compatibility_status"),
        server_default=CompatibilityStatus.PENDING.value,
    )
    compatibility_details: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    performance_metrics: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    resource_metrics: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    infrastructure_details: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    preparation: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    pricing_assumptions: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    errors: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))

    evaluation: Mapped[Evaluation] = relationship(back_populates="results")


class Deployment(UpdatedAt, Base):
    __tablename__ = "deployments"
    __table_args__ = (
        Index("ix_deployments_status", "status"),
        Index(
            "uq_deployments_active_application", "application_id",
            unique=True, postgresql_where=active_statuses(ACTIVE_DEPLOYMENT_STATUSES),
        ),
        CheckConstraint("image_digest ~ '^sha256:[0-9a-f]{64}$'", name="sha256_digest"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    application_id: Mapped[UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="RESTRICT"), index=True,
    )
    evaluation_id: Mapped[UUID] = mapped_column(
        ForeignKey("evaluations.id", ondelete="RESTRICT"), index=True,
    )
    provider: Mapped[Provider] = mapped_column(status_column(Provider, "provider"))
    status: Mapped[DeploymentStatus] = mapped_column(
        status_column(DeploymentStatus, "status"), server_default=DeploymentStatus.PENDING.value,
    )
    image_digest: Mapped[str] = mapped_column(String(71))
    endpoint_url: Mapped[str | None] = mapped_column(String(2048))

    application: Mapped[Application] = relationship(back_populates="deployments")
    evaluation: Mapped[Evaluation] = relationship(back_populates="deployments")
    pipeline_runs: Mapped[list["PipelineRun"]] = relationship(
        back_populates="deployment", passive_deletes="all",
    )


class PipelineRun(RunTimestamps, Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint(
            "(pipeline_type = 'EVALUATION' AND evaluation_id IS NOT NULL AND deployment_id IS NULL)"
            " OR (pipeline_type IN ('DEPLOYMENT', 'UNDEPLOYMENT') AND deployment_id IS NOT NULL"
            " AND evaluation_id IS NULL)",
            name="target_matches_type",
        ),
        CheckConstraint("jenkins_build_number > 0", name="positive_build_number"),
        UniqueConstraint("evaluation_id", "jenkins_phase"),
        Index("ix_pipeline_runs_jenkins_due", "next_poll_at", postgresql_where=text("jenkins_phase IS NOT NULL")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    evaluation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("evaluations.id", ondelete="RESTRICT"), index=True,
    )
    deployment_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("deployments.id", ondelete="RESTRICT"), index=True,
    )
    pipeline_type: Mapped[PipelineType] = mapped_column(status_column(PipelineType, "pipeline_type"))
    jenkins_build_number: Mapped[int | None]
    jenkins_phase: Mapped[JenkinsPhase | None] = mapped_column(status_column(JenkinsPhase, "jenkins_phase"))
    jenkins_job_name: Mapped[str | None] = mapped_column(String(64))
    jenkins_queue_id: Mapped[int | None] = mapped_column(BigInteger)
    jenkins_result: Mapped[str | None] = mapped_column(String(16))
    jenkins_stages: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detail: Mapped[str | None] = mapped_column(String(255))
    image_reference: Mapped[str | None] = mapped_column(String(255))
    validated_artifact: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None]
    poll_failures: Mapped[int] = mapped_column(server_default="0")
    git_commit: Mapped[str | None] = mapped_column(String(64))
    image_digest: Mapped[str | None] = mapped_column(String(71))
    status: Mapped[PipelineStatus] = mapped_column(
        status_column(PipelineStatus, "status"), server_default=PipelineStatus.PENDING.value,
    )

    evaluation: Mapped[Evaluation | None] = relationship(back_populates="pipeline_runs")
    deployment: Mapped[Deployment | None] = relationship(back_populates="pipeline_runs")

    @property
    def application_id(self) -> UUID:
        operation = self.evaluation if self.evaluation_id else self.deployment
        return operation.application_id
