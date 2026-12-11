# 2 Install on a server with Docker

> **0.x public preview (0.1.1):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.1` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

The packaged Docker installer needs no host Python. The source quickstart in the README is a
separate evaluation route and needs host Python 3, Docker Engine and Docker Compose.

Follow **2A** for a Linux server (recommended) or **2B** for a Windows PC. Skip this section if you
are installing in Azure (section 3).

The same versioned images also have an approved [GHCR delivery route](../../release/ghcr.md).
The packaged installer remains the recommended route; pulling images alone does not set up
settings, HTTPS or backups.

## 2A Linux server

**Who:** the installer, with someone who can sign in to the server as an administrator (`sudo`).

1. **Copy the package to the server.** Copy the zip file to the server (your IT team can help, for
   example with WinSCP), then on the server run:

   ```bash
   unzip CopilotInsights-0.1.1.zip
   cd CopilotInsights-0.1.1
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
   | Address | The name people will use to open it. Press **Enter** for the server's own name, or type the DNS name from your IT team (checklist item 7). |
   | Has your IT team given you a certificate? | **N** unless you have the `.crt` and `.key` files (checklist item 8). If **Y**, type the full path of each file. |

4. **Save the administrator password.** At the end the installer shows something like this:

   ```text
      ------------------------------------------------------------
      Dashboard:  https://insights-srv01.yourcompany.local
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
   | Address | Press **Enter** for this computer's name, or type the DNS name from your IT team. |
   | Has your IT team given you a certificate? | **N**, unless you have the `.crt` and `.key` files. |

5. **Save the administrator password** shown at the end in your password manager, then press
   **Enter**. (It is also copied to the clipboard.) Your browser opens the dashboard.
6. Go to **section 4, Connect to Microsoft 365**.

The installation folder contains **Start**, **Stop**, **Status** and **Back up** shortcuts (see
section 8). Only your account and administrators can read its settings file.

## If you see a certificate warning

Until your IT team supplies a certificate, browsers say the connection isn't private. This is
expected. Choose **Advanced**, then **Continue** (Edge and Chrome), to open the dashboard. Section 8
explains how IT replaces the certificate so the warning goes away.

![The sign-in page](images/sign-in.png)
