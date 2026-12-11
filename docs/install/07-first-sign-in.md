# 7 First sign-in and checks

> **0.x public preview (0.1.1):** Docker-first preparation for bounded Linux/amd64 pilots; planned `v0.1.1` prerelease, not stable or a claim of published availability. Windows/Azure installation remains unverified. Same-version update checks do not qualify cross-version upgrades; large-tenant performance is not qualified.

## Sign in

Open the dashboard address. There are two ways to sign in:

| How | Who |
|---|---|
| **Sign in with Microsoft** | Everyone, with their work account |
| Username and password | The `admin` account from the install. Keep it for emergencies (for example if Microsoft 365 sign-in stops working). Once Microsoft 365 sign-in is set up, this form is folded away: choose **Use the admin account** under the Microsoft button to open it. |

Landing pages depend on access: Person sees Your coaching, Organisation sees Overview, Executive sees Executive briefing, and administrator-only sees Admin overview. Administration alone grants no reporting data. Prompt reader, in addition to Organisation view, grants other people's prompt wording. An explicit fictional demo seed enables the local admin to evaluate demo reporting.

![Your coaching](images/your-coaching.png)

## Check it is working

Give it a day to collect, then check:

| Check | Where | You should see |
|---|---|---|
| Collection ran | **Run history** | Recent rows, without errors |
| Conversations are arriving | **Overview** | A conversation count above zero |
| History was loaded | **Historical backfill** | The requested window, completed reads and earliest stored prompt; completion alone does not establish full coverage |
| Conversations are analysed | **Conversations**, open one | A score and coaching (needs section 5) |
| Your own view works | Sign in with your work account | **Your coaching** with your tasks |

If **Overview** shows nothing after a day, check **Run history** for a message, then see section 8.

## Credits and cost

Microsoft Copilot Insights reads the Copilot Credits people use from Microsoft on every
collection run. There is nothing to download and nothing to upload. Check it on **Cost**: the
credit figures appear there, along with the date Microsoft itself last updated them.

If the figures are missing, the app registration is probably short a permission. Open
**Administration** and run the credit permission check — it names each permission it needs and
says which ones have been granted.

## Before go-live

- Your privacy and HR contacts have approved the use and told staff (Implementation Pack,
  section 07, includes a draft notice).
- Only approved people are in **Copilot Insights - Organisation view**.
- The admin password is in the password manager.
- A reminder is set for the client secret (section 4).
