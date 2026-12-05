"""Create CloudFusion management tables"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'applications',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('repository_url', sa.String(length=255), nullable=False),
        sa.Column('branch', sa.String(length=128), nullable=False),
        sa.Column('configuration', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_applications')),
    )
    op.create_table(
        'evaluations',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('application_id', sa.Uuid(), nullable=False),
        sa.Column('status', sa.Enum('PENDING', 'QUEUED', 'BUILDING', 'PROVISIONING', 'DEPLOYING', 'TESTING', 'COLLECTING_METRICS', 'GENERATING_REPORT', 'CLEANING_UP', 'COMPLETED', 'PARTIAL', 'FAILED', name='status', native_enum=False, create_constraint=True), server_default='PENDING', nullable=False),
        sa.Column('configuration_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('git_commit', sa.String(length=64), nullable=True),
        sa.Column('image_digest', sa.String(length=71), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['application_id'], ['applications.id'], name=op.f('fk_evaluations_application_id_applications'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_evaluations')),
    )
    op.create_index(op.f('ix_evaluations_application_id'), 'evaluations', ['application_id'], unique=False)
    op.create_index('ix_evaluations_status', 'evaluations', ['status'], unique=False)
    op.create_index('uq_evaluations_active_application', 'evaluations', ['application_id'], unique=True, postgresql_where=sa.text("status IN ('PENDING', 'QUEUED', 'BUILDING', 'PROVISIONING', 'DEPLOYING', 'TESTING', 'COLLECTING_METRICS', 'GENERATING_REPORT', 'CLEANING_UP')"))
    op.create_table(
        'deployments',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('application_id', sa.Uuid(), nullable=False),
        sa.Column('evaluation_id', sa.Uuid(), nullable=False),
        sa.Column('provider', sa.Enum('AWS', 'OCI', name='provider', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('status', sa.Enum('PENDING', 'DEPLOYING', 'DEPLOYED', 'UNDEPLOYMENT_REQUESTED', 'UNDEPLOYING', 'UNDEPLOYED', 'FAILED', name='status', native_enum=False, create_constraint=True), server_default='PENDING', nullable=False),
        sa.Column('image_digest', sa.String(length=71), nullable=False),
        sa.Column('endpoint_url', sa.String(length=2048), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("image_digest ~ '^sha256:[0-9a-f]{64}$'", name=op.f('ck_deployments_sha256_digest')),
        sa.ForeignKeyConstraint(['application_id'], ['applications.id'], name=op.f('fk_deployments_application_id_applications'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['evaluation_id'], ['evaluations.id'], name=op.f('fk_deployments_evaluation_id_evaluations'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_deployments')),
    )
    op.create_index(op.f('ix_deployments_application_id'), 'deployments', ['application_id'], unique=False)
    op.create_index(op.f('ix_deployments_evaluation_id'), 'deployments', ['evaluation_id'], unique=False)
    op.create_index('ix_deployments_status', 'deployments', ['status'], unique=False)
    op.create_index('uq_deployments_active_application', 'deployments', ['application_id'], unique=True, postgresql_where=sa.text("status IN ('PENDING', 'DEPLOYING', 'DEPLOYED', 'UNDEPLOYMENT_REQUESTED', 'UNDEPLOYING')"))
    op.create_table(
        'evaluation_results',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('evaluation_id', sa.Uuid(), nullable=False),
        sa.Column('provider', sa.Enum('AWS', 'OCI', name='provider', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('compatibility_status', sa.Enum('PENDING', 'PASSED', 'FAILED', name='compatibility_status', native_enum=False, create_constraint=True), server_default='PENDING', nullable=False),
        sa.Column('compatibility_details', postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column('performance_metrics', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column('resource_metrics', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column('infrastructure_details', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column('estimated_cost', sa.Numeric(precision=14, scale=4), nullable=True),
        sa.Column('pricing_assumptions', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column('errors', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('estimated_cost >= 0', name=op.f('ck_evaluation_results_nonnegative_cost')),
        sa.ForeignKeyConstraint(['evaluation_id'], ['evaluations.id'], name=op.f('fk_evaluation_results_evaluation_id_evaluations'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_evaluation_results')),
        sa.UniqueConstraint('evaluation_id', 'provider', name=op.f('uq_evaluation_results_evaluation_id')),
    )
    op.create_table(
        'pipeline_runs',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('evaluation_id', sa.Uuid(), nullable=True),
        sa.Column('deployment_id', sa.Uuid(), nullable=True),
        sa.Column('pipeline_type', sa.Enum('EVALUATION', 'DEPLOYMENT', 'UNDEPLOYMENT', name='pipeline_type', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('jenkins_build_number', sa.Integer(), nullable=True),
        sa.Column('git_commit', sa.String(length=64), nullable=True),
        sa.Column('image_digest', sa.String(length=71), nullable=True),
        sa.Column('status', sa.Enum('PENDING', 'QUEUED', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED', name='status', native_enum=False, create_constraint=True), server_default='PENDING', nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("(pipeline_type = 'EVALUATION' AND evaluation_id IS NOT NULL AND deployment_id IS NULL) OR (pipeline_type IN ('DEPLOYMENT', 'UNDEPLOYMENT') AND deployment_id IS NOT NULL AND evaluation_id IS NULL)", name=op.f('ck_pipeline_runs_target_matches_type')),
        sa.CheckConstraint('jenkins_build_number > 0', name=op.f('ck_pipeline_runs_positive_build_number')),
        sa.ForeignKeyConstraint(['deployment_id'], ['deployments.id'], name=op.f('fk_pipeline_runs_deployment_id_deployments'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['evaluation_id'], ['evaluations.id'], name=op.f('fk_pipeline_runs_evaluation_id_evaluations'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_pipeline_runs')),
    )
    op.create_index(op.f('ix_pipeline_runs_deployment_id'), 'pipeline_runs', ['deployment_id'], unique=False)
    op.create_index(op.f('ix_pipeline_runs_evaluation_id'), 'pipeline_runs', ['evaluation_id'], unique=False)


def downgrade() -> None:
    op.drop_table('pipeline_runs')
    op.drop_table('evaluation_results')
    op.drop_table('deployments')
    op.drop_table('evaluations')
    op.drop_table('applications')
