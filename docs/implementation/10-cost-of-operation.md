# 10 Cost of operation

All figures are **indicative US-dollar list prices** at the time of writing, for budgeting only.
Australia East and other regions are typically 10–20% higher. Confirm with the Azure pricing
calculator and the client's agreement pricing before committing a budget.

The solution itself consumes **no Copilot Credits**; the credits it reports are those Cowork uses.

## Cost drivers

| Driver | What it depends on |
|---|---|
| Container Apps | Two always-on containers (min one replica each) |
| PostgreSQL | Compute tier and storage |
| Log Analytics | Log volume (small) |
| Azure OpenAI | Number of tasks analysed — typed tasks plus one run per schedule |
| Container registry, Key Vault | Small fixed amounts |

Microsoft Graph calls used by the solution are not, at the time of writing, on Microsoft's
metered-API list; confirm before go-live.

## Model (Azure OpenAI) usage

No current prompts-only token cost has been measured for this preview. Earlier
budgets based on Copilot answers are not applicable because answers are not retained
or sent to the analysis deployment.

Budget from the model deployment's current input/output prices and actual request
usage. Eligible conversations can incur Brief and governance calls, independent
per-prompt frustration/correction calls, catalogue/opportunity calls and on-demand
suggested-prompt calls. Split governance adds another call. Sampling, lookback,
retries, cached input fingerprints and deployment/prompt changes affect volume.
Scheduled runs are classified rather than Brief-scored. There is no in-app spending
ceiling: use provider quotas and budgets, and confirm billing before enabling a model.
No live paid model calls are required to install or evaluate the fictional demo.

## Hosting

| Item | Small (≤ 100 users) | Medium (100–1,000) | Large (1,000–10,000) |
|---|---|---|---|
| Container Apps — api | 0.5 vCPU / 1 GiB ≈ US$35 | 1 vCPU / 2 GiB ≈ US$75 | 2 vCPU / 4 GiB ≈ US$150 |
| Container Apps — worker | 0.5 vCPU / 1 GiB ≈ US$35 | 0.5 vCPU / 1 GiB ≈ US$35 | 1 vCPU / 2 GiB ≈ US$75 |
| PostgreSQL flexible server | B1ms + 32 GB ≈ US$16 | D2ds + 64 GB ≈ US$150 | D4ds + 128 GB ≈ US$300 |
| Log Analytics | ≈ US$3 | ≈ US$10 | ≈ US$25 |
| Container registry (Basic) + Key Vault | ≈ US$6 | ≈ US$6 | ≈ US$6 |
| **Hosting total / month** | **≈ US$95** | **≈ US$275** | **≈ US$555** |

Container Apps figures use always-on active pricing less the monthly free grant; the API container
idles cheaper when not in use, so actuals are usually lower. Adding private networking (VNet
integration, private endpoints, a front door/WAF) adds roughly US$20–350 per month depending on the
services chosen.

## Historical hosting examples, not a current tenant budget

The hosting table above is illustrative, not a quotation or tested user-count capacity.
It excludes the unmeasured current model workload. Confirm regional pricing, storage,
backup, network egress and the selected deployment with your provider. Large-tenant
report-speed qualification remains incomplete; no cost-per-user capacity is promised.

## People cost (ongoing)

| Activity | Effort |
|---|---|
| Reviewing Run history and findings | 30 minutes a week |
| Secret rotation | 30 minutes a year |
| Image updates | 1–2 hours per release |
| Reviewing opportunities and recording decisions | As the CoE chooses |

## Ways to reduce cost

The app has no spending ceiling of its own; these are the direct levers.

- Use a small model; analysis quality on this task is good with mini-class models.
- Keep collection daily rather than hourly.
- Narrow **What gets analysed** in Settings to a sample rather than everything, or limit a
  backfill's analysis to its most recent days — unlike `ANALYSIS_MAX_TASKS`, which only paces how
  many tasks one run sends, these change how many are ever sent.
- Use the Burstable PostgreSQL tier until the database exceeds a few GB.

## Security improvements

The go-live baseline in the [Security assessment](06-security-assessment.md) adds little cost
(Key Vault, private DNS and IP restrictions). The optional target architecture adds roughly
US$350–1,300 a month — mainly Front Door Premium with WAF and Azure Firewall (or a cheaper NAT
gateway) — plus about US$7 per private endpoint and Defender for Cloud plans per resource.
