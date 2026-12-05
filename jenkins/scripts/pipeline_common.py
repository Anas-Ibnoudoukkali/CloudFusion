"""Shared contracts and bounded process helpers for the Jenkins jobs."""

import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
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


class PipelineError(RuntimeError):
    pass


class Interrupted(PipelineError):
    pass


def run(argv, *, timeout=30, input=None, env=None, stream=False, merge_output=False):
    """Never put subprocess output or command arguments in raised errors."""
    output = None if stream else subprocess.PIPE
    try:
        result = subprocess.run(
            argv, input=input, env=env if env is not None else process_env(), text=True,
            stdout=output, stderr=subprocess.STDOUT if merge_output else output,
            timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PipelineError(f"{argv[0]} could not complete within its execution bounds") from error
    if result.returncode != 0:
        raise PipelineError(f"{' '.join(argv[:2])} failed (exit {result.returncode})")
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
class Policy:
    trusted_repositories: frozenset[str]
    ghcr_owner: str
    provider_contexts: dict[Provider, str]

    @classmethod
    def load(cls, path=ROOT / "jenkins/policy.json"):
        data = load_json(path)
        owner = data["ghcr_owner"]
        if not isinstance(owner, str) or len(owner) > 39 or not OWNER.fullmatch(owner):
            raise PipelineError("Set a lowercase GHCR owner in the operator policy")
        repositories = data["trusted_repositories"]
        if not isinstance(repositories, list) or not repositories:
            raise PipelineError("The operator repository allowlist is empty")
        contexts = data["provider_contexts"]
        if not isinstance(contexts, dict) or set(contexts) != set(Provider):
            raise PipelineError("Set both provider contexts in the operator policy")
        if any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,252}", name)
               for name in contexts.values()):
            raise PipelineError("Invalid Kubernetes context in the operator policy")
        return cls(frozenset(github_url(url) for url in repositories), owner,
                   {Provider(key): value for key, value in contexts.items()})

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
