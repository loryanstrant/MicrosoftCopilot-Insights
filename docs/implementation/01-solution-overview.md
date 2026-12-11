# 01 Solution overview

## Purpose

Microsoft Copilot **Cowork** is an agent people brief to carry out multi-step work across
Outlook, Teams, SharePoint/OneDrive, the web and files — on demand or on a schedule. Microsoft's
admin centre reports how many credits Cowork consumed, but not *what* people asked it to do, how
well they briefed it, or which repeated work may be worth reviewing. Task success is not measured.

**Microsoft Copilot Insights** reports activity, Brief quality and cost-review opportunities, not task success. It collects every Copilot conversation from
the tenant's Copilot interaction history — Cowork and every other app Copilot runs in — enriches it
from the Purview audit log, analyses it with the organisation's own Azure OpenAI deployment (a
Cowork task on all seven brief-quality levers, any other typed prompt on the first four), and
presents the results in a web dashboard:

- **For each person** — *Your coaching*: their Brief score — from any Copilot app — against their
  team and the organisation, the one lever to work on, coaching tips with a stronger way to brief
  each task, what colleagues use Copilot for, and a suggested prompt for any of those use cases.
- **For the organisation** — adoption, use cases, opportunities to deliver common work once
  (shared skill, Copilot Studio agent, Azure AI Foundry agent, Power Automate flow or an existing
  Microsoft 365 feature), schedules and wastage, tools and models, and estimated cost.

It is self-hosted: conversation content is stored in the client's own PostgreSQL database and is
sent for eligible analysis to the configured deployment or gateway. Review provider terms and processing regions; self-hosting does not prevent model egress.

## Features by page

| Page | Who sees it | What it shows |
|---|---|---|
| Your coaching | Every signed-in person (own data only) | Brief score and levers (any Copilot app) vs team and organisation, coaching, Cowork tasks, schedules, credits, what others use Copilot for, suggested prompts |
| Overview | Executive view, organisation view | Tasks, people using Cowork vs licensed, tasks per person, prompts per task, follow-up rate, daily trend; execution duration unavailable (busiest people for the organisation view only) |
| Adoption | Executive view, organisation view | People using Cowork each week against licences, adoption by department, use cases on the move; nobody named |
| Cost summary | Executive view, organisation view | Credits and money by month, department and use case, Azure spend; empty-run figures unavailable; nobody named |
| Conversations | Organisation view | Every conversation, in any Copilot app, with user prompts and follow-ups, never Copilot replies; other people's wording needs Prompt reader; Cowork tasks also show analysis, tools, files and approvals |
| Prompt quality | Organisation view | Brief quality across every Copilot app, levers most often missed, task outcomes unavailable |
| People coaching | Organisation view | Per-person coaching: scores, flags and tips for anyone the viewer is allowed to see |
| Use cases | Organisation view | Catalogue of what people use Copilot for, across every app, with people, volume, trend and suggested route |
| Opportunities | Organisation view | Use cases several people do separately, with a recommended way to deliver them once and a recorded decision |
| Patterns | Organisation view | When people use Copilot, adoption by department, use cases on the move |
| Cost | Organisation view | Estimated credits and money by person, department, use case and schedule; Azure spend; no uploaded-report reconciliation |
| Schedules | Organisation view | Recurring tasks recognised from their runs, with cadence and off-hours runs; empty-run figures unavailable |
| Wastage | Organisation view | Findings with evidence and a suggestion (over-frequent schedules, approval fatigue and audit-supported stalled tasks; no empty-run findings) |
| Tools & models | Organisation view | Tool calls, files, approvals, skills, sub-agents and the model mix |
| Tenant users | Organisation view | Directory with licence status and Cowork activity |
| Admin overview, Settings, Historical backfill, Run history, Setup guide | Administrators | Operating the app: setup checks and run outcomes, configuration, history, setup instructions |
| About | Everyone | Methodology, thresholds, version |

## What it does not do

- It does not change anything in Microsoft 365. Collection reads data and creates Purview search jobs. Setup scripts separately create registrations, consent, groups and Azure resources when run by an administrator.
- It collects conversations from every Copilot app, and most reporting now matches: Conversations,
  Prompt quality, People coaching, Use cases, Opportunities, Patterns and Your coaching all count a
  conversation from any app. What still reports on Cowork only is Schedules, Wastage, Tools &
  models and task-level credit estimates. Outcomes are unavailable across every app.
- It does not list or manage Cowork schedules — Microsoft offers no API for them; schedules are
  *recognised* from their runs.
- It does not report Microsoft-billed credits per task — Microsoft only provides credits per person
  per period. Per-task credits are estimates.
- It does not name colleagues in anyone's personal view; comparisons are averages over groups of at
  least the configured smallest group the product will report on (an administrator setting, floor
  3, default 5).

## Glossary

| Term | Meaning |
|---|---|
| Conversation | One exchange with Copilot in any app, grouped from its messages |
| Task | A Cowork conversation: user prompts and follow-ups plus permitted audit metadata. Copilot progress and answers are not retained. Schedules and task-credit estimates remain task-specific |
| Brief | What the person typed to Cowork |
| Lever | One of seven qualities of a good brief: goal, context, sources, expectation, deliverable, guardrails, done criteria. Each one the task needed is rated 0–3; the last three apply to delegated Cowork work, not to a chat prompt |
| Brief score | Score out of 10 for a typed brief, calculated in code from the ratings of the levers it needed, with goal weighted double |
| Framework version | Which version of the brief-quality framework judged a brief. Scores from different versions aren't comparable |
| Outcome | Unavailable: this build does not retain Copilot answers or infer task success |
| Schedule | A recurring Cowork task, recognised from repeated runs of the same brief |
| Use case | A catalogue entry grouping the same kind of work across people, across every Copilot app |
| Opportunity | A use case done by several people that could be delivered once |
| Finding | A wastage observation with evidence and a suggestion |
| Organisation view | Access to the organisation-wide pages, granted by an Entra group |
| Credits | Copilot Credits from Microsoft Graph cost-management APIs (beta) |
