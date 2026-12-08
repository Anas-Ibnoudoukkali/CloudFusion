# FastAPI and Jenkins evaluation preparation

Tasks 34 and 35 connect evaluation requests to the existing Jenkins application jobs. FastAPI owns the operation, configuration snapshot and status in PostgreSQL. Jenkins builds and publishes the application once. LOCAL mode then deploys once to the configured Kind context and records a single local result. CLOUD mode requires explicit enablement and deploys the digest to each selected real provider after preflight. The frontend reads FastAPI’s existing endpoints.

## Execution and persistence

1. `POST /api/v1/evaluations` validates the application and execution mode and commits the evaluation and initial build intent. LOCAL is the default and preserves the application’s cloud settings in its snapshot. CLOUD also validates and records selected provider rows. The HTTP response does not wait for Jenkins. The original application snapshot remains in the API. In CLOUD mode the worker derives the effective build configuration from the snapshot and committed provider rows.
2. A background worker claims due runs with PostgreSQL `FOR UPDATE SKIP LOCKED`. Each claim has an expiring lease and a token that fences database updates by workers that lost their claim. The worker commits `DISPATCHING` before submitting the job, releases its database transaction during HTTP requests and records the queue ID, build number, result and synchronization times.
3. Both application Jenkinsfiles accept the optional `CLOUDFUSION_RUN_ID` parameter, which carries the pipeline-run UUID. After an ambiguous POST or a restart during dispatch, the worker searches the Jenkins queue and the latest 30 builds of that job for this ID. The worker sends each dispatch POST at most once. An execution with no unique match stays in reconciliation and is checked with backoff. A crash between the dispatch commit and the POST can leave an intent requiring operator review even when Jenkins never received it.
4. A successful publish must archive `artifacts/build-result.json`. FastAPI checks the application and evaluation UUIDs, selected configuration, publishing build number, commit and immutable GHCR digest reference. It commits the validated result and a unique preparation intent together. Jenkins deploy receives `EXECUTION_MODE` and that precise `PUBLISH_BUILD_NUMBER` and copies the build artifact from the fixed publishing job.
5. FastAPI validates the deployment artifact mode, operation identifiers, image digest and deterministic namespace. It records a single `local_preparation` result for LOCAL, ending in `LOCAL_VALIDATED` or `FAILED`. CLOUD records independent provider health and rollback outcomes, ending in `INFRASTRUCTURE_READY`, `PARTIAL`, or `FAILED`. Benchmark, cost, recommendation and production eligibility remain pending.

The pipeline history shows pending dispatch, dispatching, queued, running, completed, failed, cancelled, aborted, timed out and reconciliation required. A confirmed queue cancellation or abort stops the evaluation. Transient read failures show sanitized diagnostics while the worker backs off up to 120 seconds between polls. Both jobs share the evaluation deadline, including time spent in the queue. If the deadline expires while Jenkins may still be running, pipeline polling ends with `TIMED_OUT` and the evaluation remains `RECONCILIATION_REQUIRED`. This keeps a second evaluation on the same application from overlapping an unresolved run. A timeout in CloudFusion has no effect on Jenkins execution.

Migration `0002` extends the existing pipeline rows with phase, job, queue, result, timestamps, sanitized diagnostics, image reference, validated artifact and worker lease fields. It adds one build and one preparation phase per evaluation and stores deployment preparation outcomes in `evaluation_results.preparation`. Migration `0003` adds `execution_mode`, `local_preparation` and the `LOCAL_VALIDATED` status. Earlier records retain their data and appear as historical because their mode is unknown. Before upgrading, let active Jenkins-backed evaluations finish, as earlier deployment artifacts cannot establish the new execution mode. For a smoke test, register a fresh application record if an earlier pending evaluation already occupies the original application's active evaluation slot. Provider compatibility and performance records keep their original purpose.

The client uses Jenkins Basic authentication with a user API token, parameterized build endpoints, queue and build JSON APIs, and fixed JSON artifact paths. API-token requests are exempt from Jenkins crumbs. Stage names and states are recorded when the optional Pipeline REST API exposes `wfapi/describe`. Jenkins response bodies are limited to 256 KiB and safe transient reads are retried once. HTTPS uses the normal certificate trust store. The client extracts identifiers from Jenkins responses and constructs subsequent requests on the configured origin. [Jenkins Remote Access API](https://www.jenkins.io/doc/book/using/remote-access-api/) · [CSRF protection](https://www.jenkins.io/doc/book/security/csrf-protection/) · [Pipeline REST API](https://plugins.jenkins.io/pipeline-rest-api/)

## Prepare Jenkins manually

1. Give the two existing Pipeline jobs their updated Jenkinsfiles from the trusted CloudFusion SCM branch. In **Build with Parameters**, confirm that both jobs list `CLOUDFUSION_RUN_ID` and the deploy job lists the `EXECUTION_MODE` choice with `LOCAL` and `CLOUD`. An existing Declarative job may need an administrator to edit its parameter definition or let the Jenkinsfile refresh its parameters on an authorized application-job run. Leave the new parameter blank for ordinary manual builds.
2. Create a dedicated service identity in the controller's security realm, such as `cloudfusion-api`. Log in as that identity and use **Username → Security/Configure → API Token → Add new Token**. Store the token in the backend deployment's secret storage or supply it through a private operator shell. [Authenticating scripted clients](https://www.jenkins.io/doc/book/system-administration/authenticating-scripted-clients/)
3. Grant global **Overall/Read** and job-scoped **Job/Read** and **Job/Build** on `cloudfusion-build-publish` and `cloudfusion-deploy` only. If the controller enables the optional **Run/Artifacts** permission, also grant it for those two jobs. Keep cancellation with Jenkins operators. Use a project-scoped authorization strategy if required to limit the account to these jobs. The service identity needs no infrastructure job grants, credentials administration, workspace access or global administration. Check inherited grants as well. [Jenkins permissions](https://www.jenkins.io/doc/book/security/access-control/permissions/)
4. Confirm the existing Jenkins repository allowlist, publishing and pull credentials, Copy Artifact permissions, and the configured local Kind context using the [application-pipeline runbook](jenkins-application-pipelines.md). Keep the SCM branch, jobs and agent restricted to trusted operators.

## Configure Compose and migrate manually

The separately running `cloudfusion-jenkins` controller keeps its loopback host binding on port 8080. Only the Compose backend joins a dedicated internal Docker network alongside the controller. The backend reaches Jenkins through the `jenkins-controller` alias and still reaches PostgreSQL through the regular Compose network. The browser uses the frontend on port 8081.

From the repository root, using the existing Compose project and its PostgreSQL settings, run these commands manually. Create and attach the dedicated network once. If it already exists, verify that it is internal and that the controller is attached with the alias before continuing.

```bash
docker network create --internal cloudfusion-jenkins-link
docker network connect --alias jenkins-controller cloudfusion-jenkins-link cloudfusion-jenkins
docker compose build backend frontend
docker compose up -d --wait postgres
docker compose run --rm --no-deps backend python -m alembic upgrade head
```

In the same private shell, set the non-secret values and enter the token with echo disabled. If the shell uses tracing, turn it off before entering the token. The Compose overlay injects these variables only into the backend.

```bash
export JENKINS_ENABLED=true
export JENKINS_CLOUD_ENABLED=false
export JENKINS_BASE_URL=http://jenkins-controller:8080
export JENKINS_USERNAME=cloudfusion-api
read -rsp 'Jenkins API token: ' JENKINS_API_TOKEN
printf '\n'
export JENKINS_API_TOKEN
docker compose -f docker-compose.yml -f docker-compose.jenkins.yml up -d --wait backend frontend
unset JENKINS_API_TOKEN
```

The previously built backend image contains the migration. Use both Compose files for later deployment updates. To recreate the backend with a new token, export the deployment variables again and repeat the overlay `up` command. `restart backend` reuses the current container environment. Keep operator access to Docker restricted, since Docker administrators can inspect the backend container's environment. Use HTTPS for any connection that leaves this trusted local Docker network.

| Setting | Default | Purpose |
| --- | --- | --- |
| `JENKINS_ENABLED` | `false` | Enables dispatch for new evaluation requests and starts the worker. |
| `JENKINS_CLOUD_ENABLED` | `false` | Permits new cloud evaluations. Enable only after registering and testing real targets in the Jenkins policy. |
| `JENKINS_BASE_URL` | Overlay uses `http://jenkins-controller:8080` | Controller URL, including the context path if applicable. For a backend running directly on the Jenkins host, use `http://127.0.0.1:8080`. |
| `JENKINS_USERNAME` | Empty | Dedicated Jenkins identity. Required when enabled. |
| `JENKINS_API_TOKEN` | Empty | Its Jenkins API token. Required when enabled. |
| `JENKINS_REQUEST_TIMEOUT_SECONDS` | `5` | Timeout per HTTP attempt, up to 30 seconds. |
| `JENKINS_POLL_INTERVAL_SECONDS` | `5` | Base polling interval, from 1 to 60 seconds. |
| `JENKINS_WORKFLOW_TIMEOUT_SECONDS` | `5400` | Shared evaluation preparation deadline, from 60 to 86400 seconds. |

## Read-only checks and later manual validation

The following checks use the running backend's configuration and read the controller identity and application-job metadata. They make no build requests.

```bash
docker compose exec -T backend python - <<'PY'
from app.core.config import Settings
from app.services.jenkins import BUILD_JOB, DEPLOY_JOB, JenkinsClient

settings = Settings()
assert settings.jenkins_enabled, "Jenkins integration is disabled"
client = JenkinsClient(
    settings.jenkins_base_url,
    settings.jenkins_username.get_secret_value(),
    settings.jenkins_api_token.get_secret_value(),
    settings.jenkins_request_timeout,
)
identity = client.request("/whoAmI/api/json")
assert identity.get("authenticated") and not identity.get("anonymous"), "Jenkins authentication failed"
for job in (BUILD_JOB, DEPLOY_JOB):
    data = client.request(client.query(client.job_path(job) + "/api/json", "name,buildable"))
    assert data.get("name") == job and data.get("buildable"), f"Check the configuration for {job}"
    print(f"{job}: readable and buildable")
PY
curl --fail --silent --show-error http://127.0.0.1:8081/api/v1/health/db
docker compose logs --tail=100 backend
```

For a later end-to-end check, open `http://127.0.0.1:8081` and create or select the [existing Nginx demonstration application](jenkins-application-pipelines.md#manual-validation-from-build-to-deployment). Use its allowlisted repository, branch, Dockerfile, port 8080 and HTTP path `/`. From **Evaluations → New evaluation**, select **Local validation** and submit. The Nginx application may retain both cloud providers in its application configuration. Follow **Pipeline runs** and the single **Local validation result** on the detail page. In Jenkins, compare the two queue or build numbers and the `CLOUDFUSION_RUN_ID` of each job with the CloudFusion pipeline run ID. Verify one publishing build and one deployment build with `EXECUTION_MODE=LOCAL`. The deployment archive should contain one `local` result and the UI should show `LOCAL_VALIDATED` after readiness and HTTP checks pass. Compare the archived digest with CloudFusion and refresh the evaluation page to check persisted progress.

To inspect a known evaluation from the host, copy its UUID from the detail page and run:

```bash
read -rp 'Evaluation UUID: ' evaluation_id
curl --fail --silent --show-error "http://127.0.0.1:8081/api/v1/evaluations/$evaluation_id/report" | python3 -m json.tool
curl --fail --silent --show-error http://127.0.0.1:8081/api/v1/pipeline-runs | python3 -m json.tool
```

- **Build failure.** Register a disposable copy of the Nginx application with a nonexistent health path. Submit its evaluation and confirm the build fails without a preparation run.
- **Queue cancellation.** With a test build still queued, cancel it from Jenkins using an operator account. Check that the pipeline moves to cancelled and the evaluation fails.
- **Backend restart.** During a queued or running test evaluation, run `docker compose restart backend`. Refresh the pipeline view and verify that the recorded run resumes with the same queue or build ID and without a duplicate Jenkins execution.
- **Jenkins access or availability.** Verify the token and controller alias with the read-only checks above. If Jenkins loses access during monitoring, CloudFusion shows a diagnostic and resumes safe polling when access recovers before the deadline.
- **Unresolved submission.** Search both Jenkins queue and job history for the affected pipeline run UUID. Compare it with the other recorded identifiers and operation IDs. If retention removed the evidence or duplicate matches exist, keep the operation blocked pending operator review. There is currently no UI to attach a run manually, abandon an ambiguous operation, or extend its deadline. Retain Jenkins build records for longer than the workflow window.

CloudFusion currently assumes a trusted single workspace. Anyone with access to its frontend/API can submit evaluations for registered applications, which consume Jenkins, registry and Kubernetes resources. Keep the application API private and restrict access to the controller, database and Docker host. Successful preparation workloads remain in their evaluation namespaces for follow-on work or the existing [manual cleanup procedure](jenkins-application-pipelines.md#failure-handling-and-cleanup). Use the manual checks above to validate this single-cluster revision after rollout.

## Stop the redundant OCI Kind cluster manually

After confirming local validation works and the old OCI test workloads can be interrupted, use Bash on the Docker host. The label selects nodes for the exact Kind cluster name. Review the listed containers before typing the name to confirm. [Kind Docker provider](https://github.com/kubernetes-sigs/kind/blob/main/pkg/cluster/internal/providers/docker/provider.go) · [Docker container stop](https://docs.docker.com/reference/cli/docker/container/stop/)

```bash
oci_label='label=io.x-k8s.kind.cluster=cloudfusion-oci'
docker ps -a --filter "$oci_label" --format 'table {{.Names}}	{{.Status}}'
mapfile -t oci_running < <(docker ps --filter "$oci_label" --format '{{.Names}}')
if (( ${#oci_running[@]} )); then
  read -rp 'Type cloudfusion-oci to stop these nodes: ' confirmation
  if [[ "$confirmation" == cloudfusion-oci ]]; then
    docker stop --timeout 60 "${oci_running[@]}"
  fi
fi
docker ps -a --filter "$oci_label" --format 'table {{.Names}}	{{.Status}}'
kubectl --context kind-cloudfusion-aws-test --request-timeout=10s get --raw /readyz
```

Stopping containers preserves their data and reduces running resource usage. The stopped containers and images still consume disk. To restore the cluster later, review its stopped node list, start those nodes and verify the API.

```bash
oci_label='label=io.x-k8s.kind.cluster=cloudfusion-oci'
docker ps -a --filter "$oci_label" --filter status=exited --format 'table {{.Names}}	{{.Status}}'
mapfile -t oci_stopped < <(docker ps -a --filter "$oci_label" --filter status=exited --format '{{.Names}}')
if (( ${#oci_stopped[@]} )); then docker start "${oci_stopped[@]}"; fi
kubectl --context kind-cloudfusion-oci --request-timeout=10s get nodes
```
