# 04 Installation and configuration

**0.x Docker-first preview candidate, not stable.** Linux/amd64 Docker is the verification route;
Windows and Azure installation remain unverified. The package provides an
Installation Guide and setup scripts. Linux `install.sh` installs the Docker stack;
tenant consent, role assignment and model setup are separate administrator steps.
The Windows menu offers guided setup but has not been exercised for this preview.
This section explains the underlying configuration, not a completed installation.

Allow 2–3 days end to end, most of it waiting for the first backfill and audit searches.

## What the setup menu does

| Menu option | Who runs it | What it does |
|---|---|---|
| 1. Install or update (Docker) | Installer | Checks every package file against `SHA256SUMS.txt`, loads the three images (API, worker and PostgreSQL), generates the keys and passwords, writes `.env` (restricted to the installing account), records the implementer-managed HTTPS origin and restricted API backend settings, starts everything, removes the admin password from disk once the first administrator exists, and shows the password once |
| 2. Install or update (Azure) | Azure Owner, or Contributor plus Role Based Access Control Administrator (Contributor alone can't create the template's two role assignments) | Downloads the Azure CLI if needed (no admin rights), registers the resource providers, deploys `azuredeploy.json` (virtual network, private PostgreSQL, Key Vault, private registry), copies the images from the package into the registry with `crane`, deploys the container apps, and waits for `/health` |
| 3. Connect to Microsoft 365 | Global Administrator | Creates or updates the app registration with the eight Graph permissions and the sign-in redirect URI, grants admin consent, adds a 12-month client secret, creates the *Administrators*, *Organisation view* and *Executive view* groups (names from the settings file, if any), enters it all in Settings through the dashboard's API, tests the connection and starts a 30-day backfill |
| 4. Connect Azure OpenAI | Azure Owner or Contributor | Creates an Azure OpenAI resource, deploys the first available model of gpt-5.4-mini, gpt-5-mini, gpt-4.1-mini or gpt-4o-mini (regional deployment preferred), enters it in Settings, tests it and starts analysis |
| 5. Give access to Azure billing (optional) | Owner, User Access Administrator or RBAC Administrator on the billing subscription(s) | Assigns Cost Management Reader to the app registration's service principal on each subscription and enters them in Settings |
| 6. Uninstall | Installer | Docker: removes the containers, optionally the data. Azure: deletes the resource group and purges the key vault |

A same-version update is intended to retain data, keys and settings. Verify the exact candidate and recovery on an isolated copy; cross-version upgrades remain unverified.

## Step 1 — Create the app registration

Run in PowerShell 7 as a Global Administrator (or Privileged Role Administrator plus Application
Administrator). The same script is in the app's **Setup guide**.

```powershell
Install-Module Microsoft.Graph -Scope CurrentUser -Force   # first time only
Connect-MgGraph -Scopes "Application.ReadWrite.All","AppRoleAssignment.ReadWrite.All"

$graphSp = Get-MgServicePrincipal -Filter "appId eq '00000003-0000-0000-c000-000000000000'"
$needed  = "AiEnterpriseInteraction.Read.All","AuditLogsQuery.Read.All","Directory.Read.All",
  "CopilotCostManagement.Read.All","CopilotCostManagement-Reports.Read.All","CopilotCostManagement-Policy.Read.All",
  "CopilotCostManagement-Assignment.Read.All","GroupMember.Read.All"
$roles   = $graphSp.AppRoles | Where-Object { $needed -contains $_.Value }

$app = New-MgApplication -DisplayName "Microsoft Copilot Insights" -RequiredResourceAccess @{
  ResourceAppId  = "00000003-0000-0000-c000-000000000000"
  ResourceAccess = @($roles | ForEach-Object { @{ Id = $_.Id; Type = "Role" } })
}
$sp = New-MgServicePrincipal -AppId $app.AppId
foreach ($r in $roles) {
  New-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $sp.Id `
    -PrincipalId $sp.Id -ResourceId $graphSp.Id -AppRoleId $r.Id | Out-Null
}
$secret = Add-MgApplicationPassword -ApplicationId $app.Id `
  -PasswordCredential @{ DisplayName = "copilot-insights"; EndDateTime = (Get-Date).AddYears(1) }

Write-Host "Tenant ID:     $((Get-MgContext).TenantId)"
Write-Host "Client ID:     $($app.AppId)"
Write-Host "Client secret: $($secret.SecretText)"
```

Store the secret in the client's password vault; it is entered once in Settings.

**Optional — Azure spend:** in the Azure portal, open each subscription that Copilot pay-as-you-go
billing policies charge to → **Access control (IAM)** → add **Cost Management Reader** for the app
registration's service principal.

## Step 2 — Create the security groups

Create the admin, organisation-view and (optionally) report-access groups described in
[Prerequisites](03-prerequisites.md#entra-security-groups) and note their object ids.

## Step 3 — Deploy the model

In Azure AI Foundry (or Azure OpenAI), deploy the chosen chat model. Note the **endpoint**, the
**deployment name** and an **API key**.

## Step 4 — Deploy the application

### Option A — the release package (recommended)

Follow the Installation Guide: `sudo ./install.sh` on a Linux server, or `CopilotInsights.cmd`
option 1 (Docker) or 2 (Azure) on Windows.

### Option B — `azd` from source (developers)

```powershell
azd env set POSTGRES_ADMIN_PASSWORD "<strong-password>"
azd env set FERNET_KEY "<fernet-key>"
azd env set SECRET_KEY "<64+ random characters>"
azd env set ADMIN_PASSWORD "<admin-password>"
azd up
```

### Option C — Docker Compose from source (developers)

This source route requires host Python 3, Docker Engine and Docker Compose. The packaged Linux installer does not require host Python.

```powershell
Copy-Item .env.example .env
python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
# Put that value in FERNET_KEY; set SECRET_KEY, ADMIN_PASSWORD and POSTGRES_PASSWORD
docker compose up -d
```

This development stack serves plain HTTP on port 8005 and publishes the database on
`127.0.0.1:5437` (this machine only); compose refuses to start without `POSTGRES_PASSWORD`. The
package's Docker bundle (`install/docker`) publishes only a loopback API backend by default, no
published database or proxy. The implementer supplies HTTPS and certificates.

### Production hardening (recommended before go-live)

See the [Security assessment](06-security-assessment.md): verify the exact install and scan evidence; source controls do not prove a secure deployment.

## Step 5 — First sign-in and Settings

Sign in with `admin` and the admin password, open **Settings**, and work down the page.

| Section | Setting | Notes |
|---|---|---|
| Microsoft Graph | Tenant ID, Client ID, Client secret | **Test connection** reports licensed users, Copilot SKUs and any missing permission |
| Microsoft Graph | Copilot SKU ids | Detected; override only if the tenant uses unusual SKUs |
| Schedule | Collection interval | 1–24 hours; daily is the default, hourly for faster coaching |
| How your organisation works | Time zone, working hours and days | Drive schedule recognition and off-hours findings |
| Prompts-only boundary | Working/waiting duration | Unavailable; prompt-to-prompt gaps are not task duration |
| How your organisation works | Test activity phrases | Tasks containing these are marked test and excluded from analysis |
| How your organisation works | Opportunity minimum people | Default 3 |
| Azure OpenAI | Endpoint, deployment, key | **Test Azure OpenAI** shows the result beside the button |
| Azure OpenAI | What gets analysed: everything or a sample per person per week; backfill analysis-days | Defaults reproduce today's behaviour (everything, no cost ceiling); changing them doesn't re-analyse or clear anything already analysed |
| Azure cost and credits | Subscription ids, resource groups, meter-category words, re-read window, price per credit, currency | Comma-separated lists; **Test Azure cost** shows what it can read |
| Sign-in and access | Copy the redirect URI to the app registration; set the report-access, executive-view, organisation-view, prompt-reader and admin groups by **object ID** (names are refused) | See [Permissions](05-permissions-and-access.md) |
| Branding | Organisation name, colour, logos | Optional |

## Step 6 — Load data

1. **Run now** — collects the last day and runs audit enrichment, derivation and analysis.
2. **Historical backfill** — default 30 days to collect (up to the interaction history Microsoft
   retains), resumable, audit enrichment covers up to 180 days; a second field analyses only the
   most recent part of that span, defaulting to the saved backfill analysis-days setting (blank
   means all of it).
3. **Run analysis** — starts analysis immediately rather than after the next collection.

Check **Run history** for each job's result.

## Step 7 — Validate

Use the [acceptance checklist](14-acceptance-and-handover.md). At minimum: task counts on Overview
match a spot check of a known user's Cowork history; a known schedule is recognised; a signed-in
non-admin sees only *Your coaching*; a member of the organisation-view group sees organisation
pages.

## Configuration reference — environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | Compose: built from `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | SQLAlchemy URL (`postgresql+psycopg://…?sslmode=require` in Azure) |
| `SECRET_KEY` | `dev-insecure-change-me` (development only) | Signs dashboard session tokens and the sign-in state cookie (HS256). **Required** when `APP_ENV=production` — the app refuses to start with the placeholder or fewer than 32 characters; use 64+ random characters |
| `FERNET_KEY` | — (required) | Encrypts the two secrets entered in Settings — the client secret and the Azure OpenAI key — before they are stored in `app_config`. Generate with `Fernet.generate_key()`; in production the app refuses to start with fewer than 32 characters |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 720 | Session lifetime |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | unset (`.env.example` ships `admin` / blank) | Break-glass admin, created only when no app users exist and both are set. The placeholder `change-me` is refused in production |
| `APP_ENV` | `development` | Set `production` |
| `LOG_LEVEL` | `INFO` | |
| `PUBLIC_BASE_URL` | blank | Required HTTPS public origin for the packaged Docker installer. The Azure template sets it to the API container app's default `https://` address; change it if you add a custom domain. It decides the Entra redirect URI shown in Settings. When blank, the address is inferred from the proxy's forwarded headers |
| `API_BIND_ADDRESS` / `API_PORT` | `127.0.0.1` / `8005` | Packaged Docker private HTTP backend. A remote proxy needs an explicit private IPv4 bind and proxy-only firewall rules. |
| `TRUSTED_PROXY_HOPS` | 1 | Proxies in front of the API that append to `X-Forwarded-For` (Container Apps ingress or one implementer-managed proxy: 1). Set 0 if the API is exposed directly. Sign-in throttling uses the address this many entries from the right |
| `AOAI_ALLOWED_HOST_SUFFIXES` | blank | Extra hostnames (comma-separated) accepted for the Azure OpenAI endpoint, e.g. an API-management gateway or an OpenAI-compatible router. Azure hostnames are always accepted; anything else is rejected. A listed host keeps the path typed into Settings, so a router serving `/v1` is entered as `https://<host>/v1` |
| `INGEST_CONCURRENCY` | 15 | Users collected in parallel |
| `DEFAULT_BACKFILL_DAYS` | 30 | Backfill default |
| `ANALYSIS_CONCURRENCY` | 4 | Concurrent model calls |
| `ANALYSIS_MAX_TASKS` | 300 | Most tasks analysed per run; the rest follow next run |
| `API_IMAGE` / `WORKER_IMAGE` / `API_PORT` / `DB_PORT` | images built locally / 8005 / 5437 (database bound to 127.0.0.1) | Compose only |
