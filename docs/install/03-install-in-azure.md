# 3 Install in Azure

> **0.x public preview (0.1.1):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.1` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

**Who:** the installer, with an Azure administrator who can sign in. Use a Windows PC. Nothing needs
installing first: the setup menu downloads the Azure tools it needs (about 100 MB, once).

## The Azure role you need

The installer gives the app's own managed identity read access to its key vault and registry. That
is a **role assignment**, and **Contributor alone can't create one**. The person who signs in
needs, on the subscription or on the resource group:

| Option | Roles |
|---|---|
| A | **Owner** |
| B | **Contributor** plus **Role Based Access Control Administrator** (it can be limited to assigning *Key Vault Secrets User* and *AcrPull*) |
| C | **Contributor** plus **User Access Administrator** |

If the roles come through Privileged Identity Management, **activate them before you start**. The
installer checks this before it creates anything, and says so if the role is missing. With
Contributor only, Azure stops part way through with an *AuthorizationFailed* error on
`Microsoft.Authorization/roleAssignments/write`.

If your organisation creates resource groups for you, ask for the resource group first and the
role on that resource group; set its name in the settings file (below) or type it when asked.

## What gets created

Everything is created in one **resource group** (default name `rg-copilot-insights`), so it is easy
to find, cost and remove:

| Resource | Purpose |
|---|---|
| Container Apps (two) | Run the dashboard and the background collection |
| Azure Database for PostgreSQL | Stores the data. It has **no public access**: only Copilot Insights can reach it, over a private network |
| Key Vault | Holds the passwords and keys. They are created on your PC and stored only here |
| Container Registry | A private copy of the software from the package |
| Virtual network, private DNS | Keep the database private |
| Log Analytics | Logs for troubleshooting |

Indicative running cost: about **US$100-150 a month** for a small organisation (Implementation
Pack, section 10).

## Steps

1. **Open the extracted package folder** and double-click **CopilotInsights.cmd**. If Windows asks,
   choose **Run**.
2. Type **2** (*Install or update in Azure*) and press **Enter**.
3. **Sign in.** A Microsoft sign-in window opens. The Azure administrator signs in with their work
   account.
4. **Answer the questions.** Press **Enter** to accept each suggestion.

   | Question | What to answer |
   |---|---|
   | Which Azure subscription? | Only asked if you have more than one and the settings file doesn't name one. Type its number. |
   | Resource group name | Press **Enter** (`rg-copilot-insights`). |
   | Azure region | Press **Enter** for Australia East, or type the region your organisation uses (for example `uksouth`). Keep it in your country where possible. |

5. **Wait.** Creating the database and network takes **10-20 minutes**, then copying the software
   and starting it about 5 more. The window shows each step. Don't close it.
6. **Save the administrator password** shown at the end in your password manager, then press
   **Enter**. Your browser opens the dashboard, at an address ending in `azurecontainerapps.io`.
7. Go to **section 4, Connect to Microsoft 365**.

## Your organisation's names, network and IP restrictions

To use your own naming standard, network ranges or IP restrictions, set them **before** the first
install: copy **CopilotInsights.settings.example.json** (in the package folder) to
**CopilotInsights.settings.json** in the same folder, change what you need, and delete the rest.
Setup reads it automatically, skips the questions it answers, and keeps a copy in
%LOCALAPPDATA%\CopilotInsights, so the next package uses the same settings without the file.

| Setting | What it does |
|---|---|
| `azure.subscriptionId`, `region`, `resourceGroup` | Where to install; the questions are skipped |
| `azure.resourceNames` | A full name for each resource (`keyVault` 3-24 characters; `registry` 5-50 letters and digits, no hyphens). Blank keeps the generated name |
| `azure.namePrefix` | Prefix for generated names (up to 12 characters) |
| `azure.network` | Virtual network range and the two subnets. The apps subnet must be `/27` or larger, the database subnet `/28` or larger, and both inside the network range. Choose ranges that don't overlap networks you peer with |
| `azure.allowedIpRanges` | Public IP ranges (CIDR) allowed to open the dashboard. Empty allows any address |
| `azure.tags` | Extra tags on the resource group and every resource |
| `m365.appRegistrationName`, `m365.groups` | Names of the app registration and the three security groups (section 4) |
| `billing.subscriptionIds` | The subscriptions Copilot pay-as-you-go bills to (section 6) |

Names and network ranges apply when Copilot Insights is **first** installed. Updating only replaces
the software, so it keeps whatever is already there.

## Optional: restrict who can open it later

By default the dashboard can be opened from anywhere, protected by sign-in. To allow only your
organisation's networks, your Azure administrator can add IP restrictions to the `cowork-api-...`
container app (**Networking > Ingress > IP restrictions**). For a new install, use `azure.allowedIpRanges` in the settings file.
