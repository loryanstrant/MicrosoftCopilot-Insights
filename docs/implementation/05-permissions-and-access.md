# 05 Permissions and access model

## Application permissions (what the app can read)

| Permission | Type | Used for | Scope note |
|---|---|---|---|
| `AiEnterpriseInteraction.Read.All` | Graph application | Reading interaction history across Copilot apps; only user prompts are retained | Tenant-wide: the permission covers **all** Copilot interactions for **all** users. Collection reads across Copilot apps for licensed users; consent is tenant-wide |
| `AuditLogsQuery.Read.All` | Graph application | Creating and reading Purview audit-log searches for Cowork's tools, models, files and approvals | Can search any audit record type; the app only searches `CopilotInteraction` without a Cowork keyword |
| `Directory.Read.All` | Graph application | Users, departments, managers, licences (`subscribedSkus`) and group membership checks | Read-only directory |
| `CopilotCostManagement.Read.All` | Graph application | The tenant credit balance, and the service and funding reports | Preview (beta) permission — `/beta/copilot/costManagement` has no v1.0 equivalent |
| `CopilotCostManagement-Reports.Read.All` | Graph application | The service and funding usage reports | Preview (beta) permission; the per-user and per-group reports are documented delegated-only but worked app-only in a live test (`docs/sources/copilot-credits.md`) |
| `CopilotCostManagement-Policy.Read.All` | Graph application | Spending policies, their service settings and their alert recipients | Preview (beta) permission; documented delegated-only in Microsoft's tables but worked app-only in a live test |
| `CopilotCostManagement-Assignment.Read.All` | Graph application | Which groups a selected-groups spending policy applies to | Preview (beta) permission; documented delegated-only in Microsoft's tables but worked app-only in a live test |
| `GroupMember.Read.All` | Graph application | The members of those policy groups, nested members included, used to estimate a person's remaining credits | Read-only group membership; not Copilot-specific |
| Cost Management Reader | Azure RBAC (optional) | Daily Copilot pay-as-you-go cost | Scoped to the subscriptions you assign |
| Sign-in (OIDC) | Delegated, no Graph scopes | Establishing who a person is (`openid`, `profile`) | Nothing is read on the person's behalf |

Data collection reads Microsoft 365/Azure data and creates Purview search jobs. The separate setup menu can create registrations, secrets, groups, consent and Azure resources when explicitly run by an administrator; it is not a read-only operation.

**Mitigations for the broad consent:** the client secret is held only in the app's database,
encrypted; the app registration should be owned by the platform team, reviewed in access reviews,
and covered by Entra workload-identity sign-in logs and (if licensed) Conditional Access for
workload identities.

## Dashboard roles

| Role | How someone gets it | Can see | Can do |
|---|---|---|---|
| **Person** (viewer) | Signs in with their work account (and is in the report-access group, if set) | *Your coaching* — their own tasks, scores, schedules and credits; averages for their team and organisation; organisation-wide use-case names and counts | Read only |
| **Executive view** | Member of the executive-view group | *Your coaching*, and the executive pages: **Overview**, **Adoption** and **Cost summary**. Totals and trends only: nobody named, no prompts or answers, departments with fewer than five people grouped together, brief scores only where at least five people are behind them, use cases only when at least five people do them (adjustable in Settings). Person, department, manager and country filters don't apply | Read only |
| **Organisation view** | Member of the organisation-view group | *Your coaching*, the executive pages, and all organisation pages, including individual activity/scores and de-identified coaching, but not prompt wording without Prompt reader | Read only |
| **Prompt reader** | Prompt-reader group in addition to Organisation view | Other people's user-prompt wording and text search; never the owner-only stronger rewritten brief | Read only |
| **Administrator** | Member of the admin group, or the local break-glass account | The **Administration** pages only: Admin overview (counts, run outcomes, setup checks), Settings, Historical backfill, Run history. **No reporting data**: no *Your coaching*, no organisation pages, no names or task content | Settings, backfill, run analysis, run history, merge use cases, record opportunity decisions, demo data, branding |

- **Each group is set by its Entra object ID**, in **Settings → Who can see what**. A group name is
  refused: names aren't unique, and the membership check takes object IDs only. A name saved by a
  version before 0.1.4 admits nobody until it is replaced with the object ID.
- **Administering grants no reporting data.** Running the app and reading people's Cowork tasks are
  separate permissions. Groups add access: an administrator who is also in the organisation-view
  group sees those pages as well.
- **Use dedicated admin accounts.** Put separate Entra admin accounts (for example
  `adm-jsmith@…`) in the admin group, never everyday user accounts. An admin account then sees only
  Administration, and the person's everyday account sees their own coaching.
- **Anyone who can manage these groups in Entra can add themselves to them**, including IT
  administrators with User or Groups Administrator rights. The groups separate duties inside the
  app; they don't stop someone with directory rights granting themselves access. Control that in
  Entra: restrict who can change the groups (role-assignable groups, Privileged Identity Management,
  group owners), and review membership and Entra audit logs.
- If the **organisation-view group is blank**, nobody sees the organisation pages (fail-closed). If
  the **executive-view group is blank**, only the organisation view sees the executive pages.
- Organisation pages, the people list behind the filters, and another person's coaching all require
  the organisation-view group.
- **Demo data:** while demo data is loaded, the local admin account sees every page, so the product
  can be evaluated without Entra. Clearing the demo data (or the first real collection) ends this.
- **Evaluation accounts without Entra:** a local password account can be given one reporting view
  (`user`, `exec`, `org` or `reader`) and a directory user to stand in for on *Your coaching*, so each
  experience can be tried with its own login. They're set only from the command line, in the API
  container: `python -m scripts.local_account <name> --view exec --persona <UPN>` (password from
  `LOCAL_ACCOUNT_PASSWORD` or a prompt), or several at once with `--from-env <VAR>` holding a JSON
  list. `--view none` removes the view. An account with no view, as on any production install, has
  only what its role allows. Remove these accounts before connecting real data.
- If the **report-access group** is set, non-members are refused at sign-in (fail-closed). Group
  membership comes from the token's groups claim, or an app-only `checkMemberGroups` call when the
  claim is absent or overage.
- Organisation-view, admin and report-access membership are re-checked on every request; removals
  take effect within minutes. Deleting or demoting a local account takes effect on its next request.
- The **local admin** account (`ADMIN_USERNAME`) is a break-glass account. Keep its password in the
  vault and restrict who knows it. Once Entra sign-in is configured, the sign-in page shows only
  **Sign in with Microsoft**; the password form opens from the **Use the admin account** link beneath
  it. This only tidies the page: password sign-in itself stays available, so the account still works
  if Entra sign-in breaks.

## Personal data boundaries

| Rule | How it is enforced |
|---|---|
| A person only ever sees their own tasks in *Your coaching* | The `/metrics/me/*` endpoints take no user id; the user is derived from the signed-in token's object id |
| Someone else's task can't be probed | `/metrics/me/tasks/{id}` returns the same 404 for "not yours" as for "doesn't exist" |
| Comparisons never reveal an individual | Team and organisation averages are only shown when the group has at least the configured minimum number of other people (setting `min_group_size`, floor 3, default five) using **any Copilot app**; groups exclude the viewer; withheld groups are hidden with the reason, never shown as zero |
| "Your team" | The person's Entra **department**; if it has fewer than the configured minimum number of other Copilot users, their **manager's** direct-report group; otherwise withheld |
| Use-case boards | Show use-case names and **counts of people**, never names |
| Suggested prompts | Written by the model from several people's briefs, instructed to remove names, clients, projects and dates and use [placeholders] |
| Another person's coaching | Only through `/metrics/personal/{id}/…`, gated to organisation view |

## API surface

The REST API is the same surface the dashboard uses. Interactive `/docs` and schema routes are disabled in production. Every endpoint except sign-in,
`/health` and branding assets requires a bearer token; organisation endpoints additionally require
organisation view, and `/admin/*` requires administrator.

## Recommended assignment

| Group | Suggested members | Review cadence |
|---|---|---|
| Admins | Dedicated admin accounts of the platform owner and deputy | Quarterly access review |
| Executive view | Senior leaders and sponsors | Quarterly |
| Organisation view | AI adoption lead, Copilot CoE | Quarterly; HR agreement on who may see individual-level data |
| Prompt readers | Privacy-approved prompt-reading group; also requires Organisation view | Quarterly |
| Report access | All Copilot-licensed staff (dynamic group on licence) | Automatic |
