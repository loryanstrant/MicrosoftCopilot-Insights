"""Offline release regressions: no tenant, model or Docker daemon access."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))
import build_package as package
from build_documents import build_docx


def bash(script):
    return subprocess.run(["bash", "-c", f'source "{ROOT}/install/install.sh"; {script}'], capture_output=True, text=True, timeout=20)


def test_random_generation_survives_pipefail():
    result = bash('for i in {1..20}; do value=$(random_string 64); [ "${#value}" = 64 ] || exit 4; done; p=$(strong_password 32); [[ "$p" =~ [A-Z] && "$p" =~ [a-z] && "$p" =~ [0-9] ]]')
    assert result.returncode == 0, result.stderr


def test_generated_guides_are_valid_and_preserve_source(tmp_path):
    source = tmp_path / "guide.md"
    text = '# Heading\nKeep this text\n| A | B |\n```bash\nprintf "hello"\n```\nhttps://example.invalid\n'
    source.write_text(text)
    target = tmp_path / "guide.docx"
    build_docx([source], target, "Preview")
    with ZipFile(target) as archive:
        assert archive.testzip() is None
        for name in archive.namelist():
            ET.fromstring(archive.read(name))
        words = "".join(ET.fromstring(archive.read("word/document.xml")).itertext())
        for line in text.splitlines():
            assert line.lstrip("# ") in words


def test_checksums_detect_script_corruption(tmp_path):
    stage = tmp_path / "bundle"
    stage.mkdir()
    script = stage / "install.sh"
    script.write_text("original")
    package.write_checksums(stage)
    assert subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS.txt"], cwd=stage, capture_output=True).returncode == 0
    script.write_text("tampered")
    assert subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS.txt"], cwd=stage, capture_output=True).returncode != 0


def test_zip_preserves_installer_executable_bit(tmp_path):
    stage = tmp_path / "bundle"
    stage.mkdir()
    script = stage / "install.sh"
    script.write_text("#!/bin/bash\n")
    script.chmod(0o755)
    archive_path = tmp_path / "bundle.zip"
    package.archive_package(stage, archive_path)
    with ZipFile(archive_path) as archive:
        assert (archive.getinfo("bundle/install.sh").external_attr >> 16) & 0o111 == 0o111


def test_installer_checks_non_image_files(tmp_path):
    (tmp_path / "install.sh").write_text("original")
    package.write_checksums(tmp_path)
    (tmp_path / "install.sh").write_text("tampered")
    result = bash(f'PACKAGE_ROOT="{tmp_path}"; check_package')
    assert result.returncode != 0
    assert "missing or damaged" in result.stdout


def test_env_reader_preserves_single_padding_and_embedded_equals(tmp_path):
    path = tmp_path / ".env"
    path.write_text("# fixture\nFERNET_KEY=YWJjZA=\nTOKEN=a=b==\nEMPTY=\nLAST=value=")
    result = bash(f'read_env "{path}"; [[ "${{ENV[FERNET_KEY]}}" = "YWJjZA=" && "${{ENV[TOKEN]}}" = "a=b==" && "${{ENV[EMPTY]}}" = "" && "${{ENV[LAST]}}" = "value=" ]]')
    assert result.returncode == 0, result.stderr


def test_release_commands_pin_inputs_and_architecture(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    calls = []
    monkeypatch.setattr(package, "run", lambda *args: calls.append(args) or "")
    package.build_image("api", "fixture:api", "fixture-builder", tmp_path,
                        datetime(2026, 12, 10, 13, 21, tzinfo=timezone.utc))
    assert calls[0][calls[0].index("--platform") + 1] == "linux/amd64"
    assert "BUILD_DATE=2026-12-10" in calls[0]
    assert "BUILD_TIME=13:21 UTC" in calls[0]
    for target, recipe in package.SUPPORTING_RECIPES.items():
        package.build_supporting_image(target, f"fixture:{target}", "fixture-builder", tmp_path)
        assert calls[-1] == ("docker", "buildx", "build", "--builder", "fixture-builder",
                             "--platform", "linux/amd64", "--load", "-f", str(tmp_path / recipe),
                             "-t", f"fixture:{target}", str(tmp_path))
        assert (ROOT / recipe).is_file()


def test_release_rejects_wrong_image_platform(monkeypatch):
    import pytest
    monkeypatch.setattr(package, "run", lambda *args: "linux/arm64")
    with pytest.raises(RuntimeError, match="unsupported platform"):
        package.checked_platform("fixture")


def test_random_length_boundaries():
    assert bash('value=$(random_string 1); [ "${#value}" = 1 ]').returncode == 0
    for value in ("0", "-1", "bad", "4097"):
        assert bash(f'random_string {value}').returncode != 0


def image_bundle(tmp_path, monkeypatch, *, changed="docs/deploy.md"):
    import io
    import json
    import tarfile
    bundle = tmp_path / "bundle"
    stage = tmp_path / "stage"
    bundle.mkdir()
    (stage / "images").mkdir(parents=True)
    images = {}
    for target in ("api", "worker", "postgres"):
        archive = bundle / f"{target}.tar"
        ref = f"copilot-insights/{target}:0.1.4"
        config = json.dumps({"fixture_target": target}).encode()
        config_id = "sha256:" + package.hashlib.sha256(config).hexdigest()
        with tarfile.open(archive, "w") as saved:
            for name, data in (("config.json", config), ("manifest.json", json.dumps([
                    {"Config": "config.json", "RepoTags": [ref], "Layers": []}]).encode())):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                saved.addfile(info, io.BytesIO(data))
        images[target] = {"ref": ref, "file": archive.name,
                          "id": config_id, "sha256": package.sha256(archive)}
    metadata = {"source_commit": "a" * 40, "images": images}
    (bundle / "release-images.json").write_text(json.dumps(metadata))
    calls = []
    def run(*args):
        calls.append(args)
        if args[:3] == ("git", "diff", "--name-only"):
            return changed
        if "{{.Id}}" in args:
            return images[args[3].split('/')[1].split(':')[0]]["id"]
        if "{{.Os}}/{{.Architecture}}" in args:
            return "linux/amd64"
        return ""
    monkeypatch.setattr(package, "run", run)
    return bundle, stage, metadata, calls


def test_reuse_images_preserves_exact_archive_and_provenance(tmp_path, monkeypatch):
    bundle, stage, metadata, _ = image_bundle(tmp_path, monkeypatch)
    images = package.reuse_images(bundle, stage)
    for target, image in images.items():
        assert (stage / image["file"]).read_bytes() == (bundle / metadata["images"][target]["file"]).read_bytes()
        assert image["build_source_commit"] == metadata["source_commit"]
        assert image["id"] == metadata["images"][target]["id"]


def test_reuse_images_refuses_runtime_changes(tmp_path, monkeypatch):
    import pytest
    bundle, stage, _, calls = image_bundle(tmp_path, monkeypatch, changed="worker/ingest.py")
    with pytest.raises(RuntimeError, match="runtime source differs"):
        package.reuse_images(bundle, stage)
    assert not any(args[:2] == ("docker", "load") for args in calls)


def test_reuse_images_refuses_runtime_references_change(tmp_path, monkeypatch):
    import pytest
    bundle, stage, _, _ = image_bundle(tmp_path, monkeypatch, changed="docs/research/references.json")
    with pytest.raises(RuntimeError, match="runtime source differs"):
        package.reuse_images(bundle, stage)


def test_reuse_images_refuses_tampered_archive(tmp_path, monkeypatch):
    import pytest
    bundle, stage, _, calls = image_bundle(tmp_path, monkeypatch)
    (bundle / "api.tar").write_bytes(b"tampered")
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        package.reuse_images(bundle, stage)
    assert not any(args[:2] == ("docker", "load") for args in calls)


def test_reuse_images_refuses_escaping_path(tmp_path, monkeypatch):
    import json
    import pytest
    bundle, stage, metadata, _ = image_bundle(tmp_path, monkeypatch)
    metadata["images"]["api"]["file"] = "../outside.tar"
    (bundle / "release-images.json").write_text(json.dumps(metadata))
    with pytest.raises(RuntimeError, match="outside the bundle"):
        package.reuse_images(bundle, stage)


def test_reuse_images_refuses_changed_dockerignore(tmp_path, monkeypatch):
    import pytest
    bundle, stage, _, _ = image_bundle(tmp_path, monkeypatch, changed=".dockerignore")
    with pytest.raises(RuntimeError, match="runtime source differs"):
        package.reuse_images(bundle, stage)


def test_reuse_images_refuses_unexpected_installer_tag(tmp_path, monkeypatch):
    import json
    import pytest
    bundle, stage, metadata, calls = image_bundle(tmp_path, monkeypatch)
    metadata["images"]["api"]["ref"] = "unexpected/api:0.1.4"
    (bundle / "release-images.json").write_text(json.dumps(metadata))
    with pytest.raises(RuntimeError, match="Unexpected installer image"):
        package.reuse_images(bundle, stage)
    assert not any(args[:2] == ("docker", "load") for args in calls)


def test_reuse_images_refuses_archive_config_identity_mismatch(tmp_path, monkeypatch):
    import json
    import pytest
    bundle, stage, metadata, calls = image_bundle(tmp_path, monkeypatch)
    metadata["images"]["api"]["id"] = "sha256:" + "0" * 64
    (bundle / "release-images.json").write_text(json.dumps(metadata))
    with pytest.raises(RuntimeError, match="Archive config identity mismatch"):
        package.reuse_images(bundle, stage)
    assert not any(args[:2] == ("docker", "load") for args in calls)


def test_reuse_images_refuses_tag_absent_from_archive(tmp_path, monkeypatch):
    import json
    import pytest
    bundle, stage, metadata, calls = image_bundle(tmp_path, monkeypatch)
    metadata["images"]["postgres"]["ref"] = "absent/postgres:1"
    (bundle / "release-images.json").write_text(json.dumps(metadata))
    with pytest.raises(RuntimeError, match="Archive does not contain"):
        package.reuse_images(bundle, stage)


def test_package_guidance_uses_link_complete_source_tree():
    source = (ROOT / 'release/build_package.py').read_text()
    assert 'Start with source/docs/deploy.md' in source
    assert 'shutil.copytree(source / "docs", stage / "docs/source")' not in source
    for filename in ('LICENSE', 'SECURITY.md', 'THIRD-PARTY-NOTICES.md'):
        assert f'"{filename}"' in source


def test_copied_notices_resolve_every_relative_link(tmp_path):
    import re
    stage = tmp_path / 'package'
    source = stage / 'source'
    source.mkdir(parents=True)
    for name in ('LICENSE', 'SECURITY.md', 'THIRD-PARTY-NOTICES.md'):
        contents = (ROOT / name).read_text()
        (source / name).write_text(contents)
        for link in re.findall(r'\]\(([^)#]+)', contents):
            if '://' not in link:
                target = source / link
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch(exist_ok=True)
    package.copy_notices(source, stage)
    for name in ('SECURITY.md', 'THIRD-PARTY-NOTICES.md'):
        contents = (stage / name).read_text()
        assert '](source/docs/' in contents
        for link in re.findall(r'\]\(([^)#]+)', contents):
            if '://' not in link:
                assert (stage / link).is_file(), (name, link)


def test_reuse_images_refuses_mutable_source_reference(tmp_path, monkeypatch):
    import json
    import pytest
    bundle, stage, metadata, _ = image_bundle(tmp_path, monkeypatch)
    metadata['source_commit'] = 'HEAD'
    (bundle / 'release-images.json').write_text(json.dumps(metadata))
    with pytest.raises(RuntimeError, match='full immutable Git commit'):
        package.reuse_images(bundle, stage)


def test_reuse_images_refuses_multiple_images_in_one_archive(tmp_path, monkeypatch):
    import io
    import json
    import tarfile
    import pytest
    bundle, stage, metadata, _ = image_bundle(tmp_path, monkeypatch)
    archive = bundle / metadata['images']['api']['file']
    with tarfile.open(archive) as saved:
        members = {m.name: saved.extractfile(m).read() for m in saved.getmembers()}
    entries = json.loads(members['manifest.json'])
    entries.append({**entries[0], 'RepoTags': ['unexpected/image:1']})
    members['manifest.json'] = json.dumps(entries).encode()
    with tarfile.open(archive, 'w') as saved:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            saved.addfile(info, io.BytesIO(data))
    metadata['images']['api']['sha256'] = package.sha256(archive)
    (bundle / 'release-images.json').write_text(json.dumps(metadata))
    with pytest.raises(RuntimeError, match='exactly one image'):
        package.reuse_images(bundle, stage)


def test_reuse_images_checks_config_and_manifest_identity_separately(tmp_path, monkeypatch):
    import json
    bundle, stage, metadata, _ = image_bundle(tmp_path, monkeypatch)
    image = metadata['images']['api']
    image['config_digest'] = image['id']
    image['id'] = 'sha256:' + 'b' * 64
    image['source_commit'] = 'c' * 40
    (bundle / 'release-images.json').write_text(json.dumps(metadata))
    reused = package.reuse_images(bundle, stage)
    assert reused['api']['id'] == image['id']
    assert reused['api']['config_digest'] != image['id']
    assert reused['api']['build_source_commit'] == 'c' * 40


def test_reuse_images_allows_agent_guidance_only_difference(tmp_path, monkeypatch):
    bundle, stage, _, _ = image_bundle(tmp_path, monkeypatch, changed='.github/copilot-instructions.md')
    assert set(package.reuse_images(bundle, stage)) == {'api', 'worker', 'postgres'}


def test_reuse_images_copies_every_declared_build_record(tmp_path, monkeypatch):
    import json
    bundle, stage, metadata, _ = image_bundle(tmp_path, monkeypatch)
    source = bundle / 'api-build.json'
    source.write_text(json.dumps({'source_commit': metadata['source_commit']}))
    metadata['images']['api']['provenance'] = source.name
    (bundle / 'release-images.json').write_text(json.dumps(metadata))
    reused = package.reuse_images(bundle, stage)
    assert (stage / reused['api']['provenance']).read_bytes() == source.read_bytes()
    assert package.sha256(source) == reused['api']['provenance_sha256']


def test_reuse_images_refuses_missing_declared_build_record(tmp_path, monkeypatch):
    import json
    import pytest
    bundle, stage, metadata, _ = image_bundle(tmp_path, monkeypatch)
    metadata['images']['api']['provenance'] = 'missing.json'
    (bundle / 'release-images.json').write_text(json.dumps(metadata))
    with pytest.raises(RuntimeError, match='Build provenance missing'):
        package.reuse_images(bundle, stage)


CRANE_FILES = ("crane.exe", "crane-LICENSE.txt", "crane-go-version.txt", "crane-modules.json",
               "crane-go.mod", "crane-go.sum", "crane-build.json", "crane-CHANGES.txt")


def crane_build_fixture(tmp_path, monkeypatch, *, omit=None, platform="windows", fail=False):
    import json
    import shutil
    stage = tmp_path / "package"
    recipe = stage / "source" / package.CRANE_RECIPE
    recipe.parent.mkdir(parents=True)
    shutil.copy2(ROOT / package.CRANE_RECIPE, recipe)
    (stage / "install").mkdir()
    calls = []
    def run(*args):
        calls.append(args)
        if args[:3] == ("docker", "buildx", "build"):
            if fail:
                raise RuntimeError("fixture build failure")
            target = stage / "install/tools"
            for name in CRANE_FILES:
                if name != omit:
                    (target / name).write_text(json.dumps({"fixture": name}))
            if omit != "crane.exe":
                header = b"MZ" + b"\x00" * 58 + (64).to_bytes(4, "little")
                (target / "crane.exe").write_bytes(header + b"PE\x00\x00\x64\x86")
            if omit != "crane-go-version.txt":
                (target / "crane-go-version.txt").write_text(f"go1.27.5\nGOOS={platform}\nGOARCH=amd64\n")
        return ""
    monkeypatch.setattr(package, "run", run)
    return stage, calls


def test_crane_build_exports_binary_licence_and_hash_bound_provenance(tmp_path, monkeypatch):
    import json
    stage, calls = crane_build_fixture(tmp_path, monkeypatch)
    record = package.build_crane(stage)
    target = stage / "install/tools"
    assert record["platform"] == "windows/amd64"
    assert record["source_commit"] == package.CRANE_SOURCE_COMMIT
    assert record["installation_validation"] == "unverified"
    assert record["binary_scan"] == "not_run"
    assert json.loads((target / "crane-provenance.json").read_text()) == record
    assert record["files"] == {name: package.sha256(target / name) for name in CRANE_FILES}
    assert record["recipe_sha256"] == package.sha256(stage / "source" / package.CRANE_RECIPE)
    assert calls[0][:3] == ("docker", "buildx", "create")
    build = calls[1]
    assert build[build.index("--platform") + 1] == "linux/amd64"
    assert build[build.index("--output") + 1] == f"type=local,dest={target}"
    assert build[build.index("--metadata-file") + 1] == str(target / "crane-build.json")
    assert calls[-1] == ("docker", "buildx", "rm", calls[0][4])


def test_crane_build_cleans_builder_after_failure(tmp_path, monkeypatch):
    import pytest
    stage, calls = crane_build_fixture(tmp_path, monkeypatch, fail=True)
    with pytest.raises(RuntimeError, match="fixture build failure"):
        package.build_crane(stage)
    assert calls[-1][:3] == ("docker", "buildx", "rm")
    assert not (stage / "install/tools/crane-provenance.json").exists()


def test_crane_build_refuses_missing_evidence(tmp_path, monkeypatch):
    import pytest
    for name in CRANE_FILES:
        root = tmp_path / name
        root.mkdir()
        stage, _ = crane_build_fixture(root, monkeypatch, omit=name)
        with pytest.raises(RuntimeError, match="missing a binary, licence or provenance"):
            package.build_crane(stage)


def test_crane_build_refuses_wrong_platform(tmp_path, monkeypatch):
    import pytest
    stage, _ = crane_build_fixture(tmp_path, monkeypatch, platform="linux")
    with pytest.raises(RuntimeError, match="not windows/amd64"):
        package.build_crane(stage)


def test_crane_build_refuses_mismatched_source_recipe_before_build(tmp_path, monkeypatch):
    import pytest
    stage, calls = crane_build_fixture(tmp_path, monkeypatch)
    recipe = stage / "source" / package.CRANE_RECIPE
    recipe.write_text(recipe.read_text().replace(package.CRANE_SOURCE_SHA256, "0" * 64))
    with pytest.raises(RuntimeError, match="declared source provenance"):
        package.build_crane(stage)
    assert not calls


def test_crane_build_refuses_invalid_executable(tmp_path, monkeypatch):
    import pytest
    stage, _ = crane_build_fixture(tmp_path, monkeypatch)
    run = package.run
    def fake(*args):
        value = run(*args)
        if args[:3] == ("docker", "buildx", "build"):
            (stage / "install/tools/crane.exe").write_bytes(b"not an executable")
        return value
    monkeypatch.setattr(package, "run", fake)
    with pytest.raises(RuntimeError, match="not a Windows PE executable"):
        package.build_crane(stage)


def source_repository(tmp_path, monkeypatch, *, attributes=True):
    repo = tmp_path / 'repo'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    for name in ('api/main.py', 'docs/install/guide.md', 'docs/video/nested/voice.wav',
                 'docs/video/render.py', 'docs/videos-kept.md', 'LICENSE'):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('synthetic fixture\n')
    if attributes:
        (repo / '.gitattributes').write_text('docs/video export-ignore\ndocs/video/** export-ignore\n')
    subprocess.run(['git', 'add', '.'], cwd=repo, check=True)
    subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    'commit', '-qm', 'Synthetic source'], cwd=repo, check=True)
    original_run = package.run
    monkeypatch.setattr(package, 'ROOT', repo)
    monkeypatch.setattr(package, 'run', lambda *args: original_run(*args, cwd=repo))
    stage = tmp_path / 'stage'
    stage.mkdir()
    return repo, stage


def test_archive_source_excludes_video_and_history(tmp_path, monkeypatch):
    repo, stage = source_repository(tmp_path, monkeypatch)
    commit = package.export_source(stage, False)
    assert commit == subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True).strip()
    assert not (stage / 'source/docs/video').exists()
    assert not (stage / 'source/.git').exists()
    assert (stage / 'source/api/main.py').is_file()
    assert (stage / 'source/LICENSE').is_file()
    assert (stage / 'source/docs/videos-kept.md').is_file()
    assert not (stage / 'source.tar').exists()


def test_archive_export_filter_does_not_depend_only_on_attributes(tmp_path, monkeypatch):
    _, stage = source_repository(tmp_path, monkeypatch, attributes=False)
    package.export_source(stage, False)
    assert not (stage / 'source/docs/video').exists()
    assert (stage / 'source/api/main.py').is_file()


def test_dirty_export_filters_tracked_untracked_and_nested_git_metadata(tmp_path, monkeypatch):
    repo, stage = source_repository(tmp_path, monkeypatch)
    (repo / 'docs/video/new.mp4').write_text('synthetic private media')
    (repo / 'api/main.py').write_text('synthetic working source')
    (repo / 'nested/.git').mkdir(parents=True)
    (repo / 'nested/.git/history').write_text('synthetic history')
    (repo / 'docs/new-guide.md').write_text('synthetic guide')
    package.export_source(stage, True)
    assert not (stage / 'source/docs/video').exists()
    assert not (stage / 'source/.git').exists()
    assert not (stage / 'source/nested/.git').exists()
    assert (stage / 'source/api/main.py').read_text() == 'synthetic working source'
    assert (stage / 'source/docs/new-guide.md').is_file()


def test_clean_export_refuses_dirty_source(tmp_path, monkeypatch):
    import pytest
    repo, stage = source_repository(tmp_path, monkeypatch)
    (repo / 'api/main.py').write_text('changed')
    with pytest.raises(RuntimeError, match='Commit changes first'):
        package.export_source(stage, False)
    assert not (stage / 'source').exists()


def test_export_boundary_rejects_media_git_metadata_and_symlinks(tmp_path):
    import pytest
    for name in ('docs/video/voice.wav', '.git/config', 'nested/.git/history'):
        source = tmp_path / name.replace('/', '-')
        path = source / name
        path.parent.mkdir(parents=True)
        path.write_text('synthetic excluded content')
        with pytest.raises(RuntimeError, match='Excluded path'):
            package.assert_source_boundary(source)
    source = tmp_path / 'symlink'
    source.mkdir()
    (source / 'link').symlink_to('missing')
    with pytest.raises(RuntimeError, match='symlink'):
        package.assert_source_boundary(source)


def test_git_attributes_exclude_video_without_requiring_private_files():
    files = [b'docs/video/fixture.py', b'docs/video/nested/fixture.wav']
    attributes = subprocess.check_output(['git', 'check-attr', '--stdin', '-z', 'export-ignore'],
                                         cwd=ROOT, input=b'\0'.join(files) + b'\0')
    assert set(attributes.split(b'\0')[2::3]) == {b'set'}


def test_public_preview_rejects_preparation_bypasses_before_side_effects(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(package, 'ROOT', tmp_path)
    monkeypatch.setattr(package, 'run', lambda *a: pytest.fail('No build or Git commands expected'))
    for flag in ('--allow-dirty', '--skip-scan', '--skip-crane'):
        monkeypatch.setattr(sys, 'argv', ['build_package.py', '--public-preview', flag,
                                        '--output-dir', str(tmp_path / 'dist')])
        with pytest.raises(SystemExit) as error:
            package.main()
        assert error.value.code == 2
        assert not (tmp_path / 'dist').exists()


def test_public_preview_refuses_actual_dirty_source_before_output(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(package, 'ROOT', tmp_path)
    calls = []
    monkeypatch.setattr(package, 'run', lambda *a: calls.append(a) or ' M README.md')
    monkeypatch.setattr(sys, 'argv', ['build_package.py', '--public-preview', '--output-dir', str(tmp_path / 'dist')])
    with pytest.raises(SystemExit) as error:
        package.main()
    assert error.value.code == 2
    assert calls == [('git', 'status', '--porcelain')]
    assert not (tmp_path / 'dist').exists()


def test_editions_preserve_unverified_metadata_and_first_read_guidance():
    from argparse import Namespace
    from datetime import datetime, timezone
    for public in (False, True):
        args = Namespace(allow_dirty=False, public_preview=public, skip_crane=False)
        metadata = package.release_metadata(version='0.1.4', commit='a' * 40,
                                            now=datetime.now(timezone.utc), args=args,
                                            crane={'binary_scan': 'not_run'},
                                            scan={'status': 'completed_not_reviewed'}, images={})
        assert metadata['edition'] == ('public_preview_candidate' if public else 'private_preparation')
        assert metadata['preparation_only'] is True
        assert metadata['prerelease'] is True
        assert metadata['stable'] is False
        assert metadata['publication_performed'] is False
        assert metadata['source_distribution'] == {'format': 'current_source_snapshot',
                                                   'git_history_included': False,
                                                   'excluded_paths': ['docs/video/']}
        assert metadata['installation_validation'] == {'linux_docker': 'not_run', 'windows': 'unverified', 'azure': 'unverified'}
        assert metadata['qualification'] == {'cross_version_upgrade': 'unverified', 'large_tenant': 'unverified'}
        assert metadata['scan']['status'] == 'completed_not_reviewed'
        guidance = package.first_read_guidance(public)
        assert ('public-preview candidate' if public else 'private 0.x preparation package') in guidance
        assert ('private 0.x' if public else 'public-preview candidate') not in guidance
        for phrase in ('not stable', 'UNVERIFIED', 'not_run', 'no Git history', 'security certification',
                       'Cross-version upgrades are unverified', 'large-tenant performance failures'):
            assert phrase in guidance


def test_builder_writes_correct_edition_into_actual_zip(tmp_path, monkeypatch):
    """Drive packaging with synthetic image/scan bytes; this is not an installation test."""
    import json
    import shutil
    root = tmp_path / 'repo'
    (root / 'shared').mkdir(parents=True)
    (root / 'shared/version.py').write_text('APP_VERSION = "0.1.4"\n')
    monkeypatch.setattr(package, 'ROOT', root)
    def export(stage, allow_dirty, *, public_preview=False, navgen_tool=None):
        source = stage / 'source'
        for name in ('install/CopilotInsights.cmd', 'install/CopilotInsights.settings.example.json',
                     'install/install.sh', 'infra/azuredeploy.json', 'CHANGELOG.md',
                     'docs/install/01-guide.md', 'docs/implementation/01-guide.md'):
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('synthetic fixture')
        for name in ('LICENSE', 'SECURITY.md', 'THIRD-PARTY-NOTICES.md'):
            shutil.copy2(ROOT / name, source / name)
        if public_preview:
            (stage / 'source-distribution.json').write_text(json.dumps({
                'tree_sha256': 'b' * 64, 'excluded_paths': ['docs/private.md'],
                'overlays': {'CHANGELOG.md': {'sha256': package.sha256(source / 'CHANGELOG.md')}}}))
        return 'a' * 40
    tool = root / 'navgen'
    tool.write_text('synthetic tool placeholder')
    calls = []
    def run(*args):
        calls.append(args)
        if args[:2] == ('docker', 'save'):
            Path(args[args.index('-o') + 1]).write_bytes(b'synthetic image fixture')
        if '{{.Os}}/{{.Architecture}}' in args:
            return 'linux/amd64'
        if '{{json .RepoDigests}}' in args:
            return '[]'
        if '{{.Id}}' in args:
            return 'sha256:' + 'a' * 64
        if '{{json .State}}' in args:
            return '{"ExitCode": 0}'
        return ''
    monkeypatch.setattr(package, 'export_source', export)
    monkeypatch.setattr(package, 'run', run)
    monkeypatch.setattr(package, 'build_image', lambda *a: None)
    monkeypatch.setattr(package, 'build_supporting_image', lambda *a: None)
    monkeypatch.setattr(package, 'build_crane', lambda *a: {'binary_scan': 'not_run'})
    monkeypatch.setattr(package.subprocess, 'check_output', lambda *a, **kw: b'{"synthetic_scan": true}')
    for public in (False, True):
        out = root / ('public' if public else 'private')
        monkeypatch.setattr(sys, 'argv', ['build_package.py', '--output-dir', str(out)] + (['--public-preview', '--navgen-tool', str(tool)] if public else []))
        package.main()
        with ZipFile(out / 'CopilotInsights-0.1.4.zip') as archive:
            manifest = json.loads(archive.read('CopilotInsights-0.1.4/release.json'))
            readme = archive.read('CopilotInsights-0.1.4/README-FIRST.txt').decode()
            assert manifest['edition'] == ('public_preview_candidate' if public else 'private_preparation')
            assert readme == package.first_read_guidance(public)
            assert manifest['installation_validation']['linux_docker'] == 'not_run'
            assert manifest['scan']['status'] == 'completed_not_reviewed'
            if public:
                assert manifest['source_distribution']['tree_sha256'] == 'b' * 64
                assert manifest['source_distribution']['excluded_paths'] == ['docs/video/', 'docs/private.md']
                for target in ('api', 'worker'):
                    assert manifest['images'][target]['public_source_tree_sha256'] == 'b' * 64
            assert set(manifest['images']) == {'api', 'worker', 'postgres'}
            assert not any('caddy' in name.lower() for name in archive.namelist())
            assert archive.testzip() is None
        assert (out / 'CopilotInsights-0.1.4.zip.sha256').is_file()
        assert subprocess.run(['sha256sum', '--strict', '-c', 'SHA256SUMS.txt'],
                              cwd=out / 'CopilotInsights-0.1.4', capture_output=True).returncode == 0


def test_working_source_export_preserves_operator_links_and_excludes_media(tmp_path):
    import re
    from urllib.parse import unquote
    package.export_source(tmp_path, True)
    source = tmp_path / 'source'
    files = [source / name for name in (
        'README.md', 'AGENTS.md', 'NAVIGATION.md', 'SECURITY.md', 'THIRD-PARTY-NOTICES.md',
        'docs/deploy.md', 'release/README.md', 'release/publish.md')]
    files += sorted((source / 'docs/install').glob('[0-9][0-9]-*.md'))
    for path in files:
        for raw in re.findall(r'\]\(([^)]+)\)', path.read_text()):
            link = raw.split('#', 1)[0]
            if not link or '://' in link or link.startswith(('mailto:', '<')):
                continue
            target = (path.parent / unquote(link)).resolve()
            assert target.is_relative_to(source) and target.exists(), (path.name, raw)
    assert not (source / 'docs/video').exists()
    assert not any(path.name == '.git' for path in source.rglob('*'))


def public_curation_fixture(tmp_path, monkeypatch, *, fail=False):
    import shutil
    source = tmp_path / 'source'
    source.mkdir()
    shutil.copytree(ROOT / 'release/public', source / 'release/public')
    for name in ('DECISIONS.md', 'CHANGELOG.md', 'AGENTS.md', 'THIRD-PARTY-NOTICES.md',
                 'NAVIGATION.md', '.agent/navigation.json', 'docs/specs/private.md',
                 'docs/sources/evidence/private.json', 'docs/scale-results.md'):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('SYNTHETIC_PRIVATE_DIARY_SENTINEL')
    for name in ('api/main.py', 'docs/install/01-guide.md', 'docs/research/references.json'):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('synthetic public fixture')
    tool = tmp_path / 'navgen'
    tool.touch()
    calls = []
    def run(*args, **kwargs):
        calls.append((args, kwargs))
        if args[:2] == ('git', 'init'):
            (source / '.git').mkdir()
        if args[0] == str(tool):
            assert not (source / 'NAVIGATION.md').exists()
            assert not (source / '.agent/navigation.json').exists()
            assert 'SYNTHETIC_PRIVATE_DIARY_SENTINEL' not in ''.join(p.read_text() for p in source.rglob('*') if p.is_file())
            if fail:
                raise RuntimeError('synthetic navgen failure')
            (source / 'NAVIGATION.md').write_text('Generated public map')
            (source / '.agent/navigation.json').write_text('{}')
            with (source / 'AGENTS.md').open('a') as stream:
                stream.write('\nGenerated start-here block\n')
        return ''
    monkeypatch.setattr(package, 'run', run)
    return source, tool, calls


def test_public_curation_overlays_diaries_filters_docs_and_hashes_final_bytes(tmp_path, monkeypatch):
    source, tool, calls = public_curation_fixture(tmp_path, monkeypatch)
    record = package.curate_public_source(source, tool)
    assert not (source / '.git').exists()
    assert not (source / 'docs/specs/private.md').exists()
    assert not (source / 'docs/sources/evidence/private.json').exists()
    assert (source / 'api/main.py').is_file()
    assert (source / 'docs/research/references.json').is_file()
    assert 'First public-preview candidate' in (source / 'CHANGELOG.md').read_text()
    for destination, overlay in record['overlays'].items():
        assert overlay['sha256'] == package.sha256(source / destination)
    assert 'docs/specs/private.md' in record['excluded_paths']
    assert len(record['tree_sha256']) == 64
    assert ((str(tool), 'repo', str(source), '--require-repomix'), {}) in calls


def test_public_curation_removes_temporary_git_even_when_navgen_fails(tmp_path, monkeypatch):
    import pytest
    source, tool, _ = public_curation_fixture(tmp_path, monkeypatch, fail=True)
    with pytest.raises(RuntimeError, match='synthetic navgen failure'):
        package.curate_public_source(source, tool)
    assert not (source / '.git').exists()
    assert not (source / 'NAVIGATION.md').exists()


def test_direct_public_export_refuses_dirty_preparation_before_commands(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(package, 'run', lambda *a: pytest.fail('No source commands expected'))
    with pytest.raises(RuntimeError, match='refuses --allow-dirty'):
        package.export_source(tmp_path, True, public_preview=True)
    with pytest.raises(RuntimeError, match='requires --navgen-tool'):
        package.export_source(tmp_path, False, public_preview=True)


def test_public_cli_requires_navigation_tool_before_output(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(package, 'ROOT', tmp_path)
    monkeypatch.setattr(package, 'run', lambda *a: '')
    monkeypatch.setattr(sys, 'argv', ['build_package.py', '--public-preview', '--output-dir', str(tmp_path / 'dist')])
    with pytest.raises(SystemExit) as error:
        package.main()
    assert error.value.code == 2
    assert not (tmp_path / 'dist').exists()


def test_public_image_reuse_refuses_private_source_provenance(tmp_path, monkeypatch):
    import pytest
    bundle, stage, _, calls = image_bundle(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match='Public image source boundary'):
        package.reuse_images(bundle, stage, public_source_sha256='b' * 64)
    assert not any(args[:2] == ('docker', 'load') for args in calls)


def test_public_image_reuse_requires_matching_app_source_hash_only(tmp_path, monkeypatch):
    import json
    bundle, stage, metadata, _ = image_bundle(tmp_path, monkeypatch)
    for target in ('api', 'worker'):
        metadata['images'][target]['public_source_tree_sha256'] = 'b' * 64
    (bundle / 'release-images.json').write_text(json.dumps(metadata))
    reused = package.reuse_images(bundle, stage, public_source_sha256='b' * 64)
    assert reused['api']['public_source_tree_sha256'] == 'b' * 64
    assert 'public_source_tree_sha256' not in reused['postgres']


def test_real_public_exports_are_destination_independent(tmp_path, monkeypatch):
    """Opt-in integration: supported real navgen/Repomix, clean committed source, no image builds."""
    import json
    import os
    import pytest
    configured = os.environ.get('PUBLIC_PREVIEW_NAVGEN_TOOL')
    if not configured:
        pytest.skip('Set PUBLIC_PREVIEW_NAVGEN_TOOL for real public-export integration')
    tool = Path(configured).resolve()
    records = []
    for name in ('first-export', 'another-destination'):
        stage = tmp_path / name
        stage.mkdir()
        package.export_source(stage, False, public_preview=True, navgen_tool=tool)
        records.append(json.loads((stage / 'source-distribution.json').read_text()))
        assert not (stage / 'source/.git').exists()
    assert records[0] == records[1]
    tree_hash = records[0]['tree_sha256']
    bundle_root = tmp_path / 'image-reuse'
    bundle_root.mkdir()
    bundle, stage, metadata, _ = image_bundle(bundle_root, monkeypatch)
    for target in ('api', 'worker'):
        metadata['images'][target]['public_source_tree_sha256'] = tree_hash
    (bundle / 'release-images.json').write_text(json.dumps(metadata))
    assert package.reuse_images(bundle, stage, public_source_sha256=tree_hash)['api']['public_source_tree_sha256'] == tree_hash


def test_image_reuse_refuses_legacy_proxy_bundle_before_load(tmp_path, monkeypatch):
    import json
    import pytest
    bundle, stage, metadata, calls = image_bundle(tmp_path, monkeypatch)
    metadata['images']['caddy'] = dict(metadata['images']['postgres'])
    (bundle / 'release-images.json').write_text(json.dumps(metadata))
    with pytest.raises(RuntimeError, match='exactly api, worker and postgres'):
        package.reuse_images(bundle, stage)
    assert not any(args[:2] == ('docker', 'load') for args in calls)
