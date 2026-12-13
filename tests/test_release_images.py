"""Offline guards for the reviewed private-release image build inputs."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_image_build_stages_are_digest_pinned():
    paths = [ROOT / "Dockerfile", *sorted((ROOT / "release/images").glob("*.Dockerfile"))]
    assert len(paths) == 2
    for path in paths:
        stages = re.findall(r"^FROM (\S+)", path.read_text(), re.MULTILINE)
        assert stages
        for stage in stages:
            if stage == "base":
                continue
            assert re.search(r"@sha256:[0-9a-f]{64}$", stage), (path, stage)


def test_no_bundled_reverse_proxy_recipe():
    assert not (ROOT / "release/images/caddy.Dockerfile").exists()
    assert not (ROOT / "install/docker/Caddyfile.template").exists()


def test_postgres_rebuilds_verified_gosu_without_replacing_entrypoint():
    text = (ROOT / "release/images/postgres.Dockerfile").read_text()
    assert "FROM postgres:16-alpine@sha256:" in text
    assert "ADD --checksum=sha256:" in text
    assert "go mod verify" in text
    assert "go build -mod=readonly -trimpath" in text
    assert "CGO_ENABLED=0" in text
    assert "GOTOOLCHAIN=local" in text
    assert 'gosu postgres id -u' in text
    assert not re.search(r"^(ENTRYPOINT|CMD|USER|ENV PGDATA) ", text, re.MULTILINE)


def test_application_images_remove_privilege_elevation_bits():
    text = (ROOT / "Dockerfile").read_text()
    assert "-perm /6000 -exec chmod a-s" in text
    assert text.index("-perm /6000") < text.index("FROM base AS api")
    assert text.count("USER 10001") == 2


def test_crane_rebuilds_verified_source_for_windows_with_build_records():
    text = (ROOT / "release/tools/crane.Dockerfile").read_text()
    assert "FROM golang:1.27-alpine@sha256:" in text
    assert "ADD --checksum=sha256:" in text
    assert "go mod verify" in text
    assert "GOOS=windows GOARCH=amd64 go build -mod=readonly -trimpath" in text
    assert "github.com/klauspost/compress@v1.20.2" in text
    assert "GOTOOLCHAIN=local" in text
    assert "go version -m /out/crane.exe" in text
    assert "go list -mod=readonly -m -json all" in text
    assert "cp LICENSE /out/crane-LICENSE.txt" in text
