# CloudFusion

CloudFusion is a multi-cloud CI/CD platform for deploying and evaluating applications on Amazon Web Services (AWS) and Oracle Cloud Infrastructure (OCI). It is designed as a private shared workspace without user authentication or account management. PostgreSQL will persist deployment and evaluation data.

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
| `docker-compose.yml` | Placeholder for local services |

## Development status

Phase 1, Task 05 establishes the monorepo scaffold. The service map in Docker Compose is empty. Application code, infrastructure configuration, pipelines, and Kubernetes manifests are planned for later tasks. Grafana, Trivy, Checkov, and CostPilot are outside the scope of the initial version.
