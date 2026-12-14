import base64
import hashlib
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path
from unittest.mock import Mock, call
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


@pytest.fixture
def cloud_payload(payload):
    return {**payload, "schema_version": 2, "execution_mode": "CLOUD", "platforms": {
        "linux/amd64": {"manifest_digest": DIGEST, "config_digest": "sha256:" + "2" * 64,
                        "smoke_test": "native"},
    }}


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
        "", DIGEST, f"uniquetag: digest: {DIGEST} size: 123",
        json.dumps({"digest": DIGEST}),
    ])
    monkeypatch.setattr(build, "run", runner)
    build.publish()
    login = runner.call_args_list[0]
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


def test_partial_failure_keeps_both_results_and_reuses_exact_digest(monkeypatch, tmp_path, policy, cloud_payload):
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
    verification = Mock(return_value=[DIGEST])
    monkeypatch.setattr(deploy, "verify_cloud_runtime", verification)
    preflight = Mock()
    monkeypatch.setattr(deploy, "check_context", preflight)
    assert deploy.deploy_all(cloud_payload, policy, 7, str(secret), "CLOUD") == "partial"
    assert verification.call_count == 2
    assert preflight.call_args_list == [
        call("eks-demo", "https://eks.example.test"),
        call("oke-demo", "https://10.0.5.12:6443"),
    ]
    report = json.loads(Path("artifacts/deployment-result.json").read_text())
    assert [row["status"] for row in report["providers"]] == ["succeeded", "failed"]
    assert report["providers"][1]["error"]["stage"] == "HTTP health"
    assert report["providers"][1]["rollback_status"] == "new_release_removed"
    assert all(row["cpu_architecture"] == "amd64" for row in report["providers"])
    assert all(row["image_digest"] == DIGEST for row in report["providers"])
    assert len({row["namespace"] for row in report["providers"]}) == 2
    for cluster in clusters.values():
        assert cluster.values["image"]["digest"] == DIGEST
        assert cluster.values["imagePullSecrets"] == [{"name": deploy.PULL_SECRET}]
        assert cluster.ensure_quota.call_args.args[0]["spec"]["hard"]["pods"] == "2"


def test_missing_pull_credential_fails_before_cluster_access(monkeypatch, tmp_path, policy, cloud_payload):
    monkeypatch.chdir(tmp_path)
    cluster = Mock()
    monkeypatch.setattr(deploy, "Cluster", cluster)
    with pytest.raises(PipelineError, match="read-only GHCR image-pull"):
        deploy.deploy_all(cloud_payload, policy, 7, "missing-config", "CLOUD")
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


def test_cloud_requires_all_requested_targets_and_never_uses_local(monkeypatch, tmp_path, policy, cloud_payload):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(deploy, "pull_config", Mock())
    monkeypatch.setattr(deploy, "check_context", Mock())
    monkeypatch.setattr(deploy, "Cluster", Mock())
    policy.cloud_targets.pop(Provider.OCI)
    with pytest.raises(PipelineError, match=r"OCI cloud preflight target configuration failed \(target_missing\)"):
        deploy.deploy_all(cloud_payload, policy, 7, "unused", "CLOUD")
    deploy.Cluster.assert_not_called()
    deploy.check_context.assert_not_called()
    report = json.loads(Path("artifacts/deployment-result.json").read_text())
    assert report["error_code"] == "cloud_unavailable"
    assert {row["status"] for row in report["providers"]} == {"not_run"}
    with pytest.raises(PipelineError, match="EXECUTION_MODE"):
        deploy.deploy_all(cloud_payload, policy, 7, "unused", "SIMULATED")


@pytest.mark.parametrize(("name", "server", "skip_tls", "message"), [
    ("kind-aliased", "https://eks.example.test", False, "endpoint_mismatch"),
    ("eks-demo", "https://127.0.0.1:6443", False, "endpoint_mismatch"),
    ("eks-demo", "https://eks.example.test", True, "insecure_kubeconfig"),
])
def test_cloud_preflight_rejects_kind_wrong_endpoint_and_disabled_tls(monkeypatch, name, server, skip_tls, message):
    runner = Mock(return_value=json.dumps({"clusters": [
        {"name": name, "cluster": {"server": server, "insecure-skip-tls-verify": skip_tls}},
    ]}))
    monkeypatch.setattr(deploy, "run", runner)
    with pytest.raises(PipelineError, match=message):
        deploy.check_context("eks-demo", "https://eks.example.test")
    assert runner.call_count == 1


def kubeconfig_result(context, endpoint):
    return subprocess.CompletedProcess([], 0, json.dumps({"clusters": [
        {"name": context, "cluster": {"server": endpoint}},
    ]}), "")


@pytest.mark.parametrize("failures", [[], [
    subprocess.TimeoutExpired("kubectl", 60, stderr=b"private output"),
    subprocess.CompletedProcess([], 1, "", "Unable to connect to the server: connection reset by peer"),
]], ids=["ready-first-attempt", "recovers-after-timeout-and-reset"])
def test_cloud_readiness_success_uses_bounded_requests(monkeypatch, failures):
    runner = Mock(side_effect=[kubeconfig_result("eks-demo", "https://eks.example.test/"), *failures,
                               subprocess.CompletedProcess([], 0, "ok\n", "")])
    sleep = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    monkeypatch.setattr(deploy.time, "sleep", sleep)

    deploy.check_context("eks-demo", "https://eks.example.test")

    assert runner.call_args_list[0].kwargs["timeout"] == 12
    attempts = runner.call_args_list[1:]
    assert len(attempts) == 1 + len(failures)
    for attempt in attempts:
        assert attempt.args[0] == ["kubectl", "--context", "eks-demo", "--request-timeout=45s", "get", "--raw", "/readyz"]
        assert attempt.kwargs["timeout"] == 60
    assert sleep.call_args_list == [call(seconds) for seconds in range(1, len(failures) + 1)]


def test_cloud_preflight_exhaustion_records_sanitized_provider_failure(monkeypatch, tmp_path, policy, cloud_payload):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(deploy, "pull_config", Mock(return_value="test"))
    cluster = Mock()
    sleep = Mock()
    monkeypatch.setattr(deploy, "Cluster", cluster)
    monkeypatch.setattr(deploy.time, "sleep", sleep)
    timeout = subprocess.CompletedProcess(
        [], 1, "", "Get https://private-endpoint/readyz?token=private: context deadline exceeded",
    )
    runner = Mock(side_effect=[kubeconfig_result("eks-demo", "https://eks.example.test"), *([timeout] * 3)])
    monkeypatch.setattr(subprocess, "run", runner)

    with pytest.raises(PipelineError, match=r"AWS cloud preflight API readiness failed \(timeout\), attempts=3") as error:
        deploy.deploy_all(cloud_payload, policy, 7, "unused", "CLOUD")

    assert runner.call_count == 4
    assert sleep.call_args_list == [call(1), call(2)]
    cluster.assert_not_called()
    result = json.loads(Path("artifacts/deployment-result.json").read_text())
    assert result["status"] == "failed" and result["error_code"] == "cloud_unavailable"
    assert result["error"] == str(error.value)
    assert "private" not in result["error"]
    assert all(row["status"] == "not_run" for row in result["providers"])


@pytest.mark.parametrize(("stderr", "category"), [
    ("Error from server (Forbidden)", "authorization"),
    ("Error from server (Unauthorized)", "authentication"),
    ("Unable to connect to the server: x509: certificate signed by unknown authority", "tls"),
    ("Unexpected stderr from kubectl", "command_failed"),
])
def test_cloud_readiness_refuses_to_retry_nontransient_failures(monkeypatch, stderr, category):
    runner = Mock(side_effect=[kubeconfig_result("oke-demo", "https://10.0.5.12:6443"),
                               subprocess.CompletedProcess([], 1, "", stderr)])
    sleep = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    monkeypatch.setattr(deploy.time, "sleep", sleep)
    with pytest.raises(PipelineError, match=rf"API readiness failed \({category}\), attempts=1") as error:
        deploy.check_context("oke-demo", "https://10.0.5.12:6443")
    assert stderr not in str(error.value)
    assert runner.call_count == 2
    sleep.assert_not_called()


def test_local_readiness_keeps_original_timeout_and_single_attempt(monkeypatch):
    runner = Mock(side_effect=[kubeconfig_result("kind-demo", "https://127.0.0.1:6443"),
                               subprocess.TimeoutExpired("kubectl", 12)])
    sleep = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    monkeypatch.setattr(deploy.time, "sleep", sleep)
    with pytest.raises(PipelineError):
        deploy.check_context("kind-demo")
    assert runner.call_count == 2
    assert runner.call_args.args[0] == ["kubectl", "--context", "kind-demo", "--request-timeout=10s", "get", "--raw", "/readyz"]
    assert runner.call_args.kwargs["timeout"] == 12
    sleep.assert_not_called()


def test_test_container_exit_blocks_publication_and_cleans_exact_container(monkeypatch, tmp_path, payload):
    monkeypatch.chdir(tmp_path)
    write_json(build.STATE, {**payload, "attempts": 2, "delay": 1, "timeout": 2})
    container = "c" * 64
    info = {"Id": DIGEST, "Os": "linux", "Architecture": "amd64",
            "Config": {"Labels": {build.LABEL: BUILD}, "User": "101"}}
    runner = Mock(side_effect=[
        "x86_64", json.dumps(info), container, container, "127.0.0.1:41000", "false",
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
        "", DIGEST, f"unique: digest: {DIGEST}", json.dumps({"digest": "sha256:" + "c" * 64}),
    ])
    monkeypatch.setattr(build, "run", runner)
    with pytest.raises(PipelineError, match="does not match"):
        build.publish()
    assert not Path("artifacts/build-result.json").exists()
    assert not Path(runner.call_args.kwargs["env"]["DOCKER_CONFIG"]).exists()


@pytest.fixture
def build_workspace(monkeypatch, tmp_path, payload):
    monkeypatch.chdir(tmp_path)
    (build.WORK / "source").mkdir(parents=True)
    (build.WORK / "source" / "Dockerfile").write_text("FROM scratch")
    return {**payload, "execution_mode": "CLOUD", "attempts": 1, "delay": 1, "timeout": 2}


def loaded_image(image_id=DIGEST):
    return {"Id": image_id, "Os": "linux", "Architecture": "amd64",
            "Config": {"Labels": {build.LABEL: BUILD}, "User": "101"}}


def write_buildx_metadata(command, metadata):
    write_json(Path(command[command.index("--metadata-file") + 1]), metadata)


@pytest.mark.parametrize("mode", ["LOCAL", "CLOUD"])
def test_build_loads_one_native_amd64_image(monkeypatch, build_workspace, mode):
    state = {**build_workspace, "execution_mode": mode}
    config_digest = "sha256:" + "2" * 64

    def docker(command, **_kwargs):
        if command[:3] == ["docker", "buildx", "build"]:
            assert ("--metadata-file" in command) == (mode == "CLOUD")
            if mode == "CLOUD":
                write_buildx_metadata(command, {
                    "buildx.build.ref": "default/default/cachedbuild",
                    "containerimage.config.digest": config_digest,
                    "containerimage.digest": DIGEST,
                    "containerimage.descriptor": {"mediaType": "application/vnd.oci.image.manifest.v1+json",
                                                  "digest": DIGEST, "size": 506},
                })
            return ""
        assert command[:3] == ["docker", "image", "inspect"]
        return json.dumps(loaded_image())

    runner = Mock(side_effect=docker)
    monkeypatch.setattr(build, "run", runner)
    write_json(build.STATE, state)
    build.build()
    commands = [call.args[0] for call in runner.call_args_list if "buildx" in call.args[0]]
    assert len(commands) == 1
    command = commands[0]
    assert command[command.index("--platform") + 1] == "linux/amd64"
    assert "--load" in command
    assert command[command.index("--tag") + 1] == build.tag_ref(state)
    saved = json.loads(build.STATE.read_text())
    if mode == "CLOUD":
        assert saved["built_image"] == {"image_id": DIGEST, "config_digest": config_digest}
    else:
        assert runner.call_count == 1 and "built_image" not in saved


@pytest.mark.parametrize("annotation_present", [True, False], ids=["descriptor-annotation", "no-config-digest"])
def test_cloud_tracks_the_tested_config_when_top_level_digest_is_absent(
    monkeypatch, build_workspace, policy, annotation_present,
):
    state = build_workspace
    image_id = "sha256:" + "5" * 64
    config = json.dumps({"architecture": "amd64", "os": "linux",
                         "config": loaded_image()["Config"], "rootfs": {"type": "layers", "diff_ids": []}}).encode()
    config_digest = "sha256:" + hashlib.sha256(config).hexdigest()
    descriptor = {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": image_id, "size": 506}
    if annotation_present:
        descriptor["annotations"] = {"config.digest": config_digest}
    container = "c" * 64
    saved_archives = []

    def docker_build(command, **_kwargs):
        match command[:3]:
            case ["docker", "buildx", "build"]:
                write_buildx_metadata(command, {"buildx.build.ref": "default/default/missingconfigkey",
                                                "containerimage.digest": image_id,
                                                "containerimage.descriptor": descriptor})
                return ""
            case ["docker", "image", "inspect"]:
                return json.dumps(loaded_image(image_id))
            case ["docker", "image", "save"]:
                assert not annotation_present and command[-1] == image_id
                path = Path(command[4])
                saved_archives.append(path)
                config_path = f"blobs/sha256/{config_digest.split(':')[1]}"
                manifest = [{"Config": config_path, "RepoTags": [build.tag_ref(state)], "Layers": []}]
                with tarfile.open(path, "w") as archive:
                    for name, data in (("manifest.json", json.dumps(manifest).encode()), (config_path, config)):
                        member = tarfile.TarInfo(name)
                        member.size = len(data)
                        archive.addfile(member, io.BytesIO(data))
                return ""
            case _:
                pytest.fail(f"Unexpected mocked build command {command[:3]}")

    write_json(build.STATE, state)
    monkeypatch.setattr(build, "run", docker_build)
    build.build()
    assert json.loads(build.STATE.read_text())["built_image"] == {"image_id": image_id, "config_digest": config_digest}
    assert len(saved_archives) == (0 if annotation_present else 1)
    assert all(not path.exists() for path in saved_archives)

    smoke = Mock(side_effect=["x86_64", json.dumps(loaded_image(image_id)), container, container,
                              "127.0.0.1:41000", "true", "true", container, ""])
    monkeypatch.setattr(build, "run", smoke)
    monkeypatch.setattr(build, "http_healthy", Mock(return_value=True))
    build.test_application()
    assert smoke.call_args_list[2].args[0][-1] == image_id

    monkeypatch.setenv("CF_GHCR_USER", "test-user")
    monkeypatch.setenv("CF_GHCR_TOKEN", "fake-secret")
    manifest = {"mediaType": descriptor["mediaType"], "config": {"digest": config_digest}}
    publisher = Mock(side_effect=["", image_id, f"digest: {DIGEST}", json.dumps({"digest": DIGEST}), json.dumps(manifest)])
    monkeypatch.setattr(build, "run", publisher)
    build.publish()
    artifact = json.loads((build.ARTIFACTS / "build-result.json").read_text())
    assert artifact["platforms"]["linux/amd64"] == {
        "manifest_digest": DIGEST, "config_digest": config_digest, "smoke_test": "native",
    }
    assert publisher.call_args.args[0][-1] == artifact["image_reference"] == state["image_reference"]
    deploy.validate_artifact(artifact, policy, 7, "CLOUD")


@pytest.mark.parametrize(("content", "expected"), [
    (None, "metadata file is missing"),
    (b'{"secret-looking-value":', "valid JSON"),
    (b'\xff', "valid JSON"),
    (b'["secret-looking-value"]', "must be a JSON object"),
    (b'{"containerimage.config.digest": "secret-looking-value"}', "containerimage.config.digest is not a canonical"),
    (b'{"containerimage.config.digest": null}', "containerimage.config.digest is not a canonical"),
    (b'{"containerimage.descriptor": "secret-looking-value"}', "containerimage.descriptor must be an object"),
    (b'{"containerimage.descriptor": {"annotations": []}}', "annotations must be an object"),
    (json.dumps({"containerimage.config.digest": DIGEST, "containerimage.descriptor": {
        "annotations": {"config.digest": "sha256:" + "2" * 64},
    }}).encode(), "conflicting image config digests"),
])
def test_build_reports_metadata_errors_without_showing_metadata(monkeypatch, build_workspace, capsys, content, expected):
    write_json(build.STATE, build_workspace)

    def docker(command, **_kwargs):
        assert command[:3] == ["docker", "buildx", "build"]
        if content is not None:
            Path(command[command.index("--metadata-file") + 1]).write_bytes(content)

    runner = Mock(side_effect=docker)
    monkeypatch.setattr(build, "run", runner)
    monkeypatch.setattr(sys, "argv", ["build_application.py", "build"])
    monkeypatch.setattr(build.signal, "signal", Mock())
    assert build.main() == 1
    error = capsys.readouterr().err
    assert expected in error and "secret-looking-value" not in error
    assert "Invalid or missing pipeline data" not in error
    assert "built_image" not in json.loads(build.STATE.read_text())
    runner.assert_called_once()


def test_cloud_build_rejects_missing_digest_when_archive_cannot_prove_config(monkeypatch, build_workspace):
    write_json(build.STATE, build_workspace)

    def docker(command, **_kwargs):
        if command[:3] == ["docker", "buildx", "build"]:
            write_buildx_metadata(command, {"buildx.build.ref": "default/default/build", "containerimage.digest": DIGEST})
        elif command[:3] == ["docker", "image", "inspect"]:
            return json.dumps(loaded_image())
        else:
            assert command[:3] == ["docker", "image", "save"]
            Path(command[4]).write_bytes(b"invalid tar content")

    monkeypatch.setattr(build, "run", docker)
    with pytest.raises(PipelineError, match="did not provide one readable image config"):
        build.build()
    assert "built_image" not in json.loads(build.STATE.read_text())


def test_cloud_build_rejects_non_amd64_image_before_recording_digest(monkeypatch, build_workspace):
    write_json(build.STATE, build_workspace)

    def docker(command, **_kwargs):
        if command[:3] == ["docker", "buildx", "build"]:
            write_buildx_metadata(command, {"buildx.build.ref": "default/default/build", "containerimage.digest": DIGEST})
            return ""
        assert command[:3] == ["docker", "image", "inspect"]
        return json.dumps({**loaded_image(), "Architecture": "arm64"})

    monkeypatch.setattr(build, "run", docker)
    with pytest.raises(PipelineError, match="does not match linux/amd64"):
        build.build()
    assert "built_image" not in json.loads(build.STATE.read_text())


@pytest.mark.parametrize("mode", ["LOCAL", "CLOUD"])
def test_only_one_native_smoke_test(monkeypatch, tmp_path, payload, mode):
    monkeypatch.chdir(tmp_path)
    write_json(build.STATE, {**payload, "execution_mode": mode})
    monkeypatch.setattr(build, "run", Mock(return_value="x86_64"))
    smoke = Mock(return_value=DIGEST)
    monkeypatch.setattr(build, "smoke_test", smoke)

    build.test_application()

    smoke.assert_called_once()
    assert json.loads(build.STATE.read_text())["validated_image_id"] == DIGEST


@pytest.mark.parametrize("mismatch", [None, "config", "index", "untested"])
def test_cloud_publication_requires_the_tested_single_platform_manifest(monkeypatch, tmp_path, cloud_payload, mismatch):
    monkeypatch.chdir(tmp_path)
    entries = cloud_payload["platforms"]
    config_digest = entries["linux/amd64"]["config_digest"]
    loaded_id = "sha256:" + "5" * 64
    write_json(build.STATE, {**cloud_payload, "validated_image_id": loaded_id,
                            "built_image": {"config_digest": config_digest,
                                            "image_id": DIGEST if mismatch == "untested" else loaded_id}})
    monkeypatch.setenv("CF_GHCR_USER", "test-user")
    monkeypatch.setenv("CF_GHCR_TOKEN", "fake-secret")
    manifest_type = ("application/vnd.oci.image.index.v1+json" if mismatch == "index"
                     else "application/vnd.oci.image.manifest.v1+json")
    registry_config = "sha256:" + "4" * 64 if mismatch == "config" else config_digest
    runner = Mock(side_effect=["", loaded_id, f"digest: {DIGEST}", json.dumps({"digest": DIGEST}),
                              json.dumps({"mediaType": manifest_type, "config": {"digest": registry_config}})])
    monkeypatch.setattr(build, "run", runner)
    artifact = Path("artifacts/build-result.json")
    if mismatch == "untested":
        with pytest.raises(PipelineError, match="smoke test"):
            build.publish()
        runner.assert_not_called()
    elif mismatch:
        with pytest.raises(PipelineError, match="tested image config"):
            build.publish()
    else:
        build.publish()
        report = json.loads(artifact.read_text())
        assert report["schema_version"] == 2 and report["platforms"] == entries
        assert report["image_reference"] == cloud_payload["image_reference"]
    assert artifact.exists() == (mismatch is None)
    if mismatch != "untested":
        assert runner.call_args_list[2].args[0] == ["docker", "push", build.tag_ref(cloud_payload)]
        assert runner.call_args.args[0][-1] == cloud_payload["image_reference"]


def test_registry_reads_retry_boundedly(monkeypatch):
    sleep = Mock()
    monkeypatch.setattr(build.time, "sleep", sleep)
    command = Mock(side_effect=[PipelineError("temporary"), PipelineError("temporary"), '{"digest": "value"}'])
    monkeypatch.setattr(build, "run", command)
    assert build.registry_inspect("ref", {}) == {"digest": "value"}
    assert [attempt.args[0] for attempt in sleep.call_args_list] == [1, 2]
    command.reset_mock(side_effect=True)
    command.side_effect = PipelineError("unavailable")
    with pytest.raises(PipelineError, match="three attempts"):
        build.registry_inspect("ref", {})
    assert command.call_count == 3


@pytest.mark.parametrize(("representation", "node_arch", "valid"), [
    ("manifest_digest", "amd64", True), ("config_digest", "amd64", True),
    ("unverified", "amd64", False), ("manifest_digest", "arm64", False),
])
def test_runtime_verification_accepts_only_the_verified_worker_platform(cloud_payload, representation, node_arch, valid):
    platform = cloud_payload["platforms"]["linux/amd64"]
    digest = "sha256:" + "3" * 64 if representation == "unverified" else platform[representation]
    image = cloud_payload["image_reference"]
    runtime_id = (f"containerd://{digest}" if representation == "config_digest"
                  else f"docker-pullable://{cloud_payload['image_repository']}@{digest}")
    pod = {"metadata": {}, "spec": {"nodeName": "worker", "containers": [{"name": "http", "image": image}]},
           "status": {"containerStatuses": [{"name": "http", "ready": True, "imageID": runtime_id}]}}
    cluster = Mock()
    cluster.kube.side_effect = [
        json.dumps({"items": [pod, {"metadata": {"deletionTimestamp": "old"}}]}),
        json.dumps({"status": {"nodeInfo": {"operatingSystem": "linux", "architecture": node_arch}}}),
    ]
    if valid:
        assert deploy.verify_cloud_runtime(cluster, cloud_payload, 1) == [digest]
    else:
        with pytest.raises(PipelineError, match="linux/amd64"):
            deploy.verify_cloud_runtime(cluster, cloud_payload, 1)


def test_cloud_rejects_legacy_single_platform_build(payload, policy):
    with pytest.raises(PipelineError, match="linux/amd64"):
        deploy.validate_artifact(payload, policy, 7, "CLOUD")


def test_cloud_rejects_previous_multi_platform_artifact(cloud_payload, policy):
    cloud_payload["platforms"]["linux/arm64"] = {
        "manifest_digest": "sha256:" + "3" * 64, "config_digest": "sha256:" + "4" * 64, "smoke_test": "emulated",
    }
    with pytest.raises(PipelineError, match="single-platform"):
        deploy.validate_artifact(cloud_payload, policy, 7, "CLOUD")
