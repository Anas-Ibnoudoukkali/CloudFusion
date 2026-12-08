import base64
import json
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import pytest
import yaml

import build_application as build
import deploy_application as deploy
from app.models.status import Provider
from app.services.kubernetes_isolation import WorkloadIdentity
from pipeline_common import (
    PipelineError, Policy, bounded, github_url, image_repository, image_tag,
    require_digest, validated_config, workload_ids, write_json,
)

APP = "c8757129-4a78-4e25-8c4c-3c5460668114"
OP = "331c5845-e77e-4448-9cd9-3b5528600f7b"
BUILD = "572695eb-a6c7-4327-9a8b-58f89b07c34e"
SHA = "a" * 40
DIGEST = "sha256:" + "b" * 64


@pytest.fixture
def policy(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({
        "trusted_repositories": ["https://github.com/team/demo"],
        "ghcr_owner": "team",
        "local_context": "kind-demo",
        "cloud_targets": {
            "AWS": {"context": "eks-demo", "api_server": "https://eks.example.test"},
            "OCI": {"context": "oke-demo", "api_server": "https://10.0.5.12:6443"},
        },
    }))
    return Policy.load(path)


@pytest.fixture
def payload(policy):
    config = validated_config({
        "name": "Demo HTTP", "repository_url": "https://github.com/Team/Demo.git",
        "target_providers": ["AWS", "OCI"],
    })
    repository = image_repository(policy, UUID(APP))
    return {
        "schema_version": 1, "status": "published", "build_id": BUILD, "build_number": 7,
        "application_id": APP, "operation_kind": "evaluation", "operation_id": OP,
        "application_config": config.model_dump(mode="json"), "commit_sha": SHA,
        "image_repository": repository, "image_tag": image_tag(SHA, BUILD),
        "image_digest": DIGEST, "image_reference": f"{repository}@{DIGEST}",
    }


@pytest.mark.parametrize("url", [
    "https://github.com.evil.test/team/demo",
    "https://github.com/team/repo.git?filter=x",
    "https://x@github.com/team/demo",
    "git@github.com:team/demo.git",
    "https://github.com/team/../demo",
])
def test_rejects_unsafe_repository_urls(url):
    with pytest.raises(PipelineError, match="HTTPS GitHub"):
        github_url(url)


def test_rejects_repo_not_on_operator_allowlist(policy, payload):
    config = validated_config({**payload["application_config"], "repository_url": "https://github.com/team/demo-other"})
    with pytest.raises(PipelineError, match="allowlist"):
        policy.require_trusted(config)


@pytest.mark.parametrize("patch", [
    {"branch": "main;curl"}, {"dockerfile_path": "../Dockerfile"}, {"build_context": ".git"},
    {"port": "8080"}, {"health_check_endpoint": "//host/path"}, {"target_providers": ["AWS", "AWS"]},
    {"resources": {"cpu_request": "3", "cpu_limit": "1"}},
])
def test_uses_backend_to_reject_configuration(payload, patch):
    with pytest.raises(PipelineError, match="Invalid application configuration"):
        validated_config({**payload["application_config"], **patch})


def test_validates_identity_and_retry_settings(payload):
    config = validated_config(payload["application_config"])
    assert workload_ids(payload, config) == (UUID(APP), UUID(OP))
    with pytest.raises(PipelineError, match="UUID"):
        workload_ids({**payload, "application_id": "default"}, config)
    with pytest.raises(ValueError, match="operation_kind"):
        workload_ids({**payload, "operation_kind": "arbitrary"}, config)
    with pytest.raises(PipelineError, match="HEALTH_ATTEMPTS"):
        bounded("31", "HEALTH_ATTEMPTS", 1, 30)


def test_resolves_only_paths_inside_checked_out_repository(tmp_path):
    repo = tmp_path / "source"
    repo.mkdir()
    (repo / "Dockerfile").write_text("FROM scratch")
    (repo / "safe").symlink_to(repo / "Dockerfile")
    (repo / "outside").symlink_to(tmp_path, target_is_directory=True)
    (repo / "missing").symlink_to(tmp_path / "does-not-exist")
    assert build.checked_path(repo, ".", directory=True) == repo
    assert build.checked_path(repo, "safe", directory=False) == repo / "Dockerfile"
    with pytest.raises(PipelineError, match="inside"):
        build.checked_path(repo, "outside", directory=True)
    with pytest.raises(PipelineError, match="missing"):
        build.checked_path(repo, "missing", directory=False)
    with pytest.raises(PipelineError, match="relative"):
        build.checked_path(repo, "../Dockerfile", directory=False)


def test_git_checkout_detaches_verified_sha_and_uses_no_credential_helper(payload, monkeypatch, tmp_path):
    runner = Mock(side_effect=["", SHA + "\n", ""])
    monkeypatch.setattr(build, "run", runner)
    config = validated_config({**payload["application_config"], "branch": "release/v1"})
    assert build.checkout(config, tmp_path / "source") == SHA
    clone, resolution, detached = [call.args[0] for call in runner.call_args_list]
    assert "credential.helper=" in clone and "http.followRedirects=false" in clone
    assert "refs/remotes/origin/release/v1^{commit}" in resolution
    assert detached[-3:] == ["checkout", "--detach", SHA]


def test_valid_artifact_preserves_digest_and_operator_contexts(payload, policy):
    config, application_id, operation_id = deploy.validate_artifact(payload, policy, 7)
    assert (application_id, operation_id) == (UUID(APP), UUID(OP))
    assert config.repository_url.endswith("Team/Demo.git")
    assert policy.local_context == "kind-demo"
    assert policy.cloud_targets[Provider.AWS].context == "eks-demo"
    assert payload["image_repository"] == f"ghcr.io/team/cloudfusion-{UUID(APP).hex}"
    assert payload["image_tag"] != image_tag(SHA, OP)


@pytest.mark.parametrize("field, value", [
    ("schema_version", 2), ("status", "failed"), ("build_number", 8),
    ("image_digest", "sha256:123"), ("image_tag", "latest"),
    ("image_reference", "ghcr.io/team/another@sha256:" + "b" * 64),
    ("image_repository", "ghcr.io/other/team/demo"),
])
def test_rejects_invalid_artifacts(payload, policy, field, value):
    with pytest.raises(PipelineError):
        deploy.validate_artifact({**payload, field: value}, policy, 7)


def test_publish_requires_a_validated_image(monkeypatch, payload):
    monkeypatch.setattr(build, "load_json", lambda _: payload)
    runner = Mock()
    monkeypatch.setattr(build, "run", runner)
    with pytest.raises(PipelineError, match="digest"):
        build.publish()
    runner.assert_not_called()


def test_publish_verifies_registry_digest_and_keeps_auth_out_of_artifacts(monkeypatch, tmp_path, payload):
    monkeypatch.chdir(tmp_path)
    write_json(build.STATE, {**payload, "validated_image_id": DIGEST})
    monkeypatch.setenv("CF_GHCR_USER", "test-user")
    monkeypatch.setenv("CF_GHCR_TOKEN", "fake-publish-secret")
    runner = Mock(side_effect=[
        DIGEST, "", f"uniquetag: digest: {DIGEST} size: 123",
        json.dumps({"digest": DIGEST}),
    ])
    monkeypatch.setattr(build, "run", runner)
    build.publish()
    login = runner.call_args_list[1]
    assert login.args[0][-1] == "--password-stdin"
    assert login.kwargs["input"] == "fake-publish-secret\n"
    assert "CF_GHCR_TOKEN" not in login.kwargs["env"]
    assert not Path(login.kwargs["env"]["DOCKER_CONFIG"]).exists()
    result_file = Path("artifacts/build-result.json")
    assert "fake-publish-secret" not in result_file.read_text()
    assert json.loads(result_file.read_text())["image_reference"] == payload["image_reference"]


def test_cleanup_only_removes_labeled_resources(monkeypatch, tmp_path, payload):
    monkeypatch.chdir(tmp_path)
    write_json(build.STATE, payload)
    runner = Mock(side_effect=["", ""])
    monkeypatch.setattr(build, "run", runner)
    build.cleanup()
    assert runner.call_count == 2
    assert all(f"label={build.LABEL}={BUILD}" in call.args[0] for call in runner.call_args_list)
    runner.reset_mock(side_effect=True)
    runner.side_effect = ["c" * 64, "", "image-id", ""]
    build.cleanup()
    assert runner.call_args_list[1].args[0][-1] == "c" * 64
    assert runner.call_args_list[3].args[0][-1] == build.tag_ref(payload)


def test_refuses_namespace_with_different_ownership(monkeypatch):
    cluster = deploy.Cluster(WorkloadIdentity(UUID(APP), "evaluation", UUID(OP), Provider.AWS), "aws-test", "test")
    monkeypatch.setattr(cluster, "kube", Mock())
    monkeypatch.setattr(cluster, "get", Mock(return_value={"metadata": {"labels": {}}}))
    apply = Mock()
    monkeypatch.setattr(cluster, "apply", apply)
    with pytest.raises(PipelineError, match="unowned"):
        cluster.ensure_namespace()
    apply.assert_not_called()


def test_rollback_checks_namespace_uid_and_release_attempt(monkeypatch):
    cluster = deploy.Cluster(WorkloadIdentity(UUID(APP), "deployment", UUID(OP), Provider.OCI), "oci-test", "attempt-1")
    cluster.namespace_uid = "uid-1"
    helm = Mock()
    monkeypatch.setattr(cluster, "helm", helm)
    get = Mock(return_value={"metadata": {"uid": "uid-2", "labels": cluster.labels}})
    monkeypatch.setattr(cluster, "get", get)
    assert cluster.rollback(None) == "skipped_namespace_changed"
    get.return_value["metadata"]["uid"] = "uid-1"
    release = {"revision": "3", "name": deploy.RELEASE}
    monkeypatch.setattr(cluster, "release", Mock(side_effect=[release, None, release, release, release, release]))
    assert cluster.rollback(None) == "skipped_release_changed"
    helm.assert_not_called()
    assert cluster.rollback({"revision": "2"}) == "previous_revision_restored"
    assert helm.call_args.args[:3] == ("rollback", deploy.RELEASE, "2")
    assert cluster.rollback(None) == "new_release_removed"
    assert helm.call_args.args[:2] == ("uninstall", deploy.RELEASE)


def test_partial_failure_keeps_both_results_and_reuses_exact_digest(monkeypatch, tmp_path, policy, payload):
    monkeypatch.chdir(tmp_path)
    secret = tmp_path / "pull-config.json"
    secret.write_text(json.dumps({"auths": {"ghcr.io": {"auth": base64.b64encode(b"test:read-only").decode()}}}))
    clusters = {}

    def fake_cluster(identity, context, attempt):
        cluster = Mock()
        cluster.existing_release.return_value = None
        cluster.deploy.side_effect = lambda path: setattr(cluster, "values", yaml.safe_load(path.read_text()))
        cluster.rollback.return_value = "new_release_removed"
        cluster.diagnostics.return_value = []
        if identity.provider == Provider.OCI:
            cluster.health.side_effect = PipelineError("HTTP health failed")
        clusters[context] = cluster
        return cluster

    monkeypatch.setattr(deploy, "Cluster", fake_cluster)
    preflight = Mock()
    monkeypatch.setattr(deploy, "check_context", preflight)
    assert deploy.deploy_all(payload, policy, 7, str(secret), "CLOUD") == "partial"
    assert preflight.call_count == 2
    report = json.loads(Path("artifacts/deployment-result.json").read_text())
    assert [row["status"] for row in report["providers"]] == ["succeeded", "failed"]
    assert report["providers"][1]["error"]["stage"] == "HTTP health"
    assert report["providers"][1]["rollback_status"] == "new_release_removed"
    assert all(row["image_digest"] == DIGEST for row in report["providers"])
    assert len({row["namespace"] for row in report["providers"]}) == 2
    for cluster in clusters.values():
        assert cluster.values["image"]["digest"] == DIGEST
        assert cluster.values["imagePullSecrets"] == [{"name": deploy.PULL_SECRET}]
        assert cluster.ensure_quota.call_args.args[0]["spec"]["hard"]["pods"] == "2"


def test_missing_pull_credential_fails_before_cluster_access(monkeypatch, tmp_path, policy, payload):
    monkeypatch.chdir(tmp_path)
    cluster = Mock()
    monkeypatch.setattr(deploy, "Cluster", cluster)
    with pytest.raises(PipelineError, match="read-only GHCR image-pull"):
        deploy.deploy_all(payload, policy, 7, "missing-config", "CLOUD")
    cluster.assert_not_called()
    result = json.loads(Path("artifacts/deployment-result.json").read_text())
    assert result["status"] == "failed"
    assert all(row["status"] == "not_run" for row in result["providers"])


@pytest.mark.parametrize("failed", [False, True])
def test_local_deploy_calls_one_target_and_has_no_provider_rows(monkeypatch, tmp_path, policy, payload, failed):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(deploy, "pull_config", Mock(return_value="test"))
    preflight = Mock()
    monkeypatch.setattr(deploy, "check_context", preflight)
    cluster = Mock(spec=deploy.Cluster)
    cluster.existing_release.return_value = None
    cluster.deploy.side_effect = lambda path: setattr(cluster, "values", yaml.safe_load(path.read_text()))
    cluster.diagnostics.return_value = []
    cluster.rollback.return_value = "new_release_removed"
    if failed:
        cluster.health.side_effect = PipelineError("HTTP health failed")
    factory = Mock(return_value=cluster)
    monkeypatch.setattr(deploy, "Cluster", factory)

    assert payload["application_config"]["target_providers"] == ["AWS", "OCI"]
    outcome = "failed" if failed else "succeeded"
    assert deploy.deploy_all(payload, policy, 7, "unused", "LOCAL") == outcome
    preflight.assert_called_once_with("kind-demo", None)
    factory.assert_called_once()
    identity, context, _ = factory.call_args.args
    assert identity.provider == "local"
    assert context == "kind-demo"
    cluster.ensure_namespace.assert_called_once_with()
    cluster.ensure_quota.assert_called_once()
    quota = cluster.ensure_quota.call_args.args[0]
    assert quota["metadata"]["labels"]["cloudfusion.io/target"] == "local"
    assert quota["spec"]["hard"]["pods"] == "2"
    cluster.deploy.assert_called_once()
    assert cluster.values["image"]["digest"] == DIGEST
    cluster.kube.assert_called_once_with("rollout", "status", "deployment/app-workload", "--timeout=90s", timeout=100)
    cluster.health.assert_called_once()
    report = json.loads(Path("artifacts/deployment-result.json").read_text())
    assert report["local"]["status"] == outcome
    assert report["local"]["readiness_status"] == "ready"
    assert report["local"]["health_status"] == ("failed" if failed else "healthy")
    assert "provider" not in report["local"] and "providers" not in report
    assert report["local"]["namespace"].startswith("cf-evaluation-local-")
    assert quota["metadata"]["namespace"] == report["local"]["namespace"]
    if failed:
        cluster.rollback.assert_called_once_with(None)
        assert report["local"]["error"]["stage"] == "HTTP health"
        assert report["local"]["rollback_status"] == "new_release_removed"
    else:
        cluster.rollback.assert_not_called()


def test_cloud_requires_all_requested_targets_and_never_uses_local(monkeypatch, tmp_path, policy, payload):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(deploy, "pull_config", Mock())
    monkeypatch.setattr(deploy, "check_context", Mock())
    monkeypatch.setattr(deploy, "Cluster", Mock())
    policy.cloud_targets.pop(Provider.OCI)
    with pytest.raises(PipelineError, match="Cloud infrastructure is not configured or ready"):
        deploy.deploy_all(payload, policy, 7, "unused", "CLOUD")
    deploy.Cluster.assert_not_called()
    deploy.check_context.assert_not_called()
    report = json.loads(Path("artifacts/deployment-result.json").read_text())
    assert report["error_code"] == "cloud_unavailable"
    assert {row["status"] for row in report["providers"]} == {"not_run"}
    with pytest.raises(PipelineError, match="EXECUTION_MODE"):
        deploy.deploy_all(payload, policy, 7, "unused", "SIMULATED")


@pytest.mark.parametrize(("name", "server", "skip_tls"), [
    ("kind-aliased", "https://eks.example.test", False),
    ("eks-demo", "https://127.0.0.1:6443", False),
    ("eks-demo", "https://eks.example.test", True),
])
def test_cloud_preflight_rejects_kind_wrong_endpoint_and_disabled_tls(monkeypatch, name, server, skip_tls):
    runner = Mock(return_value=json.dumps({"clusters": [
        {"name": name, "cluster": {"server": server, "insecure-skip-tls-verify": skip_tls}},
    ]}))
    monkeypatch.setattr(deploy, "run", runner)
    with pytest.raises(PipelineError):
        deploy.check_context("eks-demo", "https://eks.example.test")
    assert runner.call_count == 1


def test_test_container_exit_blocks_publication_and_cleans_exact_container(monkeypatch, tmp_path, payload):
    monkeypatch.chdir(tmp_path)
    write_json(build.STATE, {**payload, "attempts": 2, "delay": 1, "timeout": 2})
    container = "c" * 64
    info = {"Id": DIGEST, "Config": {"Labels": {build.LABEL: BUILD}, "User": "101"}}
    runner = Mock(side_effect=[
        json.dumps(info), container, container, "127.0.0.1:41000", "false",
        container, "startup failure", container, "",
    ])
    monkeypatch.setattr(build, "run", runner)
    with pytest.raises(PipelineError, match="exited"):
        build.test_application()
    assert "validated_image_id" not in json.loads(build.STATE.read_text())
    assert runner.call_args.args[0] == ["docker", "container", "rm", "--force", "--volumes", container]


def test_registry_mismatch_never_writes_a_publish_artifact(monkeypatch, tmp_path, payload):
    monkeypatch.chdir(tmp_path)
    write_json(build.STATE, {**payload, "validated_image_id": DIGEST})
    monkeypatch.setenv("CF_GHCR_USER", "local-user")
    monkeypatch.setenv("CF_GHCR_TOKEN", "fake-publish-secret")
    runner = Mock(side_effect=[
        DIGEST, "", f"unique: digest: {DIGEST}", json.dumps({"digest": "sha256:" + "c" * 64}),
    ])
    monkeypatch.setattr(build, "run", runner)
    with pytest.raises(PipelineError, match="does not match"):
        build.publish()
    assert not Path("artifacts/build-result.json").exists()
    assert not Path(runner.call_args.kwargs["env"]["DOCKER_CONFIG"]).exists()
