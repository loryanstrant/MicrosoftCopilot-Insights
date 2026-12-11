# Guarded cleanup of stored Copilot responses

## Scope and approval

This procedure cleans one application database after the prompts-only correction is installed. It does not erase private exports, downloads, images or backups. Those copies require their own inventory and explicit approval. Never describe database cleanup as a complete purge of every copy.

Code review, a merged change, a migration, an approved plan and a successful dry run do not authorise production deletion. Ask separately for the database cleanup using the exact target, current counts and expected impact. Deployment and resuming the paused worker are also separate approvals.

Keep the worker paused and avoid manual Run, backfill, imports, settings changes and analysis until the correction, migration and cleanup have been verified. Confirm no collection or analysis job remains active. Do not create a new response-containing backup just to perform this cleanup.

## What the tool does

`scripts/cleanup_responses.py` defaults to a read-only, count-only dry run. No Graph request, model call, migration, source import, reporting activation or automatic reassessment is made.

The full apply removes response message rows and their message judgements; every stored response-envelope version and its observations/candidates/links; old response-based frustration assessments; transient staging; and empty-run findings. It minimises audit metadata using the same typed projection as collection, removes nested response records from retained prompt envelopes, clears retired response-derived figures and old written analysis, and removes unsafe diagnostic wording. It retains audit non-prompt identifiers and flags without response wording.

Scores, ratings, original analysis hashes/framework versions/timestamps, prompt identities/wording/timestamps/metadata, configuration and credit amounts/bases/timestamps are protected by before/after fingerprints. Retained prompt quotations must occur verbatim in a retained prompt belonging to the conversation owner and configured tenant; unproven ownership withholds the quotation without deleting the original prompt. Legacy lever reasons and tips are cleared because they were written with the response visible; numeric ratings and supported prompt quotations remain. Ambiguous records stop the operation rather than risking a user prompt. Unknown analysis provenance refuses cleanup; an explicit null basis is the documented new prompt-only contract because migration 0033 marks every pre-existing judgement. Response-like side fields (including `reply`, `reply_text` and `replyBody`) and unmarked assistant records outside a user prompt body are refused by both collection and cleanup. A person's own prompt body remains opaque and can legitimately quote an answer.

Historical analyses remain marked `response_visible` and held by the existing judge guard. Their fingerprints are not restamped to suggest they were produced by the new judge. A normal analysis run makes no provider call for those held rows. Only a separately authorised forced re-analysis or enabling `ANALYSIS_REJUDGE_LEGACY` reopens them.

## PostgreSQL procedure

1. Verify the intended database target without printing its URL or credentials. Confirm the prompts-only API code and migration 0033 are installed, the worker remains stopped and no jobs are marked running. Do not resume collection as part of deployment.
2. Run `python -m scripts.cleanup_responses` in the approved runtime environment. This writes nothing. Read the counts and any migration/format refusal. Unknown or contradictory records need investigation; do not override the refusal.
3. Obtain explicit approval for the exact cleanup scope and current counts, including removal of old written coaching and response-based frustration findings while preserving scores and prompts. The diagnostic cleanup deliberately retains known machine counters, dates and error types rather than arbitrary provider text.
4. After approval, run `python -m scripts.cleanup_responses --apply --confirm REMOVE_STORED_RESPONSES --expected-prompts <approved-prompt-count> --maintenance-confirmed`. The typed token and maintenance flag are safeguards, not substitutes for approval. Use the prompt count from the current approved dry run, not an earlier example.
5. Read the result. The operation holds the publication lock and writer locks, refuses running jobs or active combined reporting, and uses bounded keyset reads inside one atomic transaction. Readers remain available; writers can wait or cause cleanup to refuse. A preservation or final constraint-validation failure rolls back the whole operation. An interrupted operation can be retried after inspecting its state; do not assume an uncertain invocation failed.
6. Run the read-only dry run again. No destructive target should remain; `preserved_prompts` is a preserved population, not unfinished work. Verify the result reports preservation and PostgreSQL constraint validation. Inspect the corrected API and reports using appropriate access; do not use a healthy status alone as proof.
7. Obtain separate approval before resuming the worker or running new paid calibration. Combined reporting remains disabled until its independent validation and activation gates pass. Old unsupported attribution revisions remain unsupported; cleanup is not a fresh validation snapshot.

## SQLite development databases

SQLite is used by tests, not by the production stack. SQLite cannot add a `NOT VALID` check over stored response rows. If an old SQLite database needs migration 0033, use the explicit `--bootstrap-sqlite` dry run and separately approved apply with the same confirmation/count/maintenance guards. This mode removes only response message rows and their message judgements; it reports `complete: false`. Then run migration 0033 and the full dry run/apply procedure. Source copies, narratives and other targets are not cleaned by bootstrap alone. Never call bootstrap a complete cleanup.

## Verification contract

The fictional SQLite tests cover no-write dry runs, all envelope versions, prompt/score/configuration/credit preservation, zero provider calls, idempotence, ambiguous-record refusal, active-job refusal and full rollback on preservation failure. The explicitly guarded PostgreSQL test uses only disposable database names and verifies the same core preservation rules, removal of seeded response copies, final constraint validation and rejection of new response writes.

No live apply is authorised by this document. Backup expiry or deletion and cleanup of explicitly named private exports remain separate operations.
