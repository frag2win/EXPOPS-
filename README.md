# ExperimentOps — AI-Assisted Experimentation Governance

**Track 2 — AI Agents and Feature Flags** · **AI proposes. Deterministic validation decides. Humans authorize.**

ExperimentOps is an approval-first experimentation governance platform built on **FastAPI**, **React + TypeScript**, **PostgreSQL**, **Google Gemini**, and **Flagsmith**. It turns natural-language experiment ideas into structured, provenance-tracked specifications, validates them deterministically against live Flagsmith state, persists immutable SHA-256-verified plan versions, and gates execution behind explicit human approval.

> **Repository:** <https://github.com/frag2win/EXPOPS->

---

## Table of Contents

- [Problem Statement](#problem-statement)
- [Solution](#solution)
- [Architecture](#architecture)
- [Core Workflow](#core-workflow)
- [Technology Stack](#technology-stack)
- [Project Structure](#project-structure)
- [Features](#features)
- [API Documentation](#api-documentation)
- [Local Setup](#local-setup)
- [Configuration](#configuration)
- [Testing](#testing)
- [Security and Governance](#security-and-governance)
- [Current Limitations](#current-limitations)
- [Demo Walkthrough](#demo-walkthrough)
- [Roadmap](#roadmap)
- [Contributing and License](#contributing-and-license)

---

## Problem Statement

Feature flags make controlled rollouts possible, but turning an experiment idea into a safe production change still creates operational friction and risk:

- **Manual specification overhead:** Engineers must translate product hypotheses into exact flag keys, variant values, traffic allocations, and metric definitions.
- **Flagsmith state drift:** Choosing variant keys or value types without checking live feature metadata causes runtime mismatches.
- **Missing metrics and instrumentation:** Experiments fail silently when primary conversion events, identity strategies, or SDK readiness are assumed rather than verified.
- **Unverified infrastructure readiness:** Launching without confirmed warehouse/analytics connectivity compromises measurement.
- **Unsafe AI automation:** Letting an LLM infer missing allocations, fabricate metrics, or directly mutate feature flags introduces silent production risk.
- **Lack of governance and auditability:** Teams need immutable plan snapshots, explicit human sign-off, and tamper-evident audit trails.

---

## Solution

ExperimentOps separates **AI proposal**, **deterministic validation**, **human authorization**, and **controlled execution** into distinct, auditable stages:

| Capability | Status | What ExperimentOps Does |
| --- | --- | --- |
| Natural-language drafting (Gemini) | Implemented | Converts plain-English intent into a structured `GeneratedDraftContent` envelope via `google-genai` JSON Schema output; tags every field with provenance (`USER_PROVIDED`, `USER_CONFIRMED`, `AI_INFERRED`, `UNKNOWN`). |
| Deterministic planning & validation | Implemented | Inspects live Flagsmith projects, environments, and features; validates allocations, variant types, metrics, and instrumentation; computes readiness (`INVALID`, `NEEDS_INPUT`, `BLOCKED`, `READY_FOR_REVIEW`). |
| Live Flagsmith discovery | Implemented | Reads organizations' projects, environments, and feature catalogs (`STANDARD` and `MULTIVARIATE` options) without exposing environment API keys. |
| Immutable plan persistence | Implemented | Stores versioned plans in PostgreSQL with canonical SHA-256 content hashes and DB triggers blocking `UPDATE`/`DELETE` on version snapshots. |
| Human approval & rejection | Implemented | Requires explicit `Idempotency-Key` decisions; approval reruns live Flagsmith validation and fails closed when any prerequisite is missing or `UNKNOWN`. |
| Controlled Flagsmith execution | Implemented (Scoped) | Executes allowlisted multivariate option creates/updates bound to an exact `APPROVED` decision and `content_hash`, followed by read-after-write GET verification. |
| Full experiment launch & metrics sync | Planned / Not Implemented | Automated warehouse readiness verification, metric creation, and full Flagsmith experiment launch are not yet implemented. |

---

## Architecture

Gemini never accesses Flagsmith credentials, Flagsmith APIs, or PostgreSQL directly. All external reads, deterministic validation, persistence, and execution happen inside the FastAPI backend.

```mermaid
flowchart LR
    User["Operator / Judge"] --> UI["React + Vite Frontend\n(127.0.0.1:5173)"]
    UI -->|"/api & /health proxy"| API["FastAPI Backend\n(127.0.0.1:8000)"]

    API -->|"Drafting prompt + schema"| Gemini["Gemini Drafting Adapter\n(google-genai)"]
    Gemini -->|"Structured JSON proposal"| API

    API -->|"Validate proposal"| Engine["Deterministic Planning Engine"]
    Engine -->|"Read-only catalog lookup"| FlagRead["Flagsmith Read Adapter"]
    FlagRead <-->|"Management API GET"| Flagsmith["Flagsmith Cloud"]

    API -->|"Persist plans & versions"| DB[("PostgreSQL 16\nImmutable Snapshots")]
    API -->|"Approve / Reject / Execute"| Workflow["Approval & Controlled\nExecution Workflow"]
    Workflow -->|"Revalidate & apply allowlisted\nmultivariate options"| FlagWrite["Flagsmith Write Adapter"]
    FlagWrite <-->|"Management API POST/PATCH + GET verify"| Flagsmith
    Workflow -->|"Append-only records"| Audit[("Decision & Execution\nAudit Tables")]
```

---

## Core Workflow

Drafting, persistence, approval, and execution are strictly separate operations:

1. **Select target context:** Pick a Flagsmith project, environment, and feature from the live read-only catalog.
2. **Describe the experiment:** Enter a natural-language objective (plus any known constraints or variants).
3. **Preview statelessly (`POST /api/v1/experiments/draft`):** Gemini extracts a structured specification without saving anything to PostgreSQL.
4. **Validate deterministically:** The planning engine checks live Flagsmith metadata, variant allocations, metric fields, instrumentation evidence, and warehouse readiness (`UNKNOWN` when unverified).
5. **Persist an immutable plan (`POST /api/v1/experiments/drafts` or `POST /api/v1/experiments/plans`):** Saves plan identity + version `1` with a canonical SHA-256 `content_hash`.
6. **Review evidence and missing inputs:** Inspect `missing_information`, `blocking_reasons`, provenance, and version history.
7. **Approve or reject (`POST .../approve` or `POST .../reject`):** Approval reruns live Flagsmith validation and rejects incomplete plans with HTTP `422`; rejection records a required `reason`.
8. **Execute controlled updates (`POST .../execute`):** Only when an exact `APPROVED` decision and matching `content_hash` exist, apply allowlisted multivariate option updates and verify via read-after-write `GET`.
9. **Audit the lifecycle:** Inspect immutable decision records and execution audit trails.

---

## Technology Stack

| Layer | Technologies Used |
| --- | --- |
| **Backend** | Python 3.12+, FastAPI, Pydantic v2, `pydantic-settings`, Uvicorn, HTTPX |
| **Database & Migrations** | PostgreSQL 16, SQLAlchemy 2.0 (async), Alembic, Psycopg 3 (`psycopg[binary]`) |
| **AI Drafting** | Google Gemini (`google-genai`), configured default model `gemini-3.5-flash-lite` |
| **Feature Management** | Flagsmith Management API (read adapter + allowlisted multivariate-option write adapter) |
| **Frontend** | React 19, TypeScript, Vite 7, Tailwind CSS v4, TanStack React Query, React Router v7, Lucide React |
| **Testing & Tooling** | `pytest`, `pytest-asyncio`, `asgi-lifespan`, FastAPI `TestClient`, ESLint, `tsc` |

---

## Project Structure

```text
EXPOPS/
├── .env.example
├── .gitignore
├── LICENSE
├── README.md
├── backend/
│   ├── alembic.ini
│   ├── pyproject.toml
│   ├── run_windows.py
│   ├── app/
│   │   ├── main.py
│   │   ├── agents/          # Gemini specification drafting agent & provenance
│   │   ├── api/             # FastAPI routers, dependencies, schemas
│   │   ├── core/            # Settings, logging, request-size limits
│   │   ├── db/              # Async SQLAlchemy engine, session, ORM models
│   │   ├── domain/          # Experiment, draft, decision, execution, identity models & validator
│   │   ├── integrations/    # Flagsmith read/write HTTP clients & adapters
│   │   ├── llm/             # Gemini provider, schema adaptation, redacted error mapping
│   │   ├── persistence/     # Immutable plan, decision, and execution repositories
│   │   └── services/        # Deterministic planning & controlled execution services
│   ├── migrations/
│   │   ├── env.py
│   │   └── versions/        # m4_1_empty_foundation -> m5_1_execution_persistence
│   └── tests/               # Unit tests & optional live PostgreSQL/Flagsmith integration tests
├── docs/                    # Architecture, SRS, API, DB, security, and milestone specs (01–14)
└── frontend/
    ├── package.json
    ├── vite.config.ts       # Proxies /api and /health to http://127.0.0.1:8000
    └── src/
        ├── App.tsx
        ├── components/      # Layout shell, UI primitives, readiness/decision badges
        ├── hooks/           # React Query hooks and workspace context
        ├── layouts/         # AppLayout (sidebar + top bar + main content)
        ├── pages/           # Overview, Projects, Builder, Plans, Approvals, Executions, Audit, Settings
        ├── services/        # Typed fetch API client
        └── types/           # TypeScript API contracts
```

---

## Features

- **AI-Assisted Drafting:** Structured Gemini output with strict JSON Schema validation, high-risk field suppression (preventing AI-invented `feature_id`, allocations, or event names), and field-level provenance tracking.
- **Deterministic Validation:** Exact `Decimal` allocation summation (`100%`), variant role/value/type checks, metric completeness checks, and explicit `NEEDS_INPUT` / `BLOCKED` / `READY_FOR_REVIEW` readiness states.
- **Flagsmith Integration:** Live read-only project, environment, and feature catalog discovery (`GET`), plus guarded multivariate-option writes (`POST`/`PATCH`) with mandatory read-after-write `GET` verification.
- **Immutable Persistence:** Separate plan identities and append-only version snapshots verified by canonical SHA-256 hashes and protected by PostgreSQL triggers.
- **Human Approval:** Server-enforced principal (`LOCAL_OWNER_SUBJECT`), `Idempotency-Key` deduplication, 60-second live revalidation freshness checks, and mandatory rejection reasons.
- **Controlled Execution:** Execution is strictly decoupled from drafting and approval, bound to an exact `decision_id` and `content_hash`, and limited to allowlisted multivariate option operations.
- **Auditability:** Transactional decision audit rows and execution state-transition audit trails with canonical `audit_hash` values.
- **Frontend Dashboard:** 8-route dark-theme operator console for discovery, drafting, plan snapshot review, approval gating, execution status, audit inspection, and runtime diagnostics.

---

## API Documentation

All endpoints are served from `http://127.0.0.1:8000` (interactive OpenAPI docs at `/docs`).

> **Important distinction:**
> - `POST /api/v1/experiments/draft` is a **stateless preview** — it runs Gemini + deterministic validation and returns `ExperimentDraftResponse` without writing to PostgreSQL.
> - `POST /api/v1/experiments/drafts` **persists a plan** — it runs the same drafting + validation flow and saves plan version `1` in PostgreSQL (`201 Created`).

| Method | Endpoint | Operation Type | Purpose |
| --- | --- | --- | --- |
| `GET` | `/health` | Read | Service liveness check |
| `GET` | `/health/database` | Read | PostgreSQL configuration & reachability check |
| `GET` | `/api/v1/connections/flagsmith/status` | Read | Flagsmith authentication status |
| `GET` | `/api/v1/flagsmith/projects` | Read | List accessible Flagsmith projects |
| `GET` | `/api/v1/flagsmith/projects/{project_id}/environments` | Read | List project environments (UUIDs, no env API keys) |
| `GET` | `/api/v1/flagsmith/environments/{environment_id}` | Read | Get environment detail |
| `GET` | `/api/v1/flagsmith/environments/{environment_id}/flags` | Read | List project feature catalog & multivariate options |
| `GET` | `/api/v1/flagsmith/projects/{project_id}/flags/{feature_id}` | Read | Get single feature detail |
| `GET` | `/api/v1/experiments/health` | Read | Deterministic engine status (`write_operations_enabled`) |
| `POST` | `/api/v1/experiments/validate` | Read / Validate | Validate a structured `BoundedExperimentSpecification` |
| `POST` | `/api/v1/experiments/plan` | Read / Plan | Generate an ephemeral deterministic plan proposal |
| `POST` | `/api/v1/experiments/draft` | Draft (Stateless) | Gemini draft + validation preview (does **not** persist) |
| `POST` | `/api/v1/experiments/drafts` | Draft + Persist | Gemini draft + validation + persist plan v1 (`201`) |
| `POST` | `/api/v1/experiments/plans` | Persist | Persist a validated structured plan v1 (`201`) |
| `POST` | `/api/v1/experiments/plans/{plan_id}/versions` | Persist | Append a new immutable plan version (`201`) |
| `GET` | `/api/v1/experiments/plans` | Read | Paginated list of persisted plans for current principal |
| `GET` | `/api/v1/experiments/plans/{plan_id}` | Read | Inspect current plan version & verify SHA-256 hash |
| `GET` | `/api/v1/experiments/plans/{plan_id}/versions` | Read | Paginated version history with hash verification |
| `GET` | `/api/v1/experiments/plans/{plan_id}/versions/{version_number}` | Read | Inspect an exact historical version snapshot |
| `POST` | `/api/v1/experiments/plans/{plan_id}/versions/{version_number}/approve` | Approve | Live-revalidate & record `APPROVED` decision (`Idempotency-Key`) |
| `POST` | `/api/v1/experiments/plans/{plan_id}/versions/{version_number}/reject` | Reject | Record `REJECTED` decision with required `reason` (`Idempotency-Key`) |
| `GET` | `/api/v1/experiments/plans/{plan_id}/decisions` | Read | Paginated decision & audit history for a plan |
| `GET` | `/api/v1/experiments/plans/{plan_id}/decisions/{decision_id}` | Read | Inspect a single decision & its audit record |
| `POST` | `/api/v1/experiments/plans/{plan_id}/versions/{version_number}/execute` | Execute | Execute allowlisted Flagsmith multivariate option updates (`Idempotency-Key`) |

---

## Local Setup

### Prerequisites

- Python **3.12+**
- Node.js **20+** and `npm`
- **PostgreSQL 16** (native installation or Docker container bound to `127.0.0.1:5432`)
- A **Flagsmith** Management API token (and optional **Google Gemini** API key)

### 1. Clone and configure environment

```bash
git clone https://github.com/frag2win/EXPOPS.git
cd EXPOPS
cp .env.example .env
```

Edit `.env` with your local PostgreSQL, Flagsmith, and Gemini credentials (never commit `.env`).

### 2. Initialize PostgreSQL and run migrations

Create a PostgreSQL database (for example `experimentops`) and role matching your `DATABASE_URL`, then run Alembic migrations from `backend/`:

```bash
cd backend
python -m alembic -c alembic.ini upgrade head
```

### 3. Install backend dependencies & start the API

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e "backend[dev]"

cd backend
$env:LOCAL_OWNER_SUBJECT = "local-dev-operator"
python run_windows.py --host 127.0.0.1 --port 8000
```

> `run_windows.py` binds strictly to loopback and uses Psycopg's `SelectorEventLoop` on Windows.

**Linux / macOS:**

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e "backend[dev]"

LOCAL_OWNER_SUBJECT=local-dev-operator python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --app-dir backend
```

### 4. Install frontend dependencies & start Vite

In a second terminal from the repository root:

```bash
cd frontend
npm install
npm run dev
```

### 5. Local URLs

- **Frontend Dashboard:** <http://127.0.0.1:5173>
- **Backend API & OpenAPI Docs:** <http://127.0.0.1:8000/docs>

---

## Configuration

All secrets are loaded server-side via `Settings` in [backend/app/core/config.py](backend/app/core/config.py) and are never returned to the browser.

| Variable | Required | Default / Placeholder | Purpose |
| --- | --- | --- | --- |
| `DATABASE_URL` | For persistence | `postgresql+psycopg://<user>:<password>@127.0.0.1:5432/experimentops` | Async SQLAlchemy + Psycopg 3 connection string |
| `LOCAL_OWNER_SUBJECT` | For persisted/decision/execution routes | `local-development` | Server-side local principal label (cannot be overridden by client headers/body) |
| `FLAGSMITH_API_URL` | No | `https://api.flagsmith.com` | Flagsmith Management API base URL |
| `FLAGSMITH_API_KEY` | For Flagsmith reads | `your_flagsmith_api_key_here` | Server-side Flagsmith Management API read token |
| `FLAGSMITH_WRITE_API_KEY` | No | *(falls back to `FLAGSMITH_API_KEY`)* | Optional separate Flagsmith Management API write token; falls back to `FLAGSMITH_API_KEY` when unset |
| `FLAGSMITH_TIMEOUT_SECONDS` | No | `10` | HTTP timeout for Flagsmith calls (`0 < t <= 120`) |
| `GEMINI_API_KEY` | For AI drafting | `your_gemini_api_key_here` | Google Gemini API key; leave unset for mocked development |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Gemini model ID used by `GeminiProvider` |
| `LLM_TIMEOUT_SECONDS` | No | `20` | Timeout for Gemini generation calls |
| `APP_ENV` | No | `development` | Application environment label |
| `LOG_LEVEL` | No | `INFO` | Structured backend log level |

---

## Testing

### Backend Unit Tests (Mocked Providers & In-Memory/Unit Checks)

```bash
cd backend
python -m pytest --ignore=tests/integration
```

### Optional Integration Tests (PostgreSQL & Live Flagsmith Read-Only)

Integration tests under `backend/tests/integration/` require explicit environment opt-in (for example, `FLAGSMITH_INTEGRATION=1` for read-only Flagsmith checks and a dedicated PostgreSQL test database):

```bash
cd backend
python -m pytest tests/integration
```

### Frontend Typecheck, Lint, and Production Build

```bash
cd frontend
npm run typecheck
npm run lint
npm run build
```

---

## Security and Governance

- **Server-side secret handling:** Flagsmith tokens, Gemini keys, and `DATABASE_URL` remain in backend memory only and are never exposed in API responses, error messages, or the frontend bundle.
- **Owner isolation:** `LOCAL_OWNER_SUBJECT` is resolved server-side via a FastAPI dependency; client query parameters, headers, or JSON bodies cannot spoof or override ownership.
- **Immutable snapshots & audit rows:** PostgreSQL triggers block `UPDATE` and `DELETE` on persisted plan versions, decisions, and audit records; every read recomputes and verifies the canonical SHA-256 `content_hash`.
- **Approval revalidation:** `POST .../approve` reruns live Flagsmith validation against the stored specification and rejects incomplete or `UNKNOWN` readiness states with HTTP `422`.
- **Idempotency:** Decision and execution endpoints require an `Idempotency-Key` header; conflicting key reuse returns HTTP `409`.
- **Separation of concerns:** Drafting never persists unless `/drafts` is called; persistence never approves; approval never executes; execution requires an exact `decision_id` and `content_hash`.
- **Fail-closed `UNKNOWN` handling:** Missing warehouse integrations, SDK evidence, or Flagsmith options remain `UNKNOWN` and block approval rather than being guessed.

---

## Current Limitations

- **Warehouse readiness is `UNKNOWN`:** Without a verified warehouse/analytics integration, deterministic validation keeps warehouse readiness `UNKNOWN`, which blocks `READY_FOR_REVIEW` and live approval.
- **Missing metrics & instrumentation block readiness:** Plans drafted from natural language alone remain `NEEDS_INPUT` until explicit event names, aggregations, directions, and instrumentation evidence are provided.
- **Scoped Flagsmith writes only:** Controlled execution (`M5.2`/`M5.3`) only creates or updates allowlisted Flagsmith **multivariate options** with read-after-write verification. Launching a complete Flagsmith experiment or creating analytics metrics is not implemented.
- **No global execution-list endpoint:** The backend persists execution and audit records on `POST .../execute`, but does not yet expose a global `GET /executions` listing endpoint (the Executions and Audit UI pages explicitly surface this limitation).
- **No automatic approval or execution:** Every state transition requires explicit human action.

---

## Demo Walkthrough

With both servers running, open <http://127.0.0.1:5173> (recommended `1920 × 1080` maximized browser at `100%` zoom) and follow this sequence:

1. **Overview (`/`):** Live API/DB health and persisted plan count; unimplemented aggregate metrics honestly display `Unavailable`.
2. **Projects (`/projects`):** Select a Flagsmith project (e.g., `ExperimentOps Demo`), `Development` environment, and inspect real features (e.g., `expops_m53_sandbox_probe` `MULTIVARIATE` options).
3. **Builder (`/builder`):** Select the project, environment, and feature; enter an experiment objective and click **Preview Draft (`POST /draft`)** to see Gemini's structured draft + deterministic `NEEDS_INPUT` / `Warehouse: UNKNOWN` validation without persisting.
4. **Plans (`/plans`):** Inspect a persisted plan version, verified SHA-256 `content_hash`, exact snapshot JSON, and version history.
5. **Approvals (`/approvals`):** Observe `NEEDS_INPUT`, `Warehouse readiness remains UNKNOWN`, the missing-information chips, disabled **Approve Version** button, and required rejection reason.
6. **Executions (`/executions`):** Observe `NOT APPROVED`, disabled **Execute** button, and the explicit notice regarding the missing global execution-list endpoint.
7. **Audit Logs (`/audit`):** Inspect per-plan decision audit history, clearly separated from inline execution audit records.

---

## Roadmap

- **Implemented:** Read-only Flagsmith discovery (`M1`), deterministic planning & validation (`M2`), Gemini structured drafting with provenance (`M3`), immutable versioned persistence, review, local principal & human decisions (`M4`), controlled multivariate-option execution with read-after-write verification (`M5`), and the 8-route React operator dashboard (`F1–F2`).
- **In Progress:** Dedicated `GET` endpoints for global execution history and execution audit trails; expanded frontend unit/end-to-end test coverage.
- **Planned:** Verified warehouse/analytics readiness adapters, full Flagsmith experiment launch orchestration, and multi-user authentication.

---

## Contributing and License

### Contributing

1. Fork or branch from `main`.
2. Keep backend changes covered by `pytest` (`python -m pytest --ignore=tests/integration`) and frontend changes passing `npm run typecheck`, `npm run lint`, and `npm run build`.
3. Never commit `.env` files, API keys, or unverified claims about external integrations.

### License

Licensed under the **MIT License**. See [LICENSE](LICENSE) for details.
