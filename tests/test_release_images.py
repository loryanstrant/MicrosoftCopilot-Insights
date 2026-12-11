"""Offline guards for the reviewed private-release image build inputs."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_image_build_stages_are_digest_pinned():
    paths = [ROOT / "Dockerfile", *sorted((ROOT / "release/images").glob("*.Dockerfile"))]
    assert len(paths) == 3
    for path in paths:
        stages = re.findall(r"^FROM (\S+)", path.read_text(), re.MULTILINE)
        assert stages
        for stage in stages:
            if stage == "base":
                continue
            assert re.search(r"@sha256:[0-9a-f]{64}$", stage), (path, stage)


def test_caddy_preserves_release_and_patches_dependencies():
    text = (ROOT / "release/images/caddy.Dockerfile").read_text()
    assert "xcaddy build v2.11.9" in text
    assert "github.com/smallstep/certificates@v0.30.3-0.20261105213751-6d5a251fbe01" in text
    assert "go.step.sm/crypto@v0.92.0" in text
    assert "github.com/smallstep/cli-utils@v0.13.0" in text
    assert "github.com/go-jose/go-jose/v4@v4.1.9" in text
    assert "golang.org/x/net@v0.65.0" in text
    assert "github.com/klauspost/compress@v1.20.2" in text
    assert "github.com/go-chi/chi/v5@v5.5.0" in text
    assert "go.opentelemetry.io/otel@v1.48.0" in text
    assert "go.opentelemetry.io/otel/sdk/log@v1.48.0" in text
    assert "RUN apk upgrade --no-cache" in text
    assert "setcap cap_net_bind_service=+p /usr/bin/caddy" in text
    assert not re.search(r"^(ENTRYPOINT|CMD) ", text, re.MULTILINE)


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
