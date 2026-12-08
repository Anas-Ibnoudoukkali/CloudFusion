import re
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID

import pytest
import yaml
from pydantic import ValidationError

from app.models.status import Provider
from app.schemas.applications import ApplicationConfig, ApplicationRead
from app.services.helm_values import map_helm_values
from app.services.kubernetes_isolation import (
    WorkloadIdentity, namespace_manifest, namespace_name, resource_quota_hard,
    resource_quota_manifest,
)


@pytest.fixture
def identity():
    return WorkloadIdentity(
        application_id=UUID("a3cad7d1-ae96-434a-b1a7-18726bc1de3d"),
        operation_kind="evaluation",
        operation_id=UUID("cb1792e2-b959-4cdc-a340-7a9cd392235d"),
        provider=Provider.AWS,
    )


@pytest.fixture
def application():
    return ApplicationConfig.model_validate({
        "name": "Web API",
        "repository_url": "https://github.com/example/web-api",
        "target_providers": ["AWS", "OCI"],
        "replicas": 2,
        "resources": {
            "cpu_request": "250m",
            "cpu_limit": "1",
            "memory_request": "128Mi",
            "memory_limit": "1Gi",
        },
    })


def test_namespace_name_is_deterministic_and_reserved_names_are_unreachable(identity):
    same_identity = replace(identity, application_id=UUID(str(identity.application_id).upper()))
    name = namespace_name(identity)
    assert name == namespace_name(same_identity)
    assert re.fullmatch(r"cf-evaluation-aws-[a-f0-9]{40}", name)
    for kind in ("evaluation", "deployment"):
        for provider in Provider:
            candidate = namespace_name(replace(identity, operation_kind=kind, provider=provider))
            assert len(candidate) <= 63
            assert re.fullmatch(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?", candidate)
            assert candidate != "default" and not candidate.startswith("kube-")


def test_namespace_identity_includes_both_full_uuids_kind_and_provider(identity):
    others = (
        replace(identity, application_id=UUID(int=identity.application_id.int ^ 1)),
        replace(identity, operation_id=UUID(int=identity.operation_id.int ^ 1)),
        replace(identity, operation_kind="deployment"),
        replace(identity, provider=Provider.OCI),
    )
    assert len({namespace_name(item) for item in (identity, *others)}) == 5


@pytest.mark.parametrize("changes, message", [
    ({"application_id": "default"}, "application_id"),
    ({"operation_id": "kube-system"}, "operation_id"),
    ({"operation_id": UUID(int=0)}, "operation_id"),
    ({"application_id": UUID(int=0)}, "application_id"),
    ({"operation_kind": "job"}, "operation_kind"),
    ({"operation_kind": "evaluation/kube-public"}, "operation_kind"),
    ({"provider": "aws"}, "provider"),
    ({"provider": None}, "provider"),
])
def test_invalid_workload_identity_is_rejected(identity, changes, message):
    with pytest.raises(ValueError, match=message):
        replace(identity, **changes)


def test_manifests_reference_one_namespace_and_have_matching_ownership(identity, application):
    namespace = namespace_manifest(identity)
    quota = resource_quota_manifest(identity, application)
    namespace, quota = list(yaml.safe_load_all(yaml.safe_dump_all([namespace, quota])))

    assert (namespace["apiVersion"], namespace["kind"]) == ("v1", "Namespace")
    assert (quota["apiVersion"], quota["kind"]) == ("v1", "ResourceQuota")
    assert "namespace" not in namespace["metadata"]
    assert namespace["metadata"]["name"] == quota["metadata"]["namespace"] == namespace_name(identity)
    assert quota["metadata"]["name"] == "cloudfusion-workload"
    assert namespace["metadata"]["labels"] == quota["metadata"]["labels"] == {
        "app.kubernetes.io/managed-by": "cloudfusion",
        "cloudfusion.io/application-id": str(identity.application_id),
        "cloudfusion.io/operation-kind": "evaluation",
        "cloudfusion.io/operation-id": str(identity.operation_id),
        "cloudfusion.io/provider": "aws",
    }
    assert quota["spec"]["hard"] == resource_quota_hard(application)


def test_aggregates_chart_quantities_with_rollout_capacity(application):
    values = map_helm_values(application, image_repository="registry.example/web-api", image_tag="v1")
    assert values["replicaCount"] == 2
    assert values["resources"] == {
        "requests": {"cpu": "250m", "memory": "128Mi"},
        "limits": {"cpu": "1", "memory": "1Gi"},
    }
    assert resource_quota_hard(application) == {
        "pods": "4",
        "requests.cpu": "1000m",
        "limits.cpu": "4000m",
        "requests.memory": "512Mi",
        "limits.memory": "4096Mi",
    }


@pytest.mark.parametrize("replicas", [1, 2, 3, 4, 5, 8, 9, 10])
def test_pod_limit_covers_rounded_surge_and_terminating_generation(application, replicas):
    config = application.model_copy(update={"replicas": replicas})
    slots = int(resource_quota_hard(config)["pods"])
    assert slots == replicas * 2
    assert slots >= replicas + (replicas + 3) // 4


def test_upgrade_quota_covers_larger_replica_count_and_resources_from_either_generation(application):
    target = ApplicationConfig.model_validate({
        **application.model_dump(),
        "replicas": 4,
        "resources": {
            "cpu_request": "100m",
            "cpu_limit": "2",
            "memory_request": "256Mi",
            "memory_limit": "512Mi",
        },
    })
    expected = {
        "pods": "8",
        "requests.cpu": "2000m",
        "limits.cpu": "16000m",
        "requests.memory": "2048Mi",
        "limits.memory": "8192Mi",
    }
    assert resource_quota_hard(target, previous_config=application) == expected
    assert resource_quota_hard(application, previous_config=target) == expected


def test_accepts_application_api_read_model(identity, application):
    now = datetime.now(timezone.utc)
    record = ApplicationRead(**application.model_dump(), id=identity.application_id, created_at=now, updated_at=now)
    assert resource_quota_hard(record) == resource_quota_hard(application)


def test_rejects_provider_outside_application_configuration(identity, application):
    config = application.model_copy(update={"target_providers": [Provider.OCI]})
    with pytest.raises(ValueError, match="provider"):
        resource_quota_manifest(identity, config)


def test_local_evaluation_quota_accepts_application_with_both_cloud_providers(identity, application):
    local = replace(identity, provider="local")
    assert application.target_providers == [Provider.AWS, Provider.OCI]

    quota = resource_quota_manifest(local, application)

    assert quota["metadata"]["namespace"] == namespace_name(local)
    assert quota["metadata"]["labels"] == namespace_manifest(local)["metadata"]["labels"]
    assert quota["metadata"]["labels"]["cloudfusion.io/target"] == "local"
    assert "cloudfusion.io/provider" not in quota["metadata"]["labels"]
    assert quota["spec"]["hard"] == resource_quota_hard(application)


@pytest.mark.parametrize("replicas", [0, 11])
def test_rejects_invalid_copied_replica_count(application, replicas):
    with pytest.raises(ValidationError, match="replicas"):
        resource_quota_hard(application.model_copy(update={"replicas": replicas}))


@pytest.mark.parametrize("override, error", [
    ({"cpu_request": "500u"}, "millicores"),
    ({"cpu_request": "2", "cpu_limit": "1"}, "CPU requests"),
    ({"cpu_limit": "5"}, "CPU requests"),
    ({"memory_request": "512M"}, "Mi or Gi"),
    ({"memory_request": "8Mi"}, "Memory requests"),
    ({"memory_request": "2Gi", "memory_limit": "1Gi"}, "Memory requests"),
    ({"memory_limit": "9Gi"}, "Memory requests"),
])
def test_revalidates_resource_config_in_both_generations(application, override, error):
    invalid_resources = application.resources.model_copy(update=override)
    invalid = application.model_copy(update={"resources": invalid_resources})
    with pytest.raises(ValidationError, match=error):
        resource_quota_hard(invalid)
    with pytest.raises(ValidationError, match=error):
        resource_quota_hard(application, previous_config=invalid)


def test_requires_application_config(application):
    with pytest.raises(TypeError, match="ApplicationConfig"):
        resource_quota_hard(application.model_dump())
