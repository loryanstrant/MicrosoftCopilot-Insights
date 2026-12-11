# Two-source usage operations

## Default and activation

The default is validation-only. Source comparison reads a completed derived revision
of stored History and audit evidence. Ordinary reporting stays on its baseline
History population until a separately validated revision is activated. A successful
source read, rebuild or synthetic test does not activate reporting, establish
publication completeness or qualify large-tenant operation.

Opening reports starts no Graph read, import, rebuild or model analysis. Audit-only
prompt identities do not manufacture conversation or prompt-text content rows.
Analysis eligibility, Cowork classification and credit allocation are unchanged.

## Identity and safe publication

Source envelopes are immutable and fingerprinted; changed evidence is retained as
a new version. Canonical identity includes tenant, stable account, thread and
message. Current UPN or licence membership is not historical ownership or scope
proof. Unqualified, missing and conflicting evidence remains diagnostic.

Restricted Usage/location inclusion requires explicit, fresh per-prompt eligibility
proof under the current configuration. A recognised host alone is insufficient.
Broader adoption reporting can recognise validated prompts without that restricted
proof; do not label such a licence unused. Raw host strings and source payloads
must not leak into aggregate app labels.

Successful-read coverage is interval-based and preserves gaps. A failed read never
advances the other source's checkpoint or creates successful coverage. Audit pages
are staged before one transaction publishes a complete window. Abandoned staging
is not usage; never sweep a running read. Publication and revision-pointer changes
share transaction locking; comparison responses use a consistent database snapshot.

## Rereads and limitations

The collection schedule supports daily seven-day and weekly thirty-day catch-ups,
with independent durable History/account and audit clocks using UTC calendar dates.
Failures and cancellations do not advance the affected clock or shorten unread
retry bounds. Manual historical reads do not rewind automatic progress. Reads are
bounded; retained source evidence is not deleted by replay.

This is a catch-up policy, not a completeness guarantee. Publication beyond the
thirty-day horizon may still be missed. First-seen age is not a measurement of
Microsoft's publication delay. Synthetic recovery is not production replay proof.

## Operator validation

Use a throwaway database copy before any stored-record import or rebuild. Verify
legacy ownership independently of current configuration. An attested single-tenant
import can fill missing ownership but must refuse conflicting ownership and must
not alter source text, scores or freshness. Repeating the same input must not
manufacture new prompts or observations.

A staged rebuild does not replace an active revision until complete. There is no
CLI activation switch. Activation requires persisted identity, measured replay,
scale and report-validation evidence, replay policy and evidence reference; an
unfinished or outdated revision must be rejected. Do not manufacture coverage,
set the active pointer directly or treat a smaller-population check as full-size
qualification. Verify tenant/revision/source high-water under the publication lock
and read back actual reporting mode and answers afterwards. Expanded scope or a
tenant change needs fresh qualification.

Rollback restores the prior reporting pointer, or baseline History if none exists,
without deleting source evidence. Keep comparison and active-report pointers distinct.

## Reporting contract

`/metrics/source-comparison` and its CSV require organisation-view access; personal,
executive-only and administrator-only accounts gain no access. Prompt-reader access
does not expose raw source payloads there. Counts are distinct prompt identities,
not event counts or the greater of two source totals. Unavailable source counts
remain null rather than zero. App conversation buckets can overlap and must not
be summed to an organisation total. No raw bodies, URLs or message/thread IDs are
returned. Baseline-versus-staged checks must cover equal dates, app and person
filters, identity consistency and content/coverage qualifiers.

See [deployment](../deploy.md), [privacy and data](07-privacy-and-data.md),
[recovery](../install/08-looking-after-it.md) and
[public scale limitations](../scale-results.md). Full-size reporting performance
remains unqualified; successful smaller checks do not remove that limitation.
