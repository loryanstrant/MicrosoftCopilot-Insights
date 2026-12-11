# Copilot Credits API contract

Copilot Credits are collected from Microsoft Graph under
`/beta/copilot/costManagement`. This is a beta API, not a v1.0 contract or a
production-support guarantee. This public summary describes collection rules,
not tenant measurements or raw response evidence. There is no credits-upload
fallback: failed reads remain visible collection failures.

## Reports and permissions

Balance, service, funding, user/group usage records, user details and spending-policy
operations are distinct reads, with distinct availability and freshness. Use
processed records for totals and rankings, and raw details for bounded detail;
Microsoft does not guarantee exact equivalence between them. Do not assume a
billing-session ID joins to a conversation. Conversation allocations remain
labelled estimates, not measured duration or guaranteed attribution.

The daily service report covers exactly one completed UTC day: inclusive
`startDate`, exclusive next-day `endDate`. Current-day, future and multi-day ranges
are not valid for that endpoint. `$top` accepts 1 through 100, but does not guarantee
page size; `$skip` is unsupported. A continuation is not a point-in-time snapshot.
User detail has its own bounded-window rules; do not apply daily selectors to all
operations indiscriminately.

The documented daily-report application permission is
`CopilotCostManagement-Reports.Read.All`, with `CopilotCostManagement.Read.All` as
the higher-privileged alternative. Other operations have their own permissions,
including policy, assignment and user-data scopes. App-only user/group/detail and
policy behaviour may differ from published permission tables and can change in
beta. Treat access as conditional: verify each required operation in the target
environment rather than promising that one permission covers everything.
Per-user balances with the additional user-data permission, nested-group behaviour
and allowance precedence remain unverified here. A 403 is not a zero balance.

## Nine collection rules

1. Use Microsoft's `remainingQuantity`; never calculate remaining as purchased
   minus consumed. Store purchased, consumed and remaining as returned.
2. Keep provider strings verbatim; never guess billing, funding or service IDs from
   display names. An unknown unit makes a reading partial, not automatically credits.
3. A report without a source timestamp gets none. Do not borrow the balance watermark
   or treat fetch time as source freshness.
4. Revisions replace earlier readings, including downward changes. Keep fetch times,
   select the latest reading and reread the last seven days daily.
5. A fully paged successful empty list is zero for that covered read. A
   `404 usageDataUnavailable` is no data, not zero. Failed or partial reads are
   incomplete and must not fabricate a figure; `503 sourceUnavailable` is not zero.
6. One failed call does not retire another call's data. Balance and funding have
   independent collection success and availability.
7. Refuse redirects. Follow `@odata.nextLink` unchanged only on the same host and
   path; bound pagination. Make one request at a time, pace to at most about two
   per second and honour `Retry-After`. Retry a 401 exactly once with a fresh token.
8. Label the source as beta wherever its figures are presented.
9. Overage is funding-report-only. Daily service, user and group figures exclude it;
   show it separately rather than distributing it across people.

Also, never sum group records to a tenant total: policy audiences are not the
whole tenant and can overlap. Purchased pool credits are not a policy spending cap.
Non-billable use must not be subtracted indiscriminately from a paid pool.

## Freshness, estimates and billing

A sum of completed daily service records is a derived view, not documented parity
with an admin-centre month-to-date card. State covered dates and collection gaps;
exclude the current incomplete UTC day and reconcile equal periods before claiming
parity. Dashboard refresh intervals are not API availability guarantees. Absent
services are not invented zero rows, and display labels do not establish service IDs.

Estimated personal headroom is not an authoritative entitlement or hard-stop
balance. Missing current-day usage, policy precedence, overlapping audiences,
nested membership and balance freshness can affect estimates. Use Microsoft's
returned balance when available and disclose uncertainty rather than promising
that an estimated zero blocks use.

Azure currency charges are a separate billing view with their own collection clock.
Do not add credits and Azure spend as another bill or infer currency from a daily
credit record. A failed prompt-history read must not prevent the Azure cost read.

## Public provenance

- [Cost Management API overview](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api/admin-settings/cost-management/overview)
- [Daily service API: selectors, paging, permissions and sample IDs](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api/admin-settings/cost-management/costmanagementserviceusagerecord-list)
- [Admin-centre views, refresh intervals and estimated cost](https://learn.microsoft.com/en-us/copilot/implement/usage-based-billing-copilot-credits-monitor-spending)
- [Credit-managed billing experiences](https://learn.microsoft.com/en-us/copilot/plan/usage-based-billing-overview-copilot-credits)
- [Azure billing scope and availability delay](https://learn.microsoft.com/en-us/copilot/implement/usage-based-billing-compare-dashboard-views)

For application context see [deployment](../deploy.md),
[calculations](../implementation/08-calculations.md) and
[privacy and data](../implementation/07-privacy-and-data.md).
