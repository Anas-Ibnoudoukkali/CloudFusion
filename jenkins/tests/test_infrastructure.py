import hashlib
import json
import re
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

import infrastructure as infra
from app.models.status import Provider
from pipeline_common import Policy

AWS = {"region": "us-east-1", "bucket": "test-bucket", "key": "demo/terraform.tfstate",
       "use_lockfile": True, "encrypt": True}
OCI = {"region": "us-ashburn-1", "namespace": "test-namespace",
       "bucket": "test-bucket", "key": "demo/terraform.tfstate"}
S3_DEFAULTS = {"use_lockfile": True, "encrypt": True}


@pytest.fixture
def repository(tmp_path):
    infra.write_json(tmp_path / infra.POLICY_PATH, {
        "AWS": {"root": "infrastructure/terraform/aws", "backend": "s3"},
        "OCI": {"root": "infrastructure/terraform/oci", "backend": "oci"},
    })
    for provider, config in (("AWS", S3_DEFAULTS), ("OCI", {})):
        root = tmp_path / infra.TERRAFORM_TREE / provider.lower()
        root.mkdir(parents=True)
        (root / "main.tf").touch()
        (root / ".terraform.lock.hcl").touch()
        infra.write_json(root / "backend.tf.json", {"terraform": {"backend": {infra.BACKENDS[provider]: config}}})
    return tmp_path


@pytest.mark.parametrize("provider, action", [("GCP", "plan"), ("aws", "apply"), ("OCI", "auto-approve"), ("AWS", None)])
def test_rejects_invalid_parameters(provider, action):
    with pytest.raises(infra.InfraError):
        infra.parameters(provider, action)


@pytest.mark.parametrize("provider, config", [("AWS", AWS), ("OCI", OCI)])
def test_provider_roots_and_remote_backend(repository, provider, config):
    root = infra.target_root(repository, provider)
    assert root == repository / infra.TERRAFORM_TREE / provider.lower()
    location = {key: value for key, value in config.items() if key not in S3_DEFAULTS}
    assert infra.backend_config(root, provider, location) == config


@pytest.mark.parametrize("value", ["../terraform/aws", "/etc", "infrastructure/terraform/../aws"])
def test_policy_rejects_root_escape(repository, value):
    policy = infra.read_json(repository / infra.POLICY_PATH)
    policy["AWS"]["root"] = value
    infra.write_json(repository / infra.POLICY_PATH, policy)
    with pytest.raises(infra.InfraError, match="below"):
        infra.target_root(repository, "AWS")


def test_policy_rejects_symlink_root(repository):
    policy = infra.read_json(repository / infra.POLICY_PATH)
    policy["AWS"]["root"] = "infrastructure/terraform/link"
    (repository / policy["AWS"]["root"]).symlink_to(repository / infra.TERRAFORM_TREE / "aws")
    infra.write_json(repository / infra.POLICY_PATH, policy)
    with pytest.raises(infra.InfraError, match="symlink"):
        infra.target_root(repository, "AWS")


def test_clear_missing_configuration_and_lock_errors(repository):
    root = repository / infra.TERRAFORM_TREE / "aws"
    (root / ".terraform.lock.hcl").unlink()
    with pytest.raises(infra.InfraError, match="lockfile"):
        infra.target_root(repository, "AWS")
    (root / "main.tf").unlink()
    with pytest.raises(infra.InfraError, match="configuration is missing"):
        infra.target_root(repository, "AWS")


@pytest.mark.parametrize("patch", [{"use_lockfile": False}, {"encrypt": False}, {"secret_key": "fake"}, {"bucket": ""}])
def test_requires_explicit_locked_s3_backend(repository, patch):
    root = infra.target_root(repository, "AWS")
    location = {key: value for key, value in AWS.items() if key not in S3_DEFAULTS}
    with pytest.raises(infra.InfraError, match="remote state"):
        infra.backend_config(root, "AWS", location | patch)
    infra.write_json(root / "backend.tf.json", {"terraform": {"backend": {"s3": S3_DEFAULTS | patch}}})
    with pytest.raises(infra.InfraError, match="backend defaults"):
        infra.backend_config(root, "AWS", location)


@pytest.mark.parametrize("provider,backend", [("AWS", AWS), ("OCI", OCI)])
def test_prepare_stages_only_bound_inputs_and_preserves_backend_guards(repository, provider, backend):
    root = infra.target_root(repository, provider)
    (root / "danger.auto.tfvars").write_text('unbound = "ignored"')
    binding = repository / "jenkins-inputs.json"
    variables = dict.fromkeys(infra.INPUTS[provider], "test-input")
    variables["api_endpoint_cidrs"] = ["192.0.2.10/32"]
    location = {key: value for key, value in backend.items() if key not in S3_DEFAULTS}
    infra.write_json(binding, {"backend": location, "variables": variables})
    private = infra.prepare(repository, provider, "apply", "a" * 40, binding)
    try:
        assert infra.checked_private(str(private)) == private
        staged_root = private / root.relative_to(repository)
        assert not (staged_root / "danger.auto.tfvars").exists()
        assert infra.read_json(staged_root / "backend.tf.json")["terraform"]["backend"] == {infra.BACKENDS[provider]: backend}
        assert infra.read_json(private / "operator.tfvars.json") == variables
        assert infra.read_json(private / "run.json")["backend"] == backend
    finally:
        infra.clean(private, {})


@pytest.mark.parametrize("patch", [{"access_key": "blocked"}, {"api_endpoint_cidrs": "wrong type"}])
def test_operator_config_rejects_unknown_or_invalid_variables(tmp_path, patch):
    inputs = dict.fromkeys(infra.INPUTS["AWS"], "test-input")
    inputs["api_endpoint_cidrs"] = ["192.0.2.10/32"]
    file = tmp_path / "inputs.json"
    infra.write_json(file, {"backend": {}, "variables": inputs | patch})
    with pytest.raises(infra.InfraError):
        infra.operator_config(file, "AWS")


@pytest.mark.parametrize("sizing", [{"worker_ocpus": True}, {"worker_memory_gib": "4"}, {"worker_ocpus": 0}])
def test_oci_operator_config_rejects_invalid_worker_sizing(tmp_path, sizing):
    template = infra.REPO / infra.TERRAFORM_TREE / "oci/operator.json.example"
    config = infra.read_json(template)
    config["variables"].update(sizing)
    path = tmp_path / "inputs.json"
    infra.write_json(path, config)
    with pytest.raises(infra.InfraError, match="positive whole numbers"):
        infra.operator_config(path, "OCI")


def test_oci_operator_config_uses_e5_and_rejects_stale_ampere_shape(tmp_path):
    template = infra.REPO / infra.TERRAFORM_TREE / "oci/operator.json.example"
    _, variables = infra.operator_config(template, "OCI")
    assert (variables["worker_shape"], variables["worker_ocpus"], variables["worker_memory_gib"]) == (
        "VM.Standard.E5.Flex", 1, 4,
    )
    stale = infra.read_json(template)
    stale["variables"]["worker_shape"] = "VM.Standard.A1.Flex"
    path = tmp_path / "inputs.json"
    infra.write_json(path, stale)
    with pytest.raises(infra.InfraError, match="VM.Standard.E5.Flex"):
        infra.operator_config(path, "OCI")


@pytest.mark.parametrize("provider", ["AWS", "OCI"])
def test_operator_template_matches_the_provider_root(provider):
    root = infra.REPO / infra.TERRAFORM_TREE / provider.lower()
    location, variables = infra.operator_config(root / "operator.json.example", provider)
    assert set(variables) == set(re.findall(r'variable "([a-z_]+)"', (root / "variables.tf").read_text()))
    assert set(location) == ({"bucket", "key", "region", "namespace"} if provider == "OCI"
                             else {"bucket", "key", "region"})


def test_credential_env_ignores_ambient_terraform_overrides(tmp_path):
    credentials = tmp_path / "credentials"
    credentials.write_text("test fixture")
    env = infra.terraform_env(tmp_path, "AWS", {
        "CF_AWS_CREDENTIALS": str(credentials), "TF_CLI_ARGS_apply": "-lock=false",
        "TF_WORKSPACE": "production", "AWS_SECRET_ACCESS_KEY": "unbound",
    })
    assert env["AWS_SHARED_CREDENTIALS_FILE"] == str(credentials)
    assert env["TF_WORKSPACE"] == "default"
    assert "TF_CLI_ARGS_apply" not in env and "AWS_SECRET_ACCESS_KEY" not in env
    with pytest.raises(infra.InfraError, match="Missing"):
        infra.terraform_env(tmp_path, "OCI", {})


def test_plan_command_uses_lock_and_destroy_uses_saved_plan():
    root, saved = Path("/tmp/test/root"), Path("/tmp/test/plan")
    normal = infra.commands(root, saved, "apply")
    destroy = infra.commands(root, saved, "destroy")
    assert "-destroy" not in normal["plan"] and "-destroy" in destroy["plan"]
    for workflow in (normal, destroy):
        assert "-lock-timeout=60s" in workflow["plan"]
        assert "-var-file=/tmp/test/operator.tfvars.json" in workflow["plan"]
        assert workflow["execute"][2] == "apply" and workflow["execute"][-1] == str(saved)
        assert "-auto-approve" not in workflow["execute"]


@pytest.fixture
def approved_plan(tmp_path):
    file = tmp_path / "approved.tfplan"
    file.write_bytes(b"fixture only")
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    env = {"CF_APPROVAL_ACTOR": "reviewer", "CF_APPROVAL_SHA256": digest}
    state = {"provider": "AWS", "action": "apply", "phase": "planned", "plan_sha256": digest}
    return file, state, env


def test_apply_demands_approval_and_matching_saved_plan(approved_plan):
    plan, state, env = approved_plan
    assert infra.approve(state, plan, env)["actor"] == "reviewer"
    with pytest.raises(infra.InfraError, match="authenticated"):
        infra.approve(state, plan, {})
    with pytest.raises(infra.InfraError, match="saved apply or destroy"):
        infra.approve({**state, "action": "plan"}, plan, env)
    plan.write_bytes(b"changed")
    with pytest.raises(infra.InfraError, match="approved digest"):
        infra.approve(state, plan, env)


def test_destroy_requires_matching_typed_confirmation(approved_plan):
    plan, state, env = approved_plan
    state["action"] = "destroy"
    for invalid in ("", "DESTROY OCI", "destroy AWS"):
        with pytest.raises(infra.InfraError, match="confirmation"):
            infra.approve(state, plan, {**env, "CF_DESTROY_CONFIRMATION": invalid})
    assert infra.approve(state, plan, {**env, "CF_DESTROY_CONFIRMATION": "DESTROY AWS"})


@pytest.mark.parametrize("return_code", [1, 124])
def test_subprocess_failure_redacts_output(monkeypatch, tmp_path, return_code):
    runner = Mock(return_value=subprocess.CompletedProcess([], return_code, "secret state", "secret diagnostic"))
    monkeypatch.setattr(infra.subprocess, "run", runner)
    with pytest.raises(infra.InfraError, match="failed|timed out") as error:
        infra.terraform(["terraform", "apply"], step="execute", env={}, cwd=tmp_path, timeout=20)
    assert "secret" not in str(error.value)
    assert runner.call_args.args[0][:4] == ["timeout", "--signal=INT", "--kill-after=30s", "20s"]
    assert runner.call_args.kwargs["timeout"] == 60


def test_mocked_workflow_archives_only_sanitized_summary(monkeypatch, repository):
    monkeypatch.chdir(repository)
    private = repository / "private"
    private.mkdir()
    state = {"provider": "AWS", "action": "apply", "phase": "prepared", "root": "module",
             "backend": AWS, "revision": "a" * 40}
    report = {}
    calls = []

    def terraform(argv, *, step, **kwargs):
        calls.append(step)
        if step == "init":
            infra.write_json(private / "data/terraform.tfstate", {"backend": {"type": "s3", "config": AWS}})
        if step == "plan":
            (private / "approved.tfplan").write_bytes(b"mock saved plan")
        if step == "show":
            return json.dumps({
                "resource_changes": [{"address": "secret-address", "change": {"actions": ["create"]}}],
                "variables": {"credential": {"value": "sensitive-value"}},
            })
        if step == "execute":
            assert argv[-1] == str(private / "approved.tfplan")
            assert infra.read_json(private / "run.json")["phase"] == "executing"
        return ""

    monkeypatch.setattr(infra, "terraform", terraform)
    monkeypatch.setattr(infra, "terraform_env", lambda *args: {})
    for step in ("init", "validate", "plan"):
        infra.run_step(step, private, state, report, {})
    with pytest.raises(infra.InfraError, match="authenticated"):
        infra.run_step("execute", private, state, report, {})
    assert calls == ["init", "validate", "plan", "show"]
    infra.run_step("execute", private, state, report, {
        "CF_APPROVAL_ACTOR": "reviewer", "CF_APPROVAL_SHA256": report["plan_sha256"],
    })
    assert calls[-1] == "execute" and report["status"] == "applied"
    review = infra.REVIEW.read_text()
    assert '"create": 1' in review and "secret-address" not in review and "sensitive-value" not in review


def test_jenkins_has_distinct_operator_gates():
    pipeline = (infra.REPO / "jenkins/pipelines/infrastructure.Jenkinsfile").read_text()
    assert "disableConcurrentBuilds()" in pipeline
    assert "agent { label 'cloudfusion-infra' }" in pipeline
    assert "cloudfusion-local" not in pipeline
    assert "submitter: 'cloudfusion-infra-apply'" in pipeline
    assert "submitter: 'cloudfusion-infra-destroy'" in pipeline
    assert pipeline.index("stage('Confirm destroy')") < pipeline.index("infraStep('execute')")


def test_cloud_deploy_and_local_build_use_separate_agents():
    deploy = (infra.REPO / "jenkins/pipelines/deploy.Jenkinsfile").read_text()
    build = (infra.REPO / "jenkins/pipelines/build-publish.Jenkinsfile").read_text()
    assert '''agent { label "${params.EXECUTION_MODE == 'CLOUD' ? 'cloudfusion-cloud-deploy' : 'cloudfusion-local'}" }''' in deploy
    assert "agent { label 'cloudfusion-local' }" in build
    assert "cloudfusion-cloud-deploy" not in build
    assert "credentialsId: 'ghcr-credentials'" in build and "ghcr-credentials" not in deploy
    assert "credentialsId: 'ghcr-pull-dockerconfig'" in deploy and "ghcr-pull-dockerconfig" not in build

    # Load the operator policy through the deployment validator so both targets
    # must have distinct non-Kind contexts and pinned HTTPS API endpoints.
    policy = Policy.load(infra.REPO / "jenkins/policy.json")
    assert set(policy.cloud_targets) == {Provider.AWS, Provider.OCI}


def test_cleanup_keeps_recovery_state_but_discards_plan_and_backend_cache(monkeypatch, tmp_path):
    private = tmp_path / "run"
    root = private / infra.TERRAFORM_TREE / "aws"
    root.mkdir(parents=True)
    recovered = tmp_path / "recovery"
    recovered.mkdir(mode=0o700)
    monkeypatch.setattr(infra.tempfile, "mkdtemp", lambda **kwargs: str(recovered))
    (root / "errored.tfstate").write_text("mock recovery")
    (private / "approved.tfplan").write_bytes(b"mock plan")
    infra.write_json(private / "data/terraform.tfstate", {"backend": "mock backend cache"})
    report = {}
    infra.clean(private, report)
    assert not private.exists()
    assert report == {"local_recovery_retained": True}
    assert list(recovered.iterdir()) == [recovered / "1-errored.tfstate"]
    assert (recovered / "1-errored.tfstate").read_text() == "mock recovery"


def test_rejects_unexpected_initialized_backend(tmp_path):
    state = {"provider": "AWS", "backend": AWS}
    path = tmp_path / "data/terraform.tfstate"
    infra.write_json(path, {"backend": {"type": "local", "config": AWS}})
    with pytest.raises(infra.InfraError, match="initialized backend"):
        infra.verify_initialized_backend(tmp_path, state)
    infra.write_json(path, {"backend": {"type": "s3", "config": {**AWS, "use_lockfile": False}}})
    with pytest.raises(infra.InfraError, match="initialized backend"):
        infra.verify_initialized_backend(tmp_path, state)
