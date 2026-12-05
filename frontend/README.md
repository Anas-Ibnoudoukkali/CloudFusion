# CloudFusion frontend

CloudFusion is a private shared workspace for registering applications, comparing evaluations across AWS and OCI, and requesting deployments. The frontend reads and writes application data through FastAPI. PostgreSQL remains the source of record.

## Run locally

Use Node.js 22.12 or later in the 22.x line, Node.js 24.x, or Node.js 26 or later, with npm. From the repository root, run:

```bash
cd frontend
npm install
npm run dev
```

Open [http://localhost:5173](http://localhost:5173). Vite uses a strict port so the origin stays compatible with FastAPI's local CORS configuration. The default API base is `http://localhost:8000/api/v1`. For a different API address, copy `.env.example` to `.env.local` and set `VITE_API_BASE_URL` to the versioned base URL.

Start the existing PostgreSQL and FastAPI services manually before testing live data or submitting requests. The backend setup and origin settings are documented in the [backend README](../backend/README.md).

Run the fixture-based frontend tests and production checks after installing dependencies:

```bash
npm test
npm run typecheck
npm run build
```

After changing dependency versions, run `npm install` to refresh `package-lock.json`, then run `npm audit` to verify the resolved dependency tree.

The frontend test suite runs with JSDOM, controllable HTTP responses and no external services. Reports used by the tests live in `tests/`; the running app reads all report values from the API.

## Workspace pages

| Task | Page or foundation | What it does |
| --- | --- | --- |
| 16 | Workspace shell | React, TypeScript, Vite, Tailwind CSS, React Router and shared controls |
| 17 | Overview | Backend health, operational counts, provider distribution, recent evaluations, pipeline activity and a conceptual topology |
| 18 | Applications | Search and provider filters, five-step registration, saved configuration, editing and eligible deletion, history and YAML export |
| 19 | Evaluations | Request form, filters, active polling, reported stage, provider outcomes and links to pipeline runs |
| 20 | Comparison reports | Aggregate benchmark charts, AWS and OCI measurement tables, cost assumptions, observed differences and deployment eligibility |
| 21 | Deployments | Deployment history, image and endpoint details, linked pipeline runs and confirmed undeployment requests |

## Design

The workspace uses a near-black canvas, graphite surfaces, indigo interaction states, and distinct AWS and OCI accents. Geist and Geist Mono differentiate prose from identifiers, timestamps and measurements. Shared controls include keyboard-operable navigation, form fields, tabs and dialogs, scrollable tables, loading and empty states, error notices, and a YAML viewer. The desktop sidebar collapses and the mobile header exposes the same routes. The topology diagram describes the conceptual data flow. The dashboard reads current health and runtime records independently.

## API integration

`src/api/client.ts` centralizes HTTP requests, validation errors, timeouts and abort handling. `src/api/contracts.ts` describes the backend's versioned request and response models. The application sends full configurations for edits and requests the YAML export from the server.

| API path under `/api/v1` | Methods used |
| --- | --- |
| `/health`, `/health/db`, `/dashboard` | GET |
| `/applications` | GET, POST |
| `/applications/{id}` | GET, PUT, DELETE |
| `/applications/{id}/config` | GET YAML |
| `/evaluations` | GET, POST |
| `/evaluations/{id}`, `/evaluations/{id}/report` | GET |
| `/deployments` | GET, POST |
| `/deployments/{id}` | GET, DELETE to request undeployment |
| `/pipeline-runs`, `/pipeline-runs/{id}` | GET |

The UI checks the operation rules against available records and displays the backend's response for conflicts, including concurrent changes. Deployment selection requires a completed or partial evaluation, a passing provider result with successful mandatory checks, a valid image digest and no conflicting application activity. Active record polling waits for the prior request to settle and aborts outstanding reads on navigation.

## Current limits

- Evaluations, deployment requests and undeployment requests can be saved today. Jenkins and cloud execution are planned for a later phase, so new requests remain pending.
- The API exposes the current evaluation stage and run-level timestamps. The timeline highlights the reported stage or final outcome with no inferred stage completions or elapsed times.
- Reports use available aggregate metrics. Missing and failed results have explicit labels. Estimated costs show the currency, region, and pricing assumptions when supplied.
- Lists are filtered in the browser because the current API returns full collections. The status-based deployment count includes pending and transitional records, with deployed records counted separately.

## Directory structure

```text
frontend/
├── public/                  CloudFusion logo and favicon
├── src/
│   ├── api/                 FastAPI contracts and HTTP client
│   ├── components/
│   │   ├── charts/          Accessible provider bar charts
│   │   ├── layout/          Navigation, breadcrumbs and connectivity
│   │   └── ui/              Shared controls and data displays
│   ├── features/
│   │   ├── applications/    Lists, configuration and registration
│   │   ├── dashboard/       Overview and infrastructure topology
│   │   ├── deployments/     Deployment and pipeline run views
│   │   ├── evaluations/     Requests, tracking and timeline
│   │   └── reports/         Comparison, costs and deployment selection
│   ├── hooks/              Request lifecycle and polling
│   ├── styles/             Tailwind, theme and responsive layout
│   ├── utils/              Formatting and operation rules
│   ├── App.tsx
│   └── main.tsx
├── tests/                   Frontend tests and controlled fixtures
├── .env.example
├── index.html
├── package.json
├── postcss.config.cjs
├── tailwind.config.cjs
├── tsconfig.json
└── vite.config.ts
```
