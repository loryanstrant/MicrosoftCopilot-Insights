# 6 Give access to Azure billing (optional)

> **0.x public preview (0.1.1):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.1` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

**Who:** someone with **Owner**, **User Access Administrator** or **Role Based Access Control
Administrator** on the subscription(s) Copilot pay-as-you-go bills to. Contributor is not enough.
Allow 10 minutes.

**Why:** the cost pages can show what Copilot pay-as-you-go actually cost in Azure, alongside the
credits. Copilot Insights reads that from **Azure Cost Management**, as its **app registration**
(the one section 4 created). The app registration's **service principal** therefore needs the
read-only **Cost Management Reader** role on each billing subscription. Without it, everything
else works, and **Test Azure cost** in Settings reports *AuthorizationFailed*.

## Find the billing subscription(s)

In the **Microsoft 365 admin centre**, open **Billing > Pay-as-you-go services > Billing
policies**. Each policy that covers Copilot (Copilot Chat, agents or Cowork) shows the **Azure
subscription** it charges to. Note each subscription ID.

## Option 1: with the setup menu

1. Run **CopilotInsights.cmd** and type **5** (*Give access to Azure billing*).
2. Sign in to the dashboard with the administrator account, then to Azure with the account that
   has one of the roles above.
3. Choose the billing subscription(s), or list them in the settings file as
   `billing.subscriptionIds` so you aren't asked.
4. Setup assigns **Cost Management Reader** to the app registration on each subscription and
   enters the subscriptions in *Settings > Azure cost and credits*. If it can't assign the role on one,
   it says so; use option 2 for that subscription.

## Option 2: in the Azure portal

1. Open the billing **subscription** > **Access control (IAM)** > **Add** > **Add role
   assignment**.
2. **Role:** search for and select **Cost Management Reader**. Select **Next**.
3. **Assign access to:** *User, group, or service principal*. Select **+ Select members**, search
   for the app registration's name (default *Microsoft Copilot Insights*, or the name in your
   settings file) and select it. App registrations don't appear until you type part of the name.
4. Select **Review + assign**.
5. In the dashboard, open **Settings > Azure cost and credits**, enter the subscription ID(s), and
   select **Save**.

Or with the Azure CLI:

```
az ad sp list --display-name "Microsoft Copilot Insights" --query "[].id" -o tsv
az role assignment create --assignee-object-id <id from above> --assignee-principal-type ServicePrincipal --role "Cost Management Reader" --scope /subscriptions/<billing subscription ID>
```

## Check it

Role assignments can take up to **30 minutes** to apply. Then, in the dashboard, select
**Settings > Azure cost and credits > Test Azure cost**: it should list the subscriptions and the meter categories it read. Costs appear on the
cost pages after the next collection.

| Message | What to do |
|---|---|
| *AuthorizationFailed* | The role isn't assigned yet, is on the wrong subscription, or hasn't applied yet. Check IAM on the subscription, wait 30 minutes, test again |
| *The subscription could not be found* | The subscription ID is wrong, or is in another tenant |
| Setup says it couldn't assign the role | The account you signed in with has Contributor only. Use an Owner, or option 2 |
