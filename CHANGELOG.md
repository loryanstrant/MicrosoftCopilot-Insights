# Changelog

## 0.1.1 - First public-preview candidate

`v0.1.1` is a prerelease, not stable. Published availability is established by
the GitHub release, not by this source document. The preview targets bounded
Linux/amd64 Docker pilots.

- Consolidates Copilot adoption, usage, prompt quality, coaching, licences, credits
  and Azure spend in one self-hosted product, including Copilot Cowork reporting.
- Retains user prompts and permitted audit metadata, not Copilot responses.
  Eligible prompts and analysis context are sent to the configured model deployment.
- Provides five reporting/administration roles, with prompt access separate from
  named reporting and administration separate from reporting access.
- Computes headline figures from database queries and application arithmetic,
  not language-model arithmetic. Conversation-level credits are estimates.
- Supplies a current-source snapshot and bundled Docker ZIP; installation does
  not require a registry login or host Python.
- Adds separately approved manual GHCR delivery of the same accepted images, with
  fixed ZIP validation and versioned tags. Package visibility and anonymous pulls
  are verified separately; see [container image delivery](release/ghcr.md).
- Refuses HTTP redirects for authenticated registry requests, including token,
  manifest and upload requests. Existing tags must match the accepted manifest
  digest as well as config and layers; the accepted image bytes are unchanged.

Windows/Azure installation, cross-version upgrades and large-tenant performance
remain unverified. Outcomes, completion rates, response counts, working/waiting
periods and empty-run results are unavailable, not zero. Coaching is for
self-improvement and adoption, never performance management.

See the [installation guide](docs/deploy.md), [privacy guide](docs/implementation/07-privacy-and-data.md),
[security information](SECURITY.md) and [candidate build guide](release/README.md).
