# Implementation documentation pack

Documentation to prepare for implementing **Microsoft Copilot Insights** (0.x preview; Windows/Azure installation unverified) in a
client tenant. The Markdown in this folder is the source; a combined Word pack is generated from
it for the client (see [Building the Word pack](#building-the-word-pack)).

| # | Document | Audience |
|---|---|---|
| 01 | [Solution overview](01-solution-overview.md) | Sponsors, everyone |
| 02 | [Solution architecture](02-solution-architecture.md) | Architects |
| 03 | [Prerequisites and requirements](03-prerequisites.md) | Client IT, identity, Azure |
| 04 | [Installation and configuration](04-installation.md) | Implementers |
| 05 | [Permissions and access model](05-permissions-and-access.md) | Security, HR, identity |
| 06 | [Security assessment](06-security-assessment.md) | Security |
| 07 | [Privacy and data handling](07-privacy-and-data.md) | Privacy, legal, HR, works council |
| 08 | [How the figures are calculated](08-calculations.md) | Analysts, sponsors |
| 09 | [Limitations and why](09-limitations.md) | Everyone |
| 10 | [Cost of operation](10-cost-of-operation.md) | Sponsors, finance |
| 11 | [Operations runbook](11-operations-runbook.md) | Support |
| 12 | [Developer guide](12-developer-guide.md) | Developers |
| 13 | [User guide](13-user-guide.md) | End users, administrators |
| 14 | [Acceptance testing and handover](14-acceptance-and-handover.md) | Client, delivery lead |

Placeholders in square brackets — `[Client]`, `[region]`, `[support contact]` — are filled in for each
installation.

## Sources of truth

These documents summarise; when they disagree with the code, the code wins. Architecture rationale is in
[`DECISIONS.md`](../../DECISIONS.md), release notes in [`CHANGELOG.md`](../../CHANGELOG.md), and
the in-app **About** and **Setup guide** pages.

## Building the Word pack

```bash
python3 release/build_package.py --output-dir dist/preview
```

Run from the repository root with Python 3.12+ and Docker. The portable builder
includes Markdown sources and simple Word guides preserving source headings,
URLs, table rows and code. Diagrams/screenshots remain in the accompanying source
documentation. See [package tooling](../../release/README.md).
