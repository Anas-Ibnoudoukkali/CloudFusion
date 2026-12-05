"""Validate, build, smoke-test and publish a trusted application."""

import argparse
import json
import os
import re
import signal
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from app.schemas.applications import cpu_millicores, memory_mebibytes, safe_path
from pipeline_common import (
    ARTIFACTS, SHA, WORK, Interrupted, PipelineError, Policy, bounded, http_healthy, image_repository,
    image_tag, load_json, process_env, require_digest, run, timestamp, uuid_value,
    validated_config, workload_ids, write_json,
)

STATE = WORK / "build-state.json"
LABEL = "cloudfusion.io/build-id"


def validate():
    policy = Policy.load()
    cfg = validated_config(json.loads(os.environ["APPLICATION_CONFIG"]))
    policy.require_trusted(cfg)
    state = {
        "application_id": os.environ["APPLICATION_ID"],
        "operation_id": os.environ["OPERATION_ID"],
        "operation_kind": os.environ["OPERATION_KIND"],
        "application_config": cfg.model_dump(mode="json"),
        "build_id": str(uuid4()),
        "build_number": bounded(os.environ["BUILD_NUMBER"], "BUILD_NUMBER", 1, 999999),
        "attempts": bounded(os.environ["HEALTH_ATTEMPTS"], "HEALTH_ATTEMPTS", 1, 30),
        "delay": bounded(os.environ["HEALTH_DELAY_SECONDS"], "HEALTH_DELAY_SECONDS", 1, 10),
        "timeout": bounded(os.environ["HEALTH_TIMEOUT_SECONDS"], "HEALTH_TIMEOUT_SECONDS", 1, 10),
    }
    application_id, operation_id = workload_ids(state, cfg)
    state["application_id"], state["operation_id"] = str(application_id), str(operation_id)
    state["image_repository"] = image_repository(policy, application_id)
    write_json(STATE, state)
    print(f"Validated build {state['build_id']} for application {application_id}", flush=True)


def checkout(cfg, destination):
    env = {key: value for key, value in process_env().items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_TERMINAL_PROMPT="0",
               GIT_ASKPASS="/bin/false")
    git = ["git", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=",
           "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
           "-c", "http.followRedirects=false"]
    run([*git, "clone", "--no-checkout", "--no-tags", "--", cfg.repository_url, str(destination)],
        env=env, timeout=180, stream=True)
    revision = cfg.branch if SHA.fullmatch(cfg.branch) else f"refs/remotes/origin/{cfg.branch}"
    repo_git = [*git, "-C", str(destination)]
    commit = run([*repo_git, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"], env=env).strip()
    if not SHA.fullmatch(commit):
        raise PipelineError("Source revision did not resolve to a Git commit")
    run([*repo_git, "checkout", "--detach", commit], env=env, timeout=120, stream=True)
    return commit


def checked_path(repository, value, *, directory):
    root = repository.resolve(strict=True)
    if (value != "." or not directory) and not safe_path(value):
        raise PipelineError("Invalid repository-relative Dockerfile or context path")
    try:
        resolved = (root / value).resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise PipelineError("Dockerfile or build context is missing or has an invalid symlink") from error
    if not resolved.is_relative_to(root) or (root / ".git") in (resolved, *resolved.parents):
        raise PipelineError("Dockerfile and build context must stay inside the source tree")
    if not (resolved.is_dir() if directory else resolved.is_file()):
        raise PipelineError("Expected a build context directory or regular Dockerfile")
    return resolved


def tag_ref(state):
    if not re.fullmatch(r"ghcr\.io/[a-z0-9-]+/cloudfusion-[0-9a-f]{32}", state["image_repository"]):
        raise PipelineError("Invalid run image repository")
    return f"{state['image_repository']}:{image_tag(state['commit_sha'], state['build_id'])}"


def container_name(state):
    return f"cf-test-{uuid_value(state['build_id']).hex}"


def owned_test_container(state, env):
    matches = run(["docker", "container", "ls", "-aq", "--no-trunc",
                   "--filter", f"name=^/{container_name(state)}$",
                   "--filter", f"label={LABEL}={state['build_id']}"], env=env).split()
    if len(matches) > 1 or any(not re.fullmatch(r"[0-9a-f]{64}", item) for item in matches):
        raise PipelineError("Unexpected Docker container listing")
    return next(iter(matches), None)


def remove_container(state, env):
    container_id = owned_test_container(state, env)
    if container_id:
        run(["docker", "container", "rm", "--force", "--volumes", container_id], env=env)


def docker_env(directory):
    return {**process_env(), "DOCKER_CONFIG": directory}


def clone():
    state = load_json(STATE)
    cfg = validated_config(state["application_config"])
    Policy.load().require_trusted(cfg)
    source = WORK / "source"
    state["commit_sha"] = checkout(cfg, source)
    write_json(STATE, state)
    print(f"Resolved commit {state['commit_sha']}", flush=True)


def build():
    state = load_json(STATE)
    cfg = validated_config(state["application_config"])
    source = WORK / "source"
    tag = tag_ref(state)
    context = checked_path(source, cfg.build_context, directory=True)
    dockerfile = checked_path(source, cfg.dockerfile_path, directory=False)
    with TemporaryDirectory(prefix="cloudfusion-build-") as docker_config:
        run(["docker", "buildx", "build", "--platform", "linux/amd64", "--load", "--provenance=false",
             "--progress=plain", "--label", f"{LABEL}={state['build_id']}",
             "--tag", tag, "--file", str(dockerfile), str(context)],
            timeout=900, env=docker_env(docker_config), stream=True)


def test_application():
    state = load_json(STATE)
    cfg = validated_config(state["application_config"])
    with TemporaryDirectory(prefix="cloudfusion-test-") as docker_config:
        env = docker_env(docker_config)
        tag = tag_ref(state)
        info = json.loads(run(["docker", "image", "inspect", "--format", "{{json .}}", tag], env=env))
        if (info["Config"].get("Labels") or {}).get(LABEL) != state["build_id"]:
            raise PipelineError("Refusing to test an image without the run ownership label")
        user = info["Config"].get("User", "").split(":")[0]
        if not user.isascii() or not user.isdecimal() or int(user) < 1:
            raise PipelineError("The image must declare a numeric non-root USER for the Helm workload")
        if info["Config"].get("Volumes"):
            raise PipelineError("The image declares Docker volumes, which CloudFusion V1 does not support")
        image_id = require_digest(info["Id"])
        cpu = cpu_millicores(cfg.resources.cpu_limit)
        memory = memory_mebibytes(cfg.resources.memory_limit)
        healthy = False
        try:
            run(["docker", "run", "--detach", "--name", container_name(state), "--pull=never",
                 "--label", f"{LABEL}={state['build_id']}", "--publish", f"127.0.0.1::{cfg.port}",
                 "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=128",
                 "--cpus", f"{cpu // 1000}.{cpu % 1000:03}", "--memory", f"{memory}m", image_id], env=env)
            container_id = owned_test_container(state, env)
            if not container_id:
                raise PipelineError("The test container did not start")
            binding = run(["docker", "port", container_id, f"{cfg.port}/tcp"], env=env).strip()
            match = re.fullmatch(r"127\.0\.0\.1:([0-9]+)", binding)
            if not match:
                raise PipelineError("The test container did not get a loopback port")
            for attempt in range(state["attempts"]):
                running = run(["docker", "container", "inspect", "--format", "{{.State.Running}}", container_id],
                              env=env).strip()
                if running != "true":
                    raise PipelineError("The test container exited before validation")
                if http_healthy(int(match[1]), cfg.health_check_endpoint, state["timeout"]):
                    if run(["docker", "container", "inspect", "--format", "{{.State.Running}}", container_id],
                           env=env).strip() != "true":
                        raise PipelineError("The test container exited during validation")
                    healthy = True
                    break
                if attempt + 1 < state["attempts"]:
                    time.sleep(state["delay"])
            if not healthy:
                raise PipelineError("Application HTTP health check did not return 2xx")
        finally:
            if not healthy:
                try:
                    container_id = owned_test_container(state, env)
                    if container_id:
                        logs = run(["docker", "logs", "--tail", "80", container_id], env=env, merge_output=True)
                        print(logs[-8000:], flush=True)
                except PipelineError:
                    print("Test container diagnostics unavailable", file=sys.stderr)
            remove_container(state, env)

    state["validated_image_id"] = image_id
    write_json(STATE, state)


def publish():
    state = load_json(STATE)
    validated_id = require_digest(state.get("validated_image_id"))
    tag = tag_ref(state)
    username = os.environ.pop("CF_GHCR_USER", "")
    password = os.environ.pop("CF_GHCR_TOKEN", "")
    if not username or not password:
        raise PipelineError("Missing GHCR publishing credential")
    with TemporaryDirectory(prefix="cloudfusion-ghcr-") as docker_config:
        env = docker_env(docker_config)
        # Prevent auto-selection of any host credential helper.
        write_json(Path(docker_config) / "config.json", {"auths": {"ghcr.io": {}}})
        current = run(["docker", "image", "inspect", "--format", "{{.Id}}", tag], env=env).strip()
        if current != validated_id:
            raise PipelineError("The image tag no longer points to the validated image")
        run(["docker", "login", "ghcr.io", "--username", username, "--password-stdin"],
            input=password + "\n", env=env)
        pushed = run(["docker", "push", tag], timeout=300, env=env)
        pushed_digest = re.search(r"\bdigest: (sha256:[0-9a-f]{64})\b", pushed)
        if not pushed_digest:
            raise PipelineError("Docker push did not report a manifest digest")
        remote = json.loads(run(["docker", "buildx", "imagetools", "inspect", "--format",
                                 "{{json .Manifest}}", tag], timeout=60, env=env))
        digest = require_digest(remote.get("digest"))
        if digest != pushed_digest[1]:
            raise PipelineError("The registry digest does not match the pushed manifest")

    result_keys = ("application_id", "operation_id", "operation_kind", "application_config",
                   "build_id", "build_number", "commit_sha", "image_repository")
    write_json(ARTIFACTS / "build-result.json", {
        **{key: state[key] for key in result_keys},
        "schema_version": 1,
        "status": "published",
        "image_tag": image_tag(state["commit_sha"], state["build_id"]),
        "image_digest": digest,
        "image_reference": f"{state['image_repository']}@{digest}",
        "published_at": timestamp(),
    })


def cleanup():
    if not STATE.is_file():
        return
    state = load_json(STATE)
    with TemporaryDirectory(prefix="cloudfusion-cleanup-") as docker_config:
        env = docker_env(docker_config)
        remove_container(state, env)
        if "commit_sha" in state:
            tag = tag_ref(state)
            owned = run(["docker", "image", "ls", "-q", "--filter", f"reference={tag}",
                         "--filter", f"label={LABEL}={state['build_id']}"], env=env).strip()
            if owned:
                run(["docker", "image", "rm", "--no-prune", tag], env=env)


def interrupted(*_):
    raise Interrupted("Build step interrupted")


def main():
    actions = {"validate": validate, "clone": clone, "build": build, "test": test_application,
               "publish": publish, "cleanup": cleanup}
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=actions)
    selected = parser.parse_args().action
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        actions[selected]()
    except (PipelineError, KeyError, OSError, ValueError) as error:
        message = str(error) if isinstance(error, PipelineError) else "Invalid or missing pipeline data"
        if selected == "publish":
            message = f"GHCR publish failed: {message}. Check package permissions and registry access."
        print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
