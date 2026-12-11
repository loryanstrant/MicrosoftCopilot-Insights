# 07 Privacy and data handling

This section gives the inputs for a Privacy Impact Assessment (PIA) / Data Protection Impact
Assessment (DPIA) and for consultation with employee representatives. It is not legal advice; the
client's privacy officer decides what is required.

## Why this needs attention

The prompts-only build retains **user prompts**, not Copilot answers, clarifying questions or
progress messages. Directory, licence and permitted audit metadata are separate retained data.
Existing installations still require the separately approved cleanup of earlier response copies;
installing code does not erase those copies or backups. Collection covers Cowork and the other
Copilot apps, including Word, Outlook and Copilot Chat. It scores how well each person briefs
Copilot across every one of those apps, records how they came across while doing it, checks each
prompt they typed for somebody's name, confidential information and profanity, and lets authorised
staff see individual-level results. In many jurisdictions this is employee monitoring and needs a
lawful basis, transparency, proportionality and, in some, works council or union consultation.

**The stored set is wider than any one report.** Prompts are collected across Copilot apps.
Brief quality covers eligible prompts with available wording; metadata-only, unsupported-language
or excluded prompts do not acquire invented scores. Schedules and task-level credit estimates
remain Cowork-specific. Purview metadata is collected across apps, but all-app audit completeness
and individual report scope must be checked separately; absence of a handed-over task does not
prove that an app has no audit events. A DPIA must cover stored data, not only the reported subset.

**No judgement of whether a task succeeded is made or shown.** Deciding that would mean reading
what Copilot answered, and that is no longer collected. Judgements made before this change are
held as they were — they are not re-run and not restamped — and the wording in them that was
written while replies were still read (task summaries, adoption insights, coaching tips and lever
detail) is withheld before the reporting interface builds its answer, not merely hidden by the
screen. Anything that depended on a reply is reported as **unavailable**, never as a zero and
never as a success.

## Personal data processed

| Data | Source | Purpose | Who can see it |
|---|---|---|---|
| Name, UPN, department, manager, country, licence status | Entra ID | Grouping, filtering, team comparisons, adoption | Organisation view; the person sees their own |
| Cowork user prompts (briefs, follow-ups), excluding replies | Copilot interaction history | Brief-quality analysis and coaching | Owner; other people's wording requires organisation view plus Prompt reader |
| User prompts in other Copilot apps, excluding replies | Copilot interaction history | Eligible brief-quality analysis and coaching; counts include separately identified audit prompts without fabricating wording | Owner; other people's wording requires organisation view plus Prompt reader |
| Tools, models, files touched (names), approvals | Purview audit log | Usage patterns, wastage | The person (own); organisation view |
| Brief score, lever ratings, and for each lever the reason, a short quotation from the brief as evidence and a tip; coaching tip, improved brief, task summary, use case, an adoption insight. Every quotation is from the person's own prompt — there is no reply to quote | Azure OpenAI analysis | Coaching, organisation insights | The person (own); organisation view |
| **How the person sounded** (positive / neutral / negative), per conversation and per prompt | Azure OpenAI analysis | Adoption: whether people are getting on with Copilot or fighting it | The person (own); organisation view |
| **What each prompt they typed contains**: three 1-10 confidences — somebody's name, personal or confidential information, profanity | Azure OpenAI analysis | Governance: whether people are typing data into Copilot that they should not | The person (own); organisation view. The flag names nobody and needs no Prompt reader role; the prompt wording behind it does |
| **Whether a coaching tip was useful** (Yes / No), against the task it was given for | The person, answering on their own coaching page | Checking whether the coaching is worth keeping | The person (own) only. No page and no organisation view shows anybody else's answers. Reachable in the database |
| Schedules recognised, wastage findings | Derived | Reducing waste | The person (own); organisation view |
| Credits per person and estimated credits per task | Microsoft Graph cost-management API (beta) | Cost | The person (own); organisation view |

Not collected: mailbox or file **content** beyond what appears in the conversation itself,
keystrokes, presence, location.

## Data flows outside the database

| Flow | What is sent | Where |
|---|---|---|
| Task analysis | The person's prompts in clock order (up to 6,000 characters) and an audit summary (tools, files, approvals). Nothing Copilot said is sent, because none of it is stored: no final answer, no clarifying question, and no figure worked out from either | The client's own Azure OpenAI deployment |
| Governance checks, in `split` mode only | The person's prompts again, on their own, with no task context | As above — a second call, so it can be pointed at a different deployment. In the default `merged` mode there is no second call and nothing extra is sent |
| Use-case catalogue | Use-case labels and short task summaries | As above |
| Opportunities | Counts, departments and up to three example briefs per use case (600 characters each) | As above |
| Suggested prompts | Up to eight improved briefs and six summaries for one use case, with instructions to remove identifying detail | As above |
| Nothing else | No telemetry or data is sent to the solution's authors or any third party | — |

Azure OpenAI does not use prompts or completions to train models. By default Microsoft may retain
prompts for up to 30 days for abuse monitoring; the client can apply for modified abuse monitoring
if required.

## Principles applied in the design

- **Purpose limitation** — eligible prompts are used for brief scoring, coaching, the separate
  frustration/correction assessment and the documented governance and adoption insights.
  Prompt scoring covers every Copilot app, not Cowork alone. Audit metadata is collected across
  apps; schedules and task-level credit estimates remain Cowork-specific. A DPIA must include
  all these uses, not just the subset shown on one reporting page.
- **Data minimisation** — a reply is never stored, in any form: the collection step discards it
  before anything is written, the write path refuses a batch that still contains one, and the
  database itself rejects it (`ck_messages_prompt_only`). The raw Graph payload kept beside a
  prompt is a cleaned copy with any reply nested inside it removed (`shared/prompt_only.py`), so a
  reply cannot survive as evidence either. Audit records hold names of tools and files, not
  content. Three columns on `conversations` that were worked out from replies — `response_count`,
  `empty_response_count` and `elapsed_seconds` — still exist and are left holding NULL rather than
  0; nothing reads them, and dropping them is a separate schema change.
- **Individual-first** — every person sees their own coaching; colleagues are never named in it.
- **Aggregation thresholds** — team and organisation comparisons need at least the configured
  minimum number of other people (setting `min_group_size`, floor 3, default five).
- **De-identification** — suggested prompts are generalised with placeholders. Everything else the
  model writes that other people read (task summaries, coaching tips, use-case names
  and descriptions, opportunities) is instructed to leave out the names of people, clients,
  companies, projects, funds, properties and sites, and email addresses or other identifiers. This
  is an instruction to the model, so it reduces identifying detail rather than guaranteeing its
  absence. The improved brief on a person's own coaching keeps their specifics, as it is a rewrite of
  their own words, and other people's prompt wording requires Organisation view plus Prompt reader. The stronger rewritten brief is owner-only.
- **A confidence, not a verdict** — the governance checks are stored as how sure the model was out
  of 10, and the screen says so. "This prompt contains confidential information" is a judgement
  with a middle, and a stored yes/no would hide that the model was guessing. The line is drawn at 7
  in one place (`shared/governance.py`), so a client can move it without re-analysing anything.
- **Cowork's own words are never judged** — the checks and the tone are applied only to prompts a
  person actually typed. A scheduled run's brief was written by Cowork, and flagging a machine for
  its choice of words tells nobody anything.
- **Feedback is about the coaching, not the person** — the Yes / No answer under a tip measures
  whether the advice was worth giving. It is stored against the person so they can change their
  own answer, it is never aggregated into anybody's score, and the screen says so where it is
  asked.
- **Access control** — organisation-level views are restricted to a named group.
- **Residency** — stored data follows the chosen hosting/backup locations. Prompts sent for analysis follow the configured deployment or gateway; regional, data-zone and global processing arrangements must be reviewed separately.

## Decisions the client must make

| # | Decision | Recommendation |
|---|---|---|
| P1 | Lawful basis and whether a DPIA is required | Legitimate interest (adoption, cost and capability) is typical; complete a DPIA given the free-text content and scoring of individuals |
| P2 | Who may see individual-level organisation data | A small named group (CoE / adoption lead); not line managers by default |
| P3 | Whether scores may be used for performance management | **No.** State in the employee notice that coaching is for self-improvement and adoption only. This covers the tone and the governance flags as well: a record that somebody sounded negative, or swore at Copilot, is not a disciplinary record and must not become one |
| P4 | Retention period | 12 months for conversation content and analysis; aggregates may be kept longer |
| P5 | Employee transparency | Publish a notice before go-live (draft below) and link it from the intranet |
| P6 | Works council / union consultation | Required in some jurisdictions (for example Germany, France, the Netherlands) before go-live |
| P7 | Subject access and erasure requests | Process below |
| P8 | Excluding people or groups | Use the test-activity phrases for test accounts; for opt-outs, remove the person's licence from collection scope (future feature: exclusion list) |

## Subject access, correction and erasure

- **Access:** the person can see their own reporting data in *Your coaching*. An authorised operator can prepare a schema-specific export on request. This is a
  separate privileged operation requiring scope and ownership checks; no complete
  subject-export SQL recipe is supplied in the [runbook](11-operations-runbook.md).
- **Erasure:** automatic erasure is not implemented. Do not use an old table-by-table SQL recipe as proof of erasure: source evidence, staging, revisions, aggregates, exports and backups also need a schema-specific plan. Test and approve the plan on an isolated copy, stop re-collection of the subject, and independently verify the result before claiming completion.
- **Replies collected before this change:** a tenant that ran an earlier version still holds
  Copilot's replies, and they are removed by a separate one-off cleanup that keeps every prompt —
  it reports what it would do before it is allowed to change anything, and running it needs its
  own approval ([prompts-only cleanup](prompts-only-cleanup.md)). A database restored from a
  backup taken before the cleanup contains replies again.

## Draft employee notice (to adapt)

> **How we look at your Copilot use**
>
> To help everyone get more from Microsoft Copilot and to manage its cost, [Client]
> runs an internal reporting tool, Copilot Insights. It reads the requests you type into Copilot —
> in Cowork and in Word, Outlook and Copilot Chat — and uses [Client]'s own
> Azure OpenAI service to suggest how you could brief it more effectively. **It does not keep what
> Copilot replied to you in new collection by this build**. Earlier copies require the separately
> approved cleanup; a pre-cleanup backup can still contain them. The report does not judge task
> success from Copilot answers.
>
> - You can see your own coaching at [URL]. Comparisons with your team and the organisation are
>   averages over a minimum group size (five people by default) — never another person's figures.
> - It also records how your requests came across — positive, neutral or negative — and whether a
>   request appears to contain somebody's name, confidential information such as health or pay
>   details, or strong language. This is so we can help people avoid typing things into Copilot
>   that are better kept out of it. It is the tool's best guess, not a finding, and it is not used
>   for performance assessment.
> - Each tip asks you whether it was useful. That answer tells us whether the coaching is worth
>   keeping, it is only ever seen by you, and you can change it at any time.
> - A small team ([team]) can see organisation-wide results to find common needs, reduce waste and
>   plan shared solutions.
> - Results are not used for performance assessment.
> - Data is stored on [hosting location] and sent to [model deployment/processing region] for analysis. [Client] applies [retention process]; the app has no automatic retention or erasure feature.
> - Questions or requests: [contact].


## Frustration and corrective-instruction assessments

The independent frustration classifier sends each eligible typed prompt and a bounded number of
the same person's preceding prompts to the configured Azure model in an additional call.
Original context is sensitive prompt wording — their own earlier prompts, never a reply, because
no reply is stored. The existing sample, exclusions and analysis lookback apply. Cache and classifier
versioning are separate from Brief scoring. Missing wording is never manufactured.

The database retains per-prompt frustration and correction labels, classifier/model
version, input fingerprint, assessment time and validated literal evidence references.
Organisation viewers receive safe labels; evidence quotations are wording and require
Prompt reader access. Personal routes derive ownership from the signed-in identity.
Adoption receives an anonymous aggregate, ignoring person/directory filters and withholding
all figures below the minimum assessed-person group size. No named-person frustration
ranking or model-written explanation is added to an executive surface.

A **corrective instruction** is now identified from the person's own prompts alone: that they
asked again, or asked for the same thing differently. What Copilot did between the two is not
known here, so the label says what the person did and **is not proof that Copilot failed, or that
anything was missed**. Frustration is assessed independently of it, and neither changes a Brief
score.

These assessments are for adoption and self-improvement only, never performance
management or discipline. Detection accuracy
has not been measured against an authorised model calibration set. Include
`prompt_frustration` with other analysis tables in any authorised subject-access or
erasure procedure; automated retention/erasure remains out of scope.

## What a recorded failure may say

A failure message is not neutral text. When a Graph read or a model call fails, the error the
service hands back can quote what was sent to it or what it was about to send us, and those
messages are written into the database — onto a job run's statistics, onto a conversation's failed
analysis, onto a progress line — where they outlive the run and are read back on screen days
later. A length cap is no protection: it keeps the beginning of the text, which is where a quoted
payload starts.

So a failure is recorded as three things that are not prose (`shared/diagnostics.py`): the
exception's **type name**, an **HTTP status** when it carries a valid one, and the service's own
**error code** — admitted only if it is one of an explicit list of codes this product knows, such
as `Authorization_RequestDenied`, `usageDataUnavailable` or `content_filter`. A code that is not
on that list is dropped, whether it is a sentence or a short unrecognised word: nothing
uncatalogued is stored. A run that failed therefore records `GraphError http_502` and nothing
else, so whoever is diagnosing it reads the refusing service's own logs rather than ours. That is
the cost of the rule, and the status and code are kept so the label still says which failure it
was.
