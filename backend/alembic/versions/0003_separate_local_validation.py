"""Record local validation separately from cloud provider results."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

OLD_STATUSES = (
    "PENDING", "QUEUED", "BUILDING", "PROVISIONING", "DEPLOYING", "TESTING",
    "COLLECTING_METRICS", "GENERATING_REPORT", "CLEANING_UP", "COMPLETED", "PARTIAL", "FAILED",
    "RECONCILIATION_REQUIRED", "INFRASTRUCTURE_READY",
)


def replace_status_check(statuses):
    name = op.f("ck_evaluations_status")
    op.drop_constraint(name, "evaluations", type_="check")
    values = ", ".join(f"'{status}'" for status in statuses)
    op.create_check_constraint(name, "evaluations", sa.text(f"status IN ({values})"))


def upgrade():
    # Both new status and mode fit the existing column sizing. NULL mode identifies historical records.
    replace_status_check((*OLD_STATUSES, "LOCAL_VALIDATED"))
    op.add_column("evaluations", sa.Column("execution_mode", sa.String(5)))
    op.create_check_constraint(
        op.f("ck_evaluations_execution_mode"), "evaluations", "execution_mode IN ('LOCAL', 'CLOUD')",
    )
    op.add_column("evaluations", sa.Column("local_preparation", JSONB(none_as_null=True)))


def downgrade():
    op.execute("UPDATE evaluations SET status = 'INFRASTRUCTURE_READY' WHERE status = 'LOCAL_VALIDATED'")
    replace_status_check(OLD_STATUSES)
    op.drop_column("evaluations", "local_preparation")
    op.drop_constraint(op.f("ck_evaluations_execution_mode"), "evaluations", type_="check")
    op.drop_column("evaluations", "execution_mode")
