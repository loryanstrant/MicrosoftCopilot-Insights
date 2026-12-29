# Publish a Docker-first public preview

This is a maintainer procedure, not an executing publication action or evidence of
availability. The planned `v0.1.5` is a 0.1.5 prerelease, not stable. Scope is
bounded Linux/amd64 pilots: a reviewed current-source snapshot and bundled Docker
ZIP plus separately approved manual GHCR delivery of the same versioned images.
Do not distribute Git history or video or transfer private registry credentials.
See [container image delivery](ghcr.md) for the dedicated publication procedure. Windows/Azure installation, cross-version upgrades
and large-tenant performance remain unverified.

Operators start with [deployment](../docs/deploy.md),
[Docker installation](../docs/install/02-install-with-docker.md),
[recovery](../docs/install/08-looking-after-it.md) and [security](../SECURITY.md).
Public destinations are the [source repository](https://github.com/loryanstrant/MicrosoftCopilot-Insights)
and [preview releases](https://github.com/loryanstrant/MicrosoftCopilot-Insights/releases).
These links do not establish that a release exists.

## Prepare the exact candidate

1. Freeze clean, committed source. Inspect the actual checks for that commit, not
   only an aggregate status. Follow the [build guide](README.md). The builder
   defaults to private preparation; use explicit `--public-preview` and the required
   `--navgen-tool` path to a supported navgen executable. Navgen and Repomix are
   external maintainer build prerequisites. Do not use `--allow-dirty`, `--skip-scan`
   or `--skip-crane` in this route. The flag labels a candidate; it never publishes
   or certifies security.
2. Review the exact curated source. Retain only the documentation allowlist in the
   build guide plus reviewed public summaries and notices. Generate both navigation
   maps from that curated tree. Verify destination-relative links, screenshots and
   included component/asset terms. Check the manifest's source exclusions and
   overlay hashes against the actual exported contents. No other documentation,
   identifying operational material or old history belongs in the snapshot.
3. Review exact image archives, IDs, hashes, original build provenance, inventories,
   unfiltered vulnerability results and the bundled executable assessment. Do not
   equate a completed scan or unsupported/empty scanner output with a pass. A local
   image bundle is a trusted build input, not a cryptographic attestation.
4. All acceptance validation starts as `not_run` at build time. Arrange fresh checks
   against the exact final ZIP: bundled installation, sign-in, role restrictions,
   HTTPS, non-root processes and private API/database networking. Use isolated
   Linux Docker environments and fictional data. Check same-version update, backup
   and restore into a separate database; compare prompts, scores, settings and an
   encrypted sentinel that still decrypts. Health alone is insufficient.
5. Keep separate evidence identifying the ZIP checksum, manifest and image hashes.
   Do not edit the tested archive or manifest. Every rebuild, even documentation-only
   or with reused images, requires fresh exact-ZIP acceptance. Same-version update
   success does not qualify cross-version upgrades. Preserve unverified platform
   and performance limitations rather than converting them into passes.

## Publish the curated snapshot and tested ZIP

1. Disable GitHub Actions **before the first push** and confirm the setting. Keep
   unrelated workflows disabled before enabling only the dedicated manual GHCR
   workflow. Check that the private-registry public workflow's `build` job has
   `if: github.server_url != 'https://github.com'` and only echoes the source-plus-ZIP
   distribution explanation. The guard supplements disabled Actions; it does not
   authorise private-registry delivery. No private registry credentials may be transferred.
2. Inspect destination refs and contents and preserve unrelated work. Publish only
   the reviewed current-source snapshot with fresh public history, never an
   all-refs/history mirror or old branches and tags. Verify the maps and contents
   again in the destination tree.
3. Attach only the exact accepted Docker ZIP and its checksum, inventories and
   unfiltered vulnerability results to the `v0.1.5` prerelease. Include installation,
   privacy, security, third-party notices and known limitations. Do not label it
   stable. Mark it as GitHub's latest release, not with GitHub's pre-release flag,
   and say "preview, not stable" in its notes. The GHCR `latest` image tag means the newest published release, not a
   stable one. Advertise registry pulls only after the separate GHCR checks pass.
4. From an unauthenticated clean Linux/amd64 environment, download the public ZIP,
   verify hashes and prove packaged installation works without host Python or
   private registry access. Inspect notices, release links and documentation as
   downloaded, not only in the source worktree.
5. Record the public snapshot identity, exact release checksum, acceptance evidence
   and remaining limitations. Confirm destination refs and disabled unrelated workflows after
   publication. Package creation alone never establishes publication success.
6. Update the maintainer's own installation to the new release. This is part of
   every release, not a separate job. Back up its database first, check for new
   migrations, rehearse the upgrade on an isolated restored copy, then update the
   API and worker together and confirm the version, health and unchanged data.

See [third-party notices](../THIRD-PARTY-NOTICES.md),
[scale limitations](../docs/scale-results.md) and
[calibration status](../docs/judge-results.md).

## Application image provenance

Build API/worker from the exact curated public source, never a private checkout.
Non-Markdown metadata can enter the image through the Docker source copy. Public
image reuse requires API/worker `public_source_tree_sha256` values matching the
current source-distribution `tree_sha256`. Retain the final source manifest with
the image build evidence. Supporting binary-only images keep their existing
source and archive-hash checks. These records are trusted local provenance, not
proof from an independent publisher or permission to skip fresh scans/acceptance.

## Proxy ownership in current source

Future packages contain API, worker and PostgreSQL only. Supply your own trusted
HTTPS reverse proxy, certificates, DNS and restricted private backend connection;
the API defaults to `127.0.0.1:8005`. The previously published 0.1.1 ZIP is a
historical artefact, not replaced by this source change. Its separate GHCR proxy
(Caddy) image was deleted on 15 December 2026 at the owner's request, so it can no
longer be pulled; the 0.1.1 ZIP still carries its own copy. The owner approved proxy-free 0.1.2, 0.1.3, 0.1.4 and 0.1.5 previews; publication still requires
exact-artifact acceptance and successful canonical checks. Historical assets are never replaced. See [Docker installation](../docs/install/02-install-with-docker.md).
