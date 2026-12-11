# 13 User guide

## For everyone — Your coaching

Open **[dashboard URL]** and choose **Sign in with Microsoft**. You land on *Your coaching*, which
shows only your own activity. The coaching itself — your Brief score, the levers and the tips —
covers a prompt typed into any Copilot app; your task list, schedules, credits and tools stay
about Cowork specifically, because those only exist for work you hand it over to do.

| Section | What it tells you | What to do with it |
|---|---|---|
| Headline tiles | Your Cowork tasks, prompts per task, tasks with a follow-up | See how you use Cowork at a glance |
| How you compare | Your Brief score, tasks and credits per task against your team and the organisation (withheld below the configured smallest group the product will report on) | Spot where you differ |
| How you brief Copilot | Your Brief score out of 10 and each lever rated out of 3, against your team and the organisation — four levers for a prompt typed into chat, all seven for work handed to Cowork; the lever to work on is marked ◆ | Focus on one lever at a time |
| Your latest coaching | One tip per recent prompt and **A stronger way to brief it** | Copy the stronger brief next time |
| What you use Copilot for | Your use cases and whether others do them too | Find colleagues doing similar work |
| What others use Copilot for | Top use cases in your team and organisation; ● you do it, ○ you don't yet | **Click one** for a suggested prompt to try |
| Your credits | Estimated credits for your Cowork tasks | Notice expensive schedules |
| Your schedules and things to look at | Schedules recognised from your Cowork runs and any wastage findings | Trim schedules that run overnight |
| Over time | **Your tasks over time** — Cowork tasks per day — beside **Your prompts over time** — prompts typed into any Copilot app per week, with your average Brief score | See whether you're using Cowork more, and whether your briefs are getting better |
| Your conversations | Collected Copilot conversations; select one for user prompts and the tool's brief analysis | Review the prompts and available audit metadata |

**The seven levers of a good brief**

| Lever | Ask yourself |
|---|---|
| Goal | What outcome do I want, and why? |
| Context | What background, audience or situation does Copilot need? |
| Sources | Where should it look — which mailbox, site, files, people? |
| Expectation | How should it work — depth, tone, approach? |
| Deliverable | What exactly should it produce, in what format, where? |
| Guardrails | What must it not do, send, change or contact? |
| Done criteria | How will we both know it's finished? |

The first four apply to anything you type, in Cowork or any other Copilot app. The last three —
Deliverable, Guardrails, Done criteria — only ever apply to work you hand to Cowork; a prompt
typed into chat is scored on the first four alone and is never marked down for lacking the other
three.

Each lever you needed is rated out of 3 — absent, vague, adequate, or specific and actionable —
and your **Brief score** out of 10 is worked out from those ratings, with goal counting double.
Levers a task doesn't need (a quick question has no guardrails) are marked *not needed* and don't
count against you, so a one-line question with a clear goal can still score full marks. Length is
not quality: a long brief that repeats itself scores no better for the extra words.

**Opening a task**

Select a conversation to see its user prompts and the tool's brief analysis.

| What you'll see | What it means |
|---|---|
| How they sounded | ● Positive, ◐ Neutral or ○ Negative — the tone of the person's own prompts. It isn't a measure of whether the task went well: that isn't something this product can tell, since Copilot's replies aren't collected. Somebody can sound perfectly pleasant in their prompts whatever happened to the task |
| What this says about adoption | One sentence written for whoever looks after Copilot adoption, not for the person who typed the brief — a habit worth spreading, a gap worth training, or a job something else would do better. It's separate from the coaching tip, which is still addressed to the person |
| Flags beside a prompt | ▲ Name, ▲ Sensitive info or ▲ Profanity appear beside anything the person typed that the model was at least 7 out of 10 sure about; hover a flag to see exactly how sure. A prompt with nothing flagged shows no marks at all, and a prompt Cowork wrote itself — for a scheduled run — is never checked, so it shows nothing too, which is not the same as a clean bill. Each prompt the person typed also gets a short caption saying what it asked for (summarise, create, draft, review, analyse, ask a question or transcribe) and how they sounded in that one prompt |

## Reading the charts

Every band, slice and bar is a solid colour. Read a chart by the names and numbers, not by the
colours: the legend lists every series in the chart's own order with a swatch painted from the
exact same colour as its band, each slice prints its own name and share, and the tooltip gives the
figures. Trend lines are dashed, to tell a projection from measured data.

**Usage** shows a separate monthly chart for each app with dated activity. On Tools & models,
**Other** groups the models outside the seven named categories; **Every model** lists all names
and task counts, with sorting and filtering.

Overview’s **Copilot apps people use** chart also keeps at most eight bars. When more apps are
used, the seven largest stay named and the rest form **Other**. The sentence below the chart
states how many apps and conversations were grouped, and names those apps. All conversations
remain represented, so the bars add up to the headline. These single-measure bars stay plain.

## For executives

Members of the executive-view group see *Your coaching* and three pages that name nobody:

| Page | Typical question |
|---|---|
| Overview | How many people use Cowork, how much, and is it growing? |
| Adoption | What share of licensed people use it each week, and in which departments? Which use cases are growing? |
| Cost summary | What does Cowork cost by month, department and use case? |

Departments smaller than the configured **smallest group the product will report on** (an
administrator setting, floor 3, default 5) are grouped together, and the person and department
filters don't apply, so no figure can be narrowed down to one person.

## For the organisation view

| Page | Typical question |
|---|---|
| Overview | Is adoption growing? Who are the heaviest users? |
| Usage | How many prompts and conversations are recorded for each app? Who uses them most? |
| Conversations | What exactly did people ask, in any Copilot app? |
| Prompt quality | Which levers do people most often miss, across every Copilot app? |
| People coaching | Who would benefit from coaching, and what would help them? |
| Use cases | What is Copilot used for, and what is growing? |
| Opportunities | What could be built once for everyone? Record *considering*, *planned* or *dismissed* |
| Patterns | When do people use Copilot; which departments lag? |
| Cost | Where do credits go? |
| Schedules / Wastage | Which schedules to trim; where approvals are being clicked through repeatedly |
| Tools & models | Which tools, models and approvals Cowork uses |
| Tenant users | Who holds a licence and what Copilot activity is recorded |

**Tenant users → Export to CSV** keeps the existing columns and adds **Activity status**
and **Prompt text available**, the number of prompts with collected wording. With active
two-source reporting, **Activity recorded; prompt count unavailable** leaves prompt and
conversation cells blank, not zero. Metadata-only validated prompts retain their usage
counts but have no collected wording. Before combined reporting is active, these extra
qualifiers are blank and the existing History counts stay unchanged.

Reporting pages show applicable dates, Person, Department, Manager and Copilot app in one compact row.
Open **More filters** for Country, Task type and page-specific choices such as Office, Chat type,
Quick range and Measure. **Fewer filters** folds them away without clearing the selection; the
button counts active folded filters. **Reset** clears applicable filters, including folded ones,
without changing the measure. **Where it's used** keeps its existing Search user and Clear all controls.
Person and Manager choices are alphabetical and show names only. Longer lists have a search box.
Report pages always exclude configured test activity; there is no switch to include it. The records
remain stored. Tables, dropdowns and dialogs can still scroll independently of the report page.

Report dates and date filters use UTC. Conversation starts, messages and individual run times
show the time zone saved in **Settings → How your organisation works**, with the offset for that
event. An event near midnight can show a different date from the UTC day that selected it.

**Usage → Conversations & prompts by app** labels each month's collection coverage on hover and
names the partly read months in the note above the charts. Open **Empty months** under an app
chart to distinguish zero conversations from unknown activity without hovering. The **Copilot app** picker lists apps
with dated, non-test prompts; apps used only in excluded test activity are not offered.
**Partial** means collection reads cover only part of the month; **Selected days** means your
date filter chose part of the month. **Unverified** means the stored reads cannot establish
coverage, including older history collected before those spans were recorded. **Read in full**
means the selected period was read for current licence holders and the owners of selected
activity, not that Microsoft has finished publishing late records. Quiet days are not collection
gaps, and the chart never inflates partial totals into estimates.

If Settings narrows analysis to a sample, or a backlog is still draining, Prompt quality and the
other score pages say so under a **◐ What these scores cover** banner rather than showing a
partial picture silently. Adoption figures are unaffected — collection still counts every
conversation regardless.

## For administrators

Administrators see the **Administration** pages only, and land on **Admin overview**: what has run,
what is set up and how much data is held, without anyone's names or tasks. Sign in to administer
with a dedicated admin account. Merging use cases and recording opportunity decisions happen on
organisation pages, so they need the organisation-view group as well.

| Task | Where |
|---|---|
| Check setup, recent runs and data held | **Admin overview** |
| Connect Graph, Azure OpenAI, Azure cost; set organisation rules, access groups and branding | **Settings** |
| Run a collection now; run analysis | **Settings** |
| Load older history | **Historical backfill** |
| Check what ran and why something failed | **Run history** |
| Merge use cases; rebuild the catalogue (also needs organisation view) | **Use cases** |
| Record opportunity decisions (also needs organisation view) | **Opportunities** |
| Setup instructions | **Setup guide** (under Administration) |
| Methodology and version | **About** |

The Azure OpenAI card on **Settings** also chooses how prompts are checked for a name, personal or
confidential information, and profanity: **One call per task** (the default) returns those checks
together with the rest of the analysis, and costs less; **A separate governance call** checks them
on their own, so they can be pointed at a different model, at roughly twice the cost. Changing it
doesn't re-analyse anything already analysed.

The same card's **What gets analysed** choice is **Everything** (the default) or a **sample** of a
set number of conversations per person each week, newest first; a **Historical backfill**'s own
second field, "Of that, analyse the most recent", can further limit analysis to the most recent
part of what it collects. None of the three re-analyses or clears anything already analysed, and
widening back to everything picks up whatever was skipped on the next run.

**Historical backfill** shows the earliest dated prompt stored across all Copilot apps.
That date is separate from how far back recorded coverage reaches for at least one user.
The requested dates are shown in UTC. A window covers one licensed user in a seven-day slice
or shorter, and the counts add up those windows across users. **Queried** includes attempted
reads that failed; **skipped** means the window fell within that user’s recorded coverage.
An empty read means the source returned no records, not that there was no activity. The app
records coverage when the window is saved, even if the read was empty. **Prompts processed**
counts prompts written or updated during that run, not new rows or the total held. Older runs only show the
figures they recorded. Check the separate **Backfill audit enrichment** entry in **Run history**
for the audit result. A completed collection does not guarantee complete history.


## Frustrated prompts

Open **Quality -> Frustrated prompts** for the organisation report. **Your coaching**
shows only your own findings. The two independent labels are **Frustration** directed
at Copilot and **Corrective instruction**, supported by an earlier instruction and the
current prompt — both identified from what the person typed, never from a Copilot reply.
Swearing alone, quoted abuse, negative subject matter and an ordinary follow-up do not
establish either finding.

Each label says **Detected**, **Not detected** or **Not assessable**. Pending analysis
is separate from a negative finding. Missing wording, insufficient context and
unsupported languages are not assessable. These are model assessments, never a
performance rating or proof that Copilot failed, and they do not change the Brief score.
Open a conversation for the prompt-level labels; quotations require Prompt reader
access unless you are reading your own conversation.

**Frustrated prompts** opens with **Frustration only** selected; Reset restores that
selection. Choose **Corrective instructions only** or **All prompts** to change the
list. The headline counts still describe the whole selected period, not the listed
rows. A correction that cannot be judged does not remove an otherwise assessable
frustration label.

**Adoption -> Frustration with Copilot** shows both the share of assessable prompts
showing frustration and the share of people with at least one frustrated prompt.
Each percentage shows its numerator and denominator. A person is counted once,
even with several frustrated prompts. The people denominator is people with at least
one assessable frustration label, not everyone licensed or in the directory.
Missing, pending and not-assessable frustration labels are excluded, not assumed
negative. Empty denominators are unavailable, not 0%. Person, department, manager,
country and app filters do not narrow the anonymous all-app card. Dates and task type still apply; configured test activity stays excluded. The whole card is withheld below the configured
minimum assessable-person count.

Administrators find **Frustration analysis status** on **Admin overview**: current
processed/eligible counts, waiting, missing wording, failures (included in waiting)
and fixed reasons why either dimension could not be judged. This covers all retained
dates and apps, excluding test activity, regardless of report filters. Missing wording
and unsupported languages are not waiting. Processed does not mean both dimensions
were assessable. The two gap columns overlap and must not be added together.
Failed assessments counts recorded failed rows; a failed retry that preserves an earlier
successful assessment may remain waiting without adding a failure row.
Administrator access alone does not grant sentiment findings, names or prompt text.

Normal analysis runs check eligible typed prompts independently of Brief scoring,
using the configured model, sample and analysis lookback. An unchanged assessment is
cached; a changed exchange can require another call. **Run history** records separate
frustrated-prompt progress and quota backlog. The additional calls cost model tokens.
No calibrated accuracy is claimed; model results need human interpretation.
