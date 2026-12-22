# 2 Install on a server with Docker

> **0.x public preview (0.1.4):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.4` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

The packaged Docker installer needs no host Python. The source quickstart in the README is a
separate evaluation route and needs host Python 3, Docker Engine and Docker Compose.

Follow **2A** for a Linux server (recommended) or **2B** for a Windows PC. Skip this section if you
are installing in Azure (section 3).

The same versioned images also have an approved [GHCR delivery route](../../release/ghcr.md).
The packaged installer remains the recommended route; pulling images alone does not set up
settings or backups. HTTPS is supplied by your own reverse proxy, not this installer.

## 2A Linux server

**Who:** the installer, with someone who can sign in to the server as an administrator (`sudo`).

1. **Copy the package to the server.** Copy the zip file to the server (your IT team can help, for
   example with WinSCP), then on the server run:

   ```bash
   unzip CopilotInsights-0.1.4.zip
   cd CopilotInsights-0.1.4
   ```

2. **Start the installer:**

   ```bash
   sudo bash ./install.sh
   ```

3. **Answer the questions.** Press **Enter** to accept the suggestion shown in square brackets.

   | Question | What to answer |
   |---|---|
   | Install Docker Engine now? | Only asked if Docker is missing. **Y** installs it from docker.com. |
   | Folder for Copilot Insights | Press **Enter** (`/opt/copilot-insights`). |
   | Public HTTPS address | The origin your IT team will serve, for example `https://insights.strantheavy.example`. No path, query or sign-in details. |
   | Private API bind address | `127.0.0.1` for a proxy running on the host. For a remote/container proxy, use an explicitly selected private IPv4 interface and firewall the port to that proxy only. Never `0.0.0.0`. |
   | API port | `8005`, or an unused port from 1 to 65535. |
   | Trusted forwarding proxies | The actual number of trusted proxies adding `X-Forwarded-For`, from 0 to 5; default 1. |

4. **Save the administrator password.** At the end the installer shows something like this:

   ```text
      ------------------------------------------------------------
      Dashboard:  https://insights.strantheavy.example
      Username:   admin
      Password:   <generated password shown only during installation>
      ------------------------------------------------------------
   ```

   **Save the password in your organisation's password manager now.** The installer removes the bootstrap password from its settings file after creating the account; the account retains a bcrypt password hash. Then press **Enter**.

5. Go to **section 4, Connect to Microsoft 365**.

Everything Copilot Insights needs is now in `/opt/copilot-insights`. Only `root` can read its
settings file. To manage it later, see section 8.

## 2B Windows PC

**Who:** the installer, signed in to the PC.

1. **Make sure Docker is running.** Docker Desktop or Rancher Desktop must be installed and
   started. Look for its icon by the clock; wait until it says it is running.
2. **Open the extracted package folder** and double-click **CopilotInsights.cmd**. If Windows asks
   whether to run it, choose **Run** (or **More info**, then **Run anyway**).
3. Type **1** (*Install or update on this computer (Docker)*) and press **Enter**.
4. **Answer the questions.** Press **Enter** to accept each suggestion.

   | Question | What to answer |
   |---|---|
   | Folder for Copilot Insights | Press **Enter** (`C:\CopilotInsights`). |
   | Public HTTPS address | The trusted HTTPS origin configured by your IT team. |
   | Private API bind address | `127.0.0.1` for a host proxy, or an explicitly restricted private IPv4 interface. |
   | API port | `8005` unless your IT team chooses another unused port. |
   | Trusted forwarding proxies | The actual forwarding chain length, 0 to 5 (default 1). |

5. **Save the administrator password** shown at the end in your password manager, then press
   **Enter**. (It is also copied to the clipboard.) Your browser opens the dashboard.
6. Go to **section 4, Connect to Microsoft 365**.

The installation folder contains **Start**, **Stop**, **Status** and **Back up** shortcuts (see
section 8). Only your account and administrators can read its settings file.

## Configure your own reverse proxy

The current source supplies **three images**: API, worker and PostgreSQL. No HTTPS
proxy, certificate generator, certificate volume or proxy configuration is supplied.
The already published 0.1.1 ZIP and its four-image receipt predate this change;
they are not a proxy-free package. Use the 0.1.4 proxy-free preview package for the revised installer steps;
publication availability is established by its release, not this guide.

1. Have your IT team configure a DNS name and trusted HTTPS certificate on your own
   reverse proxy. Redirect public HTTP requests to HTTPS there.
2. Forward the entire site, including `/auth/oidc/callback` and `/health`, to
   `http://127.0.0.1:8005` when the proxy runs directly on the Docker host. The
   container listens on port 8000; the host's published port defaults to 8005.
3. A proxy on another host or in another container cannot use its own `localhost`
   to reach this API. Select a reachable private host IPv4 address for
   `API_BIND_ADDRESS`; permit only the proxy to reach `API_PORT` through Docker/host
   network and firewall controls. Use a trusted private transport (or an encrypted
   tunnel) for this HTTP hop. Do not expose the API's HTTP port to users or the internet.
4. Preserve the public Host, set `X-Forwarded-Proto: https`, and sanitise incoming
   forwarding headers before appending the actual connecting address. Set
   `PUBLIC_BASE_URL` to the exact HTTPS origin and `TRUSTED_PROXY_HOPS` to the
   actual trusted chain length. The app uses this chain for sign-in throttling.
5. Check the public `/health`, sign-in and Entra redirect URI through the proxy.
   Certificates must validate; do not bypass browser or installer warnings. A
   healthy internal API does not prove public HTTPS is configured.

## Migrate an older bundled-proxy installation

The new installer refuses an existing `CADDY_IMAGE` setting or bundled `proxy`
service before changing installation files or containers. This is deliberate:
a silent update would remove the old HTTPS endpoint. Test this migration on an
isolated copy first; cross-version upgrades remain unqualified.

1. Arrange a maintenance window. Back up the database and matching `.env`, old
   `compose.yaml`, image/release manifest and old certificate/proxy configuration
   to encrypted recovery storage. Preserve `FERNET_KEY`, `SECRET_KEY`, database
   password and the existing database volume unchanged.
2. Prepare your own reverse proxy, certificate, DNS and restricted backend route
   as above. Record the private bind address, port and actual forwarding-hop count.
3. Using the **old installation's** Compose file and its existing project name,
   stop and remove **only that stack's bundled `proxy` service**. From the old
   installation folder: `docker compose stop proxy`, then `docker compose rm -f proxy`.
   This interrupts the old dashboard endpoint; do not run against a shared proxy.
   Do not use `down -v`, remove `pgdata`, or delete old certificate volumes/files.
4. In the backed-up installation, remove the old `proxy` service from the working
   `compose.yaml` after saving the original. Remove `CADDY_IMAGE`, `HTTP_PORT` and
   `HTTPS_PORT` from `.env`. Keep every key/credential and add `API_BIND_ADDRESS`,
   `API_PORT`, `TRUSTED_PROXY_HOPS` and the intended `PUBLIC_BASE_URL`.
5. Run the new installer against the same folder/project. Check the new compose
   configuration before startup and verify prompts, scores, settings and saved
   credential decryption afterwards. Verify public HTTPS and all five roles.
6. Retain the old proxy files, volumes and recovery copy until rollback is no
   longer needed. Their eventual removal is an operator-controlled action, not
   something the installer does automatically. Never remove a shared proxy.

![The sign-in page](images/sign-in.png)
