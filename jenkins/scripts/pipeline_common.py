"""Shared contracts and bounded process helpers for the Jenkins jobs."""

import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import ValidationError

from app.models.status import Provider
from app.schemas.applications import ApplicationConfig, REPOSITORY
from app.services.kubernetes_isolation import WorkloadIdentity

BUILD_JOB = "cloudfusion-build-publish"
ROOT = Path(__file__).resolve().parents[2]
WORK = Path("work")
ARTIFACTS = Path("artifacts")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
OWNER = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
CONTEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,252}")
DEFAULT_LOCAL_CONTEXT = "kind-cloudfusion-aws-test"


class PipelineError(RuntimeError):
    pass


class Interrupted(PipelineError):
    pass


class CommandFailure(PipelineError):
    def __init__(self, message, category):
        super().__init__(message)
        self.category = category


def kube_failure_category(stderr):
    # Classify locally. The raw output may contain API addresses or exec credential details.
    message = (stderr or "").lower()
    categories = {
        "tls": ("x509:", "tls: handshake failure", "certificate signed by", "certificate verify failed"),
        "authorization": ("forbidden", "not authorized to", "accessdenied"),
        "authentication": ("unauthorized", "provide credentials", "getting credentials:", "exec: executable"),
        "timeout": ("context deadline exceeded", "i/o timeout", "timed out", "timeout awaiting response headers",
                    "tls handshake timeout", "client.timeout exceeded"),
        "connectivity": ("connection refused", "connection reset", "no route to host", "network is unreachable",
                         "temporary failure in name resolution", "no such host", "unexpected eof", ": eof"),
        "api_unavailable": ("serviceunavailable", "toomanyrequests", "gatewaytimeout", "bad gateway",
                            "server is currently unable to handle the request"),
    }
    return next((category for category, markers in categories.items() if any(marker in message for marker in markers)),
                "command_failed")


def run(argv, *, timeout=30, input=None, env=None, stream=False, merge_output=False):
    """Never put subprocess output or command arguments in raised errors."""
    output = None if stream else subprocess.PIPE
    try:
        result = subprocess.run(
            argv, input=input, env=env if env is not None else process_env(), text=True,
            stdout=output, stderr=subprocess.STDOUT if merge_output else output,
            timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        raise CommandFailure(f"{argv[0]} could not complete within its execution bounds", "timeout") from None
    except OSError:
        raise CommandFailure(f"{argv[0]} could not complete within its execution bounds", "command_unavailable") from None
    except UnicodeError:
        raise CommandFailure(f"{argv[0]} returned invalid text output", "invalid_output") from None
    if result.returncode != 0:
        category = kube_failure_category(result.stderr) if argv[0] == "kubectl" else "command_failed"
        raise CommandFailure(f"{' '.join(argv[:2])} failed (exit {result.returncode})", category)
    return result.stdout if not stream else ""


def process_env():
    return {k: v for k, v in os.environ.items() if k not in {
        "CF_GHCR_USER", "CF_GHCR_TOKEN", "CF_PULL_CONFIG", "APPLICATION_CONFIG",
    }}


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validated_config(data):
    try:
        return ApplicationConfig.model_validate(data)
    except ValidationError as error:
        fields = {str(item["loc"][0]) for item in error.errors(include_input=False) if item["loc"]}
        declared = sorted(fields & ApplicationConfig.model_fields.keys())
        raise PipelineError("Invalid application configuration" + (f" fields: {', '.join(declared)}" if declared else "")) from error


def uuid_value(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        raise PipelineError("Application and operation identifiers must be canonical UUIDs")
    result = UUID(value)
    if not result.int:
        raise PipelineError("Identifiers must be non-nil UUIDs")
    return result


def require_digest(value):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise PipelineError("Expected a canonical registry SHA-256 image digest")
    return value


def bounded(value, field, low, high):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,6}", value) or not low <= int(value) <= high:
        raise PipelineError(f"{field} must be an integer from {low} to {high}")
    return int(value)


def github_url(url):
    if not isinstance(url, str) or not REPOSITORY.fullmatch(url):
        raise PipelineError("Expected an HTTPS GitHub owner/repository URL")
    return url.lower().removesuffix(".git")


@dataclass(frozen=True)
class CloudTarget:
    context: str
    api_server: str


def cloud_endpoint(value):
    if not isinstance(value, str) or any(char.isspace() for char in value):
        return False
    try:
        endpoint = urlsplit(value)
        port = endpoint.port
        host = endpoint.hostname or ""
        try:
            address = ip_address(host)
        except ValueError:
            address = None
    except ValueError:
        return False
    return (endpoint.scheme == "https" and endpoint.username is None and not endpoint.query
            and not endpoint.fragment and endpoint.path in ("", "/") and port != 0
            and (address is not None or bool(re.fullmatch(r"[a-z0-9.-]+", host)))
            and host.rstrip(".") != "localhost" and not host.rstrip(".").endswith(".localhost")
            and (address is None or not (address.is_loopback or address.is_unspecified or address.is_link_local
                                         or getattr(address, "ipv4_mapped", None))))


@dataclass(frozen=True)
class Policy:
    trusted_repositories: frozenset[str]
    ghcr_owner: str
    local_context: str
    cloud_targets: dict[Provider, CloudTarget]

    @classmethod
    def load(cls, path=ROOT / "jenkins/policy.json"):
        data = load_json(path)
        owner = data["ghcr_owner"]
        if not isinstance(owner, str) or len(owner) > 39 or not OWNER.fullmatch(owner):
            raise PipelineError("Set a lowercase GHCR owner in the operator policy")
        repositories = data["trusted_repositories"]
        if not isinstance(repositories, list) or not repositories:
            raise PipelineError("The operator repository allowlist is empty")
        local = data.get("local_context", DEFAULT_LOCAL_CONTEXT)
        if not isinstance(local, str) or not CONTEXT.fullmatch(local) or not local.startswith("kind-"):
            raise PipelineError("Set a Kind context name in local_context")
        targets = data.get("cloud_targets", {})
        if not isinstance(targets, dict) or not set(targets).issubset(Provider):
            raise PipelineError("Set cloud targets by AWS or OCI provider name")
        cloud = {}
        for provider, target in targets.items():
            if not isinstance(target, dict) or set(target) != {"context", "api_server"}:
                raise PipelineError("Each cloud target must specify a context and a pinned API server")
            context, endpoint = target["context"], target["api_server"]
            if (not isinstance(context, str) or not CONTEXT.fullmatch(context)
                    or context.lower().startswith("kind-") or not cloud_endpoint(endpoint)):
                raise PipelineError("Cloud targets require a non-Kind context and a non-loopback HTTPS API server")
            cloud[Provider(provider)] = CloudTarget(context, endpoint.rstrip("/"))
        if (len({target.context for target in cloud.values()}) != len(cloud)
                or len({target.api_server for target in cloud.values()}) != len(cloud)):
            raise PipelineError("Cloud providers must use distinct contexts and API servers")
        return cls(frozenset(github_url(url) for url in repositories), owner, local, cloud)

    def require_trusted(self, config):
        if github_url(config.repository_url) not in self.trusted_repositories:
            raise PipelineError("The application repository is not on the operator allowlist")


def workload_ids(data, config):
    application_id = uuid_value(data["application_id"])
    operation_id = uuid_value(data["operation_id"])
    WorkloadIdentity(application_id, data["operation_kind"], operation_id, config.target_providers[0])
    return application_id, operation_id


def image_repository(policy, application_id):
    return f"ghcr.io/{policy.ghcr_owner}/cloudfusion-{application_id.hex}"


def image_tag(commit, build_id):
    if not isinstance(commit, str) or not SHA.fullmatch(commit):
        raise PipelineError("Expected a full lowercase Git commit SHA")
    return f"{commit}-{uuid_value(build_id).hex}"


def http_healthy(port, path, timeout):
    """Probe loopback directly, without proxies, redirects or response body capture."""
    try:
        code = run(["curl", "--disable", "--noproxy", "*", "--silent", "--output", "/dev/null",
                    "--max-time", str(timeout), "--write-out", "%{http_code}",
                    f"http://127.0.0.1:{port}{path}"], timeout=timeout + 1)
        return bool(re.fullmatch(r"2[0-9]{2}", code))
    except Interrupted:
        raise
    except PipelineError:
        return False
