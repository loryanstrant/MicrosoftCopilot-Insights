# 14 Acceptance testing and handover

## Acceptance tests

| # | Area | Test | Expected result | Pass |
|---|---|---|---|---|
| A1 | Deployment | Open the dashboard URL; check `/health` | Sign-in page; health 200 | ☐ |
| A2 | Deployment | **About** shows the expected version | Version matches the release deployed | ☐ |
| A3 | Graph | **Test connection** | Licensed-user count matches the admin centre; no missing permissions | ☐ |
| A4 | Collection | **Run now**, then Run history | Collection, audit and analysis jobs succeed | ☐ |
| A5 | Collection | Pick a known user with recent Cowork tasks | Their retained user prompts and follow-ups appear; Copilot replies and progress markers are not stored or exposed | ☐ |
| A6 | Collection | Every Copilot app is collected | **Administration** counts conversations from Copilot Chat, Word and Outlook as well as Cowork; the quality pages (Prompt quality, People coaching, Your coaching) score every app, while schedules and task-credit estimates stay Cowork-specific; outcomes, completion rate and execution duration are unavailable | ☐ |
| A7 | Enrichment | Open a task a day after it ran | Tools, model, files and approvals shown | ☐ |
| A8 | Schedules | A known recurring Cowork task | Recognised on **Schedules** with the right cadence | ☐ |
| A9 | Analysis | Open a typed task | Score and levers for eligible English prompts, prompt-only coaching where available; stronger brief only for its owner; no outcome | ☐ |
| A10 | Use cases | Use cases page | Entries are sensible; merge works for an admin | ☐ |
| A11 | Opportunities | Opportunities page | Use cases with ≥ N people listed with a route; a decision can be recorded | ☐ |
| A12 | Access | Sign in as a person outside the organisation-view group | Only *Your coaching*; organisation URLs refused | ☐ |
| A13 | Access | Sign in as an organisation-view member | Organisation pages visible; Settings not; other people's prompt text/search refused without Prompt reader | ☐ |
| A14 | Access | Sign in as an admin-group member | Settings, Backfill, Run history available; no reporting data unless separately granted | ☐ |
| A15 | Access | Person outside the report-access group (if used) | Refused at sign-in | ☐ |
| A16 | Privacy | *Your coaching* in a department with < 5 other users | Team comparison withheld with the reason, not zero | ☐ |
| A17 | Privacy | Click a use case under *What others use Copilot for* | Suggested prompt with placeholders and no names | ☐ |
| A18 | Cost | Run a collection | Credit figures appear on Cost and Your coaching; the Cost page states Microsoft's own as-of date | ☐ |
| A19 | Cost | **Test Azure cost** (if used) | Copilot spend read for the configured subscriptions | ☐ |
| A20 | Operations | Rotate the client secret per the runbook | Collection continues | ☐ |
| A21 | Security | Baseline controls in the security assessment | Each control in place or accepted as a risk | ☐ |
| A22 | Privacy | Employee notice published; DPIA signed off | Evidence on file | ☐ |

## Handover checklist

| Item | Owner | Done |
|---|---|---|
| Dashboard URL, environment and resource group documented | Implementer | ☐ |
| Break-glass admin password in the client vault; implementer's knowledge of it revoked by rotation | Client platform team | ☐ |
| App-registration owners set to the client platform team; secret expiry reminder created | Identity admin | ☐ |
| Admin, executive, organisation-view, Prompt reader and optional report-access groups reviewed | Identity admin | ☐ |
| Monitoring alerts configured | Client platform team | ☐ |
| Backup retention set and a restore tested | Client platform team | ☐ |
| Retention period agreed and purge scheduled | Privacy + platform team | ☐ |
| Support model and contacts agreed | Delivery lead | ☐ |
| Repository access and release process explained | Implementer | ☐ |
| Training: administrators (1 hour), organisation-view users (1 hour) | Implementer | ☐ |

## Risks and dependencies

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Microsoft changes the Cowork app class or interaction format | Medium | Conversations are still collected but stop being labelled Cowork, so the reporting pages empty out | Run history alerts; collection asks Graph for no app class at all, and which app a conversation belongs to is decided by two constants in one place (`COWORK_APP_CLASS` and `COWORK_CONVERSATION_TYPE` in `shared/copilot_apps.py`) |
| Graph beta audit API changes | Medium | Tools/models/approvals stop | Enrichment fails independently; collection continues |
| Microsoft releases a Cowork usage or schedules API | Medium | Opportunity to replace estimates | Adopt in a later release |
| Model deployment retired | High over 12–18 months | Analysis fails | Move to a newer deployment in Settings; bump prompt version if output changes |
| Privacy approval delayed | Medium | Go-live delayed | Start the DPIA and consultation early |
| Low trust in scores | Medium | Coaching ignored | Position scores as coaching; explain the levers; publish the methodology (About page) |

## Sign-off

| Role | Name | Signature | Date |
|---|---|---|---|
| Client sponsor | | | |
| Client security | | | |
| Client privacy | | | |
| Delivery lead | | | |
