# 09 Limitations and why

| # | Limitation | Why | Effect and workaround |
|---|---|---|---|
| L1 | **No API for Cowork credits per task** | Microsoft's Copilot Cost Management API reports credits per person per day, not per task, and it is a preview API Microsoft could change without notice | Credits are read from Microsoft Graph automatically; per-task, per-use-case and per-schedule figures are **estimates** — each person's daily credits are shared equally across that day's tasks; no duration-based matching |
| L2 | **No API for Cowork schedules** | Cowork records each scheduled run as a new task whose prompt appears to come from the person | Schedules are recognised from repetition — from the second run, with the first marked *likely*. A schedule that has run once is not yet a schedule |
| L3 | **The audit log has no prompt text; the interaction export has no tools or models** | Different Microsoft sources capture different facets | Both are collected and joined on message id. Without `AuditLogsQuery.Read.All` the tools, models, files and approvals pages are empty |
| L4 | **Audit data lags and expires** | Purview can lag activity by up to a day; Audit (Standard) keeps records 180 days | Each run re-reads 24 hours; enrichment beyond 180 days isn't possible. Stored records are kept, so history isn't lost once collected |
| L5 | **Audit queries use the Graph beta API** | `security/auditLog/queries` is only in beta | Microsoft may change it; enrichment fails independently and is reported in Run history |
| L6 | **Interaction history depends on Microsoft's retention** | Copilot interaction history is retained per the tenant's Copilot retention policies | Backfill can only reach as far back as Microsoft holds; collect regularly from go-live |
| L7 | **Only Copilot-licensed users are collected** | The interaction API is called per user; iterating every directory user would be slow and wasteful | People who lose their licence keep their history but aren't collected further |
| L8 | **Scores and use cases are model judgements** | Brief quality and the kind of work can only be judged from language | The overall score is calculated in code for repeatability; levers not needed aren't penalised; administrators can merge use cases. Treat individual scores as coaching, not measurement |
| L9 | **Grouping varies** | The catalogue model can keep apart work that people see as the same, or vice versa | Merge entries on Use cases; a rebuild regroups and replaces merges (decisions kept where names survive) |
| L10 | **Opportunities are suggestions** | Based on what people asked Cowork, not on licensing, existing projects or cost | Use as a starting list for a conversation; record decisions |
| L11 | **One time zone for the organisation** | Per-person zones need `MailboxSettings.Read`, an extra permission | Off-hours findings and schedule times use the organisation's zone |
| L12 | **Outcomes, duration and empty-run figures unavailable** | Copilot replies and progress markers are not retained | Never infer task success, working/waiting time or empty runs from user prompts |
| L13 | **Custom plugins show by id** | Display names need Agent 365 licensing to read from Graph | Tools & models shows ids for custom plugins |
| L14 | **Team comparisons need five other people** | Below that an average plus your own figure could reveal an individual | Small departments fall back to the manager's team, else no team comparison is shown |
| L15 | **No automatic retention or purge** | Not yet built | Agree a period and schedule a purge (see [runbook](11-operations-runbook.md)) |
| L16 | **No per-person exclusion list** | Not yet built | Test accounts can be excluded with test-activity phrases; for opt-outs, see [Privacy](07-privacy-and-data.md) |
| L17 | **Derivation recomputes all history each run** | Schedule labels depend on history; recomputing guarantees consistency | Large-tenant report-speed targets have not passed; see [scale results](../scale-results.md) |
| L18 | **Narrow screens** | The suite's fixed sidebar is not designed for phones | Use on a laptop or tablet |
| L19 | **Suggested prompts are cached in memory** | Simplicity | They are regenerated after an API restart (a small model cost) |
| L20 | **Azure spend needs Cost Management Reader** and a billing policy charging to Azure | Pay-as-you-go Copilot is billed through Azure; prepaid credits are not visible there | Without it, money uses the price in Settings or the US$0.01 list price |
