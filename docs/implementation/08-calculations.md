# 08 How the figures are calculated

Every figure is either **collected** (straight from Microsoft), **derived** (calculated in code
from collected data, repeatable) or **judged** (by the model, then combined in code). The in-app
**About** page carries the same thresholds.

## Conversations, tasks and messages (collected)

| Figure | Definition | Code |
|---|---|---|
| Conversation | One Copilot conversation, from Graph interaction history grouped by conversation, in any app Copilot runs in | `worker/ingest.py`, `worker/conversations.py` |
| Task | A conversation in the Cowork app (app class `IPM.SkypeTeams.Message.Copilot.CoworkChat`) | `shared/models.py` `COWORK_ONLY` |
| Prompt | A message from the person (or a schedule acting for them) | |
| Response | Not retained; response counts are unavailable | |
| Prompts per task | Total prompts ÷ tasks (mean) | `api/metrics.py` `summary` |
| Follow-up rate | Share of tasks with more than one prompt | |
| Elapsed time | Unavailable; prompt-to-prompt gaps are not task duration | |
| Working time | Unavailable in the prompts-only build | |
| Waiting time | Unavailable; audit approval metadata is not measured waiting duration | |
| Adoption | Licensed people with at least one task in the period ÷ licensed people | |

Elapsed, working and waiting durations are unavailable, never inferred from prompt gaps.

The rows above are about a **task** by definition, so they stay Cowork figures. Reporting beyond
them has widened: Conversations, Prompt quality, People coaching, Use cases, Opportunities,
Patterns and Your coaching now all count a conversation from **any** Copilot app. What still reads
the Cowork half only is Schedules, Wastage, Tools & models, task-credit estimates, because those are
about work handed over to Cowork and nothing else means the same thing (`shared.models.COWORK_ONLY`;
`docs/parity.md`).

## Two-source comparison (validation only)

The validation population counts explicit History `userPrompt` messages and explicit
Boolean audit `Messages[].isPrompt == true` references. Each validated identity is
scoped by tenant, stable account, thread and message ID. Repeated evidence is retained
but counted once. For identical filters and one canonical reporting-time basis:

```text
combined prompts = History prompts + Audit prompts - prompts in both sources
```

Prompt-text availability is a separate measured count. Audit-only facts do not
create History messages, scores, responses or inferred context. Successful reads
are evidence about collection, not guarantees that Microsoft has finished publishing.
The aggregate comparison and its CSV require organisation reporting access, even
for administrators. Neither endpoint exposes raw prompt text or file URLs, including
to Prompt readers; those permissions continue to apply on existing detail routes.
Unsupported task-type, chat-type and context filters are rejected rather than ignored.

New evidence is staged behind revision pointers. Existing reports keep their History
population until a completed revision has recorded identity, replay, scale and report
validation evidence and is explicitly promoted. Passing local tests or opening the
comparison does not promote a revision or start a tenant query. See the
[operator contract](dual-source-operations.md) for remaining delivery gates.

## Monthly Usage coverage (collected + derived)

Monthly activity totals are unchanged. Collection coverage is a separate SQL result, never an
estimate from the first or last day anybody used Copilot. `collection_coverage` records the UTC
bounds of successful interaction reads, committed with their messages. Successful empty reads
count; failed reads and rolled-back writes do not. Strictly overlapping spans merge while gaps
remain visible. PostgreSQL transaction locks and a SQLite writer lock protect span replacement.

The checked population is current licence holders selected by person filters, plus owners of
selected activity, including owners who have left the directory. Every person's recorded span
must cover the selected part of a month for **Read in full**. Some successful reads but not the
whole period means **Partial**; no overlapping read evidence means **Unverified**. Both states
can coexist: the SQL reports the counts separately, and the chart says Partial when known partial
reads exist. A shortened date selection is identified separately. No activity total is extrapolated.

Older history is not reconstructed from outer watermarks or activity dates. Historical licence
membership is not retained, and completed reads do not guarantee Microsoft has published every
late record. The fictional demo's spans describe its declared generator window, not a Microsoft
read. Usage shows a mark plus words for partial collection and shortened selections, under each month
and in the note above the chart.

## Schedules (derived)

Cowork records each scheduled run as a new task; there is no schedules API.

- A **schedule** is a series of tasks from one person with the **same opening brief** (compared
  after normalising case and whitespace) at a **regular cadence** (hourly, daily, weekdays,
  weekly…) and a **consistent time**. An edited schedule whose brief is at least **90% similar**
  to the previous version continues the same series.
- The same opening brief repeated without a regular cadence is **repeated**, not a schedule.
- Cadence is checked in the configured time zone **and** in UTC, tolerating one one-hour step, so
  daylight-saving changes don't break recognition. Weekday schedules are recognised from 24-hour
  gaps with ~72-hour weekends.
- A schedule is recognised from its **second** run; the first run after a schedule setup is marked
  *likely*.
- A **schedule setup** task is recognised from the `SetupScheduledPrompt` tool or approval in the
  audit log.
- A schedule with no run for **three intervals** (at least one day) is *stopped*.
- Everything is recalculated from history after each collection, so labels can change as more runs
  arrive.

## Task types (derived)

| Type | Meaning |
|---|---|
| Typed | A brief the person wrote |
| Scheduled run | A run of a recognised schedule (the brief was written by Cowork) |
| Repeated | The same brief from one person several times, but not at a regular cadence |
| Set up a schedule | A task that created a schedule |
| Test | Matches a test-activity phrase in Settings; excluded from analysis and, by default, from figures |

## Wastage findings (derived)

| Finding | Rule | Severity |
|---|---|---|
| Scheduled runs that find nothing | Unavailable: Copilot answers are not retained, so this finding is not produced | Unavailable |
| A very frequent schedule | Runs every ≤ 2 hours with ≥ 24 runs (and not already an empty-runs finding) | Medium |
| Runs outside working hours | ≥ 5 runs and ≥ 25% outside working hours or days | Medium when ≥ 20; otherwise low |
| The same approval clicked again and again | One action allowed "once" ≥ 10 times in one task, or ≥ 5 times across ≥ 2 tasks with "always allow" never chosen | High for a single heavy task; otherwise medium |
| Tasks left waiting for an approval | An approval asked and unanswered for more than 24 hours | Low |
| Schedule set up that never ran | A setup with no recognised run after 3 days | Low |
| Two schedules doing nearly the same thing | Two active schedules from one person with briefs ≥ 75% similar | Medium |

Off-hours wastage is costed by the off-hours runs only.

## Brief score and coaching (judged + derived)

The framework itself, with the research behind it, is in [brief quality](../brief-quality.md).

1. One Azure OpenAI call per typed conversation — a Cowork task or a chat prompt — with the
   opening prompt and bounded later user prompts, plus permitted audit metadata for Cowork,
   constrained to a JSON schema (`worker/analysis.py`). No Copilot answer or clarifying question
   is retained or sent. Prompt versions are recorded separately for Cowork and chat.
2. The model is **never asked for a number**. For each **lever** — goal, context, sources,
   expectation, deliverable, guardrails, done criteria — it says whether the task needed it at all
   (a quick question needs no guardrails), why, which words in the brief cover it, and three
   cumulative yes/no checks: is it present, is it specific, is it actionable. It adds one sentence
   of advice.
3. The **rating** is 0–3, worked out in code as the number of checks passed in order: 0 needed but
   absent, 1 present but vague, 2 adequate, 3 specific and actionable. A lever the task did not
   need is recorded as *not needed*, never as 0, and is left out of the score entirely.
4. The **Brief score** is out of 10 and is arithmetic in code over the levers that applied:
   `1 + 9 × Σ(weight × rating) ÷ Σ(weight × 3)`, with **goal weighted ×2** and every other lever
   ×1. Full marks on whatever applied is 10, and nothing at all is 1. **How many levers applied**
   is recorded and returned with the score, because "8, over five levers" is a different claim
   from "8, over all seven".
5. Whether **guardrails** applies is decided in code from the audit log — did the task send,
   reply, forward, post, share, invite, delete or remove — and not by the model, which would say
   yes to almost anything. Purview can lag by a day, so a late audit record changes what the model
   is shown and the task is judged again.
6. The three delegation levers belong to delegated work. The framework judges a **chat prompt** on
   four levers only — goal, context, sources and expectation — so it is never marked down for
   having no artefact, no boundary and no finish line. No conversation has a measured **outcome** in the prompts-only build: new `outcome`
   and `outcome_reason` values remain NULL across all apps.
7. The **lever to work on** is the lowest-rated lever that applied and is not yet specific and
   actionable. Ties go to the earliest lever in the order above, which puts goal first — it is
   worth double.
8. Task **outcome** and completion rate are unavailable; neither is judged from user prompts.
9. Scheduled runs are **classified but not scored** (Cowork wrote the brief). Only one run per
   schedule is sent; the person's own brief is scored on the setup task.
10. A task is re-analysed only when the hash of what the model would see changes (new user follow-up,
    permitted audit data, deployment or prompt version).

Every scored result records the **framework version** that produced it. Scores from different
versions are not comparable, so a change of framework starts the trends again rather than drawing
a line through them; the migration that brought in version 1 cleared the older scores instead of
converting them.

**Averages** of scores and levers include only conversations where the lever was needed.

## Comparisons on Your coaching (derived)

| Group | Definition |
|---|---|
| You | Your own activity |
| Your team | Your Entra department's other people with any Copilot conversation; if fewer than the minimum group size, your manager's other direct reports with any Copilot conversation; else withheld |
| Organisation | Everyone else with any Copilot conversation; withheld below the minimum group size |

**Minimum group size** is an administrator setting (`min_group_size`, floor 3, default 5) — the
same setting that folds small departments on the executive pages. Someone who only ever uses
Copilot Chat counts towards a group here: the comparison is a question about prompt quality across
every app, so they are a colleague the viewer is genuinely being compared with, not a stranger
padding the count.

Measures: **Brief score** and each lever count every Copilot app, so the figure here agrees with
the one on the coaching above it. **Tasks completed %** is unavailable. **Tasks per person** and **credits per
task** stay Cowork figures — a credit is charged to a handed-over task and nothing else charges
one — so they compare fairly between groups however much Copilot Chat each group's people did.
Groups exclude the viewer. Use-case boards count every Copilot app too, ranking use cases by
number of people and marking those the viewer does.

## Use cases and opportunities (judged + derived)

- The model labels each task's use case; the **catalogue** groups labels so the same work across
  people counts once. The first run groups all labels; later runs place new labels against existing
  entries so names stay stable. Administrators can merge entries; **Rebuild catalogue** regroups.
- **Trend** compares people using a use case in the last 28 days with the 28 before: new, growing,
  steady, declining, quiet.
- An **opportunity** is a use case done by at least *N* people (Settings, default 3), excluding
  test activity — decided in code. The **route** (shared skill, Copilot Studio agent, Foundry
  agent, Power Automate flow, existing feature) is recommended by the model, told first whether the
  work reads each person's own data or shared sources. Evidence is bucketed before hashing so it is
  only reassessed when it changes shape.
- **Suggested prompts** combine up to eight of the strongest improved briefs for a use case into
  one de-identified brief; cached until the use case's task count changes.

## Credits and cost (derived; estimates below person level)

1. **Copilot Credits** are read from Microsoft Graph as billing sessions — a start, an end, a
   person and a quantity — per person per day (`worker/credits.py`).
2. **Each task's credits** are an **estimate**, never a measured task bill. The person's
   collected daily billing-session quantities are shared equally across their Cowork tasks
   dated that day (`worker/taskcredits.py`, `apportioned_equally`). No prompt interval is used
   as execution duration. Credits on days without a task remain reported as unmatched, not
   spread across other days. Historical time-based figures retain a legacy-estimate label.
3. **Azure spend** — Cost Management Query API, daily actual cost grouped by resource group and
   meter category (the API allows two groupings), for the configured subscriptions; the last *N*
   days are re-read because cost restates. What counts as Copilot is set by resource groups and
   meter-category words.
4. **Price per credit** — Settings value if set; else Copilot Azure spend ÷ pay-as-you-go credits
   for months where both are loaded; else Microsoft's list price of **US$0.01** (always shown in
   USD). The page states which source was used.


## Frustrated prompts (judged labels, SQL totals)

`worker/frustration.py` assesses frustration and corrective instructions independently
for eligible typed prompts. The classifier never writes Brief scores or governance
rows. Strict closed enums and literal evidence references are validated before storing
an assessment. A positive correction needs the same person's earlier prompt and
target in time order; no Copilot reply is stored or read. Unavailable/truncated
context cannot establish a correction.

`api/frustration.py` counts prompt identities, not conversations or audit events.
Both labels may be present on one prompt; their counts must not be added as distinct
prompts. Summary counts cover the full filtered population, not the displayed page.
Dates select prompt send days in UTC, rather than conversation opening dates. Reports
use the selected observed-prompt population; audit-only wording is not invented.

Frustration percentage = 100 x present frustration / (present + absent frustration).
Only current assessable labels enter that denominator. Missing, stale, pending and
not-assessable findings do not become negative labels. Zero denominator returns null.
Coverage and the two dimensions' assessable counts remain separate. The anonymous
Adoption card ignores person/directory slicers and suppresses the whole summary when
fewer than the configured minimum assessed people contribute. These are model-labelled
prompt proportions, not a measured failure rate or employee performance score.


### Frustration reporting denominators

People percentage = 100 x distinct owners with a current positive frustration label /
distinct owners with at least one current present-or-absent frustration label.
SQL counts each owner once across conversations and prompts. Prompt and people
percentages are rounded half up to one decimal; empty denominators are null.
The executive endpoint withholds the entire aggregate below the assessable-person
minimum and returns no processing counts. Frustration and correction retain separate
denominators. Admin-only `/admin/frustration-status` returns operational counts and
seven fixed gap labels, not evidence JSON, error wording or sentiment totals.
