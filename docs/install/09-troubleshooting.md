# 9 If something goes wrong

> **0.x public preview (0.1.4):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.4` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

The setup menu stops with **X** and a message. If a log is needed, review and redact the log before sharing: errors can contain sensitive configuration or content. Never share keys, tokens, prompt wording or an unreviewed full log.

| Message or symptom | What to do |
|---|---|
| **Docker isn't installed** / **isn't running** | Start Docker Desktop or Rancher Desktop and wait until it is running, or ask IT to install Docker (checklist item 4). |
| **Docker is set to Windows containers** | Right-click the Docker icon by the clock and choose **Switch to Linux containers**. |
| **The package is incomplete** / **doesn't match its checksum** | Download the zip again and use **Extract All** to extract the whole of it. |
| **No free network ports** | Another program is using the selected private API port. Choose an unused API_PORT with your IT team. |
| **Windows protected your PC** when opening CopilotInsights.cmd | Choose **More info**, then **Run anyway**. If your organisation blocks it, ask IT to allow it. |
| The browser says the connection isn't private | Stop. Ask IT to fix the trusted certificate, name and chain on your own reverse proxy. Do not bypass the warning. |
| The dashboard address doesn't open from other PCs | IT needs to point DNS at the reverse proxy, allow HTTPS there, and restrict API backend access to the proxy. |
| **Signing in to Azure did not complete** | Run the step again and finish signing in in the Microsoft window (it may be behind other windows). |
| **This account has no Azure subscriptions** | The Azure administrator needs Owner, or Contributor plus Role Based Access Control Administrator, on a subscription. |
| **AuthorizationFailed** on `roleAssignments/write` during the Azure install | The account has Contributor only. Add Role Based Access Control Administrator (or use an Owner), activate it in PIM if needed, and run option 2 again. See section 3 |
| **Test Azure cost** says AuthorizationFailed | The app registration needs Cost Management Reader on the billing subscription. See section 6 |
| **Azure couldn't create the resources** | The message gives Azure's reason. Common ones: an Azure Policy blocks something (ask your Azure administrator), or a quota is reached. |
| **Couldn't sign in** (dashboard) | Check the admin password. After 5 wrong attempts from the same computer, wait 15 minutes. |
| **Azure OpenAI address rejected** | The address must start with https:// and end in .openai.azure.com, .cognitiveservices.azure.com or .services.ai.azure.com. Copy it from the resource in the Azure portal. If the model is behind a gateway, ask your administrator to allow the gateway's address. |
| **The connection test didn't pass yet** | Wait 10 minutes, then choose **Settings > Test connection** in the dashboard. |
| **Overview** shows no tasks after a day | Check **Run history**. *No licensed users* means nobody has a Copilot licence that was recognised: see **Settings > Test connection**. |
| People can't sign in with their work account | Check section 4 finished. If your organisation uses Conditional Access, IT may need to allow the *Microsoft Copilot Insights* app. |
| People in a group still only see **Your coaching**, or are refused at sign-in | Open **Settings > Who can see what**. Each box needs the group's **object ID**, not its name. Versions before 0.1.4 accepted a name and could even say **Found**, but let nobody in. Replace the name with the object ID (section 4) and choose **Save**. |
| Tasks have no scores | Section 5 isn't finished, or the model test failed: **Settings > Test Azure OpenAI**. |

For anything else, the Implementation Pack's **Operations runbook** (section 11) has more detail
for your IT team.
