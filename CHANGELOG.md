# Changelog

## 0.1.5 - Unselect all in tick-list filters

`v0.1.5` is a preview, not stable. Availability must be checked on the release
page. It keeps the 0.1.4 scope: API, worker and PostgreSQL only, with your own
trusted HTTPS reverse proxy.

- Every tick-list filter now has an Unselect all button, so you can clear the
  list and tick only the names you want. It says Unselect all when everything is
  ticked and Select all at any other time, and acts on the whole list even while
  you are searching.
- The report stays as it is after Unselect all until you tick a choice. Closing
  the list without ticking anything brings the old ticks back.
- Unticking the last ticked choice now leaves the list empty. It used to tick
  everything again.

There are no database or settings changes. Earlier downloads, tags and numbered
image versions remain unchanged. Fresh public-source builds and exact-package
acceptance are required for 0.1.5. Windows/Azure installation and large-tenant
performance remain unqualified.

## After 0.1.4 - Images also published as `latest`

From this change on, publishing a release to the GitHub Container Registry also
points the `latest` tag of the API and worker images at that release. `latest`
means the newest published release, not a stable one. Numbered tags are never
replaced, and PostgreSQL has no `latest` tag. The 0.1.4 ZIP and its images are
unchanged. See [container image delivery](release/ghcr.md) for availability checks.

## 0.1.4 - Access groups accept object IDs only

`v0.1.4` is a prerelease, not stable/latest. Availability must be checked on
the release page. It keeps the 0.1.3 scope: API, worker and PostgreSQL only,
with your own trusted HTTPS reverse proxy.

- The five boxes in Settings, Who can see what, accept only an Entra group
  object ID, or a blank. The screen says so, marks any other value at its box
  and refuses to save it, and the server refuses it too.
- Earlier versions accepted a group name. Test groups looked the name up and
  reported the group as found, but sign-in could not use a name, so members of
  that group saw only Your coaching. Test groups no longer looks names up.
- If you saved a name, replace it with the group's object ID: in the Microsoft
  Entra admin centre open Groups, All groups, the group, then copy Object ID.
  Until you do, that setting admits nobody and Settings shows an error. It is
  never treated as blank. The boxes save together, so replace every saved name
  before saving.
- An object ID saved in capital letters now matches at sign-in.
- The product icon is now Lens in chat.

Existing 0.1.3 installations can apply the same remedy without updating: save
the object ID, in lower case, instead of the name.

The 0.1.1, 0.1.2 and 0.1.3 downloads, tags and image versions remain unchanged.
Fresh public-source builds and exact-package acceptance are required for 0.1.4.
The change is checked by automated tests and fictional data, not against a real
Entra tenant. Windows/Azure installation, cross-version upgrades and
large-tenant performance remain unqualified.

## After 0.1.3 - Old proxy image removed from GHCR

The separate 0.1.1 Caddy proxy image was deleted from the GitHub Container
Registry on 15 December 2026 and can no longer be pulled. The 0.1.1 ZIP still
carries its own copy. The API, worker and PostgreSQL images for 0.1.1, 0.1.2
and 0.1.3 are unchanged.

## 0.1.3 - Entra sign-in redirect address fix

`v0.1.3` is a prerelease, not stable/latest. Availability must be checked on
the release page. It keeps the 0.1.2 scope: API, worker and PostgreSQL only,
with your own trusted HTTPS reverse proxy.

- Fixes the Entra redirect URI shown in Settings when a proxy reports
  `X-Forwarded-Proto: https` without `X-Forwarded-Host`, as Azure Container Apps
  ingress does. The app previously advertised an `http://` callback, which Entra
  refuses (AADSTS50011). It now uses the forwarded scheme with the Host header.
  `PUBLIC_BASE_URL` still takes precedence when set.
- The Azure template now sets `PUBLIC_BASE_URL` on the API container to its
  default `https://` Container Apps address. If you add a custom domain, change
  `PUBLIC_BASE_URL` to match and register the new redirect URI.
- Existing Azure installations can fix sign-in without reinstalling: set
  `PUBLIC_BASE_URL` on the API container app to its `https://` application URL,
  then register the redirect URI that Settings shows.

The 0.1.1 and 0.1.2 downloads, tags and image versions remain unchanged. Fresh
public-source builds and exact-package acceptance are required for 0.1.3. The
Azure change is checked by automated tests and a successful template build, not
by a real Azure deployment. Windows/Azure installation, cross-version upgrades
and large-tenant performance remain unqualified.

## 0.1.2 - Proxy-free public-preview candidate

`v0.1.2` is a prerelease, not stable/latest. Availability must be checked on
the release page. New packages contain API, worker and PostgreSQL only. Supply
your own trusted HTTPS reverse proxy and certificate; the API defaults to
`127.0.0.1:8005` and the database has no published port. The installer refuses
a silent update of an older bundled-proxy installation; follow the backed-up
migration guide first. Cross-version upgrades remain unqualified.

The historical 0.1.1 download, tags and image versions remain unchanged. Fresh
public-source builds and exact-package acceptance are required for 0.1.2; old
validation receipts do not qualify the new bytes. No proxy image is published
for 0.1.2. Windows/Azure and large-tenant qualification remain unchanged.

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

## Implementer-managed reverse proxy

Current source removes the supplied Caddy image and installer proxy/certificate
provisioning. New packages contain API, worker and PostgreSQL only; HTTPS and
restricted backend access belong to the implementer. Legacy installations need
an explicit, backed-up migration. Existing published artefacts are unchanged.
