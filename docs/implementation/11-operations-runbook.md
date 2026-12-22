# 11 Operations runbook

## Routine

| Frequency | Task | Where |
|---|---|---|
| Daily (automatic) | Azure cost on its own daily clock, independent of usage collection and analysis | Worker; **Run history** → scheduled Azure cost |
| Every 1–24 hours (Settings) | Collection → audit enrichment, then its own queue: credits → policies → task-credit matching → analysis → catalogue → opportunities | Worker; results in **Run history** |
| Weekly | Check **Run history** for failures; check **Settings → Data status** freshness | Dashboard |
| Monthly | Review Wastage findings and Opportunities with the CoE | Dashboard |
| Quarterly | Access review of the admin and organisation-view groups and app-registration owners | Entra ID |
| Before expiry | Rotate the app-registration client secret | Entra ID → Settings |
| Per release | Update images | See [Upgrades](#upgrades) |

## Health and monitoring

- **Health endpoint:** `GET /health` returns 200 when the database is reachable, 503 otherwise.
  Use it for Container Apps health probes and availability alerts. The body carries only
  `status` and `database`; the reason for a failure is in the API log.
- **The containers report their own health.** Both images carry a `HEALTHCHECK`, so
  `docker ps` shows *healthy* or *unhealthy* rather than only *Up*, and Docker, Container
  Apps and any monitor reading container state all see the same answer.
  - **API:** asks its own `/health` every 30 seconds. Unhealthy means the database is
    unreachable. The first three minutes are a grace period, which covers migrations on a
    cold start.
  - **Worker:** has no port to probe, so its scheduler writes a heartbeat file every five
    minutes and the check fails once that file is 15 minutes stale — three missed ticks.
    Unhealthy means the schedule loop has stopped, which otherwise looks identical to a
    worker idling between daily runs. Set `WORKER_HEARTBEAT_FILE` if `/tmp` is read-only.
  - **The worker's check does not prove collection is working.** The heartbeat says the
    schedule loop is still turning; a collection that fails on every run — revoked
    credentials, Graph refusing — leaves the heartbeat and reads *healthy*. **Run history**
    is the check for whether a run succeeded. Alert on both.
  - Neither check restarts anything by itself. Docker only reports the state; use
    `restart: unless-stopped` plus an alert on container health.
  - **Detection time is longer than the staleness window.** Docker flips the reported state
    only after three consecutive failed probes, so the worker reads *unhealthy* roughly 18
    minutes after its loop stops, and the API roughly 1½ minutes after its database goes.
    Set alert thresholds above those, not at them.
- **Run history** records every collection, user refresh, audit run, analysis, cost run and
  backfill with what it wrote and any error.
- **Logs:** Container Apps → **Monitoring → Log stream**, or Log Analytics:

```kusto
ContainerAppConsoleLogs_CL
| where ContainerAppName_s has "cowork"
| where Log_s has_any ("ERROR", "Traceback", "failed")
| project TimeGenerated, ContainerAppName_s, Log_s
| order by TimeGenerated desc
```

Suggested alerts: `/health` not 200 for 10 minutes; either container reporting *unhealthy*;
no successful collection in 26 hours (query Run history or logs for `ingest` success);
app-registration secret expiring within 30 days.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Run completes with no data | No licensed users found, or wrong SKU ids | **Test connection** — check the licensed-user count and SKUs |
| Test connection: missing permission | Consent not granted or not propagated | Grant admin consent; wait 10 minutes; retest |
| Tools & models empty | `AuditLogsQuery.Read.All` missing, or Purview hasn't caught up | Check Run history for the audit job; wait a day |
| Audit job slow or throttled | Purview searches take minutes and are throttled | Leave it; the watermark resumes from the last finished window |
| A collection in Run history stays *running* and never ends | The worker was stopped or killed partway through a collection | Nothing to repair. A killed process cannot write down its own ending, and the run is written as it goes so that the people already collected are kept. The next scheduled run carries on from where that one got to; the stale row is a record, not a lock |
| A collection failed partway and you want the rest | Expected: it keeps what it collected | Don't clear anything. The people collected before the failure are stored with their watermarks, so the next run starts from them. Read the failed entry's error first — a revoked credential will fail the next run at the same place |
| Scores missing | Azure OpenAI not configured, rate-limited (Run history shows ◐ Waiting for quota, not failed), or more than `ANALYSIS_MAX_TASKS` pending | **Test Azure OpenAI**; check Run history; a throttled run's backlog drains on its own, newest first |
| Analysis job failed for every task | Configuration problem (key, deployment name, network) | Fix in Settings; **Run analysis** |
| Suggested prompt returns an error | Azure OpenAI not configured or unreachable | As above |
| API container *unhealthy* | The database is unreachable | Check the database container; read the API log for the reason, which `/health` deliberately doesn't give out |
| Worker container *unhealthy* | The schedule loop has stopped, or `/tmp` isn't writable | Read the worker log; restart the worker; set `WORKER_HEARTBEAT_FILE` to a writable path if the image runs with a read-only `/tmp` |
| API log: "Request-cache lookup ... ran after its request had ended" | Something in the API now starts work that outlives the response it belongs to | No figure is wrong — that lookup was worked out fresh from live data and kept nowhere. It is a defect report, not an incident: raise it with the developer, naming the lookup in the message. One line per request, so a flood means every request is doing it |
| "Sign in with Microsoft" fails with redirect mismatch (AADSTS50011) | Redirect URI not registered; proxy not forwarding headers; or Settings shows an `http://` address (Azure installs before 0.1.3, which did not set `PUBLIC_BASE_URL`); or a custom domain was added without changing `PUBLIC_BASE_URL` | Set `PUBLIC_BASE_URL` to the `https://` address people use (Azure: on the API container app, under Containers → Environment variables), then copy the URI from Settings into the app registration under Authentication → Web |
| A person can't sign in | Not in the report-access group, or groups claim missing | Add to group; add the groups claim |
| People in a role group see only *Your coaching*, or are refused at sign-in, and **Test groups** said **Found** | The group was saved by name. Versions before 0.1.4 accepted a name and looked it up, but the membership check needs an object ID and refuses everyone. The API log says "Group membership check failed" (before 0.1.4) or "An access group setting isn't an object ID" | Replace the name with the group's object ID in **Settings → Who can see what**; no restart is needed |
| Organisation access differs from expectation | Unexpected membership or evaluation bindings | Review all five role groups and local accounts; blank Organisation group grants nobody that role |
| API unhealthy after start, migrations waiting | Another process holding database locks (for example a test run against the same database) | Stop the other process; restart the API |
| Wrong database used by the container | `DATABASE_URL` set in the shell overrides `.env` in Docker Compose | Recreate the container from a clean shell |
| Cost page has no Azure spend | Cost Management Reader missing or wrong subscription/meter words | **Test Azure cost** in Settings |
| One person is refused by Graph during collection | The history endpoint can refuse a person even when the directory licence snapshot includes them | Other people are still stored; Run history says **Partly done** (or **Failed** if everyone was refused). The person's stored history and checkpoint remain intact and unread dates are retried. A permission refusal does not change their directory licence state |
| When Azure costs are read | A daily job, not tied to the usage refresh frequency | On worker startup, resume 24 hours after the latest Azure cost attempt, or read immediately if overdue. A failed attempt is recorded and the next daily attempt still runs. Manual and backfill cost reads remain available; Settings' next scheduled refresh refers to usage, not Azure costs |

## Two-source prompt counting rollout

The agreed unit is a distinct prompt, never an audit event or response. The
existing reconciler implements the union of validated prompt identities, not the
higher of the two source totals. For example, three History prompts and two audit
prompts with one shared identity produce **four prompts**. Only three have text
if the audit-only prompt has no History content yet. Later History content must
not create a fifth prompt. Identity matching precedes app grouping.

Reporting is not enabled by collection or a successful test. To prepare rollout:

1. Back up the Insights database and restore into an isolated PostgreSQL 16 copy.
   Do not run verification harnesses against production: they clear test schemas.
2. Verify that configured tenant and stored source ownership agree. On the copy,
   use `python -m worker.usage_reconcile --import-stored --tenant <verified-tenant-id>
   --attest-single-tenant --rebuild` to stage facts from **this installation's**
   stored records. This is not an import from the retired tools. The command does
   not query Microsoft or activate reporting. Because the attestation is itself
   the ownership evidence, the same import stamps stored content that has **no**
   owner with the attested tenant, which is what lets an older installation's
   prompt wording, task context and exclusions attach to a staged prompt; the
   printed `content_tenant_stamped` counter counts stamped message rows, not
   usage prompts. A different tenant found by preflight refuses all writes;
   existing tenant labels are never overwritten. If configuration or ownership
   changes during the import, completed chunks remain and later chunks stop.
   Nothing else on the stored row changes. Repeating the same input is
   idempotent, but production retries still require their normal approval.
   Publication, configuration and content-row locks protect each local chunk;
   settings changes or collection writes may wait until that chunk commits.
3. Compare the staged identity sets, app attribution, source-only prompts and
   available text against the same fixed source windows. Repeat the rebuild and
   verify identical results and unchanged source records. Do not treat mismatched
   collection times, scopes or reporting days as lost prompts.
4. Inspect unresolved candidates. Older audit rows without an original envelope
   may lack operation/workload proof. A local rebuild cannot recover those fields;
   use a separately authorised bounded source reread where available. Do not infer
   missing proof from an app host, current licence roster or a successful rebuild.
5. Complete the approved identity, measured replay, scale and report gates before
   promoting a complete revision. Promotion rejects absent evidence. Keep current
   reporting unchanged while any gate is incomplete; never set gate flags merely
   to bypass that refusal. Deployment or live activation requires explicit approval.

The verification plan is in [two-source operator contract](dual-source-operations.md).
Private source findings belong in the session reference, never in Git. A verified
counting rule is not evidence that collection coverage or app attribution is complete.

## Secret rotation

| Secret | Procedure |
|---|---|
| App-registration client secret | Create a new secret in Entra → paste into **Settings → Microsoft Graph** → **Test connection** → delete the old secret |
| Azure OpenAI key | Regenerate key 2 → paste into Settings → test → regenerate key 1 |
| Break-glass admin password | There is no in-app password change. Generate a hash in the api container (`python -c "from shared.security import hash_password; print(hash_password('<new>'))"`, via `az containerapp exec` or `docker compose exec api`), then `UPDATE app_users SET password_hash = '<hash>' WHERE username = 'admin';`. Store the new password in the vault |
| `SECRET_KEY` | Azure: new version of the `secret-key` secret in Key Vault, then restart both container apps. Docker: change it in `.env`, then Stop and Start. All sessions sign out |
| `FERNET_KEY` | As `SECRET_KEY` (secret `fernet-key`), then **re-enter** the client secret and Azure OpenAI key (values encrypted with the old key can't be read) |
| Database password | Azure: change it on the server, then a new version of `database-url` in Key Vault, then restart. Docker: `ALTER USER cowork PASSWORD '...'` in the database, then change `POSTGRES_PASSWORD` in `.env` and restart |

In Azure, the person rotating needs the **Key Vault Secrets Officer** role on the vault (the
installer grants nobody this by default). Container Apps pick up a new secret version within 30
minutes, or straight away on restart.

## Backup and restore

- Azure Database for PostgreSQL takes automatic backups (14 days as installed; up to 35) with
  point-in-time restore to a new server in the same network. Update the `database-url` secret to the
  restored server and restart.
- Docker: the installation's **Back up** shortcut (Windows) or `sudo /opt/copilot-insights/copilot-insights backup`
  (Linux) writes a `pg_dump` custom-format file to `backups`. Keep the matching `.env` encryption/signing keys, proxy/certificate configuration and image manifest in protected recovery storage as well. Start the database only for an isolated restore; API/worker stay stopped. Use the complete [Docker recovery steps](../install/08-looking-after-it.md#recover-a-docker-installation), including `--exit-on-error --clean --if-exists --no-owner`.
- Most data can be re-collected from Microsoft while it is still retained there; analysis would
  be re-run at model cost.

## Upgrades

1. Read `CHANGELOG.md` for the release.
2. Import the new image tag into the client's registry and scan it.
3. Update both container apps to the new tag (api first — it applies database migrations on start —
   then worker).
4. Check `/health`, **About** (version) and the next Run history entry.
5. Rollback: redeploy the previous tag. Migrations are forward-only; restore the database backup if
   a migration must be undone.

**An upgrade that changes the brief-quality framework re-judges every scored task, at model
cost.** The migration clears the old scores rather than converting them — the two frameworks
measure different things, so a converted number would be a made-up one — and the next analysis
run re-scores the backlog in `ANALYSIS_MAX_TASKS` batches until it catches up — if Azure OpenAI's
quota runs out partway through, that run ends `throttled` rather than `failed`, and whatever is
left carries over to the run after. Budget for one model call per task already in the database,
warn people that the trend restarts, and watch **Run history** rather than assuming one run clears
it.

**An upgrade that changes what the judge is asked costs the same re-judge, without clearing
anything.** The judge's prompt version is part of every analysis's input hash, so adding a field —
migration 0018 added how the person sounded, an adoption insight and the per-prompt governance
checks — makes every task's hash change and the next run re-judges it. Nothing is deleted and no
backfill script exists: the old answer stays on screen until its replacement arrives. Budget for
the same one call per task, and the same batches.

**A demonstration installation must re-run the seed.** Demo rows are written with the `demo`
hash and are deliberately never sent to the model, so clearing their scores leaves them blank
for good. After the upgrade, run `python -m scripts.seed_demo --reset` in the api container.

## Data retention and erasure (until built into the app)

Automatic retention and complete subject erasure are not implemented. An old SQL
recipe covering only conversation tables is incomplete: retained source envelopes,
staging, published revisions, assessment/feedback rows, derived aggregates, private
exports and backups also need consideration. Do not apply the obsolete recipe or
claim that it erases a person. Agree a schema-specific plan, prevent recollection,
test on an isolated copy and independently verify before any approved live deletion.

## Support model

| Level | Who | Scope |
|---|---|---|
| 1 | [Client service desk] | Access requests, "I can't sign in", routing |
| 2 | [Client platform team] | Run history, Settings, secrets, restarts, upgrades |
| 3 | [Supplier / developer] | Defects, Microsoft API changes, enhancements |

The software isn't covered by a Microsoft support agreement. It's a community project: level 3
support is best effort, through the project's GitHub issues.
