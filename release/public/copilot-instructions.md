# Copilot instructions - public preview

Read [the contributor instructions](../AGENTS.md) and
[the repository map](../NAVIGATION.md) before changing code. The public snapshot
contains public architecture and release summaries, not private development
history. The included guides, rather than omitted design diaries, describe the
preview's current boundaries.

Use Python 3.12, FastAPI, async SQLAlchemy, PostgreSQL 16 and the existing
React/TypeScript frontend. Preserve existing UI components, desktop layout,
British/Australian spelling and sentence case. Report status with shapes and
words, never colour alone. Do not change a dependency stack or feature scope
without maintainer agreement.

Retain user prompts only, never Copilot responses or response-derived context.
Preserve all five access roles; administration does not grant reporting access,
and other people's prompt wording needs Organisation plus Prompt reader.
Keep rewritten briefs owner-only. SQL and application code perform arithmetic;
model output is validated, clamped and treated as untrusted. Clearly distinguish
measured figures, estimates and unavailable data. Follow the
[credit source contract](../docs/sources/copilot-credits.md).

Tests and examples use fictional data. No real tenants, prompts, credentials,
identifying operational evidence or paid model calls belong in ordinary tests.
Run focused Python tests, then the appropriate broader gates. For frontend
changes run the installed TypeScript compiler, unit tests and build. See
[developer guidance](../docs/implementation/12-developer-guide.md).

Builds produce candidates, not publication approval, installation acceptance or
security certification. Preserve Windows/Azure, cross-version and large-tenant
limitations. Keep the public mirror's workflows inert; do not add image-registry
delivery or private credentials. Read the
[build guide](../release/README.md), [privacy guide](../docs/implementation/07-privacy-and-data.md)
and [security information](../SECURITY.md).
