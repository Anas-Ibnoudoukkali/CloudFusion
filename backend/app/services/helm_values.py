"""Map a validated CloudFusion application to values for the workload chart."""

import re
from collections.abc import Sequence
from typing import Literal

from app.schemas.applications import ApplicationConfig

# Match the repository, tag, digest and Secret name accepted by the chart schema.
_REPOSITORY = re.compile(
    r"([a-z0-9]+([.-][a-z0-9]+)*(:[0-9]+)?/)?"
    r"[a-z0-9]+(([._]|__|-+)[a-z0-9]+)*"
    r"(/[a-z0-9]+(([._]|__|-+)[a-z0-9]+)*)*"
)
_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_SECRET_NAME = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*")
PullPolicy = Literal["Always", "IfNotPresent", "Never"]


def map_helm_values(
    config: ApplicationConfig,
    *,
    image_repository: str,
    image_tag: str | None = None,
    image_digest: str | None = None,
    image_pull_policy: PullPolicy = "IfNotPresent",
    image_pull_secrets: Sequence[str] = (),
) -> dict[str, object]:
    """Return a YAML-ready values overlay. The build supplies image identity separately."""
    if len(image_repository) > 255 or not _REPOSITORY.fullmatch(image_repository):
        raise ValueError("Use an image repository without a scheme, tag, or digest")
    if (image_tag is None) == (image_digest is None):
        raise ValueError("Supply exactly one of image_tag or image_digest")
    if image_tag is not None and not _TAG.fullmatch(image_tag):
        raise ValueError("Supply a valid image_tag")
    if image_digest is not None and not _DIGEST.fullmatch(image_digest):
        raise ValueError("Use a canonical sha256 image_digest")
    if image_pull_policy not in ("Always", "IfNotPresent", "Never"):
        raise ValueError("Use a Kubernetes image pull policy")
    if isinstance(image_pull_secrets, (str, bytes)) or any(
        len(name) > 253 or not _SECRET_NAME.fullmatch(name) for name in image_pull_secrets
    ):
        raise ValueError("Supply image pull secrets as a sequence of Kubernetes Secret names")
    if len(set(image_pull_secrets)) != len(image_pull_secrets):
        raise ValueError("Image pull secret names must be unique")

    image = {"repository": image_repository, "pullPolicy": image_pull_policy}
    if image_tag is not None:
        image["tag"] = image_tag
    if image_digest is not None:
        image["digest"] = image_digest

    resources = config.resources
    return {
        "applicationName": config.name,
        "image": image,
        "imagePullSecrets": [{"name": name} for name in image_pull_secrets],
        "containerPort": config.port,
        "replicaCount": config.replicas,
        "resources": {
            "requests": {"cpu": resources.cpu_request, "memory": resources.memory_request},
            "limits": {"cpu": resources.cpu_limit, "memory": resources.memory_limit},
        },
        "healthCheck": {"path": config.health_check_endpoint},
    }
