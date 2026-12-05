# CloudFusion API

FastAPI serves the CloudFusion backend. PostgreSQL stores applications, evaluations,
provider results, deployments, and pipeline runs. SQLAlchemy uses synchronous sessions
with one session per request. Alembic owns schema changes.

For the full stack and manual migrations inside the backend image, see the [root Compose guide](../README.md#run-the-web-platform-with-docker-compose).

## Local setup

From the repository root, create an ignored `.env` with a local database password and
start PostgreSQL:

```bash
cp -n .env.example .env
# Set POSTGRES_PASSWORD in .env before starting PostgreSQL.
docker compose up -d --wait postgres
docker compose ps postgres
```

PostgreSQL 16 listens on `127.0.0.1:5433`. The `postgres_data` volume persists
development data across container restarts.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m alembic current
python -m uvicorn app.main:app --reload
```

The API listens at `http://127.0.0.1:8000` by default. Swagger UI is available at
`/docs`, and the OpenAPI schema is available at `/openapi.json`.

## Environment variables

| Variable | Purpose |
| --- | --- |
| `POSTGRES_DB` | Local database name, defaults to `cloudfusion` |
| `POSTGRES_USER` | Local database role, defaults to `cloudfusion` |
| `POSTGRES_PASSWORD` | Required by Compose. Set in the repository root `.env`. |
| `POSTGRES_HOST` | Defaults to `127.0.0.1` locally. Compose supplies `postgres`. |
| `POSTGRES_PORT` | Defaults to `5433` locally. Compose supplies `5432`. |
| `CLOUDFUSION_DATABASE_URL` | Optional `postgresql+psycopg://` URL overriding the local connection settings |
| `CLOUDFUSION_CORS_ORIGINS` | JSON array of allowed origins. Defaults to `http://localhost:5173` and `http://127.0.0.1:5173`. |

Pydantic Settings reads the repository root `.env` and then `backend/.env`. Exported
variables take precedence. Copy `backend/.env.example` to `backend/.env` to customize
API settings locally.

## Database schema

| Table | Purpose and relationships |
| --- | --- |
| `applications` | Repository, branch, and current JSONB configuration |
| `evaluations` | Application reference, status, configuration snapshot, build artifact metadata, and run timestamps |
| `evaluation_results` | One row per evaluation and provider, with compatibility, metrics, infrastructure details, pricing, and errors |
| `deployments` | Application and evaluation references, selected provider, image digest, status, and endpoint |
| `pipeline_runs` | Pipeline type, status, and build metadata for either an evaluation or a deployment |

Records use UUID primary keys and UTC-aware timestamps. Foreign keys restrict deletion
of referenced history. PostgreSQL partial unique indexes enforce at most one active
evaluation and one active deployment per application.

## Migrations and tests

From `backend/` with the virtual environment active:

```bash
python -m alembic upgrade head
python -m alembic check
python -m pytest
```

The database tests create a randomly named `cloudfusion_test_*` database on the
configured PostgreSQL instance, apply Alembic migrations, and drop that test database
afterward. The configured role needs `CREATEDB` and access to the `postgres` maintenance
database. The development database retains its data.

## Application configuration

The application API accepts a flat configuration object. The minimum request is:

```json
{
  "name": "Example API",
  "repository_url": "https://github.com/example/http-api",
  "target_providers": ["AWS", "OCI"]
}
```

Optional fields include `branch`, `dockerfile_path`, `build_context`, `port`,
`replicas`, `health_check_endpoint`, `resources`, and `performance`. Swagger lists
each field and its default. Applications are modeled as single-container, stateless
HTTP services. Repository URLs use HTTPS on GitHub. Dockerfile and build context
paths are relative to the repository. Probe and load-test endpoints are HTTP paths
on the deployed application.

| Limit | Accepted range |
| --- | --- |
| Port and replicas | 1–65,535 and 1–10 respectively |
| CPU request and limit | 1 millicore to 4 cores, expressed as whole cores or millicores |
| Memory request and limit | 16 MiB–8 GiB, expressed as `Mi` or `Gi` |
| Concurrent users and duration | 1–200 users, 1–600 seconds |
| p95 latency and error rate | 1–60,000 ms and 0–1 as a fraction |

`PUT` replaces the entire configuration with the submitted values and schema
defaults. `GET /api/v1/applications/{id}/config` exports the stored configuration as
`cloudfusion.yaml` with `apiVersion: cloudfusion.io/v1`, `kind: Application`, and a
`spec` object. PostgreSQL is the source of truth for the export. Applications with
evaluation or deployment history return `409 Conflict` on deletion.

## REST endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/` | API name and version |
| GET | `/api/v1/health` | API liveness |
| GET | `/api/v1/health/db` | Database readiness |
| GET, POST | `/api/v1/applications` | List and register applications |
| GET, PUT, DELETE | `/api/v1/applications/{id}` | Read, replace, and delete an application |
| GET | `/api/v1/applications/{id}/config` | Download `cloudfusion.yaml` |
| GET, POST | `/api/v1/evaluations` | List and request evaluations |
| GET | `/api/v1/evaluations/{id}` | Read evaluation status and snapshot |
| GET | `/api/v1/evaluations/{id}/report` | Read available provider results |
| GET, POST | `/api/v1/deployments` | List and request deployments |
| GET, DELETE | `/api/v1/deployments/{id}` | Read a deployment or request undeployment |
| GET | `/api/v1/dashboard` | Application totals and evaluation and deployment counts by status |
| GET | `/api/v1/pipeline-runs` | List persisted pipeline runs |
| GET | `/api/v1/pipeline-runs/{id}` | Read one pipeline run |

Creation returns `201`. Application deletion returns `204` for records without
history. Undeployment requests return `202`. Missing resources return `404`,
state conflicts return `409`, invalid requests return `422`, and database
connection failures return `503`.

## Evaluation and deployment lifecycle

To request an evaluation, send `application_id` and optionally `providers` to
`POST /api/v1/evaluations`. The provider list defaults to the application’s target
providers. The API validates the stored configuration, snapshots it, creates one
pending result per requested provider, and records a pending pipeline run in one
transaction. Subsequent application edits leave that snapshot intact.

Evaluations start at `PENDING`. The model also supports `QUEUED`, `BUILDING`,
`PROVISIONING`, `DEPLOYING`, `TESTING`, `COLLECTING_METRICS`,
`GENERATING_REPORT`, `CLEANING_UP`, `COMPLETED`, `PARTIAL`, and `FAILED`.
The report returns each provider’s recorded compatibility checks, performance,
resource usage, infrastructure, pricing, and errors. Unavailable measurements
remain null. Response times are in milliseconds, throughput is in requests per
second, memory is in bytes, and the error rate is a fraction from 0 to 1.
Estimated cost is serialized as a decimal string. Currency, billing period, and
region belong in the pricing assumptions.

To request a deployment, send `application_id`, `evaluation_id`, and `provider`
to `POST /api/v1/deployments`. The evaluation must belong to the application and
be `COMPLETED` or `PARTIAL`. The selected provider must have passed its mandatory
compatibility checks, and the evaluation must contain a canonical SHA-256 image
digest. The API takes the digest from the evaluation and records a `PENDING`
deployment. An undeployment request moves it to `UNDEPLOYMENT_REQUESTED` and
records a separate pipeline run. Repeating the request while undeployment is
pending or in progress returns the existing state.

Per-application row locks serialize operation requests. Active evaluations and
deployment transitions block conflicting work. An application with a stable
deployment can be evaluated, and only one active deployment can exist at a time.

## Future Jenkins integration

Route handlers in `app/api` delegate to `app/services`. Request and response
contracts live in `app/schemas`, ORM models in `app/models`, and session
management in `app/db`.

A future worker can claim pending pipeline runs, dispatch Jenkins jobs, and
persist the build number, immutable artifact digest, verified provider results,
and lifecycle updates. A worker should coordinate state changes with the
application row lock, use the stored evaluation snapshot, and treat a provider
as `PASSED` only after all mandatory checks succeed. Repository inspection,
artifact verification in the registry, metric collection, and cloud operations
belong to the worker. The current backend stores requests and reports persisted
data.
