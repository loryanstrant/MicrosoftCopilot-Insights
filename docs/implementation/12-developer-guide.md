# 12 Developer guide

## Source layout

- `api/`: FastAPI routes, authentication and reporting queries.
- `worker/`: collection, audit enrichment, analysis and background scheduling.
- `shared/`: models, configuration, crypto, references and shared contracts.
- `frontend/`: React/TypeScript dashboard; `alembic/` contains migrations.
- `tests/`: synthetic regression and scale harnesses; `release/` and `install/` contain packaging and installation tooling.

## Local checks

Use Python 3.12+, PostgreSQL 16 for deployment, and the pinned frontend dependencies.
Use the [source quick start](../../README.md#quick-start-local) for a local evaluation.
The packaged Linux installer does not need host Python. Source development does.

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q
cd frontend
npm ci
./node_modules/typescript/bin/tsc --noEmit
npm test
npm run build
```

Ordinary Python tests use isolated SQLite fixtures. PostgreSQL-specific and scale
harnesses need their declared throwaway environments. Never run destructive test
harnesses against a live installation, and never make tenant or paid model calls
from ordinary tests. Keep real credentials, prompt text and production evidence
out of fixtures and commits.

## Contribution boundaries

Read [contributor instructions](../../AGENTS.md),
[architecture](../../DECISIONS.md), [privacy](07-privacy-and-data.md) and
[security](06-security-assessment.md). Preserve prompts-only retention, five roles,
explicit source coverage, unavailable measures and estimate labels. Models provide
validated assessments; application code performs arithmetic. Analysis changes
need versioned inputs and validation, not a silent reanalysis of stored work.

This source snapshot contains public summaries, not private development diaries.
Generated navigation describes the curated source. Never edit generated maps by
hand; use the supported navgen route in the [candidate build guide](../../release/README.md).
Release candidates require their own exact-artifact installation/recovery checks.
Public image registry delivery uses the separately checked manual GHCR route.
Docker packaging supplies API, worker and PostgreSQL only. Implementers provide
the trusted HTTPS reverse proxy; API backend publication defaults to loopback.
