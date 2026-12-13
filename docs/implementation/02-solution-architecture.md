# 02 Solution architecture

## Context

```mermaid
flowchart LR
  subgraph M365["Microsoft 365 tenant"]
    IH["Copilot interaction history<br/>(Graph v1.0)"]
    AUD["Purview audit log<br/>(Graph beta auditLog queries)"]
    DIR["Entra ID directory<br/>users, managers, licences"]
    SSO["Entra ID sign-in (OIDC)"]
  end
  subgraph AZ["Client Azure subscription"]
    subgraph CAE["Container Apps environment"]
      API["api container<br/>FastAPI + React dashboard"]
      WRK["worker container<br/>scheduled collection"]
    end
    PG[("Azure Database for<br/>PostgreSQL flexible server")]
    AOAI["Azure OpenAI / AI Foundry<br/>model deployment"]
    CM["Cost Management<br/>Query API"]
    LA["Log Analytics"]
  end
  USERS["People and administrators<br/>(browser)"] -->|HTTPS| API
  API --> PG
  WRK --> PG
  WRK -->|app-only token| IH
  WRK --> AUD
  WRK --> DIR
  API -->|on-demand runs| IH
  WRK --> AOAI
  API -->|suggested prompts| AOAI
  WRK --> CM
  API --> SSO
  CAE --> LA
```

All Microsoft Graph and Azure Resource Manager calls use **one Entra app registration** with
application (app-only) permissions and a client secret entered in Settings. The same registration
is used for Entra sign-in to the dashboard.

## Components

| Component | Technology | Purpose |
|---|---|---|
| `api` container | Python 3.12, FastAPI, Uvicorn; React 18 + Vite + Tailwind + Recharts bundle served by the API | Dashboard, authenticated API (interactive docs disabled in production), sign-in and on-demand runs |
| `worker` container | Python 3.12, APScheduler | Scheduled collection every 1–24 hours (Settings), audit enrichment and a separate insights queue; independent daily Azure cost collection |
| Database | PostgreSQL 16 | All collected and derived data, configuration (secrets encrypted), job history |
| Model | Azure OpenAI (Foundry) chat deployment, Structured Outputs | Task analysis, use-case catalogue, opportunity routes, suggested prompts |
| Identity | Entra ID app registration | App-only data access; OIDC + PKCE sign-in |
| Logs | Container Apps → Log Analytics | Console logs from both containers |

The images are built from one multi-stage `Dockerfile` (targets `api` and `worker`) and run as an
unprivileged user. The release package carries them as files; the Azure installer copies them
into a private Azure Container Registry it creates, pulled with a user-assigned managed identity.
On Docker, the implementer supplies the HTTPS reverse proxy and certificates outside this stack. Only the API publishes a loopback backend port by default; the worker and database publish none.

### Database tables

| Area | Tables |
|---|---|
| Collected | `conversations`, `messages`, `audit_records`, `entra_users`, `licensed_users`, `license_counts` |
| Enrichment | `conversation_audit`, `conversation_tools`, `conversation_files`, `conversation_approvals` |
| Derived | `conversation_insights`, `schedules`, `findings` |
| Analysis | `conversation_analysis`, `message_analysis`, `prompt_frustration`, `use_cases`, `use_case_labels`, `opportunities` |
| Cost | `azure_daily_costs`, `credit_imports`, `credit_consumption`, `cowork_usage_reports`, `conversation_costs` |
| Operation | `app_config`, `ingest_state`, `job_runs`, `app_users`, `branding_asset` |

Schema changes are Alembic migrations (`alembic/versions`), applied automatically when the API
starts.

## Data flow

1. **Collect** (`worker/ingest.py`) — for every Copilot-licensed user, read
   `copilot/users/{id}/interactionHistory/getAllEnterpriseInteractions` with no app filter, so
   every Copilot app is collected, re-reading two hours before the watermark plus durable daily/weekly catch-up. Only user prompts are retained; Copilot responses are discarded. Messages are upserted
   on `(conversation_id, message_id)` and each conversation's rollup is rebuilt from its messages
   (`worker/conversations.py`), with `is_cowork` set from the app class. A Graph refusal
   affects only that person: successful people are committed, the run reports partial or
   failed coverage, and refused reads keep their checkpoint and retry start.
2. **Enrich** (`worker/audit.py`) — create Purview audit-log queries for `CopilotInteraction`
   records, with no keyword, poll until complete, store allowlisted metadata without response wording, and join tools, models, files
   and approvals to conversations by conversation and message id.
3. **Derive** (`worker/derive.py`) — rebuild schedules, conversation insights (task type; working and waiting time unavailable) and wastage findings from scratch, over the Cowork conversations.
4. **Cost** (`worker/costs.py`) — read Azure Cost Management daily cost on an independent
   daily scheduler job, resuming from the latest cost attempt after a worker restart and
   catching up immediately when overdue, and work out the price per credit. Copilot Credits are read from Microsoft Graph (`worker/credits.py`) and matched to
   tasks as estimates: each person's daily credits shared equally across that day's tasks
   without duration matching (`worker/taskcredits.py`).
5. **Analyse** (`worker/analysis.py`, `catalogue.py`, `opportunities.py`) — on its own queue,
   handed off by collection rather than run inline: send new or changed tasks to Azure OpenAI,
   narrowed to a sample if Settings says so; extend the use-case catalogue; reassess opportunities
   whose evidence has changed shape. A model rate limit holds this queue, never the next
   collection.
6. **Serve** (`api/`) — the dashboard reads aggregates through `api/metrics.py`. The personal view
   is derived from the signed-in identity only.

## Hosting options

| Option | When | Notes |
|---|---|---|
| **Azure Container Apps + PostgreSQL flexible server** (unverified) | Supplied preview template | Package installer (option 2) deploys `infra/azuredeploy.json`: a virtual network; the Container Apps environment in it; PostgreSQL B1ms (32 GB, 14-day backups) with private access only; Key Vault holding every secret, read by a user-assigned managed identity; a private Container Registry; Log Analytics |
| Docker on a Linux server | Primary preview verification route | Package installer (`install.sh`) runs api, worker and PostgreSQL only. The API binds `127.0.0.1:8005` by default; the implementer manages HTTPS and proxy routing. Keys are in `.env`, readable only by root (S3) |
| Docker on a Windows PC | Unverified preview route | As above with Docker Desktop or Rancher Desktop (`CopilotInsights.cmd` option 1) |
| Kubernetes | Existing AKS platform | Same two images; supply `DATABASE_URL`, `SECRET_KEY`, `FERNET_KEY` and the admin bootstrap variables |

The [Security assessment](06-security-assessment.md) lists the remaining go-live controls and a
target architecture with no long-lived secrets.

## Sizing

Prompts-only database growth and general large-tenant capacity have not been qualified.
Do not size a deployment from response-inclusive historical measurements or a small
reference installation. Measure storage and report latency on an isolated representative
workload; see [scale results](../scale-results.md) for actual tests and failed targets.
Azure resource sizes describe template inputs, not verified capacity.

## Key design decisions

- **Interaction history is the source; the audit log is enrichment.** The audit log has no prompt
  text; the interaction export has no tools or models. They join on message id.
- **Recompute from source.** Conversation rollups, schedules and findings are rebuilt from stored records,
  so they cannot drift and a rule change applies to all history.
- **The model judges; code calculates.** For each lever the model says whether the task needed it
  and answers three yes/no checks about how well the brief covers it; the rating out of 3, the
  Brief score out of 10 and the lever to work on are then computed in `worker/brief_quality.py`,
  so they are repeatable and the model is never asked for a number. Whether the guardrails lever
  applies at all is read from the audit log rather than judged.
- **Analysis is incremental by input hash**, so a task is only sent to the model again when what
  the model would see changes — scope, sample size and backfill analysis-days are not part of that
  hash, so changing them in Settings never re-analyses or clears a task already scored.
- **No spend ceiling; back pressure instead.** A rate limit from Azure OpenAI stops a run launching
  further calls rather than failing it; the unsent conversations stay owed, not lost, and the next
  analysis run picks them up — a `throttled` outcome, not a `failed` one.
- **Personal views take no user parameter**; someone else's task answers like a missing one.

Architecture rationale is recorded in [`DECISIONS.md`](../../DECISIONS.md). Public distribution supplies a summary, not private development history.


### Independent interaction-friction analysis

Frustration and corrective-instruction assessments live in `prompt_frustration`, keyed
by conversation and message, not in the Brief writer's replaceable rows. The normal
insights queue and manual analysis trigger run the independent classifier through
existing model/scope configuration. Quota backlog requests another queue pass without
blocking collection. Input fingerprints and source-context freshness keep changed
exchanges from retaining an old published finding. Only protected conversation details
carry quotations; aggregate/list endpoints explicitly project labels and counts.


Message upserts advance their freshness timestamp only when classifier-relevant
fields change; identical rereads keep the timestamp. The assessment predicate
also compares prefix row counts, so earlier arrivals/deletions invalidate evidence.
Frustration planning after Brief quota pressure records owed work without launching
new paid calls. These changes add no Microsoft query or collection schedule.
