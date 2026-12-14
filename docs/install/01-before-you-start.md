# 1 Before you start

> **0.x public preview (0.1.3):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.3` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

This guide installs **Microsoft Copilot Insights** and connects it to your Microsoft 365
tenant. Follow the sections in order. Each step says **who** should do it, because some steps need
a particular administrator.

## What you are installing

Copilot Insights is a website your organisation runs itself. It reads how licensed people use Microsoft
Copilot, then shows each person coaching on how to brief Copilot better, and shows a small
group of people organisation-wide reporting. Stored data stays on your chosen host; eligible user prompts and permitted metadata are sent to the model deployment configured in Settings. Review that deployment and its processing region before enabling analysis.

## Choose where it will run

| Option | Choose this when | You need |
|---|---|---|
| **A Linux server with Docker** (recommended for on-premises) | You have a server, or a virtual machine, in your own network | A 64-bit Linux server (Ubuntu 22.04 or 24.04 is ideal) with 2 processors, 4 GB of memory and 40 GB of free disk. **A large organisation needs more of both — see below** |
| **Azure** | You want Microsoft to run the servers | An Azure subscription where you can create resources |
| A Windows PC with Docker Desktop | Trying it out, or a small pilot | Windows 10 or 11, Docker Desktop or Rancher Desktop |

Moving between hosts or deployment routes needs a separately tested migration and recovery
procedure; this preview does not qualify those moves or cross-version upgrades.

## How much disk space it will need

The prompts-only build stores user prompts, directory details and permitted audit metadata,
not Copilot answers. Upgrading an existing installation also needs the separately approved
[response cleanup](../implementation/prompts-only-cleanup.md); installing code alone does not
erase existing copies.

**The sizing figures below are historical response-inclusive measurements**, retained as a
conservative planning baseline, not a new measurement of prompts-only storage. The exact
post-cleanup storage requirement has not been measured. The earlier baseline was about
150 MB per 1,000 people per month of history; see `docs/scale-results.md`.

| People reported on | Keeping 12 months | Keeping 24 months |
|---|---|---|
| 1,000 | about 2 GB | about 4 GB |
| 5,000 | about 9 GB | about 17 GB |
| 10,000 | about 17 GB | about 34 GB |
| 25,000 | about 42 GB | about 85 GB |

Add about 5 GB for the software itself, and leave the usual headroom your IT team would leave on
any server. Post-cleanup capacity and large-tenant performance are not qualified. Measure your own database growth and keep backup/build headroom; do not treat this historical table as a supported tenant-size limit.

Two things to know before you plan around these numbers:

- **The figure assumes people use Copilot about as much as an average organisation does.** It comes
  from a modelled tenant of 25,000 people, not from your own. An organisation where Copilot is used
  heavily every day will use more; a pilot where a few dozen people use it occasionally will use far
  less than the table suggests, because most of that space is conversation text.
- **Disk can be added later.** Nothing in the install assumes a final size, and section 8 says how
  to see how much is actually being used once real data is in.

### Memory, for a large organisation

The following guidance comes from earlier response-inclusive builds. It is conservative
provisioning guidance, not a fresh benchmark of the prompts-only correction.

The current prompts-only large-tenant test retained the expected prompts but failed report-speed targets. No universal supported user-count or memory cutoff has been measured. This preview is for bounded pilots; see [scale results](../scale-results.md).

## Who needs to be involved

| Who | What they do | When | Time |
|---|---|---|---|
| **The installer** (you) | Runs the installer and follows this guide | Throughout | 1-2 hours, plus waiting |
| **A Microsoft 365 Global Administrator** | Signs in once so Copilot Insights can read Copilot activity (section 4) | After installing | 15 minutes |
| **An Azure administrator** (Owner, or Contributor plus Role Based Access Control Administrator, on the subscription or resource group) | Signs in to create the Azure resources (sections 3, 5 and 6). Contributor alone is not enough: see section 3 | During install | 30 minutes |
| **Your IT team** | Prepares the server or subscription and the network (checklist below) | Before you start | Varies |
| **Your privacy and HR contacts** | Approve the use of the data and tell staff (Implementation Pack, section 07) | Before go-live | Varies |

## Checklist for your IT team

Send this list to your IT team before you start. Tick each item when it is done.

| # | Item | Needed for | Done |
|---|---|---|---|
| 1 | **Microsoft Copilot licences** assigned, and Copilot Cowork available, to the people to report on | Everything | ☐ |
| 2 | **Microsoft Purview auditing** is turned on for the tenant (it is on by default) | Tools, models and approvals | ☐ |
| 3 | A **Global Administrator** is available for 15 minutes | Section 4 | ☐ |
| 4 | **Either** a Linux server with Docker Engine installed (or permission for the installer to install it), with a private API endpoint and an implementer-managed HTTPS reverse proxy | Section 2 | ☐ |
| 5 | **Or** an Azure subscription (or resource group), and an account with **Owner**, or **Contributor plus Role Based Access Control Administrator**, on it. Contributor alone can't finish the install | Section 3 | ☐ |
| 5b | Optional: someone who can assign **Cost Management Reader** on the subscription(s) Copilot pay-as-you-go bills to | Section 6 | ☐ |
| 6 | An **Azure subscription for Azure OpenAI** (it can be the same one), with Azure OpenAI available | Section 5 | ☐ |
| 7 | A **DNS name** for the HTTPS reverse proxy (for example `insights.strantheavy.example`) | Section 2 (required before sign-in) | ☐ |
| 8 | A trusted **certificate** for that name, installed and managed on your reverse proxy | Section 2 (required before sign-in) | ☐ |
| 9 | The server can reach these addresses on port 443: `login.microsoftonline.com`, `graph.microsoft.com`, `management.azure.com`, your Azure OpenAI address (`*.openai.azure.com`) | Collecting data | ☐ |
| 10 | The computer you install from can reach `aka.ms` and `*.azure.com` (Azure option only) | Section 3 | ☐ |
| 11 | People can reach the HTTPS reverse proxy; only that proxy can reach the private API port | Using it | ☐ |

Items 7 and 8 are prerequisites. The application no longer supplies a reverse proxy
or creates certificates. See section 2 for the private backend connection and
migration from the older published package.

## What is in the package

| Item | What it is |
|---|---|
| `CopilotInsights.cmd` | The setup menu for Windows. Double-click it. |
| `install.sh` | The installer for Linux servers. |
| `docs` | This guide, and the Implementation Pack (architecture, security, privacy, costs). |
| `images` | The software itself (container images). |
| `security` | A list of every component in the software and a vulnerability scan, for your security team. |
| `source` | The bounded current-source snapshot for review, without `docs/video` or Git metadata/history. |
| `SHA256SUMS.txt` | Checksums. The installer uses them to check nothing has been damaged or changed. |

**Extract the whole zip file before you start**: right-click it, choose **Extract All**, then open
the extracted folder. Running files from inside the zip does not work.
