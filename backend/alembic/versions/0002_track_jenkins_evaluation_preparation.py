"""Track Jenkins evaluation preparation and per-provider outcomes."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

EVALUATION_STATUSES = (
    "PENDING", "QUEUED", "BUILDING", "PROVISIONING", "DEPLOYING", "TESTING",
    "COLLECTING_METRICS", "GENERATING_REPORT", "CLEANING_UP", "COMPLETED", "PARTIAL", "FAILED",
)
PIPELINE_STATUSES = ("PENDING", "QUEUED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED")
NEW_EVALUATION_STATUSES = (*EVALUATION_STATUSES, "RECONCILIATION_REQUIRED", "INFRASTRUCTURE_READY")
NEW_PIPELINE_STATUSES = (*PIPELINE_STATUSES, "DISPATCHING", "ABORTED", "TIMED_OUT", "RECONCILIATION_REQUIRED")


def status_predicate(statuses):
    values = ", ".join(f"'{status}'" for status in statuses)
    return sa.text(f"status IN ({values})")


def replace_status_constraint(table, statuses):
    name = op.f(f"ck_{table}_status")
    op.drop_constraint(name, table, type_="check")
    op.alter_column(table, "status", type_=sa.String(max(map(len, statuses))), existing_nullable=False)
    op.create_check_constraint(name, table, status_predicate(statuses))


def replace_active_index(statuses):
    name = "uq_evaluations_active_application"
    op.drop_index(name, table_name="evaluations")
    op.create_index(
        name, "evaluations", ["application_id"], unique=True, postgresql_where=status_predicate(statuses),
    )


def upgrade():
    replace_status_constraint("evaluations", NEW_EVALUATION_STATUSES)
    replace_active_index((*EVALUATION_STATUSES[:9], "RECONCILIATION_REQUIRED"))
    replace_status_constraint("pipeline_runs", NEW_PIPELINE_STATUSES)
    op.add_column("evaluation_results", sa.Column("preparation", JSONB(none_as_null=True)))
    columns = (
        sa.Column("jenkins_phase", sa.String(11)),
        sa.Column("jenkins_job_name", sa.String(64)),
        sa.Column("jenkins_queue_id", sa.BigInteger()),
        sa.Column("jenkins_result", sa.String(16)),
        sa.Column("jenkins_stages", JSONB(none_as_null=True)),
        sa.Column("queued_at", sa.DateTime(timezone=True)),
        sa.Column("last_synced_at", sa.DateTime(timezone=True)),
        sa.Column("detail", sa.String(255)),
        sa.Column("image_reference", sa.String(255)),
        sa.Column("validated_artifact", JSONB(none_as_null=True)),
        sa.Column("deadline_at", sa.DateTime(timezone=True)),
        sa.Column("next_poll_at", sa.DateTime(timezone=True)),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("lease_token", sa.Uuid()),
        sa.Column("poll_failures", sa.Integer(), nullable=False, server_default="0"),
    )
    for column in columns:
        op.add_column("pipeline_runs", column)
    op.create_check_constraint(
        op.f("ck_pipeline_runs_jenkins_phase"), "pipeline_runs", "jenkins_phase IN ('BUILD', 'PREPARATION')",
    )
    op.create_unique_constraint(
        op.f("uq_pipeline_runs_evaluation_id"), "pipeline_runs", ["evaluation_id", "jenkins_phase"],
    )
    op.create_index(
        "ix_pipeline_runs_jenkins_due", "pipeline_runs", ["next_poll_at"],
        postgresql_where=sa.text("jenkins_phase IS NOT NULL"),
    )


def downgrade():
    # The old schema cannot represent readiness or preserve Jenkins diagnostics.
    op.execute("UPDATE evaluations SET status = 'DEPLOYING' WHERE status = 'RECONCILIATION_REQUIRED'")
    op.execute("UPDATE evaluations SET status = 'PARTIAL' WHERE status = 'INFRASTRUCTURE_READY'")
    op.execute("UPDATE pipeline_runs SET status = 'CANCELLED' WHERE status = 'ABORTED'")
    op.execute("UPDATE pipeline_runs SET status = 'FAILED' WHERE status IN ('TIMED_OUT', 'RECONCILIATION_REQUIRED')")
    op.execute("UPDATE pipeline_runs SET status = 'RUNNING' WHERE status = 'DISPATCHING'")
    replace_active_index(EVALUATION_STATUSES[:9])
    replace_status_constraint("evaluations", EVALUATION_STATUSES)
    replace_status_constraint("pipeline_runs", PIPELINE_STATUSES)
    op.drop_index("ix_pipeline_runs_jenkins_due", table_name="pipeline_runs")
    op.drop_constraint(op.f("uq_pipeline_runs_evaluation_id"), "pipeline_runs", type_="unique")
    op.drop_constraint(op.f("ck_pipeline_runs_jenkins_phase"), "pipeline_runs", type_="check")
    for column in (
        "jenkins_phase", "jenkins_job_name", "jenkins_queue_id", "jenkins_result", "jenkins_stages",
        "queued_at", "last_synced_at", "detail", "image_reference", "validated_artifact", "deadline_at",
        "next_poll_at", "lease_expires_at", "lease_token", "poll_failures",
    ):
        op.drop_column("pipeline_runs", column)
    op.drop_column("evaluation_results", "preparation")
