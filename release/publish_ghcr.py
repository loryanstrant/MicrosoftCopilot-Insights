"""Publish only the accepted proxy-free 0.1.4 image bytes; never rebuild or publish a proxy.

Version tags are never replaced. `latest` is the one tag that moves: it follows the
newest published release of the API and worker.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

REPOSITORY = "loryanstrant/MicrosoftCopilot-Insights"
VERSION = "0.1.4"
ZIP_NAME = f"CopilotInsights-{VERSION}.zip"
ZIP_SHA256 = "6b2c0f442880d69006e975b8e7cbd55229c2714dc2e88a3fbf16f7e00a7f1c14"
SOURCE_COMMIT = "950b807c9022ac1e2af3fc94c60ad73177a9caf6"
PUBLIC_TREE = "9c0ee67d3e007957433681894a6ff1a4a7895a801a3debee59169f73a33f4863"
CONFIGS = {
    "api": "ae5c15c2d0ecaadd662b584c4ae4003b93f664de1f8fbc0f02a956c11a2d801e",
    "worker": "b368b929ede4bc18e7d616d1faddb64d188cd0629d23971ed37d124967a6a879",
    "postgres": "efe634bb694ae8c290c4a1a6c5dde7dea95ea8279b1a000622f71b733bf518ac",
}
# PostgreSQL has no moving tag: a later major version cannot open an older data directory.
LATEST = "latest"
LATEST_COMPONENTS = ("api", "worker")
ACCEPT = ", ".join(("application/vnd.oci.image.manifest.v1+json",
                    "application/vnd.docker.distribution.manifest.v2+json"))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_name(name: str) -> bool:
    path = PurePosixPath(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and "\\" not in name


def inspect_archive(path: Path, component: str, entry: dict) -> dict:
    require(sha256(path) == entry["sha256"], f"{component}: archive checksum mismatch")
    with tarfile.open(path) as archive:
        members = archive.getmembers()
        require(len({m.name for m in members}) == len(members), "Duplicate tar paths")
        require(all(safe_name(m.name) and (m.isfile() or m.isdir()) for m in members),
                "Unsafe tar member")
        saved = json.load(archive.extractfile("manifest.json"))
        require(len(saved) == 1, "Expected one image per archive")
        image = saved[0]
        require(image["RepoTags"] == [entry["ref"]], "Unexpected saved image tag")
        config_bytes = archive.extractfile(image["Config"]).read()
        config_digest = "sha256:" + hashlib.sha256(config_bytes).hexdigest()
        require(config_digest == entry["config_digest"] == "sha256:" + CONFIGS[component],
                "Image config identity mismatch")
        config = json.loads(config_bytes)
        require((config["os"], config["architecture"]) == ("linux", "amd64"),
                "Only linux/amd64 is qualified")
        manifest_digest = entry["id"]
        manifest_bytes = archive.extractfile("blobs/sha256/" + manifest_digest.removeprefix("sha256:")).read()
        require("sha256:" + hashlib.sha256(manifest_bytes).hexdigest() == manifest_digest,
                "Image manifest identity mismatch")
        manifest = json.loads(manifest_bytes)
        require(manifest["config"]["digest"] == config_digest, "Manifest config mismatch")
        require(["blobs/sha256/" + layer["digest"].removeprefix("sha256:")
                 for layer in manifest["layers"]] == image["Layers"], "Layer manifest mismatch")
        return {"config": config_digest, "layers": [v["digest"] for v in manifest["layers"]],
                "diff_ids": config["rootfs"]["diff_ids"], "manifest": manifest_digest,
                "manifest_bytes": manifest_bytes}


def validate_package(package: Path, destination: Path) -> dict:
    require(sha256(package) == ZIP_SHA256, "Accepted ZIP checksum mismatch")
    with zipfile.ZipFile(package) as archive:
        names = archive.namelist()
        require(len(set(names)) == len(names) and all(safe_name(n) for n in names),
                "Unsafe or duplicate ZIP paths")
        root = f"CopilotInsights-{VERSION}/"
        manifest = json.loads(archive.read(root + "release.json"))
        require(manifest["version"] == VERSION and manifest["commit"] == SOURCE_COMMIT,
                "Unapproved release identity")
        require(manifest["edition"] == "public_preview_candidate" and manifest["prerelease"] is True
                and manifest["stable"] is False and manifest["source_dirty"] is False,
                "Only the accepted clean public preview can be published")
        require(manifest["source_distribution"]["tree_sha256"] == PUBLIC_TREE,
                "Public source identity mismatch")
        require(set(manifest["images"]) == set(CONFIGS),
                "Unexpected component set")
        result = {}
        for component in CONFIGS:
            entry = manifest["images"][component]
            require(entry["ref"] == f"copilot-insights/{component}:{VERSION}", "Unexpected image ref")
            require(entry["file"] == f"images/{component}.tar", "Unexpected archive path")
            require(entry["platform"] == "linux/amd64", "Unexpected platform")
            if component in ("api", "worker"):
                require(entry["public_source_tree_sha256"] == PUBLIC_TREE,
                        "Application was not built from accepted public source")
            target = destination / f"{component}.tar"
            with archive.open(root + entry["file"]) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            result[component] = {"archive": target, "ref": entry["ref"],
                                 **inspect_archive(target, component, entry)}
        return result


class RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Refusing authenticated registry redirect")


def authenticated_open(request: urllib.request.Request, *, timeout: int):
    # Check redirects in the transport, before Authorization can be forwarded.
    return urllib.request.build_opener(RefuseRedirects()).open(request, timeout=timeout)


def registry_token(component: str, credential: str, actor: str) -> str:
    scope = f"repository:loryanstrant/microsoftcopilot-insights/{component}:pull,push"
    query = urllib.parse.urlencode({"service": "ghcr.io", "scope": scope})
    basic = base64.b64encode(f"{actor}:{credential}".encode()).decode()
    request = urllib.request.Request("https://ghcr.io/token?" + query,
                                     headers={"Authorization": "Basic " + basic})
    with authenticated_open(request, timeout=60) as response:
        return json.load(response)["token"]


def remote_manifest(component: str, token: str, tag: str = VERSION) -> tuple[dict, str] | None:
    url = f"https://ghcr.io/v2/loryanstrant/microsoftcopilot-insights/{component}/manifests/{tag}"
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "Accept": ACCEPT})
    try:
        with authenticated_open(request, timeout=60) as response:
            raw = response.read()
            digest = "sha256:" + hashlib.sha256(raw).hexdigest()
            require(response.headers.get("Docker-Content-Digest") == digest, "Registry digest mismatch")
            return json.loads(raw), digest
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def check_remote(remote: tuple[dict, str] | None, expected: dict) -> None:
    if remote is not None:
        manifest, digest = remote
        require(digest == expected["manifest"]
                and manifest.get("config", {}).get("digest") == expected["config"]
                and [v["digest"] for v in manifest.get("layers", [])] == expected["layers"],
                "Existing version tag has different image content; refusing replacement")


def require_newest(component: str, token: str) -> None:
    """Stop a re-run of an older publication from moving `latest` backwards."""
    url = f"https://ghcr.io/v2/loryanstrant/microsoftcopilot-insights/{component}/tags/list?n=1000"
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with authenticated_open(request, timeout=60) as response:
            require(response.headers.get("Link") is None, "Registry tag list is incomplete")
            tags = json.load(response)["tags"] or []
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return
        raise
    versions = [tuple(map(int, tag.split("."))) for tag in tags if re.fullmatch(r"\d+\.\d+\.\d+", tag)]
    require(max(versions, default=(0,)) <= tuple(map(int, VERSION.split("."))),
            "A newer version is already published; refusing to move latest backwards")


def require_workflow() -> None:
    expected = {"GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": REPOSITORY,
                "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "workflow_dispatch"}
    require(all(os.environ.get(k) == v for k, v in expected.items()), "Not the approved manual GitHub workflow")


def registry_request(url: str, token: str, *, method: str, data: bytes | None = None,
                     content_type: str = "application/octet-stream"):
    parsed = urllib.parse.urlsplit(url)
    require(parsed.scheme == "https" and parsed.netloc == "ghcr.io"
            and parsed.path.startswith("/v2/"), "Refusing registry credential redirect")
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Authorization": "Bearer " + token,
                                              "Content-Type": content_type})
    return authenticated_open(request, timeout=120)


def push_image(component: str, image: dict, token: str) -> None:
    base = f"https://ghcr.io/v2/loryanstrant/microsoftcopilot-insights/{component}"
    with tarfile.open(image["archive"]) as archive:
        # Copy compressed OCI blobs unchanged; Docker load/push can recompress layers.
        for digest in dict.fromkeys([image["config"], *image["layers"]]):
            try:
                with registry_request(base + "/blobs/" + digest, token, method="HEAD") as response:
                    require(response.status == 200, "Unexpected blob lookup status")
                continue
            except urllib.error.HTTPError as error:
                if error.code != 404:
                    raise
            data = archive.extractfile("blobs/sha256/" + digest.removeprefix("sha256:")).read()
            require("sha256:" + hashlib.sha256(data).hexdigest() == digest, "OCI blob checksum mismatch")
            with registry_request(base + "/blobs/uploads/", token, method="POST", data=b"") as response:
                require(response.status == 202, "Registry refused upload initialisation")
                location = urllib.parse.urljoin(base + "/", response.headers["Location"])
            parsed = urllib.parse.urlsplit(location)
            query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            query.append(("digest", digest))
            location = urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(query)))
            with registry_request(location, token, method="PUT", data=data) as response:
                require(response.status == 201 and response.headers.get("Docker-Content-Digest") == digest,
                        "Registry blob upload identity mismatch")
    put_manifest(component, image, token, VERSION)


def put_manifest(component: str, image: dict, token: str, tag: str) -> None:
    url = f"https://ghcr.io/v2/loryanstrant/microsoftcopilot-insights/{component}/manifests/{tag}"
    content_type = json.loads(image["manifest_bytes"])["mediaType"]
    with registry_request(url, token, method="PUT",
                          data=image["manifest_bytes"], content_type=content_type) as response:
        require(response.status == 201 and response.headers.get("Docker-Content-Digest") == image["manifest"],
                "Registry manifest upload identity mismatch")


def publish(images: dict) -> dict:
    require_workflow()
    require(set(images) <= set(CONFIGS), "Refusing publication of a retired or unknown component")
    credential = os.environ["GH_TOKEN"]
    actor = os.environ["GITHUB_ACTOR"]
    # Check every destination before pushing any image. Any non-404 error stops publication.
    tokens = {c: registry_token(c, credential, actor) for c in images}
    existing = {c: remote_manifest(c, tokens[c]) for c in images}
    for component, image in images.items():
        check_remote(existing[component], image)
    moving = [c for c in images if c in LATEST_COMPONENTS]
    for component in moving:
        require_newest(component, tokens[component])
    receipt = {"version": VERSION, "zip_sha256": ZIP_SHA256, "platform": "linux/amd64",
               "public_visibility_verified": False, "images": {}}
    for component, image in images.items():
        target = f"ghcr.io/loryanstrant/microsoftcopilot-insights/{component}:{VERSION}"
        if existing[component] is None:
            push_image(component, image, tokens[component])
        remote = remote_manifest(component, tokens[component])
        require(remote is not None, "Pushed image is absent")
        check_remote(remote, image)
        receipt["images"][component] = {"ref": target, "digest": remote[1], "config_digest": image["config"]}
    # Only after every version tag is verified, so `latest` never names a partial release.
    for component in moving:
        image = images[component]
        current = remote_manifest(component, tokens[component], LATEST)
        if current is None or current[1] != image["manifest"]:
            put_manifest(component, image, tokens[component], LATEST)
            current = remote_manifest(component, tokens[component], LATEST)
        require(current is not None and current[1] == image["manifest"],
                "The latest tag does not match the accepted image")
        receipt["images"][component]["latest_ref"] = (
            f"ghcr.io/loryanstrant/microsoftcopilot-insights/{component}:{LATEST}")
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, help="Use a local accepted ZIP instead of downloading it")
    parser.add_argument("--check-only", action="store_true", help="Validate without registry or Docker access")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix=".ghcr-publication-", dir=Path.cwd()) as folder:
        scratch = Path(folder)
        package = args.zip
        if package is None:
            package = scratch / ZIP_NAME
            url = f"https://github.com/{REPOSITORY}/releases/download/v{VERSION}/{ZIP_NAME}"
            with urllib.request.urlopen(url, timeout=120) as source, package.open("xb") as output:
                shutil.copyfileobj(source, output)
        images = validate_package(package, scratch)
        print("All three accepted proxy-free images validated; no image rebuild performed.")
        if args.check_only:
            return
        receipt = publish(images)
        Path("ghcr-publication.json").write_text(json.dumps(receipt, indent=2) + "\n")
        lines = ["## Preview images published", "", "Package visibility still requires a separate public-access check.", ""]
        lines += [f"- `{v['ref']}`: `{v['digest']}`" + (" (also `latest`)" if "latest_ref" in v else "")
                  for v in receipt["images"].values()]
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a") as output:
                output.write("\n".join(lines) + "\n")
        print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
