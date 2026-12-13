#!/usr/bin/env python3
"""Build a self-contained preview candidate (private by default). Never publishes or deploys."""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from build_documents import build_docx

ROOT = Path(__file__).resolve().parents[1]
CRANE_VERSION = "v0.22.1"
CRANE_SOURCE_COMMIT = "8a72a424fdecb4caa14f2d525e5d2503331442b5"
CRANE_SOURCE_SHA256 = "b3f8abacfba9f69113a5f9c90accc2e27b4bfc4a01c52efd89c354f130982344"
CRANE_RECIPE = "release/tools/crane.Dockerfile"
PLATFORM = "linux/amd64"
SOURCE_EXCLUSIONS = ("docs/video/",)
PUBLIC_DOC_ALLOWLIST = (
    "docs/install/**", "docs/implementation/**", "docs/screenshots/**", "docs/branding-sample/**",
    "docs/deploy.md", "docs/brief-quality.md", "docs/app-icons.md",
    "docs/research/references.json", "docs/research/brief-quality-research.md",
    "docs/mockups/issue6-brief-quality.png",
)
PUBLIC_OVERLAYS = {
    "CHANGELOG.md": "CHANGELOG.md", "DECISIONS.md": "DECISIONS.md", "AGENTS.md": "AGENTS.md",
    "THIRD-PARTY-NOTICES.md": "THIRD-PARTY-NOTICES.md",
    ".github/workflows/publish-images.yml": "publish-images.yml",
    ".github/copilot-instructions.md": "copilot-instructions.md",
    "release/README.md": "README.md", "release/publish.md": "publish.md",
    "docs/scale-results.md": "scale-results.md", "docs/judge-results.md": "judge-results.md",
    "docs/sources/copilot-credits.md": "copilot-credits.md",
    "docs/implementation/dual-source-operations.md": "dual-source-operations.md",
    "docs/implementation/12-developer-guide.md": "developer-guide.md",
}
# The supporting images use the same upstream entry points, with narrow security rebuilds.
SUPPORTING_RECIPES = {
    "postgres": "release/images/postgres.Dockerfile",
}


def run(*args: str, cwd: Path = ROOT) -> str:
    print("Running:", args[0], args[1] if len(args) > 1 else "", flush=True)
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def build_image(target: str, ref: str, builder: str, source: Path, now: datetime) -> None:
    run("docker", "buildx", "build", "--builder", builder, "--platform", PLATFORM,
        "--load", "--target", target, "-t", ref, "--build-arg", f"BUILD_DATE={now:%Y-%m-%d}",
        "--build-arg", f"BUILD_TIME={now:%H:%M} UTC", str(source))


def build_supporting_image(target: str, ref: str, builder: str, source: Path) -> None:
    run("docker", "buildx", "build", "--builder", builder, "--platform", PLATFORM,
        "--load", "-f", str(source / SUPPORTING_RECIPES[target]), "-t", ref, str(source))


def checked_platform(ref: str) -> str:
    value = run("docker", "image", "inspect", ref, "--format", "{{.Os}}/{{.Architecture}}")
    if value != PLATFORM:
        raise RuntimeError(f"Image {ref} has unsupported platform {value}")
    return value


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_checksums(stage: Path) -> None:
    rows = [f"{sha256(p)}  {p.relative_to(stage).as_posix()}" for p in sorted(stage.rglob("*"))
            if p.is_file() and p.name != "SHA256SUMS.txt"]
    (stage / "SHA256SUMS.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")


def archive_package(stage: Path, destination: Path) -> None:
    with ZipFile(destination, "w", ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                archive.write(path, f"{stage.name}/{path.relative_to(stage).as_posix()}")


def excluded_source_path(rel: str) -> bool:
    return ".git" in Path(rel).parts or any(
        rel == prefix.rstrip("/") or rel.startswith(prefix) for prefix in SOURCE_EXCLUSIONS)


def assert_source_boundary(source: Path) -> None:
    for path in source.rglob("*"):
        rel = path.relative_to(source).as_posix()
        if excluded_source_path(rel) or path.is_symlink():
            raise RuntimeError(f"Excluded path or symlink in exported source: {rel}")


def curate_public_source(source: Path, navgen_tool: Path) -> dict:
    excluded = []
    for path in sorted(source.rglob("*")):
        if path.is_file():
            rel = path.relative_to(source).as_posix()
            if rel.startswith("docs/") and not any(fnmatch.fnmatchcase(rel, pat) for pat in PUBLIC_DOC_ALLOWLIST):
                excluded.append(rel)
                path.unlink()
    overlays = {}
    for destination, template in PUBLIC_OVERLAYS.items():
        path = source / destination
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / "release/public" / template, path)
        overlays[destination] = {"template": f"release/public/{template}", "sha256": sha256(path)}
    # Canonical maps can carry private headings even after their source files are replaced.
    for rel in ("NAVIGATION.md", ".agent/navigation.json"):
        (source / rel).unlink(missing_ok=True)
    git_dir = source / ".git"
    if git_dir.exists():
        raise RuntimeError("Public navigation source unexpectedly contains Git metadata")
    try:
        run("git", "init", "-q", str(source))
        run("git", "remote", "add", "origin", "https://github.com/loryanstrant/MicrosoftCopilot-Insights.git", cwd=source)
        run("git", "add", ".", cwd=source)
        run(str(navgen_tool), "repo", str(source), "--require-repomix")
    finally:
        if git_dir.exists():
            shutil.rmtree(git_dir)
    for rel in ("NAVIGATION.md", ".agent/navigation.json"):
        if not (source / rel).is_file():
            raise RuntimeError(f"Public navigation generation did not produce {rel}")
    assert_source_boundary(source)
    for destination in overlays:
        overlays[destination]["sha256"] = sha256(source / destination)
    inventory = "\n".join(f"{sha256(path)}  {path.relative_to(source).as_posix()}"
                          for path in sorted(source.rglob("*")) if path.is_file())
    return {"tree_sha256": hashlib.sha256(inventory.encode()).hexdigest(),
            "documentation_allowlist": list(PUBLIC_DOC_ALLOWLIST), "excluded_paths": excluded,
            "overlays": overlays, "navigation": "regenerated_from_curated_source_with_navgen_repomix"}


def export_source(stage: Path, allow_dirty: bool, *, public_preview: bool = False,
                  navgen_tool: Path | None = None) -> str:
    if public_preview and allow_dirty:
        raise RuntimeError("Public source export refuses --allow-dirty")
    if public_preview and (navgen_tool is None or not navgen_tool.is_file()):
        raise RuntimeError("Public source export requires --navgen-tool")
    status = run("git", "status", "--porcelain")
    if status and not allow_dirty:
        raise RuntimeError("Commit changes first. --allow-dirty is for preparation tests only.")
    commit = run("git", "rev-parse", "HEAD")
    source = stage / "source"
    source.mkdir()
    if allow_dirty:
        files = subprocess.check_output(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT).decode().split("\0")
        for rel in set(files) - {""}:
            if excluded_source_path(rel):
                continue
            path = ROOT / rel
            if path.is_symlink():
                raise RuntimeError(f"Refusing symlink in package: {rel}")
            if path.is_file():
                target = source / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
    else:
        temporary = stage / "source.tar"
        run("git", "archive", "--format=tar", "-o", str(temporary), "HEAD")
        with tarfile.open(temporary) as archive:
            members = [m for m in archive.getmembers() if not excluded_source_path(m.name)]
            archive.extractall(source, members=members, filter="data")
        temporary.unlink()
    assert_source_boundary(source)
    if public_preview:
        if navgen_tool is None:
            raise RuntimeError("Public source export requires --navgen-tool")
        record = curate_public_source(source, navgen_tool)
        (stage / "source-distribution.json").write_text(json.dumps(record, indent=2) + "\n")
    return commit


def reuse_images(bundle: Path, stage: Path, *, public_source_sha256: str | None = None) -> dict[str, dict]:
    """Reuse tested image archives only when runtime source has not changed."""
    bundle = bundle.resolve()
    metadata = json.loads((bundle / "release-images.json").read_text())
    built_from = metadata["source_commit"]
    if not re.fullmatch(r"[0-9a-f]{40}", built_from):
        raise RuntimeError("Image source_commit must be a full immutable Git commit hash.")
    run("git", "cat-file", "-e", f"{built_from}^{{commit}}")
    changed = run("git", "diff", "--name-only", built_from, "HEAD").splitlines()
    # Only non-runtime guidance and packaging/test inputs may differ.
    if any(not (("/" not in p and p.endswith(".md")) or p == ".github/copilot-instructions.md" or p.startswith(("docs/", "tests/", "release/", "install/")))
           or p == "docs/research/references.json" for p in changed):
        raise RuntimeError("Image bundle runtime source differs from HEAD; rebuild the images.")
    images = metadata["images"]
    if set(images) != {"api", "worker", "postgres"}:
        raise RuntimeError("Image bundle must contain exactly api, worker and postgres.")
    version = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', (ROOT / "shared/version.py").read_text())[1]
    result = {}
    for target, image in images.items():
        if public_source_sha256 and target in ("api", "worker") and image.get("public_source_tree_sha256") != public_source_sha256:
            raise RuntimeError(f"Public image source boundary does not match curated source for {target}; rebuild from public source.")
        if target in ("api", "worker") and image["ref"] != f"copilot-insights/{target}:{version}":
            raise RuntimeError(f"Unexpected installer image reference for {target}")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._:/@-]+", image["ref"]):
            raise RuntimeError(f"Invalid image reference for {target}")
        archive = (bundle / image["file"]).resolve()
        if not archive.is_relative_to(bundle) or not archive.is_file():
            raise RuntimeError("Image archive is missing or outside the bundle.")
        if sha256(archive) != image["sha256"]:
            raise RuntimeError(f"Image archive checksum mismatch for {target}")
        with tarfile.open(archive) as saved:
            def member_bytes(name: str) -> bytes:
                member = saved.getmember(name)
                if not member.isfile() or member.size > 16 * 1024 * 1024:
                    raise RuntimeError("Invalid image manifest/config member")
                return saved.extractfile(member).read()
            entries = json.loads(member_bytes("manifest.json"))
            if not isinstance(entries, list) or len(entries) != 1:
                raise RuntimeError("Each archive must contain exactly one image.")
            matching = [entry for entry in entries if image["ref"] in (entry.get("RepoTags") or [])]
            if len(matching) != 1:
                raise RuntimeError(f"Archive does not contain exactly one declared tag for {target}")
            config_id = "sha256:" + hashlib.sha256(member_bytes(matching[0]["Config"])).hexdigest()
            if config_id != image.get("config_digest", image["id"]):
                raise RuntimeError(f"Archive config identity mismatch for {target}")
        run("docker", "load", "-i", str(archive))
        actual = run("docker", "image", "inspect", image["ref"], "--format", "{{.Id}}")
        if actual != image["id"]:
            raise RuntimeError(f"Image identity mismatch for {target}")
        checked_platform(image["ref"])
        destination = stage / "images" / f"{target}.tar"
        shutil.copy2(archive, destination)
        result[target] = {**image, "file": f"images/{target}.tar",
                          "build_source_commit": image.get("build_source_commit", image.get("source_commit", built_from)),
                          "bundle_source_commit": built_from,
                          "platform": PLATFORM}
        if image.get("provenance"):
            provenance = (bundle / image["provenance"]).resolve()
            if not provenance.is_relative_to(bundle) or not provenance.is_file():
                raise RuntimeError(f"Build provenance missing or outside the bundle for {target}")
            json.loads(provenance.read_text())
            destination = stage / f"build-{target}.json"
            shutil.copy2(provenance, destination)
            result[target]["provenance"] = destination.name
            result[target]["provenance_sha256"] = sha256(destination)
    return result


def copy_notices(source: Path, stage: Path) -> None:
    for filename in ("LICENSE", "SECURITY.md", "THIRD-PARTY-NOTICES.md"):
        contents = (source / filename).read_text()
        if filename != "LICENSE":
            contents = contents.replace("](docs/", "](source/docs/")
        (stage / filename).write_text(contents)


def build_crane(stage: Path) -> dict:
    source = stage / "source"
    recipe = source / CRANE_RECIPE
    text = recipe.read_text()
    if not all(value in text for value in (CRANE_VERSION, CRANE_SOURCE_COMMIT, CRANE_SOURCE_SHA256)):
        raise RuntimeError("crane recipe does not match declared source provenance")
    target = stage / "install/tools"
    target.mkdir()
    builder = f"rufus-preview-crane-{uuid.uuid4().hex[:12]}"
    run("docker", "buildx", "create", "--name", builder, "--driver", "docker-container")
    try:
        run("docker", "buildx", "build", "--builder", builder, "--platform", PLATFORM,
            "--output", f"type=local,dest={target}", "--metadata-file", str(target / "crane-build.json"),
            "-f", str(recipe), str(recipe.parent))
    finally:
        run("docker", "buildx", "rm", builder)
    files = ("crane.exe", "crane-LICENSE.txt", "crane-go-version.txt", "crane-modules.json",
             "crane-go.mod", "crane-go.sum", "crane-build.json", "crane-CHANGES.txt")
    if any(not (target / name).is_file() or not (target / name).stat().st_size for name in files):
        raise RuntimeError("crane build is missing a binary, licence or provenance file")
    with (target / "crane.exe").open("rb") as binary:
        header = binary.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise RuntimeError("crane build is not a Windows PE executable")
        binary.seek(int.from_bytes(header[60:64], "little"))
        if binary.read(6) != b"PE\x00\x00\x64\x86":
            raise RuntimeError("crane build is not a Windows amd64 PE executable")
    metadata = (target / "crane-go-version.txt").read_text()
    if "GOOS=windows" not in metadata or "GOARCH=amd64" not in metadata:
        raise RuntimeError("crane build is not windows/amd64")
    json.loads((target / "crane-build.json").read_text())
    record = {"version": CRANE_VERSION, "platform": "windows/amd64", "source_commit": CRANE_SOURCE_COMMIT,
              "source_archive_sha256": CRANE_SOURCE_SHA256, "recipe": CRANE_RECIPE,
              "recipe_sha256": sha256(recipe), "installation_validation": "unverified",
              "binary_scan": "not_run", "files": {name: sha256(target / name) for name in files}}
    (target / "crane-provenance.json").write_text(json.dumps(record, indent=2) + "\n")
    return record


def release_metadata(*, version: str, commit: str, now: datetime, args: argparse.Namespace,
                     crane: dict | None, scan: dict, images: dict) -> dict:
    return {"product": "Microsoft Copilot Insights", "version": version, "commit": commit,
            "built": now.isoformat(), "preparation_only": True, "source_dirty": args.allow_dirty,
            "edition": "public_preview_candidate" if args.public_preview else "private_preparation",
            "prerelease": True, "stable": False, "publication_performed": False,
            "source_distribution": {"format": "current_source_snapshot", "git_history_included": False,
                                    "excluded_paths": list(SOURCE_EXCLUSIONS)},
            "installation_validation": {"linux_docker": "not_run", "windows": "unverified", "azure": "unverified"},
            "qualification": {"cross_version_upgrade": "unverified", "large_tenant": "unverified"},
            "crane_included": not args.skip_crane, "crane": crane, "scan": scan, "images": images}


def first_read_guidance(public_preview: bool) -> str:
    edition = "public-preview candidate" if public_preview else "private 0.x preparation package"
    return (f"Microsoft Copilot Insights - {edition}\n\n"
            "Start with source/docs/deploy.md and docs/Installation Guide.docx.\n"
            "Linux/amd64 Docker: sudo bash install.sh\n"
            "Prerelease, not stable. Windows/Azure: supplied but UNVERIFIED.\n"
            "Current source snapshot only: no Git history or docs/video media/code.\n"
            "Read release.json for scan and validation status. Installation validation starts as not_run.\n"
            "This builder does not publish, grant publication approval or provide security certification.\n"
            "Configure your own HTTPS reverse proxy; no proxy or certificates are supplied.\n"
            "Cross-version upgrades are unverified; same-version update tests do not qualify them.\n"
            "Known large-tenant performance failures remain; see source/docs/scale-results.md.\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--allow-dirty", action="store_true")
    parser.add_argument("--public-preview", action="store_true", help="Prepare a public-labelled prerelease candidate; never publishes or certifies")
    parser.add_argument("--navgen-tool", type=Path, help="Supported navgen executable; required with --public-preview (Repomix required)")
    parser.add_argument("--image-bundle", type=Path, help="Reuse hash-checked image archives from unchanged runtime source")
    parser.add_argument("--skip-scan", action="store_true")
    parser.add_argument("--skip-crane", action="store_true", help="Preparation only; Azure installer will be incomplete")
    parser.add_argument("--trivy-image", default="aquasec/trivy:latest")
    args = parser.parse_args()
    if args.public_preview and (args.allow_dirty or args.skip_scan or args.skip_crane):
        parser.error("--public-preview requires clean committed source, image scans and crane; preparation bypasses are not allowed.")
    if args.image_bundle and args.allow_dirty:
        parser.error("Image reuse requires clean committed source, not --allow-dirty.")
    args.output_dir = args.output_dir.resolve()
    if not args.output_dir.is_relative_to(ROOT):
        parser.error("Output must remain inside this worktree.")
    if args.public_preview and run("git", "status", "--porcelain"):
        parser.error("--public-preview requires clean committed source.")
    if args.public_preview:
        if args.navgen_tool is None or not args.navgen_tool.is_file():
            parser.error("--public-preview requires --navgen-tool pointing to the supported navgen executable.")
        args.navgen_tool = args.navgen_tool.resolve()
    version = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', (ROOT / "shared/version.py").read_text())[1]
    name = f"CopilotInsights-{version}"
    stage = args.output_dir / name
    if stage.exists() or (args.output_dir / f"{name}.zip").exists():
        parser.error("Output already exists; choose a fresh output directory, do not overwrite a previous build.")
    stage.mkdir(parents=True)
    commit = export_source(stage, args.allow_dirty, public_preview=args.public_preview, navgen_tool=args.navgen_tool)
    source = stage / "source"
    shutil.copytree(source / "install", stage / "install")
    for filename in ("CopilotInsights.cmd", "CopilotInsights.settings.example.json", "install.sh"):
        shutil.copy2(source / "install" / filename, stage / filename)
    (stage / "install.sh").chmod(0o755)
    (stage / "install/azure").mkdir()
    shutil.copy2(source / "infra/azuredeploy.json", stage / "install/azure/azuredeploy.json")
    notes = (source / "CHANGELOG.md").read_text()
    if args.public_preview:
        notes = notes.replace("](docs/", "](source/docs/").replace("](release/", "](source/release/")
    (stage / "RELEASE-NOTES.md").write_text(notes)
    crane = None if args.skip_crane else build_crane(stage)
    copy_notices(source, stage)
    build_docx(sorted((source / "docs/install").glob("[0-9][0-9]-*.md")), stage / "docs/Installation Guide.docx", "Microsoft Copilot Insights - Installation guide")
    build_docx(sorted((source / "docs/implementation").glob("[0-9][0-9]-*.md")), stage / "docs/Implementation Pack.docx", "Microsoft Copilot Insights - Implementation pack")
    now = datetime.now(timezone.utc)
    (stage / "images").mkdir()
    if args.image_bundle:
        source_hash = json.loads((stage / "source-distribution.json").read_text())["tree_sha256"] if args.public_preview else None
        images = reuse_images(args.image_bundle, stage, public_source_sha256=source_hash)
    else:
        images = {}
        builder = f"rufus-preview-package-{uuid.uuid4().hex[:12]}"
        run("docker", "buildx", "create", "--name", builder, "--driver", "docker-container")
        try:
            for target in ("api", "worker"):
                ref = f"copilot-insights/{target}:{version}"
                build_image(target, ref, builder, source, now)
                images[target] = {"ref": ref, "file": f"images/{target}.tar", "build_source_commit": commit}
                if args.public_preview:
                    images[target]["public_source_tree_sha256"] = json.loads((stage / "source-distribution.json").read_text())["tree_sha256"]
            for target, recipe in SUPPORTING_RECIPES.items():
                ref = f"copilot-insights/{target}:{version}"
                build_supporting_image(target, ref, builder, source)
                images[target] = {"ref": ref, "source": recipe, "file": f"images/{target}.tar",
                                  "build_source_commit": commit}
        finally:
            run("docker", "buildx", "rm", builder)
    for image in images.values():
        image["platform"] = checked_platform(image["ref"])
        if not args.image_bundle:
            run("docker", "save", "-o", str(stage / image["file"]), image["ref"])
        image["sha256"] = sha256(stage / image["file"])
        image["id"] = run("docker", "image", "inspect", image["ref"], "--format", "{{.Id}}")
        image["digests"] = json.loads(run("docker", "image", "inspect", image["ref"], "--format", "{{json .RepoDigests}}"))
    security = stage / "security"
    security.mkdir()
    scan = {"status": "not_run" if args.skip_scan else "incomplete", "tool_image": args.trivy_image,
            "scope": {"images": sorted(images), "windows_crane": "not_assessed_by_image_scan"}}
    if not args.skip_scan:
        # Docker stdout is copied locally; no daemon-host bind path assumptions or shared scan cache.
        scan["version"] = run("docker", "run", "--rm", args.trivy_image, "--version")
        for target, image in images.items():
            for kind, flags in (("sbom", ["--format", "cyclonedx"]), ("vulnerabilities", ["--scanners", "vuln", "--format", "json"])):
                container = f"rufus-scratch-preview-scan-{uuid.uuid4().hex[:12]}"
                run("docker", "create", "--name", container, args.trivy_image, "image", "--quiet", "--input", "/image.tar", *flags)
                try:
                    run("docker", "cp", str(stage / image["file"]), f"{container}:/image.tar")
                    output = subprocess.check_output(["docker", "start", "-a", container])
                    state = json.loads(run("docker", "inspect", container, "--format", "{{json .State}}"))
                    if state["ExitCode"] != 0:
                        raise RuntimeError(f"Image scan failed for {target}")
                    payload = json.loads(output)
                finally:
                    run("docker", "rm", "-f", container)
                (security / f"{kind}-{target}.json").write_text(json.dumps(payload, indent=2) + "\n")
        scan["status"] = "completed_not_reviewed"
    manifest = release_metadata(version=version, commit=commit, now=now, args=args,
                                crane=crane, scan=scan, images=images)
    if args.public_preview:
        distribution = json.loads((stage / "source-distribution.json").read_text())
        distribution["excluded_paths"] = list(SOURCE_EXCLUSIONS) + distribution["excluded_paths"]
        manifest["source_distribution"].update(distribution)
    (stage / "release.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (security / "README.txt").write_text("Scans are evidence, not a security certification. See release.json for completion status.\nReview every vulnerability result before publication; do not assume remaining findings have no fix.\nRescan the exact images before go-live. SHA256SUMS detects changes but is not a signature.\n")
    (stage / "README-FIRST.txt").write_text(first_read_guidance(args.public_preview))
    write_checksums(stage)
    destination = args.output_dir / f"{name}.zip"
    archive_package(stage, destination)
    destination.with_suffix(".zip.sha256").write_text(f"{sha256(destination)}  {destination.name}\n")
    print("Public-preview candidate:" if args.public_preview else "Preparation package:", destination, flush=True)


if __name__ == "__main__":
    main()
