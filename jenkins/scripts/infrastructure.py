"""Plan and execute approved infrastructure changes without logging Terraform data."""

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TERRAFORM_TREE = Path("infrastructure/terraform")
POLICY_PATH = Path("jenkins/infrastructure-policy.json")
ARTIFACT = Path("artifacts/infrastructure-result.json")
REVIEW = Path("artifacts/infrastructure-review.json")
BACKENDS = {"AWS": "s3", "OCI": "oci"}
ACTIONS = {"plan", "apply", "destroy"}
EXCLUDED = (".terraform", "*.tfstate*", "*.tfvars*", "*.tfplan", ".env*", "*.pem", "*.key")
INPUTS = {
    "AWS": {"kubernetes_version", "api_endpoint_cidrs", "cluster_role_arn", "worker_role_arn",
            "cluster_admin_principal_arn", "deployment_principal_arn"},
    "OCI": {"compartment_id", "api_endpoint_cidrs", "kubernetes_version", "availability_domain",
            "worker_image_id"},
}
OCI_WORKER_SIZING = {"worker_ocpus", "worker_memory_gib"}
PLAN_TIMEOUT = 600
APPLY_TIMEOUT = 3000


class InfraError(RuntimeError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def parameters(provider, action):
    if provider not in BACKENDS:
        raise InfraError("TARGET_PROVIDER must be AWS or OCI")
    if action not in ACTIONS:
        raise InfraError("INFRA_ACTION must be plan, apply or destroy")
    return provider, action


def target_root(repo, provider):
    repo = repo.resolve(strict=True)
    if (repo / POLICY_PATH).resolve() != repo / POLICY_PATH:
        raise InfraError("The infrastructure policy must be a regular file inside the checkout")
    policy = read_json(repo / POLICY_PATH)
    target = policy.get(provider, {})
    root_value = target.get("root", "")
    if not isinstance(root_value, str) or not re.fullmatch(r"infrastructure/terraform(/[a-zA-Z0-9_-]+)+", root_value):
        raise InfraError("Policy must name a Terraform root below infrastructure/terraform")
    if target.get("backend") != BACKENDS[provider]:
        raise InfraError("Policy must use the locking backend supported for this provider")
    root = repo / root_value
    if root.resolve() != root or not root.is_dir():
        raise InfraError("Terraform root is missing or contains a symlink")
    if not any(file.is_file() and file.name != "backend.tf.json"
               and file.name.endswith((".tf", ".tf.json")) for file in root.iterdir()):
        raise InfraError(f"Terraform configuration is missing for {provider}")
    lock = root / ".terraform.lock.hcl"
    if lock.is_symlink() or not lock.is_file():
        raise InfraError("Commit the Terraform provider lockfile before running the pipeline")
    return root


def backend_config(root, provider, location):
    backend = BACKENDS[provider]
    backend_file = root / "backend.tf.json"
    if backend_file.is_symlink():
        raise InfraError("The remote backend configuration must not be a symlink")
    try:
        declaration = read_json(backend_file)["terraform"]["backend"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise InfraError(f"Configure the {backend} remote backend in backend.tf.json") from error
    if not isinstance(declaration, dict) or set(declaration) != {backend}:
        raise InfraError(f"The Terraform root requires exactly one {backend} backend")
    defaults = {"encrypt": True, "use_lockfile": True} if provider == "AWS" else {}
    if declaration[backend] != defaults:
        raise InfraError("The checked-in backend must contain only the expected backend defaults")
    required = {"bucket", "key", "region"} | ({"namespace"} if provider == "OCI" else set())
    location_name = r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,254}"
    object_key = r"[a-zA-Z0-9][a-zA-Z0-9_./-]{0,255}"
    if not isinstance(location, dict) or set(location) != required or not all(
        isinstance(value, str) and re.fullmatch(object_key if key == "key" else location_name, value)
        for key, value in location.items()
    ):
        raise InfraError("Supply the remote state bucket, key, region and OCI namespace in the operator file")
    if any(part in ("", ".", "..") for part in location["key"].split("/")):
        raise InfraError("The state key must be an explicit object path")
    return defaults | location


def operator_config(path, provider):
    if Path(path).stat().st_size > 32768:
        raise InfraError("The Jenkins operator JSON file exceeds 32 KiB")
    document = read_json(Path(path))
    if not isinstance(document, dict) or set(document) != {"backend", "variables"}:
        raise InfraError("The operator JSON file must contain backend and variables objects")
    variables = document["variables"]
    required = INPUTS[provider]
    optional = {"instance_type"} if provider == "AWS" else {"worker_shape"} | OCI_WORKER_SIZING
    if not isinstance(variables, dict) or not required <= set(variables) <= required | optional:
        raise InfraError("Set the provider inputs listed in its operator template")
    cidrs = variables["api_endpoint_cidrs"]
    if not isinstance(cidrs, list) or not cidrs or not all(isinstance(cidr, str) and cidr.strip() for cidr in cidrs):
        raise InfraError("The operator file must supply a non-empty list of API endpoint CIDRs")
    numeric = OCI_WORKER_SIZING if provider == "OCI" else set()
    if provider == "OCI" and variables.get("worker_shape", "VM.Standard.E5.Flex") != "VM.Standard.E5.Flex":
        raise InfraError("OCI requires the verified x86_64 VM.Standard.E5.Flex worker shape")
    if any(type(variables[key]) is not int or variables[key] < 1 for key in numeric & variables.keys()):
        raise InfraError("OCI worker OCPUs and memory must be positive whole numbers")
    if not all(isinstance(value, str) and value.strip() for key, value in variables.items()
               if key != "api_endpoint_cidrs" and key not in numeric):
        raise InfraError("Provider inputs must be non-empty strings")
    return document["backend"], variables


def ignore_local(directory, names):
    ignored = []
    for name in names:
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in EXCLUDED):
            ignored.append(name)
        elif (Path(directory) / name).is_symlink():
            raise InfraError("Symlinks are unsupported in the Terraform source tree")
    return ignored


def prepare(repo, provider, action, revision, input_file):
    parameters(provider, action)
    root = target_root(repo, provider)
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise InfraError("Expected the exact CloudFusion SCM commit")
    location, variables = operator_config(input_file, provider)
    config = backend_config(root, provider, location)
    private = Path(tempfile.mkdtemp(prefix="cloudfusion-tf-", dir="/tmp"))
    try:
        shutil.copytree(repo.resolve() / TERRAFORM_TREE, private / TERRAFORM_TREE, ignore=ignore_local)
        staged_root = private / root.relative_to(repo.resolve())
        write_json(staged_root / "backend.tf.json", {"terraform": {"backend": {BACKENDS[provider]: config}}})
        write_json(private / "operator.tfvars.json", variables)
        (private / "home").mkdir(mode=0o700)
        (private / "terraform.rc").touch(mode=0o600)
        (private / "aws-config").touch(mode=0o600)
        write_json(private / "run.json", {
            "provider": provider, "action": action, "revision": revision,
            "root": root.relative_to(repo.resolve()).as_posix(), "backend": config, "phase": "prepared",
        })
    except BaseException:
        shutil.rmtree(private)
        raise
    return private


def checked_private(value):
    if not re.fullmatch(r"/tmp/cloudfusion-tf-[a-z0-9_]{8}", value):
        raise InfraError("Missing or invalid private Terraform run directory")
    path = Path(value)
    attributes = path.lstat()
    if not stat.S_ISDIR(attributes.st_mode) or attributes.st_uid != os.getuid() or stat.S_IMODE(attributes.st_mode) != 0o700:
        raise InfraError("The Terraform run directory must be owned by the agent and private")
    return path


def credential_file(env, key):
    value = env.get(key)
    if not value or not Path(value).is_absolute() or not Path(value).is_file() or not Path(value).stat().st_size:
        raise InfraError(f"Missing or unreadable Jenkins credential binding {key}")
    return value


def terraform_env(private, provider, env):
    # Start clean to keep Terraform flags, workspaces, cloud profiles and debug logging operator controlled.
    child = {
        "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(private / "home"), "LANG": "C.UTF-8",
        "TF_IN_AUTOMATION": "1", "TF_INPUT": "0", "TF_WORKSPACE": "default",
        "TF_DATA_DIR": str(private / "data"), "TF_CLI_CONFIG_FILE": str(private / "terraform.rc"),
        "CHECKPOINT_DISABLE": "1",
    }
    if provider == "AWS":
        child.update(
            AWS_SHARED_CREDENTIALS_FILE=credential_file(env, "CF_AWS_CREDENTIALS"),
            AWS_CONFIG_FILE=str(private / "aws-config"),
            AWS_PROFILE="default", AWS_EC2_METADATA_DISABLED="true",
        )
    else:
        key_path = credential_file(env, "CF_OCI_PRIVATE_KEY")
        for key in ("TENANCY_OCID", "USER_OCID", "FINGERPRINT"):
            value = env.get(f"CF_OCI_{key}", "")
            if not value.strip():
                raise InfraError(f"Missing OCI Jenkins credential CF_OCI_{key}")
            child[f"OCI_{key}"] = value
            child[f"OCI_{key.lower()}"] = value
        child["OCI_PRIVATE_KEY_PATH"] = key_path
        child["OCI_private_key_path"] = key_path
    return child


def commands(root, plan_file, action):
    tf = ["terraform", f"-chdir={root}"]
    return {
        "init": [*tf, "init", "-input=false", "-no-color", "-lockfile=readonly", "-lock-timeout=60s"],
        "validate": [*tf, "validate", "-no-color"],
        "plan": [*tf, "plan", "-input=false", "-no-color", "-lock-timeout=60s", "-detailed-exitcode",
                 f"-var-file={plan_file.parent / 'operator.tfvars.json'}",
                 *(["-destroy"] if action == "destroy" else []), f"-out={plan_file}"],
        "show": [*tf, "show", "-json", str(plan_file)],
        "execute": [*tf, "apply", "-input=false", "-no-color", "-lock-timeout=60s", str(plan_file)],
    }


def terraform(argv, *, step, env, cwd, timeout, allowed=(0,)):
    # Give Terraform time to persist state and release its backend lock on timeout.
    bounded = ["timeout", "--signal=INT", "--kill-after=30s", f"{timeout}s", *argv]
    try:
        result = subprocess.run(bounded, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                env=env, cwd=cwd, timeout=timeout + 40, check=False)
    except subprocess.TimeoutExpired:
        raise InfraError(f"Terraform {step} timed out") from None
    except OSError:
        raise InfraError("Terraform or its timeout wrapper could not be started") from None
    if result.returncode in (124, 137):
        raise InfraError(f"Terraform {step} timed out")
    if result.returncode not in allowed:
        hints = {
            "init": "Verify backend existence, permissions, credentials and provider lockfile.",
            "validate": "Check the Terraform configuration and installed providers.",
            "plan": "Verify cloud access, input values, and remote state lock availability.",
            "execute": "Check for a stale saved plan, lock contention or a partial infrastructure change.",
        }
        raise InfraError(f"Terraform {step} failed (exit {result.returncode}). {hints.get(step, '')}".strip())
    return result.stdout


def verify_initialized_backend(private, state):
    try:
        initialized = read_json(private / "data/terraform.tfstate")["backend"]
        matches = initialized["type"] == BACKENDS[state["provider"]] and all(
            initialized["config"].get(key) == value for key, value in state["backend"].items()
        )
    except (KeyError, OSError, ValueError, TypeError, AttributeError):
        matches = False
    if not matches:
        raise InfraError("The initialized backend does not match the approved remote state configuration")


def plan_digest(path):
    if not path.is_file() or path.is_symlink():
        raise InfraError("The saved Terraform plan is missing or unsafe")
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def change_counts(plan):
    counts = {"create": 0, "update": 0, "delete": 0, "replace": 0, "read": 0, "forget": 0}
    for change in plan.get("resource_changes", []):
        actions = change["change"]["actions"]
        if "create" in actions and "delete" in actions:
            counts["replace"] += 1
        elif len(actions) == 1 and actions[0] in counts:
            counts[actions[0]] += 1
        elif actions != ["no-op"]:
            raise InfraError("This Terraform plan contains an unsupported change action")
    return counts


def approve(state, plan_file, env):
    if state["action"] not in {"apply", "destroy"} or state["phase"] != "planned":
        raise InfraError("Only a saved apply or destroy plan can be executed")
    actor = env.get("CF_APPROVAL_ACTOR", "")
    digest = env.get("CF_APPROVAL_SHA256", "")
    if not re.fullmatch(r"[A-Za-z0-9_.@+\\-]{1,128}", actor) or actor.lower() == "anonymous":
        raise InfraError("Execution requires an authenticated Jenkins approval")
    if digest != state["plan_sha256"] or digest != plan_digest(plan_file):
        raise InfraError("The saved Terraform plan does not match the approved digest")
    if state["action"] == "destroy" and env.get("CF_DESTROY_CONFIRMATION") != f"DESTROY {state['provider']}":
        raise InfraError("Destroy requires separate typed confirmation for this provider")
    return {"actor": actor, "approved_plan_sha256": digest}


def run_step(step, private, state, report, env):
    root = private / state["root"]
    plan_file = private / "approved.tfplan"
    arguments = commands(root, plan_file, state["action"])
    child = terraform_env(private, state["provider"], env)

    def invoke(name, timeout, allowed=(0,)):
        return terraform(arguments[name], step=name, env=child, cwd=private, timeout=timeout, allowed=allowed)

    if step == "init" and state["phase"] == "prepared":
        invoke("init", 300)
        verify_initialized_backend(private, state)
        state["phase"] = "initialized"
    elif step == "validate" and state["phase"] == "initialized":
        invoke("validate", 120)
        state["phase"] = "validated"
    elif step == "plan" and state["phase"] == "validated":
        verify_initialized_backend(private, state)
        invoke("plan", PLAN_TIMEOUT, allowed=(0, 2))
        digest = plan_digest(plan_file)
        counts = change_counts(json.loads(invoke("show", 120)))
        review = {"provider": state["provider"], "action": state["action"], "revision": state["revision"],
                  "root": state["root"], "backend_type": BACKENDS[state["provider"]],
                  "plan_sha256": digest, "resource_changes": counts}
        write_json(REVIEW, review)
        report.update(review)
        state.update(phase="planned", plan_sha256=digest)
        report["status"] = "planned" if state["action"] == "plan" else "awaiting_approval"
    elif step == "execute":
        verify_initialized_backend(private, state)
        report["approval"] = approve(state, plan_file, env)
        state["phase"] = "executing"
        # Record the authorization and consume the execution slot before calling Terraform.
        write_json(private / "run.json", state)
        report["status"] = "executing"
        write_json(ARTIFACT, report)
        invoke("execute", APPLY_TIMEOUT)
        state["phase"] = "executed"
        report["status"] = "destroyed" if state["action"] == "destroy" else "applied"
    else:
        raise InfraError("Terraform stages ran out of order")
    write_json(private / "run.json", state)


def clean(private, report):
    recovery = [path for location in (private.glob("*.tfstate*"), (private / TERRAFORM_TREE).rglob("*.tfstate*"))
                for path in location if path.is_file()]
    if recovery:
        directory = tempfile.mkdtemp(prefix="cloudfusion-tf-recovery-", dir="/tmp")
        for index, path in enumerate(recovery, start=1):
            shutil.copyfile(path, Path(directory) / f"{index}-{path.name}")
        report["local_recovery_retained"] = True
        print(f"Terraform wrote local state. Authorized operators can inspect recovery files under {directory}.",
              file=sys.stderr)
    shutil.rmtree(private)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["prepare", "init", "validate", "plan", "execute", "cleanup"])
    args = parser.parse_args()
    report = read_json(ARTIFACT) if ARTIFACT.is_file() else {
        "schema_version": 1, "started_at": now(), "status": "running",
    }
    try:
        if args.step == "cleanup":
            value = os.environ.get("CF_INFRA_DIR", "")
            if value:
                clean(checked_private(value), report)
            if report["status"] in {"running", "awaiting_approval", "executing"}:
                outcome = os.environ.get("CF_JENKINS_OUTCOME", "")
                report["status"] = "aborted" if outcome == "ABORTED" else "failed"
                report.setdefault("error", "Pipeline ended before the workflow completed")
            report["finished_at"] = now()
        else:
            provider, action = parameters(os.environ.get("TARGET_PROVIDER"), os.environ.get("INFRA_ACTION"))
            report.update(provider=provider, action=action, stage=args.step)
            if args.step == "prepare":
                private = prepare(REPO, provider, action, os.environ.get("CF_INFRA_REVISION", ""),
                                  credential_file(os.environ, "CF_INFRA_INPUTS"))
                print(private)
            else:
                private = checked_private(os.environ.get("CF_INFRA_DIR", ""))
                state = read_json(private / "run.json")
                if (provider, action) != (state["provider"], state["action"]):
                    raise InfraError("Pipeline parameters do not match this run")
                run_step(args.step, private, state, report, os.environ)
    except (InfraError, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        message = str(error) if isinstance(error, InfraError) else "Missing or malformed infrastructure workflow files"
        report.update(status="failed", stage=args.step, error=message)
        print(message, file=sys.stderr)
        return 1
    finally:
        write_json(ARTIFACT, report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
