"""Public operator guidance must describe the current prompts-only contract."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def text(path):
    return (ROOT / path).read_text()


def test_acceptance_does_not_require_responses_or_outcomes():
    guide = text('docs/implementation/14-acceptance-and-handover.md')
    assert 'Their tasks appear with brief, progress and answer' not in guide
    assert 'Score, levers, outcome, coaching tip' not in guide
    assert 'Copilot replies and progress markers are not stored or exposed' in guide
    assert 'Prompt reader' in guide
    assert 'no reporting data unless separately granted' in guide


def test_calculations_describe_equal_share_estimates_not_duration_matches():
    guide = text('docs/implementation/08-calculations.md')
    assert 'apportioned_equally' in guide
    assert 'never a measured task bill' in guide
    assert 'a measurement, what Microsoft billed for that task' not in guide
    assert 'is judged from Cowork' not in guide
    for measure in ('Elapsed time', 'Working time', 'Waiting time'):
        row = next(line for line in guide.splitlines() if line.startswith(f'| {measure} |'))
        assert 'Unavailable' in row


def test_framework_description_uses_only_user_prompts():
    guide = text('docs/brief-quality.md')
    assert 'never Copilot answers or clarifying questions' in guide
    assert "plus Cowork's clarifying questions" not in guide


def test_public_notices_do_not_claim_asset_clearance():
    assert 'not a cryptographic attestation' in text('release/README.md')
    notice = ' '.join(text('THIRD-PARTY-NOTICES.md').split())
    assert 'not affiliated with, endorsed by or sponsored by Microsoft' in notice
    assert 'MIT licence' in notice or 'MIT licence' in text('release/public/THIRD-PARTY-NOTICES.md')
    security = text('SECURITY.md')
    assert 'not a publisher signature' in security
    assert 'Do not put credentials, user prompts' in security


def test_no_reference_tenant_budget_claim():
    for path in ('docs/implementation/02-solution-architecture.md',
                 'docs/implementation/10-cost-of-operation.md'):
        guide = text(path)
        assert 'Measured from the reference deployment' not in guide
        assert 'The reference deployment (' not in guide


def test_runtime_risk_guidance_keeps_findings_and_conditions_explicit():
    guide = ' '.join(text('docs/implementation/06-security-assessment.md').split())
    for phrase in ('UID 10001', 'no blanket ignore file', 'PostgreSQL is the supported database',
                   'Do not run API/worker as root', 'Terminal utilities remain',
                   'do not establish complete dependency call paths'):
        assert phrase in guide


def test_preview_guides_preserve_distribution_and_validation_limits():
    for path in sorted((ROOT / 'docs/install').glob('[0-9][0-9]-*.md')):
        guide = path.read_text()
        for phrase in ('0.x public preview (0.1.5)', 'Linux/amd64', 'prerelease, not stable',
                       'Windows/Azure installation remains unverified', 'cross-version',
                       'large-tenant performance is not qualified'):
            assert phrase in guide, (path, phrase)
        assert 'No public package is available yet' not in guide
    readme = text('README.md')
    assert 'Private preview preparation' not in readme
    for phrase in ('public preview candidate (0.1.5)', 'not a stable release', 'cross-version',
                   'no video', 'GHCR delivery'):
        assert phrase in readme
    for name in ('release/README.md', 'release/publish.md'):
        guide = text(name)
        for phrase in ('--public-preview', '--skip-scan', '--skip-crane', '--allow-dirty',
                       'GitHub Actions', 'current-source snapshot', 'not stable'):
            assert phrase in guide, (name, phrase)
    recovery = text('docs/install/08-looking-after-it.md')
    assert 'same-version reinstall/update' in recovery
    assert 'isolated copy' in recovery


def test_source_quickstart_uses_only_declared_host_prerequisites():
    import ast
    import base64
    import re
    import subprocess
    import sys
    guide = text('README.md').split('## Quick start (local)', 1)[1].split('## First-run checklist', 1)[0]
    assert 'host Python 3' in guide
    assert 'does not need host Python' in guide
    assert 'cryptography' not in guide
    commands = re.findall(r'python3 -c "([^"]+)"', guide)
    assert len(commands) == 3
    values = []
    for command in commands:
        imports = [alias.name for node in ast.walk(ast.parse(command))
                   if isinstance(node, ast.Import) for alias in node.names]
        assert set(imports) <= {'base64', 'secrets'}
        values.append(subprocess.check_output([sys.executable, '-c', command], text=True).strip())
    assert len(base64.urlsafe_b64decode(values[0])) == 32
    assert len(values[1]) >= 64
    assert len(values[2]) == 48 and values[2].isalnum()


def test_private_registry_job_skips_github_without_changing_test_jobs():
    import re
    publish = text('.github/workflows/publish-images.yml')
    assert "    if: github.server_url != 'https://github.com'" in publish
    jobs = re.findall(r'^    name: (.+)$', text('.github/workflows/tests.yml'), re.M)
    assert jobs == ['pytest', 'scale smoke', 'brief quality gates', 'migrations round-trip',
                    'pages on PostgreSQL', 'types and build']


def test_distribution_navigation_excludes_video_via_supported_config():
    import json
    import tomllib
    config = tomllib.loads(text('.navgen.toml'))
    assert 'docs/video/**' in config['excludes']
    nav = text('NAVIGATION.md')
    assert nav.startswith('<!-- GENERATED BY navgen')
    assert '](docs/video/' not in nav
    assert '`docs/video/test_harness.py`' not in nav
    data = json.loads(text('.agent/navigation.json'))
    def strings(value):
        if isinstance(value, dict):
            return [s for v in value.values() for s in strings(v)]
        if isinstance(value, list):
            return [s for v in value for s in strings(v)]
        return [value] if isinstance(value, str) else []
    assert not any(value.startswith('docs/video/') for value in strings(data))


def test_public_copilot_instructions_use_only_included_guidance():
    guide = text('release/public/copilot-instructions.md')
    assert 'docs/ui-standard.md' not in guide
    assert 'docs/build-plan.md' not in guide
    assert 'developer guidance' in guide
    assert 'Retain user prompts only' in guide


def test_release_version_declarations_agree_without_dependency_changes():
    import json
    import tomllib
    from shared.version import APP_VERSION
    assert APP_VERSION == "0.1.5"
    assert tomllib.loads(text("pyproject.toml"))["project"]["version"] == APP_VERSION
    frontend = json.loads(text("frontend/package.json"))
    lock = json.loads(text("frontend/package-lock.json"))
    assert frontend["version"] == lock["version"] == lock["packages"][""]["version"] == APP_VERSION
    for component, version in frontend["dependencies"].items():
        assert lock["packages"][""]["dependencies"][component] == version


def test_latest_image_tag_is_described_as_newest_release_not_stable():
    guide = " ".join(text("release/ghcr.md").split())
    assert "No `latest`" not in guide
    assert "`latest` means the newest published release, not a stable one" in guide
    assert "PostgreSQL has no `latest` tag" in guide
    for name in ("CHANGELOG.md", "DECISIONS.md", "release/publish.md"):
        assert "`latest`" in text(name)
    assert text("CHANGELOG.md") == text("release/public/CHANGELOG.md")
    assert text("DECISIONS.md") == text("release/public/DECISIONS.md")
    assert text("release/publish.md") == text("release/public/publish.md")


def test_proxy_free_preview_keeps_historical_delivery_distinct():
    for path in ("release/README.md", "release/publish.md", "release/ghcr.md",
                 "release/public/README.md", "release/public/publish.md"):
        guide = text(path)
        assert "0.1.2" in guide and "0.1.1" in guide
        assert "historical" in guide
    for path in ("release/README.md", "release/publish.md",
                 "release/public/README.md", "release/public/publish.md"):
        assert "0.1.5" in text(path), path
    assert "0.1.5 - Unselect all in tick-list filters" in text("release/public/CHANGELOG.md")
    assert "0.1.4 - Access groups accept object IDs only" in text("release/public/CHANGELOG.md")
    assert "0.1.3 - Entra sign-in redirect" in text("release/public/CHANGELOG.md")
    assert "0.1.2 - Proxy-free" in text("release/public/CHANGELOG.md")
    assert "0.1.1 - First public-preview" in text("release/public/CHANGELOG.md")
