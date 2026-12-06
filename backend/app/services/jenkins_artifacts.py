"""Validate archived application results before using or persisting them."""

import json
import re
from datetime import datetime, timezone
from uuid import UUID

from app.models.status import Provider
from app.services.jenkins import JenkinsError
from app.services.kubernetes_isolation import WorkloadIdentity, namespace_name

ROLLBACK_STATES = (
    "not_needed", "new_release_removed", "previous_revision_restored", "no_release",
    "skipped_namespace_changed", "skipped_release_changed", "failed_manual_review",
)


def require(valid: bool) -> None:
    if not valid:
        raise JenkinsError("artifact")


def canon_timestamp(value):
    require(isinstance(value, str) and len(value) <= 40)
    try:
        timestamp = datetime.fromisoformat(value)
        require(timestamp.tzinfo is not None)
        return timestamp.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        raise JenkinsError("artifact") from None


def build_artifact(data, *, application_id, evaluation_id, configuration, number):
    require(type(data.get("schema_version")) is int and data["schema_version"] == 1)
    require(data.get("status") == "published" and type(data.get("build_number")) is int
            and data["build_number"] == number)
    require(data.get("application_id") == str(application_id) and data.get("operation_id") == str(evaluation_id)
            and data.get("operation_kind") == "evaluation")
    require(json.dumps(data.get("application_config"), sort_keys=True) == json.dumps(configuration, sort_keys=True))

    commit = data.get("commit_sha")
    repository = data.get("image_repository")
    digest = data.get("image_digest")
    require(isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit) is not None)
    require(isinstance(repository, str) and re.fullmatch(
        rf"ghcr\.io/[a-z0-9-]{{1,39}}/cloudfusion-{application_id.hex}", repository,
    ) is not None)
    require(isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is not None)
    image = f"{repository}@{digest}"
    require(data.get("image_reference") == image)
    build_id = data.get("build_id")
    try:
        build_uuid = UUID(build_id) if isinstance(build_id, str) else None
    except ValueError:
        raise JenkinsError("artifact") from None
    require(build_uuid is not None and build_uuid.int != 0 and data.get("image_tag") == f"{commit}-{build_uuid.hex}")

    return {
        "schema_version": 1, "status": "published", "application_id": str(application_id),
        "operation_id": str(evaluation_id), "operation_kind": "evaluation", "build_number": number,
        "build_id": str(build_uuid), "commit_sha": commit, "image_repository": repository,
        "image_digest": digest, "image_reference": image, "published_at": canon_timestamp(data.get("published_at")),
    }


def deployment_artifact(data, *, application_id, evaluation_id, providers, published, jenkins_result):
    require(type(data.get("schema_version")) is int and data["schema_version"] == 1)
    require(type(data.get("publish_build_number")) is int and data["publish_build_number"] == published["build_number"]
            and data.get("image_reference") == published["image_reference"])
    rows = data.get("providers")
    require(isinstance(rows, list) and len(rows) == len(providers))
    selected = {provider.value for provider in providers}
    results = {}
    for row in rows:
        require(isinstance(row, dict))
        provider = row.get("provider")
        require(isinstance(provider, str) and provider in selected and provider not in results)
        identity = WorkloadIdentity(application_id, "evaluation", evaluation_id, Provider(provider))
        namespace = namespace_name(identity)
        require(row.get("application_id") == str(application_id) and row.get("operation_id") == str(evaluation_id)
                and row.get("operation_kind") == "evaluation" and row.get("namespace") == namespace
                and row.get("helm_release") == "workload" and row.get("image_digest") == published["image_digest"])
        status, ready, health, rollback = (
            row.get(key) for key in ("status", "readiness_status", "health_status", "rollback_status")
        )
        require(status in ("succeeded", "failed", "aborted", "not_run"))
        require(ready in ("not_checked", "ready", "failed") and health in ("not_checked", "healthy", "failed"))
        require(rollback in ROLLBACK_STATES)
        require(status != "succeeded" or (ready == "ready" and health == "healthy" and rollback == "not_needed"))
        require(status != "not_run" or (ready == health == "not_checked" and rollback == "not_needed"))
        results[provider] = {
            "namespace": namespace, "status": status, "readiness_status": ready, "health_status": health,
            "rollback_status": rollback,
            "started_at": canon_timestamp(row["started_at"]) if row.get("started_at") is not None else None,
            "finished_at": canon_timestamp(row["finished_at"]) if row.get("finished_at") is not None else None,
        }

    succeeded = sum(row["status"] == "succeeded" for row in results.values())
    status = data.get("status")
    expected = "succeeded" if succeeded == len(providers) else "partial" if succeeded else "failed"
    require(status == expected or (status == "aborted" and jenkins_result in ("ABORTED", "FAILURE")))
    require(jenkins_result != "SUCCESS" or status == "succeeded")
    return {
        "schema_version": 1, "status": status, "publish_build_number": published["build_number"],
        "image_reference": published["image_reference"], "started_at": canon_timestamp(data.get("started_at")),
        "finished_at": canon_timestamp(data.get("finished_at")), "providers": results,
    }
