# Deploying Microsoft Copilot Insights

Start here, then follow the Installation Guide in order. Every page is written for the person
installing it, not for a developer.

## Pick where it runs

| | Install on a server with Docker | Install in Azure |
|---|---|---|
| You need | A Linux or Windows server with Docker | An Azure subscription and an administrator account on it |
| What you get | Two containers and a PostgreSQL database on that one machine | A private PostgreSQL flexible server, two Container Apps, a Key Vault and a virtual network, in one resource group |
| Reached at | Your own reverse proxy's trusted HTTPS address | The HTTPS address the deployment prints |
| Follow | [2 Install on a server with Docker](install/02-install-with-docker.md) | [3 Install in Azure](install/03-install-in-azure.md) |

**0.x public preview (0.1.1):** the approved scope is Docker-first, bounded Linux/amd64 pilots. The planned tag is `v0.1.1`, a prerelease, not stable; this guide does not establish published availability. Windows/Azure installation and the one-click Azure route remain unverified. Cross-version upgrades and large-tenant performance are not qualified. Public distribution includes a current-source snapshot, Docker ZIP and separately approved GHCR delivery of the same versioned images, without video or private Git history. See [container image delivery](../release/ghcr.md) for package links and pull commands. Stored data stays on your chosen host; analysis sends eligible prompts and metadata to the configured model deployment. Packaged Docker installation needs no host Python; the README's source quickstart needs host Python 3 and Docker Compose.

## The Installation Guide, in order

1. [Before you start](install/01-before-you-start.md) — licences, permissions and the decisions
   to make first.
2. [Install on a server with Docker](install/02-install-with-docker.md) — *or* —
3. [Install in Azure](install/03-install-in-azure.md)
4. [Connect to Microsoft 365](install/04-connect-microsoft-365.md) — the app registration, its
   permissions, and the client secret.
5. [Connect Azure OpenAI](install/05-connect-azure-openai.md) — the model deployment that scores
   briefs and prompts.
6. [Give access to Azure billing](install/06-give-access-to-azure-billing.md) — optional, and only
   needed for Azure spend figures.
7. [First sign-in and checks](install/07-first-sign-in.md) — what to look at to know it is working.
8. [Looking after it](install/08-looking-after-it.md) — backups, updates, logs.
9. [If something goes wrong](install/09-troubleshooting.md).

## Behind the installer

- The Azure template is [`infra/main.bicep`](../infra/main.bicep), which calls
  [`infra/resources.bicep`](../infra/resources.bicep). `azd up` deploys it directly.
- The source evaluation stack is [`docker-compose.yml`](../docker-compose.yml), configured from `.env` — see
  [`.env.example`](../.env.example) for what each setting does.
- What the deployment needs from Microsoft 365, and why, is in
  [docs/implementation/03-prerequisites.md](implementation/03-prerequisites.md).
- What is stored, what is sent to a language model, and what the product must never be used for is
  in [docs/implementation/07-privacy-and-data.md](implementation/07-privacy-and-data.md).

For packaged Docker installs use `install/docker/compose.yaml`, which publishes only the API on `127.0.0.1:8005` by default, with no database port. Supply your own HTTPS reverse proxy, certificates and restricted backend routing; see section 2. Do not substitute the plain-HTTP source evaluation stack for this layout. Release preparation and its known limitations are documented in [release/README.md](../release/README.md).
