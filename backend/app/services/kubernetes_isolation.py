"""Build namespace and quota manifests for a CloudFusion workload."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal
from uuid import UUID

from app.models.status import Provider
from app.schemas.applications import ApplicationConfig, cpu_millicores, memory_mebibytes

OperationKind = Literal["evaluation", "deployment"]


@dataclass(frozen=True, slots=True)
class WorkloadIdentity:
    application_id: UUID
    operation_kind: OperationKind
    operation_id: UUID
    provider: Provider | Literal["local"]

    def __post_init__(self) -> None:
        for field in ("application_id", "operation_id"):
            value = getattr(self, field)
            if not isinstance(value, UUID) or value.int == 0:
                raise ValueError(f"{field} must be a non-nil UUID")
        if self.operation_kind not in ("evaluation", "deployment"):
            raise ValueError("operation_kind must be evaluation or deployment")
        if not isinstance(self.provider, Provider) and not (self.provider == "local" and self.operation_kind == "evaluation"):
            raise ValueError("Expected a CloudFusion provider or a local evaluation target")


def namespace_name(identity: WorkloadIdentity) -> str:
    """Return a DNS label under CloudFusion's prefix, independent of display names."""
    scope = f"{identity.operation_kind}-{identity.provider.lower()}"
    key = f"{scope}:{identity.application_id.hex}:{identity.operation_id.hex}"
    return f"cf-{scope}-{sha256(key.encode('ascii')).hexdigest()[:40]}"


def _ownership_labels(identity: WorkloadIdentity) -> dict[str, str]:
    return {
        "app.kubernetes.io/managed-by": "cloudfusion",
        "cloudfusion.io/application-id": str(identity.application_id),
        "cloudfusion.io/operation-kind": identity.operation_kind,
        "cloudfusion.io/operation-id": str(identity.operation_id),
        **({"cloudfusion.io/target": "local"} if identity.provider == "local"
           else {"cloudfusion.io/provider": identity.provider.lower()}),
    }


def namespace_manifest(identity: WorkloadIdentity) -> dict[str, object]:
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": namespace_name(identity), "labels": _ownership_labels(identity)},
    }


def _validated(config: ApplicationConfig) -> ApplicationConfig:
    if not isinstance(config, ApplicationConfig):
        raise TypeError("Pass a CloudFusion ApplicationConfig")
    # Revalidate copied or edited models and accept ApplicationRead's configuration fields.
    return ApplicationConfig.model_validate(
        config.model_dump(include=set(ApplicationConfig.model_fields)),
    )


def _quota_hard(
    target: ApplicationConfig, previous_config: ApplicationConfig | None,
) -> dict[str, str]:
    previous = target if previous_config is None else _validated(previous_config)
    # Two generations cover the chart's 25% surge and overlap with terminating Pods.
    pods = 2 * max(target.replicas, previous.replicas)
    current, old = target.resources, previous.resources
    cpu_request = max(cpu_millicores(current.cpu_request), cpu_millicores(old.cpu_request))
    cpu_limit = max(cpu_millicores(current.cpu_limit), cpu_millicores(old.cpu_limit))
    memory_request = max(memory_mebibytes(current.memory_request), memory_mebibytes(old.memory_request))
    memory_limit = max(memory_mebibytes(current.memory_limit), memory_mebibytes(old.memory_limit))
    return {
        "pods": str(pods),
        "requests.cpu": f"{pods * cpu_request}m",
        "limits.cpu": f"{pods * cpu_limit}m",
        "requests.memory": f"{pods * memory_request}Mi",
        "limits.memory": f"{pods * memory_limit}Mi",
    }


def resource_quota_hard(
    config: ApplicationConfig, *, previous_config: ApplicationConfig | None = None,
) -> dict[str, str]:
    """Calculate the aggregate workload budget, including one rolling update."""
    return _quota_hard(_validated(config), previous_config)


def resource_quota_manifest(
    identity: WorkloadIdentity,
    config: ApplicationConfig,
    *,
    previous_config: ApplicationConfig | None = None,
) -> dict[str, object]:
    target = _validated(config)
    if identity.provider != "local" and identity.provider not in target.target_providers:
        raise ValueError("The workload provider must be configured for the application")
    return {
        "apiVersion": "v1",
        "kind": "ResourceQuota",
        "metadata": {
            "name": "cloudfusion-workload",
            "namespace": namespace_name(identity),
            "labels": _ownership_labels(identity),
        },
        "spec": {"hard": _quota_hard(target, previous_config)},
    }
