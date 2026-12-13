# Public contributor instructions

<!-- navgen:start-here:begin -->
## Start here (generated)

1. Read [NAVIGATION.md](NAVIGATION.md) - the repository map: docs, headings,
   entry points, public symbols, operations.
2. Use [`.agent/navigation.json`](.agent/navigation.json) when structured paths
   are easier to consume than prose.
3. Use the Gitea MCP server for live state: issues, pull requests, CI results.

Do not hand-edit `NAVIGATION.md` or `.agent/navigation.json`; they are generated
by navgen (`tools/navgen/navgen repo` in dev-standards) and refreshed nightly.
<!-- navgen:start-here:end -->


Start with [README.md](README.md), [NAVIGATION.md](NAVIGATION.md) and the
[structured repository map](.agent/navigation.json). Generated maps describe this
curated source tree; regenerate them with the supported navgen tool rather than
editing them by hand.

Read [deployment guidance](docs/deploy.md), the [public architecture summary](DECISIONS.md),
[candidate build guide](release/README.md) and [publication procedure](release/publish.md).
Use Python/FastAPI, React/TypeScript and PostgreSQL 16; preserve existing UI patterns,
British/Australian spelling and sentence case.

Retain prompts only, never responses. Preserve role boundaries, source coverage
qualifiers and explicit estimates. Do not replace unavailable measures with zero,
use models for arithmetic or present coaching as performance management. Keep
secrets, real prompt text and identifying operational evidence out of contributions.
Use fictional data for examples and screenshots.

Make focused changes and document checks and remaining limitations. Build output
is a candidate, not publication or security certification. Keep the mirror workflow
inert. Only the dedicated manually triggered GHCR workflow may publish the
accepted preview images; never transfer private registry credentials or publish
a private-source build. See [container image delivery](release/ghcr.md). Consult [SECURITY.md](SECURITY.md) for
security reporting and [third-party notices](THIRD-PARTY-NOTICES.md) for asset terms.
