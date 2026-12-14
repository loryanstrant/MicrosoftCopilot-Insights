"""Offline gates for publishing the accepted public image bytes, not rebuilding."""
import hashlib
import io
import json
from email.message import Message
from pathlib import Path
import tarfile
import urllib.request
import urllib.response
import zipfile

import pytest

from release import publish_ghcr as publisher


def digest(data):
    return hashlib.sha256(data).hexdigest()


def image(component, platform="amd64"):
    config = json.dumps({"os": "linux", "architecture": platform,
                         "rootfs": {"diff_ids": ["sha256:" + "f" * 64]}}).encode()
    config_hash = digest(config)
    layer = b"accepted compressed layer bytes"
    layer_hash = digest(layer)
    manifest = json.dumps({"mediaType": "application/vnd.oci.image.manifest.v1+json",
                           "config": {"digest": "sha256:" + config_hash},
                           "layers": [{"digest": "sha256:" + layer_hash}]}).encode()
    manifest_hash = digest(manifest)
    saved = [{"Config": "blobs/sha256/" + config_hash,
              "RepoTags": [f"copilot-insights/{component}:{publisher.VERSION}"],
              "Layers": ["blobs/sha256/" + layer_hash]}]
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, data in {"manifest.json": json.dumps(saved).encode(),
                           "blobs/sha256/" + config_hash: config,
                           "blobs/sha256/" + manifest_hash: manifest,
                           "blobs/sha256/" + layer_hash: layer}.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    data = stream.getvalue()
    return data, {"ref": f"copilot-insights/{component}:{publisher.VERSION}", "file": f"images/{component}.tar",
                  "sha256": digest(data), "config_digest": "sha256:" + config_hash,
                  "id": "sha256:" + manifest_hash, "platform": "linux/amd64",
                  "public_source_tree_sha256": publisher.PUBLIC_TREE}, config_hash


@pytest.fixture
def package(tmp_path, monkeypatch):
    def create(mutate=lambda manifest: None, platform="amd64", extra=None):
        blobs = {}
        entries = {}
        configs = {}
        for component in publisher.CONFIGS:
            blobs[component], entries[component], configs[component] = image(component, platform)
        monkeypatch.setattr(publisher, "CONFIGS", configs)
        manifest = {"version": publisher.VERSION, "commit": publisher.SOURCE_COMMIT,
                    "edition": "public_preview_candidate", "prerelease": True,
                    "stable": False, "source_dirty": False,
                    "source_distribution": {"tree_sha256": publisher.PUBLIC_TREE}, "images": entries}
        mutate(manifest)
        path = tmp_path / "package.zip"
        root = f"CopilotInsights-{publisher.VERSION}/"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(root + "release.json", json.dumps(manifest))
            for component, blob in blobs.items():
                archive.writestr(root + f"images/{component}.tar", blob)
            if extra:
                archive.writestr(extra, "unsafe")
        monkeypatch.setattr(publisher, "ZIP_SHA256", publisher.sha256(path))
        target = tmp_path / "extracted"
        target.mkdir(exist_ok=True)
        return path, target
    return create


def test_accepted_package_validates_every_image(package):
    images = publisher.validate_package(*package())
    assert set(images) == set(publisher.CONFIGS)
    assert all(value["config"] == "sha256:" + publisher.CONFIGS[key] for key, value in images.items())


def test_corrupt_zip_stops_before_extract(package):
    path, destination = package()
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="ZIP checksum"):
        publisher.validate_package(path, destination)
    assert not list(destination.iterdir())


@pytest.mark.parametrize("mutate", [
    lambda m: m.update(version="0.1.1"),
    lambda m: m.update(commit="private"),
    lambda m: m.update(edition="private"),
    lambda m: m.update(stable=True),
    lambda m: m.update(source_dirty=True),
    lambda m: m["source_distribution"].update(tree_sha256="private"),
    lambda m: m["images"].pop("worker"),
    lambda m: m["images"]["api"].update(public_source_tree_sha256="private"),
    lambda m: m["images"]["api"].update(ref="other/api:latest"),
    lambda m: m["images"]["api"].update(file="../api.tar"),
    lambda m: m["images"]["api"].update(platform="linux/arm64"),
    lambda m: m["images"]["api"].update(sha256="0" * 64),
    lambda m: m["images"]["api"].update(config_digest="sha256:" + "0" * 64),
    lambda m: m["images"]["api"].update(id="sha256:" + "0" * 64),
])
def test_manifest_mismatch_refuses_package(package, mutate):
    with pytest.raises((ValueError, KeyError)):
        publisher.validate_package(*package(mutate))


def test_config_platform_checked_not_only_manifest(package):
    with pytest.raises(ValueError, match="linux/amd64"):
        publisher.validate_package(*package(platform="arm64"))


@pytest.mark.parametrize("name", ["../escape", "/absolute", "a/../../escape", "a\\escape"])
def test_unsafe_zip_members_refused(package, name):
    with pytest.raises(ValueError, match="ZIP paths"):
        publisher.validate_package(*package(extra=name))


def test_existing_version_must_match_config_and_layers():
    expected = {"config": "sha256:approved", "layers": ["sha256:layer"],
                "manifest": "sha256:remote"}
    publisher.check_remote(None, expected)
    publisher.check_remote(({"config": {"digest": expected["config"]},
                             "layers": [{"digest": "sha256:layer"}]}, "sha256:remote"), expected)
    with pytest.raises(ValueError, match="refusing replacement"):
        publisher.check_remote(({"config": {"digest": "sha256:different"}, "layers": []}, "x"), expected)


def test_existing_manifest_must_match_even_with_accepted_config_and_layers():
    expected = {"config": "sha256:approved", "layers": ["sha256:layer"],
                "manifest": "sha256:accepted"}
    different_manifest = {"config": {"digest": expected["config"]},
                          "layers": [{"digest": "sha256:layer", "mediaType": "wrong"}]}
    with pytest.raises(ValueError, match="refusing replacement"):
        publisher.check_remote((different_manifest, "sha256:different"), expected)


def test_workflow_guard_precedes_credentials_or_network(monkeypatch, tmp_path):
    monkeypatch.delenv("GITHUB_SERVER_URL", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    with pytest.raises(ValueError, match="manual GitHub"):
        publisher.publish({})


def test_all_destination_checks_precede_upload(monkeypatch, tmp_path):
    monkeypatch.setattr(publisher, "require_workflow", lambda: None)
    monkeypatch.setenv("GH_TOKEN", "offline-standin")
    monkeypatch.setenv("GITHUB_ACTOR", "offline")
    monkeypatch.setattr(publisher, "registry_token", lambda *args: "offline-standin")
    monkeypatch.setattr(publisher, "remote_manifest", lambda *args: ({"config": {"digest": "wrong"}}, "x"))
    monkeypatch.setattr(publisher, "push_image", lambda *a: pytest.fail("No upload may run"))
    with pytest.raises(ValueError, match="refusing replacement"):
        publisher.publish({"api": {"config": "approved", "layers": [], "manifest": "accepted"}})


def test_workflow_is_manual_github_only_with_job_scoped_package_write():
    text = (Path(__file__).resolve().parents[1] / ".github/workflows/publish-ghcr.yml").read_text()
    assert "  workflow_dispatch:" in text
    assert "  push:" not in text and "pull_request" not in text and "  release:" not in text
    assert "github.server_url == 'https://github.com'" in text
    assert "github.repository == 'loryanstrant/MicrosoftCopilot-Insights'" in text
    assert "github.ref == 'refs/heads/main'" in text
    assert text.count("packages: write") == 1
    assert "REGISTRY_TOKEN" not in text and "github.token" in text
    assert "persist-credentials: false" in text


def test_successful_publication_checks_all_targets_then_uploads(monkeypatch):
    monkeypatch.setattr(publisher, "require_workflow", lambda: None)
    monkeypatch.setenv("GH_TOKEN", "offline-standin")
    monkeypatch.setenv("GITHUB_ACTOR", "offline")
    monkeypatch.setattr(publisher, "registry_token", lambda *args: "offline-standin")
    expected = {"config": "sha256:accepted", "layers": ["sha256:layer"],
                "manifest": "sha256:remote"}
    state = {}
    events = []
    def remote(component, token):
        events.append(("lookup", component))
        return state.get(component)
    def upload(component, image, token):
        events.append(("upload", component))
        state[component] = ({"config": {"digest": image["config"]},
                             "layers": [{"digest": d} for d in image["layers"]]}, "sha256:remote")
    monkeypatch.setattr(publisher, "remote_manifest", remote)
    monkeypatch.setattr(publisher, "push_image", upload)
    receipt = publisher.publish({"api": expected, "worker": expected})
    assert events[:2] == [("lookup", "api"), ("lookup", "worker")]
    assert set(receipt["images"]) == {"api", "worker"}
    assert receipt["public_visibility_verified"] is False
    events.clear()
    publisher.publish({"api": expected, "worker": expected})
    assert not any(event[0] == "upload" for event in events)


def test_exact_oci_blobs_and_manifest_are_uploaded(package, monkeypatch):
    from urllib.error import HTTPError
    from urllib.parse import parse_qs, urlsplit
    images = publisher.validate_package(*package())
    uploads = []
    class Response(io.BytesIO):
        def __init__(self, status, headers):
            super().__init__(b"")
            self.status = status
            self.headers = headers
    def request(url, token, *, method, data=None, content_type="application/octet-stream"):
        if method == "HEAD":
            raise HTTPError(url, 404, "not found", {}, None)
        if method == "POST":
            return Response(202, {"Location": "/v2/loryanstrant/microsoftcopilot-insights/api/blobs/uploads/id?state=kept"})
        assert method == "PUT"
        uploads.append((url, data))
        if "/manifests/" in url:
            assert content_type == "application/vnd.oci.image.manifest.v1+json"
            return Response(201, {"Docker-Content-Digest": "sha256:" + digest(data)})
        query = parse_qs(urlsplit(url).query)
        assert query["state"] == ["kept"]
        assert query["digest"] == ["sha256:" + digest(data)]
        return Response(201, {"Docker-Content-Digest": query["digest"][0]})
    monkeypatch.setattr(publisher, "registry_request", request)
    publisher.push_image("api", images["api"], "offline-standin")
    assert len(uploads) == 3  # config, layer, then original manifest
    assert uploads[-1][1] == images["api"]["manifest_bytes"]


@pytest.mark.parametrize("url", ["http://ghcr.io/v2/x", "https://external.example/v2/x", "https://ghcr.io/other"])
def test_registry_credentials_cannot_follow_untrusted_upload_locations(url):
    with pytest.raises(ValueError, match="credential redirect"):
        publisher.registry_request(url, "offline-standin", method="PUT", data=b"")


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("location", ["https://external.example/receive",
                                     "http://ghcr.io/v2/receive",
                                     "https://ghcr.io/v2/other"])
@pytest.mark.parametrize("operation", ["token", "manifest", "HEAD", "POST", "PUT"])
def test_authenticated_requests_refuse_redirects(monkeypatch, status, location, operation):
    requests = []

    class Transport(urllib.request.HTTPSHandler, urllib.request.HTTPHandler):
        def https_open(self, request):
            requests.append(request)
            headers = Message()
            headers["Location"] = location
            response = urllib.response.addinfourl(io.BytesIO(b""), headers,
                                                  request.full_url, status)
            response.msg = "offline redirect"
            return response

        http_open = https_open

    build_opener = urllib.request.build_opener

    def offline_opener(*handlers):
        return build_opener(Transport(), *handlers)

    monkeypatch.setattr(urllib.request, "build_opener", offline_opener)
    monkeypatch.setattr(urllib.request, "urlopen", offline_opener().open)
    with pytest.raises(ValueError, match="authenticated registry redirect"):
        if operation == "token":
            publisher.registry_token("api", "offline-standin", "offline")
        elif operation == "manifest":
            publisher.remote_manifest("api", "offline-standin")
        else:
            publisher.registry_request("https://ghcr.io/v2/test/blobs/sha256:fake",
                                       "offline-standin", method=operation,
                                       data=b"offline bytes" if operation != "HEAD" else None)
    assert len(requests) == 1
    assert requests[0].get_header("Authorization")
    assert requests[0].host == "ghcr.io"


@pytest.mark.parametrize("status", [200, 404])
@pytest.mark.parametrize("operation", ["token", "manifest", "HEAD", "POST", "PUT"])
def test_authenticated_direct_requests_keep_success_and_not_found(monkeypatch, status, operation):
    from urllib.error import HTTPError

    body = json.dumps({"token": "offline-result", "config": {"digest": "sha256:accepted"}}).encode()
    requests = []

    class Transport(urllib.request.HTTPSHandler):
        def https_open(self, request):
            requests.append(request)
            headers = Message()
            headers["Docker-Content-Digest"] = "sha256:" + digest(body)
            response = urllib.response.addinfourl(io.BytesIO(body), headers,
                                                  request.full_url, status)
            response.msg = "offline response"
            return response

    build_opener = urllib.request.build_opener
    monkeypatch.setattr(urllib.request, "build_opener",
                        lambda *handlers: build_opener(Transport(), *handlers))
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: pytest.fail("Unsafe opener used"))

    def request():
        if operation == "token":
            return publisher.registry_token("api", "offline-standin", "offline")
        if operation == "manifest":
            return publisher.remote_manifest("api", "offline-standin")
        with publisher.registry_request("https://ghcr.io/v2/test/blobs/sha256:fake",
                                        "offline-standin", method=operation,
                                        data=b"offline bytes" if operation != "HEAD" else None) as response:
            return response.read()

    if status == 404 and operation != "manifest":
        with pytest.raises(HTTPError) as error:
            request()
        assert error.value.code == 404
    else:
        result = request()
        if status == 404:
            assert result is None
        elif operation == "token":
            assert result == "offline-result"
        elif operation == "manifest":
            assert result == (json.loads(body), "sha256:" + digest(body))
        else:
            assert result == body
    assert len(requests) == 1
    expected_method = "GET" if operation in ("token", "manifest") else operation
    assert requests[0].get_method() == expected_method
    assert requests[0].get_header("Authorization")
    if operation in ("POST", "PUT"):
        assert requests[0].data == b"offline bytes"


def test_new_accepted_package_refuses_any_retired_proxy_before_extraction(package):
    path, target = package(lambda m: m['images'].update(caddy={'file': 'images/caddy.tar'}))
    with pytest.raises(ValueError, match='Unexpected component set'):
        publisher.validate_package(path, target)
    assert not list(target.iterdir())


def test_retired_proxy_cannot_be_published_directly(monkeypatch):
    monkeypatch.setattr(publisher, 'require_workflow', lambda: None)
    monkeypatch.delenv('GH_TOKEN', raising=False)
    with pytest.raises(ValueError, match='retired or unknown'):
        publisher.publish({'caddy': {}})


def test_publisher_pins_new_preview_without_touching_historical_version():
    assert publisher.VERSION == "0.1.3"
    assert publisher.ZIP_SHA256 == "f7dfaafa5bc100a8bf626745314f646f2a851d2022fb5c02065b6849e4b1d517"
    assert publisher.SOURCE_COMMIT == "a44eee520b4aadb840d7cd8915204932bdfc5a59"
    assert publisher.PUBLIC_TREE == "1ce68d70523d03400a7f689817f547d742099efc318fe984c627b2e76388ca39"
    assert set(publisher.CONFIGS) == {"api", "worker", "postgres"}
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/publish-ghcr.yml").read_text()
    assert f"group: ghcr-accepted-preview-{publisher.VERSION}" in workflow
