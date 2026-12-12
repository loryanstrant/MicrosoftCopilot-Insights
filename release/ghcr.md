# Container image delivery

The 0.1.1 preview has a separately approved GitHub Container Registry (GHCR)
delivery route. Publication and anonymous availability must be checked in GitHub;
this document alone does not prove that packages are public. The downloadable
[preview ZIP](https://github.com/loryanstrant/MicrosoftCopilot-Insights/releases/tag/v0.1.1)
remains the recommended installation route, including settings, HTTPS and recovery
support. Pulling images alone does not configure or install the application.

## Images and pull commands

These versioned Linux/amd64 images are the same accepted image bytes supplied in
the preview ZIP. Do not substitute upstream proxy/database images: the bundled
supporting images include the reviewed component rebuilds.

| Component | GitHub package |
| --- | --- |
| Dashboard/API | [API](https://github.com/users/loryanstrant/packages/container/package/microsoftcopilot-insights%2Fapi) |
| Background collection/analysis | [Worker](https://github.com/users/loryanstrant/packages/container/package/microsoftcopilot-insights%2Fworker) |
| HTTPS proxy | [Caddy](https://github.com/users/loryanstrant/packages/container/package/microsoftcopilot-insights%2Fcaddy) |
| Database | [PostgreSQL](https://github.com/users/loryanstrant/packages/container/package/microsoftcopilot-insights%2Fpostgres) |

After public visibility is verified, these pulls require no registry login:

```sh
docker pull ghcr.io/loryanstrant/microsoftcopilot-insights/api:0.1.1
docker pull ghcr.io/loryanstrant/microsoftcopilot-insights/worker:0.1.1
docker pull ghcr.io/loryanstrant/microsoftcopilot-insights/caddy:0.1.1
docker pull ghcr.io/loryanstrant/microsoftcopilot-insights/postgres:0.1.1
```

No `latest` or stable tag is published by this route. Windows/Azure installation,
cross-version upgrades and large-tenant performance remain unverified. Existing
security findings and operating restrictions still apply; registry delivery is
not a new security certification. See [security information](../SECURITY.md).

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
4. Inspect the actual job execution. The publisher downloads the accepted v0.1.1
   ZIP and checks the fixed SHA-256, release/source identity and all four image
   archives/configs/platforms before any push. It copies the OCI blobs and manifest
   byte-for-byte, without Docker recompression. It checks all destinations first
   and refuses existing version tags unless the manifest digest, config and
   compressed layer digests all match the accepted image. It never builds or
   changes image labels. After pushing, remote configs and compressed layer digests must
   match. Authenticated token, manifest and upload requests refuse HTTP redirects,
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
6. Check all four package pages without signing in and pull all four versioned
   images using an empty Docker credential configuration. Verify remote image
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
python3 release/publish_ghcr.py --zip /path/to/CopilotInsights-0.1.1.zip --check-only
```
