"""Installer transport tests: no Docker, network, tenant or model access."""
from pathlib import Path
import os
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install/install.sh"


def bash(script, *, input="\n"):
    return subprocess.run(["bash", "-c", f'source "{INSTALLER}"; {script}'],
                          text=True, input=input, capture_output=True, timeout=20)


@pytest.mark.parametrize("url", ["https://insights.strantheavy.example", "https://localhost:8443"])
def test_https_origins(url):
    assert bash(f'valid_public_url "{url}"').returncode == 0


@pytest.mark.parametrize("url", ["http://localhost", "https://user@localhost", "https://localhost/path",
                                 "https://localhost?q=1", "https://localhost#x", "https://localhost:0",
                                 "https://localhost:65536", "https://localhost:999999", "https://"])
def test_invalid_public_origins(url):
    assert bash(f'valid_public_url "{url}"').returncode != 0


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "172.16.0.1", "172.31.255.254", "192.168.1.5"])
def test_private_backend_addresses(address):
    assert bash(f'valid_bind_address "{address}"').returncode == 0


@pytest.mark.parametrize("address", ["0.0.0.0", "8.8.8.8", "172.15.1.1", "172.32.1.1", "192.169.0.1",
                                     "10.1.2.256", "localhost", "::1", "010.1.2.3"])
def test_unsafe_or_ambiguous_backend_addresses(address):
    assert bash(f'valid_bind_address "{address}"').returncode != 0


@pytest.mark.parametrize("port,hops,success", [("1", "0", True), ("65535", "5", True),
                                               ("0", "1", False), ("65536", "1", False),
                                               ("8005", "6", False), ("8005", "-1", False),
                                               ("08", "1", False), ("8005", "", False)])
def test_proxy_settings_limits(port, hops, success):
    result = bash('declare -A ENV=([PUBLIC_BASE_URL]=https://insights.strantheavy.example '
                  '[API_BIND_ADDRESS]=127.0.0.1 ' + f'[API_PORT]="{port}" [TRUSTED_PROXY_HOPS]="{hops}"); '
                  'validate_proxy_settings')
    assert (result.returncode == 0) is success, result.stderr


def install_harness(tmp_path, *, update=False, legacy=False, compose_legacy=False, invalid=False):
    target = tmp_path / "installed"
    package = tmp_path / "package"
    (package / "install/docker").mkdir(parents=True)
    (package / "install/docker/compose.yaml").write_bytes((ROOT / "install/docker/compose.yaml").read_bytes())
    target.mkdir()
    if update or legacy:
        (target / ".env").write_text(
            "APP_VERSION=0.1.1\nPUBLIC_BASE_URL=https://insights.strantheavy.example\n"
            "API_BIND_ADDRESS=192.168.1.5\nAPI_PORT=8123\nTRUSTED_PROXY_HOPS=2\n"
            "FERNET_KEY=fixture-key-with-padding=\nSECRET_KEY=fixture-signing-key\nPOSTGRES_PASSWORD=fixture-db\n"
            + ("CADDY_IMAGE=fixture-proxy\n" if legacy else ""))
    if compose_legacy:
        (target / "compose.yaml").write_bytes((ROOT / "tests/fixtures/legacy-proxy-compose.yaml").read_bytes())
    # Overrides are process-local test transports, never installed into product code.
    script = f'''
INSTALL_DIR="{target}"; PACKAGE_ROOT="{package}"; EVENTS="{tmp_path / 'events'}"
require_root() {{ :; }}
check_docker() {{ echo check-docker >> "$EVENTS"; }}
check_package() {{ echo check-package >> "$EVENTS"; }}
release_value() {{ echo 0.1.1; }}
image_field() {{ echo "$1-fixture"; }}
docker() {{ printf '%s\\n' "$*" >> "$EVENTS"; }}
compose() {{ printf 'compose %s\\n' "$*" >> "$EVENTS"; }}
wait_healthy() {{ return 0; }}
curl() {{ return 1; }}
clear() {{ :; }}
confirm() {{ return 0; }}
admin_password() {{ echo fixture-admin-password; }}
write_env() {{ for k in "${{ENV_KEYS[@]}}"; do printf '%s=%s\\n' "$k" "${{ENV[$k]}}"; done > "$1"; chmod 600 "$1"; }}
ask() {{ case "$1" in
  "Folder for Copilot Insights") echo "$INSTALL_DIR";;
  "Public HTTPS address"*) echo https://insights.strantheavy.example/;;
  "Private API bind address"*) echo {'0.0.0.0' if invalid else '127.0.0.1'};;
  "API port") echo 8005;;
  "Trusted forwarding proxies"*) echo 1;;
  *) printf '%s\\n' "${{2:-}}";;
esac; }}
install_or_update
'''
    return target, tmp_path / "events", script


def test_new_installer_loads_three_images_without_certificates(tmp_path):
    target, events, script = install_harness(tmp_path)
    result = bash(script)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = events.read_text()
    assert calls.count("load -i") == 3
    assert "proxy-fixture" not in calls and "caddy" not in calls.lower()
    env = (target / ".env").read_text()
    for line in ("API_BIND_ADDRESS=127.0.0.1", "API_PORT=8005", "TRUSTED_PROXY_HOPS=1",
                 "PUBLIC_BASE_URL=https://insights.strantheavy.example"):
        assert line in env
    assert "ADMIN_PASSWORD=" not in env
    assert not (target / "certificates").exists()
    assert not (target / "Caddyfile").exists()
    assert os.stat(target / ".env").st_mode & 0o777 == 0o600


def test_update_preserves_keys_and_backend_settings(tmp_path):
    target, events, script = install_harness(tmp_path, update=True)
    before = dict(line.split("=", 1) for line in (target / ".env").read_text().splitlines())
    result = bash(script)
    assert result.returncode == 0, result.stdout + result.stderr
    after = dict(line.split("=", 1) for line in (target / ".env").read_text().splitlines())
    for key in ("FERNET_KEY", "SECRET_KEY", "POSTGRES_PASSWORD", "PUBLIC_BASE_URL",
                "API_BIND_ADDRESS", "API_PORT", "TRUSTED_PROXY_HOPS"):
        assert after[key] == before[key]
    assert events.read_text().count("load -i") == 3


@pytest.mark.parametrize("legacy,compose_legacy", [(True, False), (False, True)])
def test_legacy_refusal_precedes_every_file_and_docker_change(tmp_path, legacy, compose_legacy):
    target, events, script = install_harness(tmp_path, update=True, legacy=legacy, compose_legacy=compose_legacy)
    before = {p.name: p.read_bytes() for p in target.iterdir()}
    result = bash(script)
    assert result.returncode != 0
    assert "legacy bundled proxy" in result.stdout
    assert not events.exists()
    assert before == {p.name: p.read_bytes() for p in target.iterdir()}


def test_invalid_fresh_configuration_has_no_side_effects(tmp_path):
    target, events, script = install_harness(tmp_path, invalid=True)
    result = bash(script)
    assert result.returncode != 0
    assert "API_BIND_ADDRESS" in result.stdout
    assert not events.exists()
    assert not list(target.iterdir())


def test_compose_has_no_proxy_or_database_port():
    text = (ROOT / "install/docker/compose.yaml").read_text()
    assert "${API_BIND_ADDRESS:-127.0.0.1}:${API_PORT:-8005}:8000" in text
    assert text.count("    ports:") == 1
    assert "  proxy:" not in text and "caddy" not in text.lower()
    assert "  db:" in text and "  worker:" in text and "  api:" in text


def test_windows_route_has_no_certificate_bypass_or_proxy_creation():
    text = (ROOT / "install/CopilotInsights.ps1").read_text()
    docker = text.split("function Install-WithDocker {", 1)[1].split("function Uninstall-Docker", 1)[0]
    assert "$Release.images.caddy" not in text
    assert "Caddyfile.template" not in text
    assert "SkipCertificateCheck" not in text
    assert "CwiTls" not in text
    assert "-Insecure)" not in docker
    assert docker.index("Stop-LegacyProxy") < docker.index("Test-Docker") < docker.index("'load'")
    for key in ("PUBLIC_BASE_URL", "API_BIND_ADDRESS", "API_PORT", "TRUSTED_PROXY_HOPS"):
        assert key in docker


def test_migration_keeps_unused_legacy_volumes_without_false_refusal(tmp_path):
    target, events, script = install_harness(tmp_path, update=True, compose_legacy=True)
    old = (target / 'compose.yaml').read_text()
    # Follow the documented migration: remove the service, keep old volume declarations.
    start = old.index('  proxy:')
    end = old.index('\nvolumes:\n', start)
    migrated = old[:start] + old[end:]
    assert 'caddy_data:' in migrated and 'Caddy' in migrated
    (target / 'compose.yaml').write_text(migrated)
    result = bash(script)
    assert result.returncode == 0, result.stdout + result.stderr
    assert events.read_text().count('load -i') == 3
    assert 'caddy_data' not in (target / 'compose.yaml').read_text()
    assert 'FERNET_KEY=fixture-key-with-padding=' in (target / '.env').read_text()
