# Scale limits for the public preview

The 0.1.1 Docker-first preview is for bounded Linux/amd64 pilots, not a
qualified large-tenant release. Current prompts-only full-size testing retained
the expected prompts but failed report-speed targets. No universal supported
user-count or memory cutoff has been established. Successful smaller tests do
not qualify larger installations.

Earlier response-inclusive storage figures are historical planning examples,
not measured prompts-only growth rates or capacity guarantees. Measure database
growth, report latency, collection memory, backlog and backup requirements on
an isolated representative workload before expanding a pilot. Do not use a
healthy endpoint or a successful import as proof that reports meet speed targets.

Public distribution does not include private development diaries, tenant rollout
evidence or infrastructure measurements. This summary preserves the unresolved
qualification boundary without presenting those records as public benchmarks.
The source includes synthetic scale and fault-profile harnesses under
`tests/scale/`; their results apply only to the exact workload and build exercised.

Windows/Azure installation and cross-version upgrades also remain unverified.
See [installation prerequisites](install/01-before-you-start.md),
[solution sizing](implementation/02-solution-architecture.md#sizing),
[operational limits](implementation/09-limitations.md) and
[recovery](install/08-looking-after-it.md).
