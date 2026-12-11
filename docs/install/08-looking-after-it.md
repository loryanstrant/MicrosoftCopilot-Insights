# 8 Looking after it

> **0.x public preview (0.1.1):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.1` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

## Everyday tasks

| Task | Linux server | Windows PC | Azure |
|---|---|---|---|
| Check it is running | `sudo /opt/copilot-insights/copilot-insights status` | Double-click **Copilot Insights status** in `C:\CopilotInsights` | Azure portal, then the resource group, then `cowork-api-...` (Overview) |
| Stop | `sudo /opt/copilot-insights/copilot-insights stop` | **Stop Copilot Insights** | Container app, then **Stop** |
| Start | `sudo /opt/copilot-insights/copilot-insights start` | **Start Copilot Insights** | Container app, then **Start** |
| Back up | `sudo /opt/copilot-insights/copilot-insights backup` (saved in `backups`) | **Back up Copilot Insights** (saved in `backups`) | Automatic: Azure keeps 14 days of database backups |
| See recent errors | `sudo /opt/copilot-insights/copilot-insights logs` | **Run history** in the dashboard | **Run history** in the dashboard |
| See how much space the data is using | `sudo /opt/copilot-insights/copilot-insights size` | In `C:\CopilotInsights`, run `docker compose exec db psql -U cowork -d copilotinsights -tAc "SELECT pg_size_pretty(pg_database_size(current_database()))"` | Azure portal, then the database resource, then **Overview** |

On Docker, Copilot Insights starts again by itself when the server restarts. Back up regularly (for
example weekly with a scheduled task) and copy the backups somewhere safe: they contain everything
collected.

## Watch the disk

The earlier 150 MB per 1,000 people/month figure included responses and is not a measured prompts-only growth rate. Check actual size and free space regularly. The large-tenant report-speed gate has not passed.

## Install an update

Before changing an installation, back up the database and matching configuration/keys as
explained below. On an isolated copy, extract the intended package and run the installer again
as for the first installation (`sudo bash ./install.sh`, or **CopilotInsights.cmd** option **1**
or **2**, with Windows/Azure still unverified). The installer is intended to find the existing
installation and retain data and settings; verify prompt/score totals, settings and credential
decryption rather than assuming preservation.

A successful same-version reinstall/update checks that exact candidate only. It does not qualify
cross-version migrations or rollback. Test the exact old-to-new version pair and recovery on an
isolated copy before any cross-version pilot update; this preview makes no cross-version
qualification claim. Keep the pre-update database, configuration and old images together.

## Renew the client secret (every 12 months)

Run **CopilotInsights.cmd** option **3** again as a Global Administrator, before the date shown when
it was created. It adds a new secret and keeps everything else.

## Replace the certificate (Docker)

When your IT team supplies a certificate (a `.crt` and a `.key` file for the dashboard's address):

1. Copy them into the `certificates` folder of the installation (`/opt/copilot-insights/certificates`
   or `C:\CopilotInsights\certificates`), named `certificate.crt` and `certificate.key`.
2. Open the file `Caddyfile` in that folder, and change the line `tls internal` to:

   ```text
   tls /certificates/certificate.crt /certificates/certificate.key
   ```

3. Start Copilot Insights again (**Stop**, then **Start**).

The browser warning goes away. If the address itself changes, run the installer's uninstall
(keeping the data) and install again with the new address, then run section 4 again.

## Uninstall

| Where | How |
|---|---|
| Linux server | `sudo bash ./install.sh uninstall` |
| Windows PC or Azure | **CopilotInsights.cmd**, option **6** |

Uninstalling asks whether to keep the data. In Azure it deletes the whole resource group. Also
delete the app registration and the role groups in the Microsoft Entra admin centre if you no longer
need them.

## Recover a Docker installation

A database dump alone is not a complete backup. Keep the matching `.env` (including `FERNET_KEY`, `SECRET_KEY` and database password), `compose.yaml`, `Caddyfile`, certificate/key files and release manifest in encrypted, access-controlled backup storage. Never commit or email these files. Losing `FERNET_KEY` prevents decryption of saved Graph/model credentials.

1. Prefer a separate Docker host with no tenant or model access. If sharing a daemon, use a new empty recovery directory and the unique project name `copilot-recovery-check` for **every** command below. The Compose file fixes a default project name, so copying to another folder alone is not isolation. Keep the original installation untouched.
2. Restore the configuration and the matching package/image versions. Start **db only** (`docker compose -p copilot-recovery-check up -d db`); leave API and worker stopped.
3. Confirm `docker compose -p copilot-recovery-check ps` shows the recovery database and inspect its named volume: it must not be the original installation's volume. Stop if the destination is uncertain. Restore the dump: `docker compose -p copilot-recovery-check exec -T db pg_restore --exit-on-error --clean --if-exists --no-owner -U cowork -d copilotinsights < backups/<backup>.dump`. This replaces data in the selected database: confirm the isolated destination first.
4. Verify schema, prompt/score totals, settings and credential decryption on the isolated copy before reconnecting any tenant or model. Start the API before the worker. Confirm the served dashboard and access restrictions, not just health.
5. Roll back a failed upgrade using the matching pre-upgrade database backup, configuration and old images. Do not assume an older image can run a newer migrated schema. Obtain downtime/deletion approval before applying a tested recovery to a live installation.

A pre-cleanup backup may restore old Copilot responses. Apply the documented, separately approved prompts-only cleanup before that copy returns to reporting. Automatic retention and complete erasure are not implemented.
