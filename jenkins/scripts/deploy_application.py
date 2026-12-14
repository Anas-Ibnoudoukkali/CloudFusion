"""Deploy one archived image digest to the operator-selected Kubernetes contexts."""

import base64
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import uuid4

import yaml

from app.models.status import ExecutionMode
from app.services.helm_values import map_helm_values
from app.services.image_platforms import AMD64, cloud_platforms, runtime_digests
from app.services.kubernetes_isolation import (
    WorkloadIdentity, namespace_manifest, namespace_name, resource_quota_manifest,
)
from pipeline_common import (
    ARTIFACTS, ROOT, CommandFailure, Interrupted, PipelineError, Policy, bounded, http_healthy, image_repository, image_tag,
    load_json, process_env, require_digest, run, timestamp, validated_config, workload_ids, write_json,
)

RELEASE = "workload"
QUOTA = "cloudfusion-workload"
PULL_SECRET = "cloudfusion-ghcr-pull"
CHART = ROOT / "kubernetes/helm/application"


def validate_artifact(data, policy, build_number, mode=ExecutionMode.LOCAL):
    version = 2 if mode == ExecutionMode.CLOUD else 1
    if type(data.get("schema_version")) is not int or data["schema_version"] != version:
        raise PipelineError("Expected a verified single-platform linux/amd64 build for the selected mode")
    if mode != ExecutionMode.CLOUD and (data.get("execution_mode") not in (None, "LOCAL") or "platforms" in data):
        raise PipelineError("LOCAL requires a single-platform amd64 build artifact")
    if data["status"] != "published" or type(data["build_number"]) is not int or data["build_number"] != build_number:
        raise PipelineError("Expected the published result from the selected build")
    config = validated_config(data["application_config"])
    policy.require_trusted(config)
    application_id, operation_id = workload_ids(data, config)
    repository = image_repository(policy, application_id)
    digest = require_digest(data["image_digest"])
    if (data["image_repository"] != repository or data["image_reference"] != f"{repository}@{digest}"
            or data["image_tag"] != image_tag(data["commit_sha"], data["build_id"])):
        raise PipelineError("Build artifact image repository, tag, or immutable reference is inconsistent")
    if mode == ExecutionMode.CLOUD:
        try:
            cloud_platforms(data)
        except ValueError as error:
            raise PipelineError(str(error)) from None
    return config, application_id, operation_id


def pull_config(path):
    try:
        raw = Path(path).read_bytes()
        auth = json.loads(raw)["auths"]["ghcr.io"]["auth"]
        user, separator, token = base64.b64decode(auth, validate=True).partition(b":")
        if not (user and separator and token):
            raise ValueError
    except (OSError, KeyError, ValueError, TypeError) as error:
        raise PipelineError("Missing or invalid read-only GHCR image-pull credential (ghcr-pull-dockerconfig)") from error
    return base64.b64encode(raw).decode("ascii")


def require_ownership(resource, expected, kind):
    labels = resource["metadata"].get("labels", {})
    if resource["metadata"].get("deletionTimestamp") or any(labels.get(k) != v for k, v in expected.items()):
        raise PipelineError(f"Refusing to modify an unowned or terminating {kind}")


def previous_config(config, values):
    resources = values["resources"]
    return validated_config({
        **config.model_dump(mode="json"),
        "replicas": values["replicaCount"],
        "resources": {
            "cpu_request": resources["requests"]["cpu"], "cpu_limit": resources["limits"]["cpu"],
            "memory_request": resources["requests"]["memory"], "memory_limit": resources["limits"]["memory"],
        },
    })


class Cluster:
    def __init__(self, identity, context, attempt):
        self.namespace = namespace_name(identity)
        self.context = context
        self.document = namespace_manifest(identity)
        self.labels = self.document["metadata"]["labels"]
        self.release_labels = ",".join(f"{key}={value}" for key, value in self.labels.items())
        self.attempt_label = f"cloudfusion.io/attempt={attempt}"
        self.namespace_uid = None

    def kube(self, *args, timeout=30, input=None):
        return run(["kubectl", "--context", self.context, "--namespace", self.namespace, *args],
                   timeout=timeout, input=input)

    def helm(self, *args, timeout=30):
        return run(["helm", "--kube-context", self.context, "--namespace", self.namespace, *args], timeout=timeout)

    def get(self, resource, name):
        result = self.kube("get", resource, name, "--ignore-not-found", "-o", "json")
        return json.loads(result) if result.strip() else None

    def apply(self, document, *, create=False):
        result = self.kube("create" if create else "apply", "-f", "-", "-o", "json",
                           input=json.dumps(document))
        return json.loads(result)

    def ensure_namespace(self):
        self.kube("get", "--raw", "/version")
        namespace = self.get("namespace", self.namespace)
        if namespace is None:
            namespace = self.apply(self.document, create=True)
        require_ownership(namespace, self.labels, "namespace")
        self.namespace_uid = namespace["metadata"]["uid"]

    def release(self, selector=None):
        args = ["list", "--filter", f"^{RELEASE}$", "--output", "json"]
        if selector:
            args += ["--selector", selector]
        releases = json.loads(self.helm(*args)) or []
        if len(releases) > 1 or any(record["name"] != RELEASE for record in releases):
            raise PipelineError("Unexpected Helm release listing")
        return next(iter(releases), None)

    def existing_release(self):
        current = self.release()
        if current is None:
            for kind in ("deployment", "service"):
                if self.get(kind, f"app-{RELEASE}") is not None:
                    raise PipelineError(f"Refusing to adopt an existing {kind} without an owned Helm release")
            return None
        owned = self.release(self.release_labels)
        if owned != current or current["status"] != "deployed":
            raise PipelineError("The existing release is unowned or requires manual recovery")
        bounded(str(current["revision"]), "Helm revision", 1, 999999)
        return current

    def ensure_quota(self, quota):
        current = self.get("resourcequota", QUOTA)
        if current is not None:
            require_ownership(current, self.labels, "ResourceQuota")
        applied = self.apply(quota, create=current is None)
        hard = applied["spec"]["hard"]
        # Compare canonical API quantities, not the original millicore/MiB strings.
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            current = self.get("resourcequota", QUOTA)
            if current and current.get("status", {}).get("hard") == hard and "used" in current["status"]:
                require_ownership(current, self.labels, "ResourceQuota")
                return
            time.sleep(1)
        raise PipelineError("ResourceQuota did not initialize")

    def ensure_pull_secret(self, config_data):
        current = self.get("secret", PULL_SECRET)
        desired = {
            "apiVersion": "v1", "kind": "Secret", "type": "kubernetes.io/dockerconfigjson",
            "metadata": {"name": PULL_SECRET, "namespace": self.namespace, "labels": self.labels},
            "data": {".dockerconfigjson": config_data},
        }
        if current is None:
            self.apply(desired, create=True)
            return
        require_ownership(current, self.labels, "registry Secret")
        if current.get("type") != desired["type"]:
            raise PipelineError("The existing registry Secret has an unexpected type")
        if current.get("data") != desired["data"]:
            raise PipelineError("The owned pull Secret differs from the bound credential; rotate it explicitly")

    def deploy(self, values_file):
        self.helm("upgrade", "--install", RELEASE, str(CHART), "--reset-values",
                  "--values", str(values_file), "--labels", f"{self.release_labels},{self.attempt_label}",
                  "--wait", "--timeout", "180s", timeout=200)

    def rollback(self, prior):
        namespace = self.get("namespace", self.namespace)
        if not namespace or namespace["metadata"]["uid"] != self.namespace_uid:
            return "skipped_namespace_changed"
        require_ownership(namespace, self.labels, "namespace")
        latest = self.release()
        if latest is None:
            return "no_release"
        if latest != self.release(f"{self.release_labels},{self.attempt_label}"):
            return "skipped_release_changed"
        if prior:
            self.helm("rollback", RELEASE, str(prior["revision"]), "--wait", "--timeout", "120s", timeout=140)
            return "previous_revision_restored"
        self.helm("uninstall", RELEASE, "--wait", "--timeout", "90s", timeout=110)
        return "new_release_removed"

    def health(self, config):
        # kubectl chooses the local port and selects a ready Pod through this Service.
        argv = ["kubectl", "--context", self.context, "--namespace", self.namespace,
                "port-forward", "--address", "127.0.0.1", f"service/app-{RELEASE}", f":{config.port}"]
        with TemporaryFile() as output, subprocess.Popen(
            argv, stdout=output, stderr=subprocess.STDOUT, env=process_env(),
        ) as process:
            try:
                deadline = time.monotonic() + 35
                while time.monotonic() < deadline and process.poll() is None:
                    match = re.search(rb"Forwarding from 127\.0\.0\.1:(\d+) ->", os.pread(output.fileno(), 8192, 0))
                    if match and http_healthy(int(match[1]), config.health_check_endpoint, 3):
                        if process.poll() is None:
                            return
                    time.sleep(0.5)
                raise PipelineError("HTTP health through the selected cluster Service did not return 2xx")
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()

    def diagnostics(self):
        # Expose only whitelisted Pod state fields, never raw logs, events or Secrets.
        pods = json.loads(self.kube("get", "pods", "-l", f"app.kubernetes.io/instance={RELEASE}", "-o", "json"))
        observations = []
        for pod in pods["items"]:
            status = pod.get("status", {})
            reasons = [container.get("state", {}).get("waiting", {}).get("reason", "")
                       for container in status.get("containerStatuses", [])]
            observations.append({
                "pod": pod["metadata"]["name"],
                "phase": status.get("phase"),
                "waiting_reasons": [reason for reason in reasons if re.fullmatch("[a-zA-Z0-9]{1,60}", reason)],
            })
        return observations


def verify_cloud_runtime(cluster, data, replicas):
    pods = json.loads(cluster.kube("get", "pods", "-l", f"app.kubernetes.io/instance={RELEASE}", "-o", "json"))
    expected = runtime_digests(data["platforms"])
    image = data["image_reference"]
    nodes, observed = {}, set()
    active = [pod for pod in pods["items"] if not pod["metadata"].get("deletionTimestamp")]
    if len(active) != replicas:
        raise PipelineError("Runtime verification did not find the expected number of workload Pods")
    for pod in active:
        node = pod["spec"]["nodeName"]
        if node not in nodes:
            info = json.loads(cluster.kube("get", "node", node, "-o", "json"))["status"]["nodeInfo"]
            nodes[node] = (info["operatingSystem"], info["architecture"])
        if nodes[node] != ("linux", AMD64):
            raise PipelineError("Workload is not running on the expected linux/amd64 worker")
        images = [row["image"] for row in pod["spec"]["containers"] if row["name"] == "http"]
        statuses = [row for row in pod["status"].get("containerStatuses", []) if row["name"] == "http"]
        if images != [image] or len(statuses) != 1 or statuses[0].get("ready") is not True:
            raise PipelineError("The workload container is not ready with the pinned image digest")
        image_id = statuses[0].get("imageID", "").split("://", 1)[-1]
        repository, separator, digest = image_id.rpartition("@")
        if (separator and repository != data["image_repository"]) or digest not in expected:
            raise PipelineError("Runtime image digest does not match the verified linux/amd64 image")
        observed.add(digest)
    return sorted(observed)


def deploy_provider(cluster, identity, config, data, auth, result):
    prior = None
    changed = False
    stage = "namespace"
    try:
        cluster.ensure_namespace()
        stage = "release ownership"
        prior = cluster.existing_release()
        previous = None
        if prior:
            old_values = json.loads(cluster.helm("get", "values", RELEASE, "--all", "--output", "json"))
            previous = previous_config(config, old_values)
        stage = "quota"
        cluster.ensure_quota(resource_quota_manifest(identity, config, previous_config=previous))
        stage = "image pull credentials"
        cluster.ensure_pull_secret(auth)
        stage = "Helm release"
        values = map_helm_values(config, image_repository=data["image_repository"],
                                 image_digest=data["image_digest"], image_pull_secrets=[PULL_SECRET])
        with TemporaryDirectory(prefix="cloudfusion-helm-") as directory:
            path = Path(directory) / "values.yaml"
            path.write_text(yaml.safe_dump(values), encoding="utf-8")
            changed = True
            cluster.deploy(path)
        stage = "rollout readiness"
        cluster.kube("rollout", "status", f"deployment/app-{RELEASE}", "--timeout=90s", timeout=100)
        result["readiness_status"] = "ready"
        if data.get("execution_mode") == "CLOUD":
            stage = "runtime image verification"
            result["runtime_image_digests"] = verify_cloud_runtime(cluster, data, config.replicas)
            result["cpu_architecture"] = AMD64
        stage = "HTTP health"
        cluster.health(config)
        result["health_status"] = "healthy"
        result["status"] = "succeeded"
    except (PipelineError, ValueError, KeyError, OSError, TypeError) as error:
        result["status"] = "aborted" if isinstance(error, Interrupted) else "failed"
        result["error"] = {"stage": stage, "message": str(error) if isinstance(error, PipelineError)
                           else "Invalid or unavailable deployment data"}
        if stage in {"Helm release", "rollout readiness"}:
            result["readiness_status"] = "failed"
        if stage == "HTTP health":
            result["health_status"] = "failed"
        if changed:
            try:
                result["pods"] = cluster.diagnostics()
            except (PipelineError, ValueError, KeyError, TypeError):
                result["diagnostics_unavailable"] = True
            try:
                result["rollback_status"] = cluster.rollback(prior)
            except (PipelineError, ValueError, KeyError, TypeError):
                result["rollback_status"] = "failed_manual_review"
        if isinstance(error, Interrupted):
            raise


class PreflightError(PipelineError):
    def __init__(self, check, category, attempts=None):
        suffix = f", attempts={attempts}" if attempts is not None else ""
        super().__init__(f"{check} failed ({category}){suffix}")


def check_cloud_readiness(context):
    argv = ["kubectl", "--context", context, "--request-timeout=45s", "get", "--raw", "/readyz"]
    transient = {"timeout", "connectivity", "api_unavailable"}
    for attempt in range(1, 4):
        try:
            readiness = run(argv, timeout=60)
        except CommandFailure as error:
            if error.category not in transient or attempt == 3:
                raise PreflightError("API readiness", error.category, attempt) from None
            time.sleep(attempt)
            continue
        if readiness.strip() != "ok":
            raise PreflightError("API readiness", "not_ready", attempt)
        return


def check_context(context, api_server=None):
    argv = ["kubectl", "--context", context, "--request-timeout=10s"]
    try:
        entries = json.loads(run([*argv, "config", "view", "--minify", "-o", "json"], timeout=12))["clusters"]
        if not isinstance(entries, list) or len(entries) != 1:
            raise ValueError
        entry = entries[0]
        cluster = entry["cluster"]
        kind = entry["name"].lower().startswith("kind-")
        insecure = cluster.get("insecure-skip-tls-verify")
        server = cluster["server"].rstrip("/") if api_server is not None else None
    except CommandFailure as error:
        raise PreflightError("kubeconfig lookup", error.category) from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise PreflightError("kubeconfig lookup", "invalid_kubeconfig") from None

    if insecure:
        raise PreflightError("TLS verification", "insecure_kubeconfig")
    if api_server is not None:
        if kind or server != api_server:
            raise PreflightError("endpoint pinning", "endpoint_mismatch")
        check_cloud_readiness(context)
    elif not kind or run([*argv, "get", "--raw", "/readyz"], timeout=12).strip() != "ok":
        raise PipelineError("The Kubernetes API server is not ready")


def cloud_preflight(policy, providers):
    targets = []
    for provider in providers:
        target = policy.cloud_targets.get(provider)
        if target is None:
            raise PipelineError(f"{provider.value} cloud preflight target configuration failed (target_missing)")
        targets.append((target.context, target.api_server))
    for provider, (context, api_server) in zip(providers, targets, strict=True):
        try:
            check_context(context, api_server)
        except PreflightError as error:
            raise PipelineError(f"{provider.value} cloud preflight {error}") from None
    return targets


def deploy_all(data, policy, build_number, credential_path, mode):
    try:
        mode = ExecutionMode(mode)
    except ValueError:
        raise PipelineError("EXECUTION_MODE must be LOCAL or CLOUD") from None
    config, app_id, op_id = validate_artifact(data, policy, build_number, mode)
    local = mode == ExecutionMode.LOCAL
    if local and data["operation_kind"] != "evaluation":
        raise PipelineError("LOCAL mode requires an evaluation build artifact")
    scope = ["local"] if local else config.target_providers
    identities = [WorkloadIdentity(app_id, data["operation_kind"], op_id, target) for target in scope]
    results = [{
        "application_id": str(app_id), "operation_id": str(op_id), "operation_kind": data["operation_kind"],
        **({} if local else {"provider": identity.provider.value}), "namespace": namespace_name(identity),
        "helm_release": RELEASE, "image_digest": data["image_digest"], "status": "not_run",
        "readiness_status": "not_checked", "health_status": "not_checked", "rollback_status": "not_needed",
        "started_at": None, "finished_at": None,
    } for identity in identities]
    report = {"schema_version": 2, "execution_mode": mode.value, "status": "running", "started_at": timestamp(),
              "finished_at": None, "publish_build_number": build_number, "image_reference": data["image_reference"],
              **({"local": results[0]} if local else {"providers": results})}
    path = ARTIFACTS / "deployment-result.json"
    write_json(path, report)
    try:
        auth = pull_config(credential_path)
        try:
            if local:
                targets = [(policy.local_context, None)]
                check_context(*targets[0])
            else:
                targets = cloud_preflight(policy, scope)
        except Interrupted:
            raise
        except PipelineError:
            report["error_code"] = "local_unavailable" if local else "cloud_unavailable"
            if local:
                raise PipelineError("Local Kind context is not ready") from None
            raise
        for identity, (context, _), result in zip(identities, targets, results, strict=True):
            result["context"] = context
            result["started_at"] = timestamp()
            try:
                deploy_provider(Cluster(identity, context, uuid4().hex), identity, config, data, auth, result)
            finally:
                result["finished_at"] = timestamp()
                write_json(path, report)
        succeeded = sum(row["status"] == "succeeded" for row in results)
        report["status"] = "succeeded" if succeeded == len(results) else "partial" if succeeded else "failed"
    except Interrupted:
        report["status"] = "aborted"
        raise
    except PipelineError as error:
        report["status"] = "failed"
        report["error"] = str(error)
        raise
    finally:
        report["finished_at"] = timestamp()
        write_json(path, report)
    return report["status"]


def interrupted(*_):
    raise Interrupted("Deployment was interrupted")


def main():
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        data = load_json(ARTIFACTS / "build-result.json")
        build_number = bounded(os.environ["PUBLISH_BUILD_NUMBER"], "PUBLISH_BUILD_NUMBER", 1, 999999)
        status = deploy_all(data, Policy.load(), build_number, os.environ.get("CF_PULL_CONFIG", ""),
                            os.environ.get("EXECUTION_MODE", ""))
        print(f"Deployment result: {status}. See deployment-result.json for details.")
        return int(status != "succeeded")
    except (PipelineError, KeyError, OSError, ValueError, TypeError) as error:
        print(str(error) if isinstance(error, PipelineError) else "Invalid or missing deployment input", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
