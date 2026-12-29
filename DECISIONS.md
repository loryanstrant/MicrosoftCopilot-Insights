# Architecture and product boundaries

This is a public architecture summary, not a historical decision log.

## Self-hosted application

The backend uses Python 3.12 and FastAPI, with a React/TypeScript frontend and
PostgreSQL 16. Separate API and worker services support interactive reporting and
background collection/analysis. Docker is the bounded Linux/amd64 preview route;
Windows/Azure installation remains unverified.

## Prompts only

Collection retains user prompts and permitted audit metadata, not Copilot response
text. Raw source copies and model context follow the same rule. Existing response
copies in older databases, exports or backups are not automatically removed by
changing the collector; remediation and recovery require their own verified process.
Outcomes, completion rates, response counts, working/waiting periods and empty-run
results cannot be measured and must remain unavailable rather than zero.

## Figures and model egress

SQL and application code compute reported figures and score arithmetic. The model
supplies structured assessments and wording, with validation and clamping; it is
not used for arithmetic. Eligible opening and bounded later user prompts, permitted
audit metadata and short analysis summaries leave the host for the configured
model deployment. Self-hosting is not a promise of no model egress. Responses are
not sent. Conversation/task credit allocations are labelled estimates, not measured
response duration. Credits and Azure currency spend are not two additive bills.

## Five roles

| Role | Boundary |
| --- | --- |
| Person | Own coaching only |
| Executive | Aggregated reports without names |
| Organisation view | Named reporting without prompt text |
| Prompt reader | Adds user-prompt text, never responses |
| Administrator | Operates the application without reporting access |

No role permits response retention. Coaching and governance signals support
self-improvement and adoption, never employee performance management.

## Implementer-managed HTTPS

The 0.1.2, 0.1.3, 0.1.4 and 0.1.5 previews supply API, worker and PostgreSQL only. Implementers own
the reverse proxy, trusted certificate and restricted backend route. Older
0.1.1 downloads and API, worker and PostgreSQL image versions are historical and
unchanged; the separate 0.1.1 Caddy image was deleted from GHCR in December 2026.
Installing new code does not qualify an old-to-new migration.

## Sign-in redirect address

`PUBLIC_BASE_URL` is the authoritative public address for the Entra redirect
URI. Without it, the app infers the address from proxy headers, honouring a
forwarded `https` scheme even when no forwarded host is sent. The Azure template
sets `PUBLIC_BASE_URL` to the default Container Apps address, so a custom domain
requires changing it.

## Access groups are object IDs

The five access-group settings accept an Entra group object ID or a blank. The
settings screen and the server both refuse anything else, and group names are
never looked up. A name saved by an earlier version is not treated as blank: it
admits nobody, and Settings marks it until it is replaced. Saved IDs match
whatever their letter case.

## A cleared filter is not a filter

An empty selection means "All" in the app and the API. Unselect all therefore
clears the ticks in the open list only: the report keeps its last filter until the
first tick, and nothing is sent that means "nobody".

## Container image delivery

A dedicated manual GitHub workflow publishes only the accepted preview images to
GHCR, without rebuilding or transferring private registry credentials. Existing
version tags with different content are refused. `latest` is the one tag that moves:
it follows the newest published API and worker release, never moves to an older one,
and does not mean stable. PostgreSQL has no `latest` tag, because a later major
version cannot open an older data directory. Repository linkage, package
visibility and anonymous access are separate checks. The ZIP remains unchanged;
see [container image delivery](release/ghcr.md).

## Qualified evidence

The preview is a prerelease, not stable. Build completion, scan completion and
installation acceptance are distinct evidence. Cross-version upgrades and
large-tenant performance remain unverified. Two-source reporting defaults to
validation-only; collection success does not activate a reporting revision.

See [deployment](docs/deploy.md), [privacy and data](docs/implementation/07-privacy-and-data.md),
[two-source operations](docs/implementation/dual-source-operations.md),
[credit source contract](docs/sources/copilot-credits.md) and
[release preparation](release/README.md).

## Implementer-managed reverse proxy

Current source removes the supplied Caddy image and installer proxy/certificate
provisioning. New packages contain API, worker and PostgreSQL only; HTTPS and
restricted backend access belong to the implementer. Legacy installations need
an explicit, backed-up migration. Existing published artefacts are unchanged.
