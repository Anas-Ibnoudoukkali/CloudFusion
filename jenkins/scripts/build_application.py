"""Validate, build, smoke-test and publish a trusted application."""

import argparse
import hashlib
import json
import os
import re
import signal
import sys
import tarfile
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from app.models.status import ExecutionMode
from app.schemas.applications import cpu_millicores, memory_mebibytes, safe_path
from app.services.image_platforms import AMD64, LINUX_AMD64, cloud_platforms
from pipeline_common import (
    ARTIFACTS, DIGEST, SHA, WORK, Interrupted, PipelineError, Policy, bounded, http_healthy, image_repository,
    image_tag, load_json, process_env, require_digest, run, timestamp, uuid_value,
    validated_config, workload_ids, write_json,
)

STATE = WORK / "build-state.json"
LABEL = "cloudfusion.io/build-id"
MANIFEST_TYPES = {"application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"}


def validate():
    policy = Policy.load()
    cfg = validated_config(json.loads(os.environ["APPLICATION_CONFIG"]))
    policy.require_trusted(cfg)
    try:
        mode = ExecutionMode(os.environ.get("EXECUTION_MODE", "LOCAL"))
    except ValueError:
        raise PipelineError("EXECUTION_MODE must be LOCAL or CLOUD") from None
    state = {
        "execution_mode": mode.value,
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


def buildx_digests(path):
    try:
        metadata = load_json(path)
    except FileNotFoundError:
        raise PipelineError("Buildx metadata file is missing after the build") from None
    except OSError:
        raise PipelineError("Buildx metadata file could not be read") from None
    except (ValueError, RecursionError):
        raise PipelineError("Buildx metadata file does not contain valid JSON") from None
    if not isinstance(metadata, dict):
        raise PipelineError("Buildx metadata must be a JSON object")

    descriptor = metadata.get("containerimage.descriptor", {})
    if not isinstance(descriptor, dict):
        raise PipelineError("Buildx metadata containerimage.descriptor must be an object")
    annotations = descriptor.get("annotations", {})
    if not isinstance(annotations, dict):
        raise PipelineError("Buildx metadata containerimage.descriptor annotations must be an object")

    def read_digest(fields, key, name=None):
        if key not in fields:
            return None
        value = fields[key]
        if not isinstance(value, str) or not DIGEST.fullmatch(value):
            raise PipelineError(f"Buildx metadata {name or key} is not a canonical SHA-256 digest")
        return value

    config = read_digest(metadata, "containerimage.config.digest")
    annotated = read_digest(annotations, "config.digest", "descriptor annotation config.digest")
    if config and annotated and config != annotated:
        raise PipelineError("Buildx metadata contains conflicting image config digests")

    exported = read_digest(metadata, "containerimage.digest")
    described = read_digest(descriptor, "digest", "containerimage.descriptor digest")
    if exported and described and exported != described:
        raise PipelineError("Buildx metadata contains conflicting exported image digests")
    return config or annotated, exported or described


def inspect_loaded_image(tag, build_id, env):
    try:
        info = json.loads(run(["docker", "image", "inspect", "--format", "{{json .}}", tag], env=env))
    except Interrupted:
        raise
    except PipelineError:
        raise PipelineError("Could not inspect the loaded image") from None
    except ValueError:
        raise PipelineError("Docker returned invalid JSON when inspecting the loaded image") from None
    if not isinstance(info, dict) or not isinstance(info.get("Config"), dict):
        raise PipelineError("Docker inspection did not return a loaded image config object")
    if info.get("Os") != "linux" or info.get("Architecture") != AMD64:
        raise PipelineError("Loaded image does not match linux/amd64")
    labels = info["Config"].get("Labels")
    if not isinstance(labels, dict) or labels.get(LABEL) != build_id:
        raise PipelineError("Loaded image does not have the run ownership label")
    if not isinstance(info.get("Id"), str) or not DIGEST.fullmatch(info["Id"]):
        raise PipelineError("Docker inspection did not return a canonical loaded image ID")
    return info


def saved_config_digest(image_id, archive, env):
    try:
        run(["docker", "image", "save", "--output", str(archive), image_id], timeout=180, env=env)
    except Interrupted:
        raise
    except PipelineError:
        raise PipelineError("Could not save the loaded image to verify its config digest") from None

    # A local image ID can identify a manifest. Hash the actual config bytes
    # exported for that immutable ID whenever Buildx provides no usable link.
    try:
        with tarfile.open(archive, "r:") as saved:
            def read_member(name):
                member = saved.getmember(name)
                if not member.isfile() or not 0 < member.size <= 16 * 1024 * 1024:
                    raise ValueError
                with saved.extractfile(member) as stream:
                    return stream.read()

            manifest = json.loads(read_member("manifest.json"))
            if (not isinstance(manifest, list) or len(manifest) != 1 or not isinstance(manifest[0], dict)
                    or not isinstance(manifest[0].get("Config"), str)):
                raise ValueError
            config_bytes = read_member(manifest[0]["Config"])
            config = json.loads(config_bytes)
            if not isinstance(config, dict) or config.get("os") != "linux" or config.get("architecture") != AMD64:
                raise PipelineError("Saved image config does not match linux/amd64")
            return "sha256:" + hashlib.sha256(config_bytes).hexdigest()
    except (KeyError, OSError, ValueError, RecursionError, tarfile.TarError):
        raise PipelineError("Saved image archive did not provide one readable image config") from None


def build():
    state = load_json(STATE)
    cloud = state.get("execution_mode") == "CLOUD"
    cfg = validated_config(state["application_config"])
    source = WORK / "source"
    context = checked_path(source, cfg.build_context, directory=True)
    dockerfile = checked_path(source, cfg.dockerfile_path, directory=False)
    tag = tag_ref(state)
    with TemporaryDirectory(prefix="cloudfusion-build-") as docker_config:
        env = docker_env(docker_config)
        metadata = Path(docker_config) / "image.json"
        try:
            run(["docker", "buildx", "build", "--builder", "default", "--platform", LINUX_AMD64,
                 "--load", "--provenance=false", "--sbom=false", "--progress=plain",
                 *(["--metadata-file", str(metadata)] if cloud else []),
                 "--label", f"{LABEL}={state['build_id']}", "--tag", tag,
                 "--file", str(dockerfile), str(context)], timeout=900, env=env, stream=True)
        except Interrupted:
            raise
        except PipelineError as error:
            raise PipelineError("Build failed for linux/amd64. Check application and base-image support.") from error
        if cloud:
            config_digest, exported_digest = buildx_digests(metadata)
            image_id = inspect_loaded_image(tag, state["build_id"], env)["Id"]
            if config_digest is None:
                print("Buildx metadata omitted the image config digest. Verifying the loaded image config.", flush=True)
            if config_digest is None or image_id not in (config_digest, exported_digest):
                verified = saved_config_digest(image_id, Path(docker_config) / "loaded-image.tar", env)
                if config_digest is not None and config_digest != verified:
                    raise PipelineError("Buildx metadata image config digest does not match the loaded image config")
                config_digest = verified
            state["built_image"] = {"config_digest": config_digest, "image_id": image_id}
            write_json(STATE, state)


def smoke_test(state, cfg, env):
    tag = tag_ref(state)
    info = inspect_loaded_image(tag, state["build_id"], env)
    user = info["Config"].get("User", "").split(":")[0]
    if not user.isascii() or not user.isdecimal() or int(user) < 1:
        raise PipelineError("The image must declare a numeric non-root USER for the Helm workload")
    if info["Config"].get("Volumes"):
        raise PipelineError("The image declares Docker volumes, which CloudFusion V1 does not support")
    image_id = info["Id"]
    if state.get("execution_mode") == "CLOUD" and image_id != state["built_image"]["image_id"]:
        raise PipelineError("The loaded image no longer matches the Buildx result")
    cpu = cpu_millicores(cfg.resources.cpu_limit)
    memory = memory_mebibytes(cfg.resources.memory_limit)
    healthy = False
    try:
        run(["docker", "run", "--detach", "--name", container_name(state), "--pull=never",
             "--platform", LINUX_AMD64,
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

    return image_id


def test_application():
    state = load_json(STATE)
    cfg = validated_config(state["application_config"])
    with TemporaryDirectory(prefix="cloudfusion-test-") as docker_config:
        env = docker_env(docker_config)
        if run(["docker", "info", "--format", "{{.Architecture}}"], env=env).strip() not in ("x86_64", AMD64):
            raise PipelineError("Smoke tests require an amd64 Docker host for native amd64 validation")
        state["validated_image_id"] = smoke_test(state, cfg, env)

    print("linux/amd64 native HTTP smoke test passed", flush=True)
    write_json(STATE, state)


def registry_inspect(ref, env, *, raw=False):
    options = ["--raw"] if raw else ["--format", "{{json .Manifest}}"]
    for attempt in range(3):
        try:
            output = run(["docker", "buildx", "imagetools", "inspect", *options, ref], timeout=20, env=env)
            break
        except Interrupted:
            raise
        except PipelineError:
            if attempt == 2:
                raise PipelineError("GHCR manifest inspection failed after three attempts") from None
            time.sleep(2 ** attempt)
    # Malformed manifests and digest mismatches are validation failures, not retryable reads.
    document = json.loads(output)
    if not isinstance(document, dict):
        raise PipelineError("GHCR returned invalid manifest metadata")
    return document


def push_validated(tag, image_id, env):
    current = run(["docker", "image", "inspect", "--format", "{{.Id}}", tag], env=env).strip()
    if current != image_id:
        raise PipelineError("The image tag no longer points to the validated image")
    pushed = run(["docker", "push", tag], timeout=300, env=env)
    pushed_digest = re.search(r"\bdigest: (sha256:[0-9a-f]{64})\b", pushed)
    if not pushed_digest:
        raise PipelineError("Docker push did not report a manifest digest")
    if registry_inspect(tag, env).get("digest") != pushed_digest[1]:
        raise PipelineError("The registry digest does not match the pushed manifest")
    return pushed_digest[1]


def verify_cloud_manifest(state, digest, config_digest, env):
    manifest = registry_inspect(f"{state['image_repository']}@{digest}", env, raw=True)
    config = manifest.get("config")
    if (manifest.get("mediaType") not in MANIFEST_TYPES or not isinstance(config, dict)
            or config.get("digest") != config_digest):
        raise PipelineError("Registry manifest for linux/amd64 does not reference the tested image config")
    evidence = {
        "schema_version": 2, "execution_mode": "CLOUD",
        "platforms": {LINUX_AMD64: {"manifest_digest": digest, "config_digest": config_digest,
                                   "smoke_test": "native"}},
    }
    cloud_platforms({**evidence, "image_digest": digest})
    return evidence


def publish():
    state = load_json(STATE)
    cloud = state.get("execution_mode") == "CLOUD"
    validated_id = require_digest(state.get("validated_image_id"))
    if cloud:
        built = state.get("built_image") or {}
        config_digest = require_digest(built.get("config_digest"))
        if built.get("image_id") != validated_id:
            raise PipelineError("The native smoke test did not validate the Buildx image")
    username = os.environ.pop("CF_GHCR_USER", "")
    password = os.environ.pop("CF_GHCR_TOKEN", "")
    if not username or not password:
        raise PipelineError("Missing GHCR publishing credential")
    with TemporaryDirectory(prefix="cloudfusion-ghcr-") as docker_config:
        env = docker_env(docker_config)
        write_json(Path(docker_config) / "config.json", {"auths": {"ghcr.io": {}}})
        run(["docker", "login", "ghcr.io", "--username", username, "--password-stdin"],
            input=password + "\n", env=env)
        digest = push_validated(tag_ref(state), validated_id, env)
        evidence = verify_cloud_manifest(state, digest, config_digest, env) if cloud else {"schema_version": 1}

    result_keys = ("application_id", "operation_id", "operation_kind", "application_config",
                   "build_id", "build_number", "commit_sha", "image_repository")
    write_json(ARTIFACTS / "build-result.json", {
        **{key: state[key] for key in result_keys},
        **evidence,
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
        if "commit_sha" not in state:
            return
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
        message = str(error) if isinstance(error, PipelineError) else f"Invalid or missing pipeline data in {selected} stage"
        if selected == "publish":
            message = f"GHCR publish failed: {message}. Check package permissions and registry access."
        print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
