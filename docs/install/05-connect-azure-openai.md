# 5 Connect Azure OpenAI

> **0.x public preview (0.1.1):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.1` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

**Who:** someone with Owner or Contributor on an Azure subscription. Allow 15 minutes.

Copilot Insights uses an Azure OpenAI model **in your own Azure subscription** to judge how well
each task was briefed and to write coaching. Eligible user prompts and permitted metadata are sent to the configured deployment. Copilot responses are not retained or sent. Review the deployment type, gateway and processing region; hosting the app yourself does not prevent model egress.

## Steps

1. Double-click **CopilotInsights.cmd**, type **4** (*Connect Azure OpenAI*) and press **Enter**.
2. **Dashboard address and admin password:** as in section 4.
3. Choose **1** (*Create a new Azure OpenAI resource and model for me*). If your organisation
   already has an Azure OpenAI deployment, choose **2** and type its endpoint, deployment name and
   key instead.
4. **Sign in** to Azure in the window that opens, then answer the questions:

   | Question | What to answer |
   |---|---|
   | Which Azure subscription? | Type its number (only asked if there are several). |
   | Resource group for the model | Press **Enter**. |
   | Azure region | Press **Enter**, or type your region. |

5. Wait for **The model answered**. Analysis then starts on the tasks collected so far, and runs
   after every collection from now on.

## If it says no model is available

Not every region offers every model. Run the step again and choose a nearby region that does (for
example `eastus2` or `swedencentral`). If it mentions capacity or quota, ask your Azure
administrator to request Azure OpenAI quota for the subscription.

If it says **"Global Standard"**, the model is only offered that way in your region: Microsoft may
process requests in any of its regions, although data at rest stays in yours. Check this is
acceptable with your privacy contact, or choose a region with a regional deployment.
