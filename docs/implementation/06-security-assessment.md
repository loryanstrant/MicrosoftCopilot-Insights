# 06 Security assessment

Security guidance for the **0.x prompts-only preview**, not a certification or a
completed version 1.0 assessment. Source controls below describe implementation;
they do not prove a particular host, installer, package or tenant is secure.
Linux Docker installation, recovery and image checks must be evidenced separately.
Windows and Azure installation remain **unverified** for this preview.

## Assets

| Asset | Sensitivity and boundary |
|---|---|
| User prompts and cleaned source copies | High: personal, customer or confidential wording may be present. Stored in PostgreSQL; eligible wording is sent to the configured analysis deployment |
| Brief scores, governance and frustration assessments, summaries | Personal/performance-adjacent data. For coaching and adoption, never discipline or performance management |
| Directory and audit metadata | Names, work addresses, department, manager, licence state; permitted app/agent/tool/file/approval metadata. File names and identifiers can themselves be sensitive |
| Graph client secret and model API key | High: Fernet-encrypted columns in `app_config`, write-only through the configuration API |
| Encryption/signing keys and database credentials | High: outside the database, injected through environment/configuration. Docker's `.env` is plaintext and requires host and backup access controls |
| Credits and costs | Financial and individual activity information. Figures below person level remain estimates |

New collection retains user prompts only, not Copilot responses, clarifying
questions or working steps. Deploying this code does not erase old response rows,
private exports or backups. Follow the separately approved
[prompts-only cleanup](prompts-only-cleanup.md) for existing installations.

## Secrets and keys

`FERNET_KEY` encrypts **only** the Graph client secret and model API key. Prompt
content, directory data, database dumps and the host disk are not encrypted by
Fernet. A valid generated Fernet key is preferred; compatible arbitrary strings
are deterministically derived into a key. Length checks do not prove randomness.

`SECRET_KEY` signs HS256 dashboard tokens and short-lived sign-in state. Protect
this key as privileged authentication material. Local passwords are bcrypt hashes,
not Fernet ciphertext. `ADMIN_PASSWORD` is a first-run bootstrap input; after the
account exists the installer removes the bootstrap value from `.env`. Docker
administrators can still inspect container environments, and host administrators
can read the database and keys. Never treat container environment variables as a
vault or a security boundary against the host owner.

Keep the keys with the matching database backup in encrypted, access-controlled
recovery storage. Never email `.env`, paste keys into issues or commit them. A dump
without `FERNET_KEY` cannot recover saved connection credentials. See the
[recovery instructions](../install/08-looking-after-it.md#recover-a-docker-installation).
Azure templates describe Key Vault references and managed-identity infrastructure;
that is not evidence of a tested Azure install, nor managed-identity Graph auth.
The application still uses a Graph client secret.

## Controls already in place

| Area | Implemented control and limit |
|---|---|
| Startup | With `APP_ENV=production` or `prod`, rejects placeholder/short signing keys, short/missing encryption keys, placeholder bootstrap passwords and redirected Microsoft test endpoints. The default environment in code is development; deployments must set production explicitly |
| Authentication | Local password verification plus optional app-managed Entra sign-in. Local account existence and current role are re-read for authenticated requests |
| Roles | Five roles: Person, Executive, Organisation, Prompt reader, Administrator. Administration alone grants no reporting data. Blank role-group configuration grants that role to nobody |
| Optional report-access restriction | A configured report-access group restricts Entra access. Blank means no extra sign-in restriction, not denial to everybody. Membership checks use a short cache; removal is not necessarily instantaneous |
| Prompt wording | Other people's prompt wording and text search require Organisation plus Prompt reader. The stronger rewritten brief remains owner-only. Executive views omit named people and apply disclosure thresholds |
| Evaluation exceptions | Explicit demo loading gives the local admin demo reporting access. Local evaluation accounts can carry explicit view/persona bindings. Remove demo data and review evaluation accounts before connecting a real tenant |
| Browser and headers | CSP, anti-framing, content-type, referrer and permissions headers; HSTS over HTTPS. JWTs remain in browser storage, so XSS risk is reduced, not eliminated |
| Local login throttling | Failure counters are in process memory, with account/address windows. Not a distributed lockout; process restart or multiple replicas change the effective protection. Set trusted proxy hops to the actual ingress chain |
| API documentation | Interactive docs/schema routes are disabled in production configuration; do not use that as a substitute for authentication |
| Model endpoint | HTTPS Azure hosts or explicitly allowed gateway suffixes; endpoint validation is not a guarantee about a gateway's privacy or downstream region |
| Model output | Structured output, validated enums/scores and code-calculated arithmetic; model text is not executed. De-identification is an instruction and can fail |
| Images | API/worker run as UID 10001. Docker build excludes local environment, scratch artefacts and dependencies not required at runtime. Inspect the exact built artefact and scan it before publication |
| Network | Packaged Docker Compose publishes only the API at `127.0.0.1:8005` by default. The implementer supplies HTTPS and restricts any private bind to the proxy. The database has no host port. Source evaluation Compose exposes plain HTTP and loopback PostgreSQL and is a different layout |

The source references are `api/auth.py`, `api/redact.py`, `api/main.py`,
`api/routers/auth.py`, `shared/config.py`, `shared/crypto.py`, `shared/llm.py`,
`shared/prompt_only.py`, `Dockerfile` and `install/docker/compose.yaml`.
Route-specific access regression tests complement these controls; the table is
not an independent penetration test or proof that every future route is gated.

## Findings and risks

These identifiers are retained for compatibility with earlier documentation.
They are enduring risk topics, not a claim that the inherited 1.0 assessment ran.

| ID | Risk and required operator response |
|---|---|
| S1 | Broad tenant read consent: govern the app registration as a privileged workload identity; limit owners, review consent and monitor sign-ins |
| S2 | Database/network exposure: verify no database host port in the packaged layout; protect host networking. Azure private-network claims require deployment verification |
| S3 | Key custody: plaintext Docker `.env` and host access can expose data and keys together. Restrict permissions, encrypt host/backups and use a suitable secret-injection system |
| S4 | Break-glass password/throttling: store a generated password securely; process-local counters are not a distributed defence |
| S5 | Ingress: never expose the API HTTP backend to users or the internet. Configure your own trusted HTTPS proxy; explicitly restrict private binds and forwarding headers to the trusted chain |
| S6 | Browser-token theft: tokens remain in local storage; CSP is defence in depth, not proof against XSS |
| S7 | API exposure: production docs are disabled; all endpoints still need appropriate access control |
| S8 | Container isolation: non-root processes do not protect against a compromised Docker host or socket |
| S9 | Key rotation: no overlapping-key rotation tooling. Test credential re-entry and recovery; see runbook |
| S10 | Supply chain: checksums detect changes relative to a manifest, not publisher authenticity. Review SBOMs/scans and obtain packages through a trusted channel |
| S11 | Preview APIs: beta credit/audit interfaces may change. Failed/partial reads are gaps, not zero activity or spend |
| S12 | Prompt injection: user prompts and permitted metadata are untrusted model inputs. Constrained output does not guarantee factual or de-identified text |
| S13 | Sensitive wording: Organisation plus Prompt reader exposes other people's prompts; use the smallest approved membership and review model-written summaries too |
| S14 | Retention/erasure: neither automatic retention nor complete subject-erasure tooling is implemented. Do not mistake a partial SQL deletion for complete erasure |
| S15 | Access audit: no application record of who viewed each person's data. Request logs are not equivalent |
| S16 | Key randomness: production length validation is not entropy validation; use cryptographically generated keys |
| S17 | Database password: use a generated password and protect its configuration/backup copies |
| S18 | Production configuration: explicitly set production mode; never deploy the published development signing key |
| S19 | Allowed model/gateway hosts: review suffix additions, gateways, processing regions and provider terms before sending prompts |
| S20 | Encryption scope: Fernet protects two credential fields, not prompts, dumps or disk |
| S21 | Diagnostics: health exposes status only; review logs before sharing because runtime and installer errors can still reveal sensitive context |
| S22 | Role separation: never grant Organisation/Prompt reader implicitly to administrators; review demo bindings and Entra group-management rights |
| S23 | Session revocation: local accounts are rechecked and group membership is cached; individual JWT revocation is not implemented. Signing-key rotation signs everyone out |

## Status in version 1.0.0

This heading is retained as a link target only. **This product is not a verified
1.0 release.** Earlier prose under this heading was inherited from the base
product and is not evidence for this preview. Use the current package's manifest,
executed installation/recovery checks and reviewed scan output instead.

## Recommended controls (go-live baseline)

1. Approve a privacy assessment and staff notice covering stored prompts, model
   egress, governance/frustration assessments and the absence of automatic erasure.
2. Restrict ingress, protect the host and Docker socket, use trusted TLS, encrypt
   disks/backups, protect keys and prove recovery on an isolated copy.
3. Configure and test each role, including revoked access and owner-only wording;
   review group owners and remove evaluation accounts/demo data before live use.
4. Review the exact image identities, SBOMs, vulnerabilities and package content.
   Rebuild/rescan before go-live; a successful scan does not mean no vulnerabilities.
5. Monitor collection failures, source freshness, analysis backlog, secret expiry
   and access changes. Health alone proves neither collection nor completeness.

## Preview runtime restrictions

Keep the supported PostgreSQL deployment and the packaged API/worker user
**UID 10001**. The assessed image set removes SUID/SGID privilege-elevation bits;
its base filesystem has no active `fstab` mount entries, `systemd-homed` service
or Perl `Archive::Tar` module. These are specific image observations, not proof
that installed distribution libraries are vulnerability-free.

- Do not run API/worker as root, add privileged mode, mount the Docker socket or
  expose host namespaces/cgroups. Do not use privileged namespace/mount helpers
  against attacker-controlled targets as part of routine operation.
- PostgreSQL is the supported database. SQLite is for development fixtures, not
  a production upload or changeset-processing feature. Do not introduce untrusted
  SQLite files, FTS indexes or session changesets without a new security review.
- Terminal utilities remain in the base image. Do not process untrusted terminal
  descriptions or run those utilities as privileged operators on untrusted data.
- Do not add privileged ACL operations, mount entries, local-home services or
  archive-processing modules without reassessing their inputs and permissions.

The distribution scanner's package-level findings remain in the supplied JSON;
there is no blanket ignore file or automatic acceptance of an empty fixed-version
field. The restrictions above reduce relevant exposure conditions but do not
establish complete dependency call paths or exploitability. Rebuild/rescan and
repeat the runtime checks when the image, permissions, database or processing
paths change. Runtime tests and owner publication approval are separate from a
claim that every vulnerability is resolved.

## Target security architecture (potential improvements)

Future options include federated Graph credentials, managed-identity model/database
authentication, stronger session storage/revocation, distributed throttling,
image signing, controlled egress and an application access audit. They are not
implemented guarantees or approved scope for this preparation. Azure private
endpoints/WAF and their cost need separate assessment and deployment approval.

## Residual risk

Free-text prompts and broad consent remain sensitive even on a self-hosted app.
The configured model/gateway receives eligible content and may process outside
the hosting region. No performance-management use, guaranteed anonymity, complete
collection coverage, supported large-tenant capacity or vulnerability-free release
is established by this guide.
