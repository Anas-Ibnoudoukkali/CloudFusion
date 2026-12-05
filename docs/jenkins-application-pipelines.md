# CloudFusion Jenkins application pipelines

Tasks 30–32 use two manually triggered Jenkins jobs on `cloudfusion-local`. The build job validates an application, tests its built image, and publishes it once. The deploy job consumes that build's archived immutable reference and deploys the same digest to each selected provider. The jobs share the existing FastAPI configuration schema, Helm values mapper, namespace and quota generator, and application chart. The repository supplying the application never supplies the Jenkinsfile.

## Operator setup

1. Edit [jenkins/policy.json](../jenkins/policy.json) on the trusted CloudFusion jobs branch. Set `ghcr_owner` to a lowercase GitHub organization or user account with write access for `ghcr-credentials`. Set `trusted_repositories` to the exact HTTPS GitHub repository URLs you have reviewed. The policy ships closed. Repository comparison is case-insensitive and ignores a terminal `.git` suffix. Review the Dockerfiles, dependencies, and source refs operators will allow this agent to run. The provider map is maintained in the same trusted file.

   | Provider | Current kubeconfig context |
   | --- | --- |
   | AWS | `kind-cloudfusion-aws-test` |
   | OCI | `kind-cloudfusion-oci` |

2. Ensure the existing agent is online and that it is the only executor with this label. Use the existing Jenkins **Pipeline**, **Git**, **Credentials Binding**, and **Copy Artifact** plugins. If Copy Artifact is missing, install a controller-compatible version manually. Keep it in Production mode. The build Jenkinsfile grants artifact copy permission only to the deploy job. [Copy Artifact permissions](https://plugins.jenkins.io/copyartifact/#permissions-to-copy-artifact)

3. Provision the job helper's Python environment on the existing agent once. Run this on the host after confirming the agent container name. Only the existing schema and YAML dependencies are needed. The jobs do not install packages.

   ```bash
   docker exec cloudfusion-agent python3 -m venv /home/jenkins/agent/cloudfusion-venv
   docker exec cloudfusion-agent /home/jenkins/agent/cloudfusion-venv/bin/python -m pip install \
     'pydantic==2.14.4' 'PyYAML==6.0.4'
   docker exec cloudfusion-agent /home/jenkins/agent/cloudfusion-venv/bin/python -c 'import pydantic, yaml'
   ```

4. Prepare the distinct GHCR credentials as described below. In Jenkins, create two jobs at the root using **New Item → Pipeline**, choose **Pipeline script from SCM → Git**, and select the operator-controlled **CloudFusion** repository and branch containing the pipeline files and policy. Use the following exact names and script paths. Restrict who can edit those jobs or the SCM ref.

   | Jenkins job | Script path |
   | --- | --- |
   | `cloudfusion-build-publish` | `jenkins/pipelines/build-publish.Jenkinsfile` |
   | `cloudfusion-deploy` | `jenkins/pipelines/deploy.Jenkinsfile` |

   If a new Pipeline job shows only **Build Now**, run it once to register Declarative parameters. It may fail due to missing initial inputs. Subsequent builds use **Build with Parameters**.

## Credentials and private packages

The build job binds the existing `ghcr-credentials` username and password only during publishing. It sends the password via stdin, uses a temporary Docker configuration outside the workspace, and removes that configuration afterward. The jobs do not change package visibility. [GHCR authentication and permissions](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)

For deployment, create a **Secret file** in Jenkins with ID `ghcr-pull-dockerconfig`. Use a separate GitHub PAT (classic) with `read:packages` and access to the GHCR package. A new private package may require granting that account read access in its GitHub package settings, including SSO authorization where required. The file must contain a Docker auth entry for `ghcr.io`, without a credential helper. Do not reuse the publishing token. To create the upload file privately, use an interactive host terminal:

```bash
credential_dir=$(mktemp -d)
python3 - "$credential_dir/config.json" <<'PY'
import base64
import getpass
import json
import os
import sys

user = input("Read-only registry username: ").strip()
token = getpass.getpass("Read-only registry token: ")
if not user or not token:
    raise SystemExit("Both fields are required")
auth = base64.b64encode(f"{user}:{token}".encode()).decode()
with open(sys.argv[1], "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
    json.dump({"auths": {"ghcr.io": {"auth": auth}}}, stream)
PY
```

Upload `$credential_dir/config.json` as the Secret file, then remove that local file and directory:

```bash
rm "$credential_dir/config.json"
rmdir "$credential_dir"
```

The deploy job creates the `cloudfusion-ghcr-pull` Secret in each owned namespace and passes its name as `imagePullSecrets`. It reuses a matching owned Secret. If the credential is absent, malformed, or differs from one already stored in the namespace, the job reports the problem. For a rotation, update the existing Secret using your approved Kubernetes credential process while preserving its ownership labels, then rerun with the updated Jenkins Secret file. Secret data is never included in archived manifests, deployment results, or logs. Restrict access to Jenkins artifacts and to namespace Secrets through RBAC.

## Inputs and artifact contract

| Parameter | Source and validation |
| --- | --- |
| `APPLICATION_ID` | CloudFusion application UUID. Use a stable non-nil UUID. |
| `OPERATION_KIND` | `evaluation` or `deployment`. |
| `OPERATION_ID` | The corresponding non-nil CloudFusion UUID. Reuse it for retries of the same operation. |
| `APPLICATION_CONFIG` | JSON serialization of the existing FastAPI `ApplicationConfig` or saved evaluation configuration snapshot. Include `name`, `repository_url`, and `target_providers`. The backend schema defines defaults and validation for `branch`, `dockerfile_path`, `build_context`, `port`, `replicas`, `resources`, `health_check_endpoint`, and `performance`. The performance fields are stored with the snapshot for future use. |
| `HEALTH_ATTEMPTS` | Build smoke-test attempts, 1–30. Default 12. |
| `HEALTH_DELAY_SECONDS` | Delay between build smoke-test attempts, 1–10 seconds. Default 2. |
| `HEALTH_TIMEOUT_SECONDS` | Deadline per build HTTP request, 1–10 seconds. Default 3. |
| `PUBLISH_BUILD_NUMBER` | Deploy job only. Select the build number of `cloudfusion-build-publish` that archived a published result. |

Specify a branch name or a full lowercase Git SHA reachable in the cloned public repository through `branch`. Checkout uses HTTPS without redirects, submodules, or Git credential helpers. Dockerfile and context paths must resolve inside the checkout, including symlink resolution. Workspaces, image tags and test containers are isolated by run. The test uses a Docker-assigned loopback port, CPU and memory limits, a PID cap, dropped capabilities and no privilege escalation. It requires a numeric non-root image user, rejects Dockerfile-declared volumes, and checks for direct HTTP 2xx and a running container. The user application never mounts Docker or Kubernetes credentials.

The build archives `artifacts/build-result.json` only after testing, pushing, and verifying that GHCR reports the same digest as the push. Schema version 1 includes:

- `status: "published"`, build number and unique UUID, UTC publishing timestamp, and exact Git commit SHA
- `application_id`, `operation_kind`, `operation_id`, and `application_config`
- `image_repository`, `image_tag`, `image_digest`, and `image_reference`

Repositories use `ghcr.io/<owner>/cloudfusion-<application-uuid-hex>`. The tag combines the full commit SHA and build UUID. Downstream deployment uses only the digest, and the deploy job copies the artifact from the fixed source job with Copy Artifact. It revalidates identity, configuration, allowlist, tag and digest before cluster access. Do not expire a GHCR artifact while it is still deployed or needed for rollback.

## Manual validation from build to deployment

1. In an operator-approved public GitHub repository, add a root `Dockerfile` with the following test application. Review the upstream base and add the exact GitHub URL to the operator allowlist.

   ```dockerfile
   FROM ghcr.io/nginx/nginx-unprivileged:stable-alpine
   USER 101
   ```

2. From a host terminal, generate two UUIDs for a fresh, isolated demonstration. Use actual application and operation IDs when testing registered CloudFusion records.

   ```bash
   python3 -c 'from uuid import uuid4; print("APPLICATION_ID", uuid4()); print("OPERATION_ID", uuid4())'
   ```

3. Run **cloudfusion-build-publish → Build with Parameters** using the UUIDs, `OPERATION_KIND=evaluation`, default health timings, and this `APPLICATION_CONFIG`. Replace `YOUR-OWNER/YOUR-REPO` and change `main` if your trusted repository uses a different branch.

   ```json
   {
     "name": "CloudFusion Nginx Demo",
     "repository_url": "https://github.com/YOUR-OWNER/YOUR-REPO",
     "branch": "main",
     "dockerfile_path": "Dockerfile",
     "build_context": ".",
     "port": 8080,
     "replicas": 1,
     "health_check_endpoint": "/",
     "resources": {
       "cpu_request": "100m",
       "cpu_limit": "250m",
       "memory_request": "64Mi",
       "memory_limit": "128Mi"
     },
     "target_providers": ["AWS", "OCI"]
   }
   ```

4. Open the completed build's archived `build-result.json`. Verify the commit and `ghcr.io/…@sha256:…` reference, and grant the separate pull identity read access to the new package if needed.
5. Run **cloudfusion-deploy → Build with Parameters** with the build number from step 4. Check `artifacts/deployment-result.json`. It records each provider's context, namespace, release, identical image digest, readiness and HTTP status, timestamps, diagnostic Pod states, and any rollback outcome. A mixed outcome produces `partial` and a failed Jenkins build.
6. Verify both clusters using the exact namespace strings in that artifact. From the host, set the two variables to those values first.

   ```bash
   kubectl --context kind-cloudfusion-aws-test -n "$aws_namespace" get deployment,service,pods,resourcequota
   kubectl --context kind-cloudfusion-oci -n "$oci_namespace" get deployment,service,pods,resourcequota
   kubectl --context kind-cloudfusion-aws-test -n "$aws_namespace" get deployment app-workload \
     -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
   kubectl --context kind-cloudfusion-oci -n "$oci_namespace" get deployment app-workload \
     -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
   ```

7. Rerun `cloudfusion-deploy` with the same build number to check repeatability. Both providers should keep their original namespace and release names.

## Failure handling and cleanup

- Each provider is deployed independently. The job verifies cluster access, checks namespace ownership, applies the rollout-aware quota before the release, and waits for quota initialization. It verifies the Deployment rollout and direct HTTP through a short-lived Service port-forward scoped to the right context and namespace. This verifies one selected Pod through the Service selector.
- If a provider fails after Helm was attempted, the job checks the namespace UID and release ownership labels, including the specific attempt marker. It restores the prior deployed revision or uninstalls only a newly installed release that it can identify as its own. Unverifiable or superseded resources require manual review. The namespace, quota and pull Secret remain for diagnostics and retries. Keep one workload release per generated namespace. Avoid concurrent manual changes to the same release, quota or Secret while a job is running.
- An image pull error usually means the separate reader lacks package access or the bound pull file is invalid. Check the provider report for `ErrImagePull` or `ImagePullBackOff`. Check readiness errors against the configured HTTP path, application port, numeric user, resource limits and available capacity. If Copy Artifact fails, check the fixed job names, build number, and Production-mode permissions. If the repository was renamed, explicitly review and update the allowlist.
- The build removes only its uniquely tagged, labeled local image and exact labeled test container. Jenkins removes that run's workspace. Forced interruption or loss of the agent can prevent cleanup. Inspect the run's labels and IDs before manually removing leftovers; avoid broad Docker cleanup. GHCR retention is managed separately.
- To clean up the demo, use each provider's context and namespace from the result. Confirm the ownership labels match both UUIDs before running the uninstall and namespace deletion. Repeat for the other provider. If the owned release was already removed by rollback, skip the Helm uninstall after confirming it is absent.

  ```bash
  kubectl --context "$context" get namespace "$namespace" --show-labels
  helm --kube-context "$context" uninstall workload -n "$namespace" --wait --timeout 2m &&
  kubectl --context "$context" delete namespace "$namespace" --wait --timeout=2m
  ```

The host Docker socket is root-equivalent and the local Kind kubeconfig has administrative privileges. Build arguments and runtime restrictions limit ordinary workload access. They do not make this agent a security boundary for arbitrary repositories. Keep it restricted to trusted operators and workloads. [Agent security and networking](../jenkins/agent/README.md)
