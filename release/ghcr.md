# Container image delivery

The 0.1.5 preview has a separately approved GitHub Container Registry (GHCR)
delivery route. Publication and anonymous availability must be checked in GitHub;
this document alone does not prove that packages are public. The downloadable
[preview ZIP](https://github.com/loryanstrant/MicrosoftCopilot-Insights/releases/tag/v0.1.5)
remains the recommended installation route, including settings and recovery
support. Pulling images alone does not configure or install the application.

## Images and pull commands

The 0.1.5 preview contains API, worker and PostgreSQL only. Supply your own
trusted HTTPS reverse proxy and restricted backend connection. The published
0.1.2, 0.1.3 and 0.1.4 ZIPs and images, and the 0.1.1 ZIP and its API, worker and PostgreSQL images,
are historical artefacts and remain unchanged; their receipts are not acceptance of
the 0.1.5 bytes. The separate 0.1.1 Caddy package was deleted from GHCR on
15 December 2026 at the owner's request; the 0.1.1 ZIP still carries its own copy.

These versioned Linux/amd64 images are the same accepted image bytes supplied in
the preview ZIP. Do not substitute upstream database images: the bundled
supporting images include the reviewed component rebuilds.

| Component | GitHub package |
| --- | --- |
| Dashboard/API | [API](https://github.com/users/loryanstrant/packages/container/package/microsoftcopilot-insights%2Fapi) |
| Background collection/analysis | [Worker](https://github.com/users/loryanstrant/packages/container/package/microsoftcopilot-insights%2Fworker) |
| Database | [PostgreSQL](https://github.com/users/loryanstrant/packages/container/package/microsoftcopilot-insights%2Fpostgres) |

After public visibility is verified, these pulls require no registry login:

```sh
docker pull ghcr.io/loryanstrant/microsoftcopilot-insights/api:0.1.5
docker pull ghcr.io/loryanstrant/microsoftcopilot-insights/worker:0.1.5
docker pull ghcr.io/loryanstrant/microsoftcopilot-insights/postgres:0.1.5
```

### The `latest` tag

Each publication also points `latest` at the same API and worker images:

```sh
docker pull ghcr.io/loryanstrant/microsoftcopilot-insights/api:latest
docker pull ghcr.io/loryanstrant/microsoftcopilot-insights/worker:latest
```

`latest` means the newest published release, not a stable one. It is the only tag
that moves; numbered tags are never replaced. Use the same tag for both images,
back up first, and use a numbered tag if you need to choose when versions change.
PostgreSQL has no `latest` tag, because a later major version cannot open an older
data directory.

No stable tag is published by this route. Windows/Azure installation,
cross-version upgrades and large-tenant performance remain unverified. Existing
security findings and operating restrictions still apply; registry delivery is
not a new security certification. See [security information](../SECURITY.md).

## Accepted package and source identity

The 0.1.5 delivery record pins the accepted ZIP SHA-256
`e043f3585e3ff5b2fab0c579e3436d8531640c7b52afb1b904c44c8a603688be`
and package/image source freeze
`c6cd08c76770df85039e10195876ab07a5955146`. The public source inventory hash is
`f2978eb9728a3db8d79c1f7d85b3baaa771adc3321c3a5a1ade5e1b4025de3d1`.
The publisher update is a later delivery commit, not the package's build source.
The archive and build-time manifest remain unchanged. Validation and publication
receipts are separate assets; current delivery source may therefore differ from
the source inside the ZIP without changing the accepted image bytes.

The current publisher requires exactly three components and rejects a proxy or
any other package, including the historical 0.1.1, 0.1.2, 0.1.3 and 0.1.4 ZIPs. It never
replaces an old tag, ZIP or validation receipt.

## Maintainer publication procedure

1. Merge reviewed changes and passing checks on canonical Gitea first. Transfer
   only the reviewed public-safe changes to the GitHub snapshot; never push
   private Git history, media or private-source application images.
2. Keep Actions disabled during that transfer. Disable every unrelated GitHub
   workflow, including Tests and Public distribution information, before enabling
   Actions for **Publish accepted preview to GHCR** only. The canonical private
   registry workflow remains guarded to skip on github.com. Transfer no private
   registry credentials or saved PAT into GitHub secrets.
3. On GitHub open **Actions**, select **Publish accepted preview to GHCR**, select
   **Run workflow**, choose **main**, then press **Run workflow**. The workflow is
   manual only and has no version or checksum override. Its job uses GitHub's
   built-in credential with contents-read and packages-write permissions.
4. Inspect the actual job execution. The publisher downloads the accepted v0.1.5
   ZIP and checks the fixed SHA-256, release/source identity and all three retained image
   archives/configs/platforms before any push. It copies the OCI blobs and manifest
   byte-for-byte, without Docker recompression. It checks all destinations first
   and refuses existing version tags unless the manifest digest, config and
   compressed layer digests all match the accepted image. It never builds or
   changes image labels. After pushing, remote configs and compressed layer digests must
   match. Only then does it point `latest` at the same API and worker manifests
   and check the result. It refuses the whole run, before any push, if a newer
   version is already published, so re-running an old job cannot move `latest`
   backwards. Re-running the current version is safe. Authenticated token, manifest and upload requests refuse HTTP redirects,
   including same-host redirects, before forwarding authentication or image bytes.
   The unsigned public ZIP download may follow redirects and is checked against
   the fixed accepted checksum before use. The job summary and
   `ghcr-publication.json` identify remote digests; they deliberately do not claim
   public visibility.
5. Open each package's **Package settings**, then **Change visibility**, select
   **Public** and confirm the displayed package name. GitHub initially creates
   packages private even for a public linked repository. Confirm repository
   linkage separately. Once public, a package cannot be made private again;
   never use this step for unreviewed private image bytes.
6. Check all three retained package pages without signing in and pull all three retained versioned
   images using an empty Docker credential configuration. Check that API and worker
   `latest` have the same digests as the version just published. Verify remote image
   configs/layers against the accepted ZIP. A green workflow, an authenticated
   pull or a public repository alone does not establish anonymous availability.
7. Keep the existing ZIP, manifest and validation receipt unchanged. Add registry
   links and a separate exact-digest publication receipt to the release only
   after those checks. Preserve preview limitations and do not promote stable.

The fixed checksum and original public-source identity live in
[`publish_ghcr.py`](publish_ghcr.py). A future release needs a separately reviewed
publisher update and its own acceptance evidence, not an input override.
For a local offline check, with no Docker or registry writes:

```sh
python3 release/publish_ghcr.py --zip /path/to/CopilotInsights-0.1.5.zip --check-only
```

## Proxy ownership in current source

Future packages contain API, worker and PostgreSQL only. Supply your own trusted
HTTPS reverse proxy, certificates, DNS and restricted private backend connection;
the API defaults to `127.0.0.1:8005`. The previously published 0.1.1 ZIP is a
historical artefact, not replaced by this source change. Its old proxy (Caddy)
package was deleted from GHCR on 15 December 2026 at the owner's request. The owner approved the 0.1.2, 0.1.3, 0.1.4 and 0.1.5 previews; exact-artifact acceptance and
successful canonical checks remain mandatory before publication. See [Docker installation](../docs/install/02-install-with-docker.md).
