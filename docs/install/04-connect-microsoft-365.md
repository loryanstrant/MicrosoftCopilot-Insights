# 4 Connect to Microsoft 365

> **0.x public preview (0.1.4):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.4` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

**Who:** a **Global Administrator** of your Microsoft 365 tenant, on any Windows PC that can open
the dashboard. Allow 15 minutes. You also need the dashboard's **admin password** from the install.

This step does everything in one go:

- creates an **app registration** named *Microsoft Copilot Insights*, with read-only
  permission to Copilot activity, the audit log and the directory, and grants admin consent;
- creates a **client secret** for it, valid for 12 months;
- creates three **security groups**: *Copilot Insights - Administrators* and *Copilot Insights -
  Organisation view* and *Executive view*;
- sets up **sign-in with work accounts**;
- enters all of that into the dashboard, tests it, and starts collecting.

## Steps

1. Copy the extracted package folder to the Global Administrator's PC (or use the PC you installed
   from), and double-click **CopilotInsights.cmd**.
2. Type **3** (*Connect to Microsoft 365*) and press **Enter**.
3. **Dashboard address:** press **Enter** if it is suggested, otherwise type it (for example
   `https://copilotinsights.yourcompany.com`).
4. **Dashboard administrator username and password:** press **Enter** for `admin`, then type the
   admin password from the install. (Nothing appears as you type; that is normal.)
5. **Sign in** as the Global Administrator in the Microsoft window that opens.
6. Answer the questions:

   | Question | What to answer |
   |---|---|
   | Email address of the first Copilot Insights administrator | Press **Enter** for yourself, or type the email of the person who will run Copilot Insights. |
   | Your organisation's time zone | Press **Enter** if it is right, or type it like `Australia/Sydney`. |
   | Start collecting the last 30 days of Copilot activity now? | **Y**. |

7. Wait for **Connected**. It shows how many people have a Copilot licence. If it says the test
   didn't pass yet, wait 10 minutes: new permissions can take a while to apply. Then open the
   dashboard, go to **Settings**, and choose **Test connection**.

## Afterwards: who can see what

Add people to the groups in the **Microsoft Entra admin centre** (**Groups**, then the group,
then **Members**, then **Add members**):

| Group | Members can | Who to add |
|---|---|---|
| Copilot Insights - Administrators | Change settings, check runs. They don't see anyone's tasks | The **separate admin accounts** of the 2-3 people who run Copilot Insights, not their everyday accounts |
| Copilot Insights - Executive view | See Overview, Adoption and Cost summary: totals and trends, with nobody named | Senior leaders |
| Copilot Insights - Organisation view | See organisation-wide reporting, including individual activity and scores, but not prompt wording without Prompt reader | Only the people your privacy and HR contacts have approved. If nobody is in it, nobody sees organisation reporting |
| *(everyone else with a work account)* | See their own coaching and tasks only | Nobody: this is automatic |

**Settings > Who can see what** in the dashboard shows which group gives each role. Every box there
takes the group's **object ID**, not its name; a name is refused. The setup menu fills in the three
groups above for you. To use a different group:

1. Open the **Microsoft Entra admin centre** and choose **Groups**.
2. Open the group and stay on its **Overview** page.
3. Copy **Object ID**. It looks like `1a2b3c4d-1111-2222-3333-444455556666`.
4. Paste it into the box for that role in **Settings > Who can see what**, then choose **Save**.
5. Choose **Test groups**. The box should say **Found**, with the number of members.

Leave **Report access** blank to let anyone in your organisation sign in. Any other blank box admits
nobody.

Anyone who can manage groups in Entra, such as your IT team, can add themselves to these groups.
Agree with your privacy and HR contacts who may change them, and review the members regularly.

## Put a reminder in your calendar

The client secret expires after **12 months** (the date is shown on screen). Before then, run this
step again: it adds a new secret and keeps everything else. If it expires, collection stops until
you do.

## Prompt-reading access

The Windows setup menu currently creates the three groups above. To grant access to other people's prompt wording, create a separate **Copilot Insights - Prompt readers** security group in Entra and enter its object ID in **Settings > Who can see what > Prompt reader**. Membership also requires Organisation view. Leave this group blank unless your privacy review explicitly approves this access. The stronger rewritten brief remains owner-only.
