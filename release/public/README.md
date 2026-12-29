# Build a Docker-first preview candidate

This maintainer guide describes the 0.1.5 public-preview packaging contract, with
planned tag `v0.1.5`: a prerelease, not stable and not evidence of publication.
The supported preview scope is bounded Linux/amd64 Docker pilots. Distribution is
a reviewed current-source snapshot, bundled Docker ZIP and separately approved manual
GHCR delivery of the same versioned images, with no Git history or video. Windows/Azure installation, cross-version upgrades and
large-tenant performance remain unverified.

Operators should start with the [installation guide](../docs/deploy.md),
[Docker instructions](../docs/install/02-install-with-docker.md),
[recovery guide](../docs/install/08-looking-after-it.md) and
[security information](../SECURITY.md). Packaged Docker installation requires neither
host Python nor a registry login. These build prerequisites are for maintainers.

## Maintainer prerequisites and build

Use Python 3.12+, Git, Docker Engine with Buildx, Repomix and the supported navgen
executable. Navgen and Repomix are external maintainer build prerequisites, not
application runtime dependencies. Supply the executable through `--navgen-tool`;
do not substitute hand-written navigation or an unrelated executable.

Commit the intended source and ensure the worktree is clean. The default builder
mode remains private preparation. For a public-labelled candidate, from the root:

```sh
python3 release/build_package.py --public-preview --navgen-tool /path/to/navgen --output-dir dist/public-preview
```

Public-preview mode requires `--navgen-tool`, clean committed source, image scans
and the bundled crane tool. Do not use `--allow-dirty`, `--skip-scan` or
`--skip-crane`. Use a new output directory for each build. Candidate labelling does
not publish, certify security or establish successful installation.

## Curated source boundary

Public documentation is allowlisted, not an export of all maintainer documentation:

- `docs/install/**`, `docs/implementation/**`, `docs/screenshots/**`, `docs/branding-sample/**`.
- `docs/deploy.md`, `docs/brief-quality.md`, `docs/app-icons.md`.
- `docs/research/references.json`, `docs/research/brief-quality-research.md`.
- `docs/mockups/issue6-brief-quality.png`.
- Reviewed public summaries replacing `docs/scale-results.md`, `docs/judge-results.md`,
  `docs/implementation/dual-source-operations.md` and `docs/sources/copilot-credits.md`.

No other documentation belongs in the public source tree. Apply reviewed root
notices, contributor guidance, release guides and the inert workflow overlay.
Generate `NAVIGATION.md` and `.agent/navigation.json` from the final curated tree,
not the full development tree. Check links at their exported destinations, including
the illustrated Markdown accompanying generated Word guides.

The manifest must record source exclusions and overlay hashes, source commit and
image identities/hashes, preserving original image-build provenance separately
when images are reused. Inspect actual exclusions and hashes against exported
bytes. Checksums detect changes but are not signatures. A local image bundle is a
trusted build input, not a cryptographic attestation.

## Fresh acceptance for every ZIP

All installation, update, recovery and other acceptance validation starts as
`not_run` at build time; unsupported platform qualification remains explicitly
unverified. Completed scans are separate evidence, not acceptance passes or a
security verdict. Inspect inventories, unfiltered vulnerability results, executable
assessments and notices before distribution.

Every rebuild, including documentation-only changes or image reuse, creates a new
candidate requiring acceptance of the exact fresh ZIP. Keep its checksum, manifest
and image hashes unchanged and store evidence separately. In an isolated Linux
Docker environment with fictional data, run the bundled installer and verify
sign-in, role restrictions, HTTPS, non-root processes and private API/database
networking. Verify same-version update, backup and isolated restore against prompts,
scores, settings and an encrypted sentinel that still decrypts. Health alone is
insufficient; same-version success does not validate cross-version upgrades.

## Publication

Follow [the publication procedure](publish.md). Disable GitHub Actions before the
first push. The separately approved GHCR route enables only the dedicated manual
workflow after disabling unrelated workflows. The private-registry mirror workflow's
`build` job remains guarded by `github.server_url != 'https://github.com'`.
Do not copy private registry credentials. See [container image delivery](ghcr.md).

Review the exact snapshot, archive, maps, screenshots, notices and scan results for
excluded or identifying material. A scanner cannot establish that all content is
public-safe. See [third-party notices](../THIRD-PARTY-NOTICES.md) and retain the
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
