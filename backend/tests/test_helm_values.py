import pytest

from app.schemas.applications import ApplicationConfig
from app.services.helm_values import map_helm_values


@pytest.fixture
def config():
    return ApplicationConfig.model_validate({
        "name": "3rd Party API_V2",
        "repository_url": "https://github.com/example/http-api",
        "branch": "release",
        "port": 9090,
        "replicas": 3,
        "health_check_endpoint": "/system/health",
        "target_providers": ["AWS", "OCI"],
        "performance": {"endpoint": "/benchmark"},
        "resources": {
            "cpu_request": "250m",
            "cpu_limit": "1",
            "memory_request": "128Mi",
            "memory_limit": "1Gi",
        },
    })


def test_maps_workload_fields_and_tag(config):
    values = map_helm_values(
        config,
        image_repository="registry.example:5000/team/api",
        image_tag="v1.2.3-rc.1",
        image_pull_policy="Always",
        image_pull_secrets=["registry.team", "mirror-registry"],
    )

    assert values == {
        "applicationName": "3rd Party API_V2",
        "image": {
            "repository": "registry.example:5000/team/api",
            "tag": "v1.2.3-rc.1",
            "pullPolicy": "Always",
        },
        "imagePullSecrets": [{"name": "registry.team"}, {"name": "mirror-registry"}],
        "containerPort": 9090,
        "replicaCount": 3,
        "resources": {
            "requests": {"cpu": "250m", "memory": "128Mi"},
            "limits": {"cpu": "1", "memory": "1Gi"},
        },
        "healthCheck": {"path": "/system/health"},
    }


def test_maps_digest_and_keeps_application_defaults():
    config = ApplicationConfig.model_validate({
        "name": "HTTP API",
        "repository_url": "https://github.com/example/http-api",
        "target_providers": ["OCI"],
    })
    digest = "sha256:" + "a" * 64
    values = map_helm_values(config, image_repository="iad.ocir.io/tenant/api", image_digest=digest)

    assert values["image"] == {
        "repository": "iad.ocir.io/tenant/api",
        "digest": digest,
        "pullPolicy": "IfNotPresent",
    }
    assert values["imagePullSecrets"] == []
    assert values["containerPort"] == 8080
    assert values["replicaCount"] == 1
    assert values["healthCheck"] == {"path": "/health"}
    assert values["resources"] == {
        "requests": {"cpu": "100m", "memory": "64Mi"},
        "limits": {"cpu": "500m", "memory": "256Mi"},
    }


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"image_tag": None}, "exactly one"),
        ({"image_digest": "sha256:" + "a" * 64}, "exactly one"),
        ({"image_tag": ""}, "image_tag"),
        ({"image_tag": "release/1"}, "image_tag"),
        ({"image_tag": None, "image_digest": "sha256:" + "A" * 64}, "sha256"),
        ({"image_tag": None, "image_digest": "sha256:abc"}, "sha256"),
        ({"image_repository": "https://registry.example/team/api"}, "repository"),
        ({"image_repository": "registry.example/team/api:tag"}, "repository"),
        ({"image_repository": "registry.example/team/api@sha256:" + "a" * 64}, "repository"),
        ({"image_pull_policy": "Sometimes"}, "pull policy"),
        ({"image_pull_secrets": ["registry/credentials"]}, "Secret names"),
        ({"image_pull_secrets": "registry"}, "Secret names"),
        ({"image_pull_secrets": ["registry", "registry"]}, "unique"),
    ],
)
def test_rejects_invalid_image_inputs(config, overrides, error):
    inputs = {"image_repository": "registry.example/team/api", "image_tag": "v1"}
    with pytest.raises(ValueError, match=error):
        map_helm_values(config, **(inputs | overrides))
