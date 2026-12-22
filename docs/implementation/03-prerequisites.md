# 03 Prerequisites and requirements

## Summary checklist

| # | Requirement | Owner | Required? |
|---|---|---|---|
| 1 | Microsoft Copilot licences with Copilot Cowork enabled for the people in scope | M365 admin | Required |
| 2 | Purview **audit (Standard)** enabled for the tenant | Compliance admin | Required for tools, models, files and approvals |
| 3 | Entra **app registration** with eight Graph application permissions, admin-consented, and a client secret | Global Administrator (or Privileged Role Administrator + Application Administrator) | Required |
| 4 | Azure subscription and resource group for hosting | Azure owner | Required (or an existing Docker/Kubernetes host) |
| 5 | Azure OpenAI / AI Foundry **model deployment** with an API key | Azure AI owner | Required for analysis, coaching, catalogue, opportunities and suggested prompts |
| 6 | Entra **security groups**: admin, organisation view, report access | Identity admin | Strongly recommended |
| 7 | **Cost Management Reader** on the subscriptions Copilot pay-as-you-go bills to | Azure owner | Optional (Azure spend) |
| 8 | Implementer-managed HTTPS reverse proxy, DNS name and trusted TLS certificate for Docker | Network | Required for Docker sign-in |
| 9 | Privacy and works-council approval (see [Privacy](07-privacy-and-data.md)) | Privacy / HR | Required before go-live |

## Microsoft 365

- **Licences.** Collection iterates users holding a Microsoft Copilot licence. The licence SKU
  ids are detected by **Test connection** and can be overridden in Settings (`copilot_sku_ids`).
- **Cowork availability.** Cowork must be available to the people being reported on (Frontier /
  targeted release where applicable).
- **Audit.** Purview Audit (Standard) keeps `CopilotInteraction` records for 180 days. Audit
  (Premium) extends retention but is not required.

## Entra ID app registration

One registration serves data collection, Azure cost reading and dashboard sign-in.

| Setting | Value |
|---|---|
| Supported account types | Single tenant |
| Graph **application** permissions (admin consent) | `AiEnterpriseInteraction.Read.All`, `AuditLogsQuery.Read.All`, `Directory.Read.All`, `CopilotCostManagement.Read.All`, `CopilotCostManagement-Reports.Read.All`, `CopilotCostManagement-Policy.Read.All`, `CopilotCostManagement-Assignment.Read.All`, `GroupMember.Read.All` |
| Credential | Client secret (12 months recommended; see rotation in the [runbook](11-operations-runbook.md)) |
| Authentication → Web redirect URI | `https://<dashboard host>/auth/oidc/callback` (shown in Settings) — only for sign-in |
| Token configuration → groups claim | Recommended when the report-access group is used |
| Azure role (optional) | **Cost Management Reader** on each Copilot billing subscription |

Why each permission is needed is in [Permissions and access](05-permissions-and-access.md). A
PowerShell script that creates the registration is in [Installation](04-installation.md).

## Entra security groups

| Group (suggested name) | Purpose | Members |
|---|---|---|
| `SG-CopilotInsights-Admins` | Administers the app (Settings, imports, backfill, run history, merge use cases, record decisions). Sees no reporting data | **Dedicated admin accounts** of the platform owners, 2–4 people — not their everyday accounts |
| `SG-CopilotInsights-ExecView` (optional) | Sees the executive pages: totals and trends with nobody named | Senior leaders, sponsors |
| `SG-CopilotInsights-OrgView` | Sees organisation-wide pages, including everyone's tasks | AI/adoption leads, CoE |
| `SG-CopilotInsights-Access` (optional) | Who may open the dashboard at all | Everyone who should see *Your coaching* — usually the Copilot-licensed population |

The names are suggestions for creating the groups. **Settings → Who can see what** takes each
group's **object ID**, not its name, so note the object ID of each one (Entra admin centre →
**Groups** → the group → **Overview** → **Object ID**).

Without an organisation-view group nobody sees the organisation pages. Without an admin group
nobody is an administrator through sign-in (the local break-glass account still is).

Administering grants no reporting data: an admin account sees only the Administration pages unless
it is also in the organisation-view group. Anyone who can manage these groups in Entra (for example
a User or Groups Administrator) can add themselves to them, so restrict and review who can change
them — see [Permissions and access](05-permissions-and-access.md).

## Azure

| Resource | Default (template) | Notes |
|---|---|---|
| Resource group | New or existing | One per environment |
| Container Apps environment | Consumption | Log Analytics workspace (30-day retention) |
| `api` container app | 0.5 vCPU / 1 GiB, 1–3 replicas, external HTTPS ingress | Serves dashboard and API |
| `worker` container app | 0.5 vCPU / 1 GiB, 1 replica, no ingress | Scheduled collection |
| PostgreSQL flexible server | Burstable B1ms, PostgreSQL 16, 32 GB, 14-day backups, private access only | Size up per [sizing](02-solution-architecture.md#sizing) |
| Virtual network and private DNS zone | 10.40.0.0/16: `apps` /23 and `database` /24 subnets | Change the address space in the template if it overlaps a network you peer with |
| Key Vault | Standard, RBAC only, 7-day soft delete | Holds the database URL, `FERNET_KEY`, `SECRET_KEY` and the first admin password |
| Container registry | Basic, private | The installer copies the images from the package into it |
| User-assigned managed identity | | Reads Key Vault secrets and pulls images |

**Region:** choose the region that meets the client's data-residency requirement; the Azure OpenAI
deployment should be in the same geography.

**Resource providers:** `Microsoft.App`, `Microsoft.ContainerRegistry`, `Microsoft.DBforPostgreSQL`,
`Microsoft.KeyVault`, `Microsoft.ManagedIdentity`, `Microsoft.Network` and
`Microsoft.OperationalInsights` (and `Microsoft.CognitiveServices` for Azure OpenAI). The installer
registers any that aren't.

## Azure OpenAI / AI Foundry

| Item | Requirement |
|---|---|
| Model | A chat model supporting **Structured Outputs** (JSON schema). Default deployment name `gpt-5.4-mini`; any GPT-4.1-mini-class or better model works |
| Deployment type | Standard or Data Zone Standard in the client's geography; Global Standard only if residency allows |
| Throughput | 30–50k tokens per minute is ample for up to ~1,000 users; analysis runs at 4 concurrent calls (`ANALYSIS_CONCURRENCY`) |
| Endpoint and key | Entered in Settings; the key is encrypted at rest. Endpoint form `https://<resource>.openai.azure.com` or the Foundry project's endpoint. It must be https on an Azure hostname (`.openai.azure.com`, `.cognitiveservices.azure.com` or `.services.ai.azure.com`); a gateway in front of the model must be listed in `AOAI_ALLOWED_HOST_SUFFIXES`. A gateway listed there keeps whatever path you type after the hostname, so an OpenAI-compatible router that serves `/v1` is entered as `https://<host>/v1`; an Azure hostname always gets `/openai/v1` added for you |
| Content filtering | Default filters are fine; briefs are business text |
| Network | If the resource is private, the container apps need VNet integration and private DNS |

## Network and egress

The containers make outbound HTTPS calls to:

| Destination | Purpose |
|---|---|
| `login.microsoftonline.com` | Tokens and sign-in |
| `graph.microsoft.com` | Interaction history, audit queries, directory, licences |
| `management.azure.com` | Cost Management (optional) |
| `<resource>.openai.azure.com` / Foundry endpoint | Analysis |
| Container registry | Image pulls |

Inbound: HTTPS through Azure ingress or the implementer-managed Docker reverse proxy only. Docker API publication defaults to loopback on port 8005; restrict any explicitly selected private bind address to the proxy. The worker and packaged database have no host ingress.

## People and time

| Role | Effort (indicative) |
|---|---|
| Implementer | 2–3 days: deploy, configure, first backfill, validate |
| Identity admin | 1–2 hours: app registration, consent, groups |
| Azure owner | 1–2 hours: subscription, roles, model deployment |
| Privacy / HR | Lead time for approval and employee communication — often the critical path |
