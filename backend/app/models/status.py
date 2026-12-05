from enum import StrEnum


class Provider(StrEnum):
    AWS = "AWS"
    OCI = "OCI"


class EvaluationStatus(StrEnum):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    BUILDING = "BUILDING"
    PROVISIONING = "PROVISIONING"
    DEPLOYING = "DEPLOYING"
    TESTING = "TESTING"
    COLLECTING_METRICS = "COLLECTING_METRICS"
    GENERATING_REPORT = "GENERATING_REPORT"
    CLEANING_UP = "CLEANING_UP"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


FINAL_EVALUATION_STATUSES = (
    EvaluationStatus.COMPLETED, EvaluationStatus.PARTIAL, EvaluationStatus.FAILED,
)
ACTIVE_EVALUATION_STATUSES = tuple(
    status for status in EvaluationStatus if status not in FINAL_EVALUATION_STATUSES
)


class CompatibilityStatus(StrEnum):
    PENDING = "PENDING"
    PASSED = "PASSED"
    FAILED = "FAILED"


class DeploymentStatus(StrEnum):
    PENDING = "PENDING"
    DEPLOYING = "DEPLOYING"
    DEPLOYED = "DEPLOYED"
    UNDEPLOYMENT_REQUESTED = "UNDEPLOYMENT_REQUESTED"
    UNDEPLOYING = "UNDEPLOYING"
    UNDEPLOYED = "UNDEPLOYED"
    FAILED = "FAILED"


ACTIVE_DEPLOYMENT_STATUSES = (
    DeploymentStatus.PENDING,
    DeploymentStatus.DEPLOYING,
    DeploymentStatus.DEPLOYED,
    DeploymentStatus.UNDEPLOYMENT_REQUESTED,
    DeploymentStatus.UNDEPLOYING,
)


class PipelineType(StrEnum):
    EVALUATION = "EVALUATION"
    DEPLOYMENT = "DEPLOYMENT"
    UNDEPLOYMENT = "UNDEPLOYMENT"


class PipelineStatus(StrEnum):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
