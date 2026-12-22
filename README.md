# Microsoft Copilot Insights

Self-hosted reporting for **Microsoft Copilot**, including Copilot Cowork. It shows who is using
Copilot, how well they are using it, and what it is returning for the money, and it coaches each
person on how to get more from it. It replaces the Copilot Usage Reporter, the Copilot Prompt
Analyser and the Cowork Reporter with one product. It runs as self-hosted containers or
in your own Azure subscription. You control storage and the analysis deployment that receives
user prompts.

> Community project, MIT-licensed. Not covered by a Microsoft support agreement.

> **Docker-first public preview candidate (0.1.4).** The approved scope is bounded
> Linux/amd64 pilots, with a planned `v0.1.4` prerelease, not a stable release or a claim
> that a package has been published. Windows/Azure installers and the one-click Azure
> route remain unverified; cross-version upgrades and large-tenant performance are not qualified.
> Public distribution includes a current-source snapshot, Docker ZIP and approved GHCR delivery
> of the same versioned preview images: no video or private Git history. Canonical source and
> history remain in Gitea. See [container image delivery](release/ghcr.md) for package links,
> pull commands and publication status checks.
> Start with the [installation guide](docs/deploy.md) and [security information](SECURITY.md).
> Public destination: [source repository](https://github.com/loryanstrant/MicrosoftCopilot-Insights)
> and [preview releases](https://github.com/loryanstrant/MicrosoftCopilot-Insights/releases).
> Hosting the app yourself does not prevent eligible prompts being sent to the configured model deployment.

Docker installation in current source supplies API, worker and PostgreSQL only.
You provide the HTTPS reverse proxy and certificates. The existing public 0.1.1 ZIP
predates this change; a replacement proxy-free release has not been published.
See the [Docker guide](docs/install/02-install-with-docker.md) before installing or updating.

## Screenshots

Every picture below is the real app at 1440×1000, loaded with the built-in demo tenant.

### Sign in

Local password sign-in on an unconnected evaluation install. Work-account sign-in appears once Entra is configured; the admin account remains available for recovery.

![The sign-in page](docs/screenshots/login.png)

### Overview

Start with priorities, trends and comparisons. Open the detailed reports to investigate a finding,
or press Ctrl+K to search the reports available to your role.

![The Overview page](docs/screenshots/overview.png)

### Overview, dark mode

The same page in dark mode. Every page has both.

![The Overview page in dark mode](docs/screenshots/overview-dark.png)

### Your coaching

What one person asked Copilot, how their briefs scored, and the one change that would most improve them.

![The Your coaching page](docs/screenshots/your-coaching.png)

### Executive briefing

The last 30 days against the 30 before, in plain English, with every figure taken from the database.

![The Executive briefing page](docs/screenshots/executive-briefing.png)

### Adoption & engagement

Compare all apps or Cowork alone across four consecutive seven-day blocks. Regular users appear
in three or four blocks, occasional users in one or two. Complete licence syncs record daily
assignments and departments for 90 days. The report identifies any current-snapshot fallback.
History starts at collection, not deployment of a backdated estimate. Newly activated means first
observed use; lapsing means previously regular but now below three weeks. Comparisons require
both snapshots and 56 days of collection coverage. Missing history is not zero activity.

![Adoption and engagement by department](docs/screenshots/adoption.png)

### Value & ROI

Enter costs and usable time recovered for the same period, population and currency. Count each
charge once. The break-even and sensitivity figures model capacity, not realised savings.
Cowork consumption remains available separately.

![Value and ROI scenario with break-even analysis](docs/screenshots/cost-summary.png)

### Outcomes & targets

Administrators with executive access can add a business measure, baseline, target, intervention
and dated follow-ups. Record evidence from outside Copilot, not guesses from prompt volume.
Executive readers see progress and period-specific realised ROI, not private financial inputs.
ROI uses independently confirmed cash benefits and actual costs for the same period, scope
and currency. Confirmation is administrator-attested, not an automated audit. A change after
an intervention does not establish causation. Demo mode hides customer records and disables edits.

Use **Explore** to follow a finding. Unsupported filters pause on the destination and resume
where supported. Back restores the earlier report within the same session. Targets have their
own measurement dates; scenario inputs are temporary and do not create evidence.

![Fictional outcomes and targets with dated follow-ups](docs/screenshots/outcomes.png)

### Usage

Copilot use over time, by app, department and person. A conversation spanning two months
can appear in both monthly breakdowns. Use the distinct period total rather than adding those counts.

![The Usage page](docs/screenshots/usage.png)

### Where it's used

Which Copilot apps the work actually happens in — Word, Excel, Teams, Outlook, Copilot Chat and the rest.
Recorded app totals remain visible even when the chat type is unknown.

![The Where it's used page](docs/screenshots/where-used.png)

### Source comparison

Filter by host to distinguish recorded audit events from prompts. An event alone does not prove
that a prompt was sent. Missing or conflicting app evidence is not filled in by guessing.

![Source comparison in the fictional tenant](docs/screenshots/source-comparison.png)

### Leaderboards

Compare recorded activity and identify possible coaching partners. Volume is not a measure of work quality.

![The Leaderboards page](docs/screenshots/leaderboards.png)

### Patterns

When Copilot is used across the week, how departments compare, and which use cases are new, growing or fading.

![The Patterns page](docs/screenshots/patterns.png)

### Laggards

Licensed people who have not started. Coaching pairs is a separate report for finding a colleague who can help.

![Licensed people with no recorded activity](docs/screenshots/laggards-and-pairs.png)

### Coaching pairs

Review suggestions before introducing colleagues. Consider whether their roles and working patterns match.

![Suggested coaching pairs](docs/screenshots/coaching-pairs.png)

### Effectiveness

Explore the weakest parts of scored instructions and compare illustrative coaching examples.
Prompt scores do not establish task completion, quality of the answer or time saved.

![Effectiveness and coaching opportunities](docs/screenshots/prompt-quality.png)

### Frustrated prompts

Clear frustration directed at Copilot and repeated or corrective user requests,
assessed from user prompts only and separate from Brief scoring. Your coaching shows your own findings; Adoption shows
an anonymous percentage with assessment coverage. These are model assessments, not
employee performance ratings or proof that Copilot failed.

![Frustrated prompts with fictional data](docs/screenshots/frustrated-prompts.png)

### People coaching

The same scoring rolled up per person, so a manager can see who would benefit from help.

![The People coaching page](docs/screenshots/people-coaching.png)

### Conversations

Every Copilot conversation, newest first — a question typed into Copilot Chat as much as a task handed to Cowork.

![The Conversations page](docs/screenshots/conversations.png)

### Use cases

What people are actually using Copilot for, grouped and counted.

![The Use cases page](docs/screenshots/use-cases.png)

### Opportunities

Work being repeated by hand that is worth turning into a shared prompt, an agent or a schedule.

![The Opportunities page](docs/screenshots/opportunities.png)

### Schedules

Cowork work that runs on a timer: how often it runs, whether the schedule is active, and runs outside working hours. Working duration and whether a run found anything are unavailable.

![The Schedules page](docs/screenshots/schedules.png)

### Wastage

Unused licences, schedules that fire too often, and approval friction supported by the audit record. Empty-run and outcome figures are unavailable.

![The Wastage page](docs/screenshots/wastage.png)

### Tools & models

Which tools and which models Copilot reached for, taken from the Purview audit record.

![The Tools and models page](docs/screenshots/tools-and-models.png)

### Cost

Azure spend and Copilot Credits broken down by person, department and policy.

![The Cost page](docs/screenshots/cost.png)

### Licences

Licences bought against licences used, with the ones sitting idle named.

![The Licences page](docs/screenshots/licences.png)

### Tenant users

Everyone the directory knows about, their department, manager, country and licence.

![The Tenant users page](docs/screenshots/tenant-users.png)

### Admin overview

Whether collection is working, what ran last, and what is still to set up.

![The Admin overview page](docs/screenshots/admin-overview.png)

### Settings

Connection to Microsoft Graph and Azure OpenAI, the analysis options, access groups and demo data.

![The Settings page](docs/screenshots/settings.png)

### Historical backfill

Loading the history Purview still holds, so the first month of reporting is not empty.

![The Historical backfill page](docs/screenshots/historical-backfill.png)

### Run history

Every collection, refresh and backfill, with status, duration, results and any error. Backfill
collection and its audit enrichment appear as separate entries.

![The Run history page](docs/screenshots/run-history.png)

### Setup guide

The app registration steps and the PowerShell script, inside the app, with copy buttons.

![The Setup guide page](docs/screenshots/setup-guide.png)

### About

What the product is, how it works out its figures, and what it does not do.

![The About page](docs/screenshots/about.png)

## Deploy to Azure (one click, unverified for this preview)

The Azure deployment is a Bicep template, `infra/main.bicep`, run either by the installer or by
`azd up`. Everything lands in one resource group:

| What | Notes |
|---|---|
| PostgreSQL 16 flexible server | Private, no public access, Burstable B1ms, 32 GB, 14-day backups |
| Two Container Apps — `api` and `worker` | `api` has external HTTPS ingress on port 8000 and scales 1–3; `worker` has no ingress |
| Container Apps managed environment | With a Log Analytics workspace |
| Key Vault | Holds the database URL, Fernet key, secret key and admin password; RBAC-only, 7-day soft delete |
| Virtual network and private DNS | An `apps` subnet and a `database` subnet, so the database is never reachable from the internet |
| User-assigned managed identity | How the apps read the Key Vault |
| Container registry | Created unless you point `imageRegistry` at your own |

**What you enter.** Running the installer, you sign in as an Azure administrator — Owner, or
Contributor plus RBAC Administrator, or Contributor plus User Access Administrator — and answer
three things: the subscription (only if you have more than one), the resource group name (default
`rg-copilot-insights`) and the region (default Australia East). Passwords and keys are generated
for you.

Running `azd up` yourself, you give `environmentName` and `location`, and set
`POSTGRES_ADMIN_PASSWORD`, `FERNET_KEY`, `SECRET_KEY` and `ADMIN_PASSWORD` with `azd env set`
first. The full steps are in [docs/install/03-install-in-azure.md](docs/install/03-install-in-azure.md).

## After it's deployed

Open the address the deployment prints, sign in with the `admin` account, and go to **Settings →
Microsoft Graph**. Paste the tenant ID, client ID and client secret from the app registration, then
press **Test connection**. Collection starts on its own once the connection works; use
**Historical backfill** to load the history Purview still holds.

### Enabling Entra ID single sign-on (optional)

Single sign-on reuses the same app registration — there is no second set of credentials.

1. In the app, go to **Settings → Sign in with Microsoft (optional)** and copy the **Redirect URI**
   shown there.
2. In the Azure portal, open your app registration → **Authentication** → **Add a platform** →
   **Web**, and paste that redirect URI.
3. Reload the sign-in page. A **Sign in with Microsoft** button appears and the password form folds
   away behind **Use the admin account**.

The local `admin` account keeps working either way, so a broken sign-in never locks you out.

### Where to find run history, logs, and errors

- **Run history** (`/run-history`, administrators only) lists every collection, user refresh and
  backfill, newest first, with status, duration, results and the error detail if one
  failed. Status is shown as a shape and a word — `●` Succeeded, `◐` In progress, `◐` Waiting for
  quota, `○` Failed, `○` Cancelled — never colour alone.
- **Admin overview** (`/admin-overview`) is the shorter version: is collection working, what ran
  last, what is still to set up.
- **Container logs on Azure**: Container Apps → **Monitoring → Log stream**, or a Log Analytics
  query against `ContainerAppConsoleLogs_CL`.
- **Container logs on Docker**: `sudo /opt/copilot-insights/copilot-insights logs`.
- **Health check**: `GET /health` returns 200 when the database is reachable, 503 when it is not.

## What it does

It answers four questions about Microsoft Copilot in your organisation.

- **Are people using it?** Adoption across every Copilot app, by department, team and person, with
  the licences nobody has touched named.
- **Are they using it well?** Every prompt and every Cowork brief scored against seven levers, with
  the weakest one named and a worked example of a better version.
- **Is it worth the money?** Licences bought against licences used, Copilot Credits consumed, and
  Azure spend, per person and per department.
- **What should we do next?** Repeated manual work worth automating, unused licences,
  and a colleague to pair each non-starter with.

Alongside that, each person gets their own coaching page, and executives get a plain-English
briefing comparing the last 30 days with the 30 before. Headline figures come from SQL, not from a
language model; the model's output is validated and clamped and is never used for arithmetic.

It consolidates four solutions into one product: the **Usage Reporter**, the **Prompt Analyser**,
**Cowork Insights** and the **Cowork Reporter**. Copilot Cowork is the deepest view inside it
rather than a separate product.

## Prerequisites & permissions

**In Microsoft 365**

- Microsoft Copilot licences, with Copilot Cowork enabled for the people in scope.
- Purview audit (Standard) switched on for the tenant. That is where tools, models, files and
  approvals come from, and it retains Copilot interaction records for 180 days.
- Global Administrator access to create the app registration and grant consent (or Privileged Role
  Administrator plus Application Administrator).

**In Azure**

- An Azure OpenAI or AI Foundry deployment of a model that supports Structured Outputs. The default
  is `gpt-5.4-mini`; anything of GPT-4.1-mini class or better works.
- **Cost Management Reader** on the subscriptions Copilot is billed to, if you want Azure spend.
  Optional.

**App registration**

The app's own **Setup guide** page carries the PowerShell script with a copy button, and the same
script is in [docs/implementation/04-installation.md](docs/implementation/04-installation.md). It
needs PowerShell 7 and the Microsoft Graph module:

```powershell
Install-Module Microsoft.Graph -Scope CurrentUser -Force
Connect-MgGraph -Scopes "Application.ReadWrite.All","AppRoleAssignment.ReadWrite.All"
```

It creates an app registration called *Microsoft Copilot Insights*, assigns these eight Graph
**application** permissions, grants admin consent and creates a client secret:

| Permission | What it is for |
|---|---|
| `AiEnterpriseInteraction.Read.All` | Interaction history; only user prompts are retained |
| `AuditLogsQuery.Read.All` | The Purview audit record: tools, models, files, approvals |
| `Directory.Read.All` | People, departments, managers, countries |
| `GroupMember.Read.All` | Who is in the access groups |
| `CopilotCostManagement.Read.All` | Copilot Credits |
| `CopilotCostManagement-Reports.Read.All` | Credit reports |
| `CopilotCostManagement-Policy.Read.All` | Credit policies |
| `CopilotCostManagement-Assignment.Read.All` | Who each credit policy covers |

You can do the same by hand in the portal; the Setup guide page lists those steps too.

## Quick start (local)

For a look around, or for development from source. This route needs host Python 3,
Docker Engine and Docker Compose. The packaged Docker installer does not need host Python;
see [Install on a server with Docker](docs/install/02-install-with-docker.md).

```bash
cp .env.example .env

# A Fernet key that encrypts the credentials stored in the database
python3 -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"

# A key that signs sign-in tokens
python3 -c "import secrets; print(secrets.token_urlsafe(64))"

# A database password — letters and digits only, it goes into a URL
python3 -c "import secrets; print(secrets.token_hex(24))"
```

Put those three into `FERNET_KEY`, `SECRET_KEY` and `POSTGRES_PASSWORD` in `.env`, set
`ADMIN_PASSWORD` to something you will remember, then:

```bash
docker compose up -d
```

- Dashboard and API: <http://localhost:8005> (change with `API_PORT`)
- PostgreSQL: `localhost:5437`, bound to this machine only (change with `DB_PORT`)

**To look around without connecting a tenant**, sign in as `admin` and go to **Settings → Demo
data → Load demo data**. That fills the app with a fictional organisation, Strant Heavy Industries,
with fictional people and departments using the supported Copilot apps. **Clear demo data** removes it again;
neither button touches real data or credentials.

Start in **Adoption & engagement** with no dates selected to see the latest four weeks against
the previous four. Compare **All Copilot apps** with **Cowork only** in **Value & ROI**. Then
open **Outcomes & targets** and expand Finance’s earlier follow-up to see how the recorded
business measure changed. The demo has 90 days of licence history and read-only fictional
targets. None of the illustrative amounts are your organisation’s results.

## First-run checklist

Give it a day to collect, then check these five things.

| Check | Where | You should see |
|---|---|---|
| Collection ran | **Run history** | Recent rows, without errors |
| Work is arriving | **Overview** | A conversation count above zero |
| History was loaded | **Historical backfill** | Earliest stored prompt and the run’s result (completion does not guarantee full coverage) |
| Work is being analysed | **Conversations** | Open one and see a score and coaching |
| Personal view works | **Your coaching** | Sign in with your work account and see your own page |

## Data & privacy notes

- **What is stored.** User prompts only, never Copilot responses. Also retained: Brief and
  lever scores with their prompt evidence, sentiment, governance signals, audit identity and
  tool/file/approval metadata, credits consumed, and directory details — name, work address,
  department, manager, country, licence. Raw source copies and analysis context follow the same
  no-response rule.
- **What is sent to a language model.** To the deployment you configure: the user's opening
  prompt and bounded later user prompts, permitted audit metadata, and short summaries used for
  labelling use cases and opportunities. Copilot responses, including clarifying questions and
  final answers, are not sent. The independent frustration classifier also uses user prompts only.
- **What cannot be measured.** Without responses, task outcomes, completion rates, working and
  waiting time, response counts and whether a run found nothing are unavailable, not zero.
  Per-task credits are labelled estimates rather than inferred from prompt-to-prompt intervals.
- **Upgrading older installations.** The new collector does not erase existing responses by
  itself. Existing response rows, raw copies and response-based evidence need the separately
  approved database cleanup. Private exports and backups require separate handling; neither
  hiding responses nor cleaning one database proves every copy has been removed.
- **What it must never be used for.** Performance management. Coaching scores and governance flags
  are for self-improvement and adoption only; a flagged prompt is not a disciplinary record. This
  is a stated rule of the product, not a preference.
- **How long it is kept.** Twelve months for conversation text and analysis is the recommendation;
  aggregated figures can be kept longer. Automatic retention/erasure is not implemented; define and apply a separately tested process.
- **Who sees what.** Five roles. A *person* sees only their own page. An *executive* sees
  aggregated pages with no names. *Organisation view* sees everyone by name but no prompt text.
  *Prompt reader* adds user-prompt text, not responses. An *administrator* runs the app and sees no
  reporting data at all. No role grants response retention.
- Get privacy or works-council approval before go-live. The full detail is in
  [docs/implementation/07-privacy-and-data.md](docs/implementation/07-privacy-and-data.md).

## License

[MIT](LICENSE). A community project, not covered by a Microsoft support agreement.

Microsoft, Microsoft 365, Microsoft Copilot and the Copilot logo are trademarks of Microsoft
Corporation. This project is not affiliated with, endorsed by or sponsored by Microsoft. The
Copilot mark shown in the app identifies the product this tool reports on; the MIT licence above
covers the code, not that mark.

Third-party components and product marks have separate terms; see
[third-party notices](THIRD-PARTY-NOTICES.md). Public asset clearance is not implied
by the MIT licence or by private preview testing.
