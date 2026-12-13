# CloudFusion

CloudFusion is a multi-cloud CI/CD platform for deploying and evaluating applications on Amazon Web Services (AWS) and Oracle Cloud Infrastructure (OCI). It is designed as a private shared workspace without user authentication or account management. PostgreSQL persists application, evaluation, and deployment records.

## Objectives

- Automate repeatable deployments across AWS and OCI.
- Compare application compatibility, performance, resource usage, and cost across providers.
- Let workspace users select a preferred provider and automate future deployments through Jenkins.

## Planned functionality

- Deploy containerized applications to Amazon EKS and Oracle Kubernetes Engine (OKE).
- Run compatibility checks and k6 load tests against deployed applications.
- Collect resource metrics with Prometheus and generate evaluation and cost comparison reports.
- Use Jenkins to orchestrate future deployments to the selected provider.

## Technology stack

| Area | Technologies |
| --- | --- |
| Frontend | React, Tailwind CSS, Recharts |
| Backend and persistence | FastAPI, Python, SQLAlchemy, Alembic, PostgreSQL |
| CI/CD | Jenkins, Groovy, Bash |
| Infrastructure | Terraform, AWS, OCI |
| Containers | Docker, Docker Compose, GitHub Container Registry (GHCR) |
| Orchestration and local testing | Kubernetes, EKS, OKE, Helm, Kind |
| Performance and monitoring | k6, Prometheus |

## Repository structure

| Path | Purpose |
| --- | --- |
| `frontend/` | Web interface |
| `backend/` | API and persistence |
| `infrastructure/terraform/{aws,oci}/` | Provider-specific infrastructure |
| `kubernetes/{helm,kind}/` | Helm charts and local Kubernetes configuration |
| `jenkins/{pipelines,scripts}/` | CI/CD pipelines and supporting scripts |
| `evaluation/{compatibility,performance,monitoring,cost,reporting}/` | Evaluation tools and reports |
| `examples/` | Example applications and workflows |
| `tests/` | Cross-component tests |
| `docs/` | Project documentation |
| `docker-compose.yml` | Local frontend, API, and PostgreSQL services |

## Run the web platform with Docker Compose

Use Docker with the Compose v2 plugin and run the commands from the repository root. Keep the existing Compose project name and PostgreSQL settings when adding the web services to an existing installation.

### Architecture

| Service | Role | Access |
| --- | --- | --- |
| `frontend` | Nginx serves React, handles deep links, and proxies `/api/v1/*` to FastAPI | `http://127.0.0.1:8081` by default |
| `backend` | FastAPI runs under Uvicorn as a non-root user | `backend:8000` on the Compose network |
| `postgres` | Existing PostgreSQL 16 service and `postgres_data` named volume | `postgres:5432` on the Compose network. Host-based development can still use `127.0.0.1:5433`. |

The frontend image builds with Node 22 and `npm ci`, then copies the compiled files into Nginx. The backend image installs `backend/requirements.txt` on Python 3.13 slim and includes the Alembic files for manual migrations. Compose waits for PostgreSQL readiness before starting FastAPI and checks database connectivity through FastAPI before starting Nginx. Jenkins continues to run separately.

### Environment

Keep the existing root `.env` if present. On a fresh checkout, copy `.env.example` to `.env` and set a PostgreSQL password.

| Variable in the root `.env` | Value |
| --- | --- |
| `POSTGRES_PASSWORD` | Required. Use the existing database role password if the volume is initialized. |
| `POSTGRES_DB` | Existing database name. Defaults to `cloudfusion`. |
| `POSTGRES_USER` | Existing database role. Defaults to `cloudfusion`. |
| `FRONTEND_PORT` | Optional loopback port. Defaults to `8081`. Substitute your chosen port in the verification URLs. |

Compose supplies `POSTGRES_HOST=postgres` and `POSTGRES_PORT=5432` to FastAPI and the migration command. The container build uses the same-origin `/api/v1` path. The separate [frontend](frontend/README.md) and [backend](backend/README.md) development workflows retain their localhost defaults.

### Build, migrate, and start

```bash
docker compose config --quiet
docker compose build frontend backend
docker compose up -d --wait --no-recreate postgres
docker compose run --rm --no-deps backend python -m alembic upgrade head
docker compose up -d --wait --no-recreate backend frontend
```

Run these steps in order. The API health check verifies database connectivity. Apply migrations before serving application requests, and repeat the Alembic command when updating to a release with new migrations.

### Verify and inspect logs

```bash
docker compose ps
curl -fsS http://127.0.0.1:8081/api/v1/health
curl -fsS http://127.0.0.1:8081/api/v1/health/db
curl -fsS -o /dev/null http://127.0.0.1:8081/applications
docker compose logs --tail=100 frontend backend postgres
```

Open [the workspace](http://127.0.0.1:8081), select **Applications**, and refresh the browser to verify React Router navigation through Nginx.

### Stop services and preserve data

```bash
docker compose stop frontend backend
```

This leaves PostgreSQL running for host-based development. Run `docker compose stop` to stop all three services. PostgreSQL data remains on `postgres_data` across stops and container replacement. Reuse the same Compose project name and avoid volume-removal commands. PostgreSQL reads the initialization variables when the volume is empty. An initialized volume retains its existing database name, user, and password.

### Troubleshooting

- **Port 8081 is in use.** Set `FRONTEND_PORT` to a free local port in the root `.env` and apply it with `docker compose up -d --wait --no-deps frontend` once the backend is running.
- **Nginx reports 502 or the backend is unhealthy.** Check `docker compose ps` and the backend and PostgreSQL logs. Confirm the database name, role, and password match the existing volume. On a new volume, allow PostgreSQL initialization to finish before retrying the migration.
- **Database health passes but an API request reports missing tables.** Check the schema revision with `docker compose run --rm --no-deps backend python -m alembic current` and apply the migration command above.
- **A rebuild still serves older files.** The initial startup commands preserve existing containers. To deploy rebuilt web images with PostgreSQL already running, run `docker compose up -d --wait --no-deps backend`, followed by `docker compose up -d --wait --no-deps frontend`.

The stack is intended for loopback access. The workspace has no authentication, and the container entry point serves HTTP.

## Kubernetes workload chart

See the [application chart guide](kubernetes/helm/application/README.md) for CloudFusion values mapping and manual rendering, validation, and release commands for Kind, EKS, and OKE.

## Kubernetes workload isolation

See the [namespace and quota guide](kubernetes/policies/README.md) for lifecycle, rollout headroom, NetworkPolicy prerequisites, and a manual Kind test using the application chart.

## Jenkins application pipelines

See the [build, publish, and deployment runbook](docs/jenkins-application-pipelines.md) for the operator policy, credentials, job setup, and manual validation.

## Jenkins infrastructure CI/CD

See the [infrastructure pipeline runbook](docs/jenkins-infrastructure.md) for the EKS and OKE roots, remote state setup, Jenkins approvals, and manual rollout and teardown.

## Jenkins evaluation preparation

FastAPI dispatches the application jobs and records their progress. Local validation uses one configured Kind cluster and records a single health result. Cloud evaluation requires explicitly enabled real provider targets. Follow the [integration runbook](docs/jenkins-evaluation-integration.md) for the private Compose network, migration, manual checks, and steps to stop the redundant OCI Kind cluster.

## Development status

The containerized web platform supports application registration and Jenkins-backed evaluation preparation. The EKS and OKE Terraform roots are ready for operator setup and live validation. Benchmarking is upcoming work.
