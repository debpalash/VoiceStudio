#!/usr/bin/env python3
"""Submit an uploaded build to App Store review through the App Store Connect API.

Used by the iOS and Mac App Store workflows after a Stable release upload
(docs/RELEASING.md → Store uploads). It waits until Apple finishes processing the
build, reuses the editable App Store version (or creates one), writes What's New
from CHANGELOG.md, sets the app name and subtitle from store/metadata.json,
attaches the build and submits the version for review. An approved version is
released automatically.

Standard library only; the ES256 token is signed with the `openssl` CLI so the
step needs no extra packages on the runner.

Environment: ASC_KEY_ID, ASC_ISSUER_ID and ASC_KEY_PATH (the .p8 private key).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.appstoreconnect.apple.com/v1"
ROOT = Path(__file__).resolve().parents[1]
# Versions App Store Connect still lets us edit and (re)submit.
EDITABLE_STATES = {"PREPARE_FOR_SUBMISSION", "DEVELOPER_REJECTED", "REJECTED", "METADATA_REJECTED", "INVALID_BINARY"}
WHATS_NEW_LIMIT = 4000
METADATA = ROOT / "store" / "metadata.json"


def listing_names(metadata: Path = METADATA) -> dict:
    """The App Store name and subtitle, shared by the iPhone and Mac apps."""
    listing = json.loads(metadata.read_text(encoding="utf-8"))["listing"]
    return {"name": listing["title"], "subtitle": listing["subtitle"]}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _der_to_raw(der: bytes, size: int = 32) -> bytes:
    """Convert an ASN.1 DER ECDSA signature (openssl output) to JOSE r||s."""
    if der[0] != 0x30:
        raise ValueError("not a DER ECDSA signature")
    index = 2 if der[1] < 0x80 else 2 + (der[1] & 0x7F)
    parts = []
    for _ in range(2):
        if der[index] != 0x02:
            raise ValueError("malformed DER integer")
        length = der[index + 1]
        value = der[index + 2:index + 2 + length].lstrip(b"\x00")
        if len(value) > size:
            raise ValueError("ECDSA integer too long")
        parts.append(value.rjust(size, b"\x00"))
        index += 2 + length
    return parts[0] + parts[1]


def make_token(key_id: str, issuer_id: str, key_path: str, now: int | None = None) -> str:
    now = int(time.time()) if now is None else now
    header = _b64url(json.dumps({"alg": "ES256", "kid": key_id, "typ": "JWT"}).encode())
    payload = _b64url(json.dumps({"iss": issuer_id, "iat": now, "exp": now + 1200, "aud": "appstoreconnect-v1"}).encode())
    signing_input = f"{header}.{payload}".encode()
    der = subprocess.run(["openssl", "dgst", "-sha256", "-sign", key_path], input=signing_input,
                         capture_output=True, check=True).stdout
    return f"{header}.{payload}.{_b64url(_der_to_raw(der))}"


def whats_new(version: str, changelog: Path = ROOT / "CHANGELOG.md") -> str:
    """Plain-text release notes: the version's Highlights, or every entry when it has none."""
    text = changelog.read_text(encoding="utf-8")
    match = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    if not match:
        return "Improvements and fixes."
    section = match.group(1)
    highlights = re.search(r"^\*\*Highlights\*\*\s*\n(.*?)(?=^\s*$\n(?!- )|^###|\Z)", section, re.M | re.S)
    lines = [line for line in (highlights.group(1) if highlights else section).splitlines() if line.lstrip().startswith(("- ", "* "))]
    cleaned = []
    for line in lines:
        line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line.strip()[2:])  # links → text
        line = re.sub(r"\s*\(#\d+(?:,\s*#\d+)*\)", "", line)  # PR refs
        line = re.sub(r"\s*— thanks [^.!]*!", "", line)
        line = line.replace("**", "").replace("`", "").strip()
        if line:
            cleaned.append(f"• {line}")
    notes = "\n".join(cleaned) or "Improvements and fixes."
    return notes if len(notes) <= WHATS_NEW_LIMIT else notes[:WHATS_NEW_LIMIT - 1].rsplit("\n", 1)[0]


def marketing_version(tag_or_version: str) -> str:
    """App Store Connect accepts only X.Y.Z; a beta uploads under its X.Y.Z."""
    match = re.fullmatch(r"v?(\d+\.\d+\.\d+)(?:-beta\.\d+)?", tag_or_version)
    if not match:
        raise ValueError(f"Not a release version: {tag_or_version}")
    return match.group(1)


class AppStoreConnect:
    def __init__(self, token_factory, opener=urllib.request.urlopen):
        self._token = token_factory
        self._open = opener

    def request(self, method: str, path: str, body: dict | None = None) -> dict:
        url = path if path.startswith("http") else API + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self._token()}", "Content-Type": "application/json"})
        try:
            with self._open(req) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:1500]
            raise RuntimeError(f"{method} {path} → HTTP {error.code}: {detail}") from None
        return json.loads(raw) if raw else {}


def submit(api: AppStoreConnect, *, bundle_id: str, platform: str, version: str, build_number: str,
           notes: str, names: dict | None = None, wait_seconds: int = 18000, poll_seconds: int = 60, sleep=time.sleep, log=print) -> str:
    apps = api.request("GET", f"/apps?filter[bundleId]={bundle_id}")["data"]
    if not apps:
        raise RuntimeError(f"No App Store Connect app for {bundle_id}")
    app_id = apps[0]["id"]
    names = listing_names() if names is None else names

    def submittable_versions() -> list[dict]:
        """Every version of this app, or an error when one of them stops a new submission."""
        found = api.request("GET", f"/apps/{app_id}/appStoreVersions?filter[platform]={platform}&limit=50")["data"]
        for existing in found:
            state = existing["attributes"]["appStoreState"]
            if existing["attributes"]["versionString"] == version and state not in EDITABLE_STATES:
                raise RuntimeError(f"{platform} version {version} is already {state}; nothing to submit")
            if state in {"WAITING_FOR_REVIEW", "IN_REVIEW", "PENDING_DEVELOPER_RELEASE"}:
                raise RuntimeError(f"{platform} version {existing['attributes']['versionString']} is {state}; "
                                   "resolve it in App Store Connect before submitting another")
        return found

    # A version already in review blocks this one: say so now, not after the wait.
    submittable_versions()

    # 1. Wait for Apple to finish processing the uploaded build.
    deadline = time.monotonic() + wait_seconds
    while True:
        builds = api.request("GET", f"/builds?filter[app]={app_id}&filter[version]={build_number}"
                                    f"&filter[preReleaseVersion.platform]={platform}&limit=1")["data"]
        state = builds[0]["attributes"]["processingState"] if builds else "NOT_FOUND"
        log(f"Build {build_number}: {state}")
        if state == "VALID":
            build = builds[0]
            break
        if state in {"INVALID", "FAILED"}:
            raise RuntimeError(f"Apple rejected build {build_number} during processing ({state})")
        if time.monotonic() > deadline:
            raise RuntimeError(f"Build {build_number} was still {state} after {wait_seconds // 60} minutes")
        sleep(poll_seconds)

    # 2. Export compliance: VoiceStudio uses only exempt (HTTPS/OS) encryption.
    if build["attributes"].get("usesNonExemptEncryption") is None:
        api.request("PATCH", f"/builds/{build['id']}", {"data": {"type": "builds", "id": build["id"],
                    "attributes": {"usesNonExemptEncryption": False}}})

    # 3. Reuse the editable version or create one. Checked again: the wait can take hours.
    versions = submittable_versions()
    editable = next((v for v in versions if v["attributes"]["appStoreState"] in EDITABLE_STATES), None)
    released_before = any(v["attributes"]["appStoreState"] in {"READY_FOR_SALE", "REPLACED_WITH_NEW_VERSION"} for v in versions)
    if editable:
        version_id = editable["id"]
        # A reused draft may be set to manual release; releases always go out once approved.
        api.request("PATCH", f"/appStoreVersions/{version_id}", {"data": {"type": "appStoreVersions",
                    "id": version_id, "attributes": {"versionString": version, "releaseType": "AFTER_APPROVAL"}}})
    else:
        version_id = api.request("POST", "/appStoreVersions", {"data": {"type": "appStoreVersions",
            "attributes": {"platform": platform, "versionString": version, "releaseType": "AFTER_APPROVAL"},
            "relationships": {"app": {"data": {"type": "apps", "id": app_id}}}}})["data"]["id"]

    # 4. What's New exists only for updates; the first version must leave it empty.
    if released_before:
        for loc in api.request("GET", f"/appStoreVersions/{version_id}/appStoreVersionLocalizations")["data"]:
            api.request("PATCH", f"/appStoreVersionLocalizations/{loc['id']}", {"data": {
                "type": "appStoreVersionLocalizations", "id": loc["id"], "attributes": {"whatsNew": notes}}})

    # 5. Name and subtitle live on the app info, editable only alongside a new version.
    for info in api.request("GET", f"/apps/{app_id}/appInfos")["data"]:
        # The API reports `state` (current) or `appStoreState` (older responses).
        if not {info["attributes"].get("state"), info["attributes"].get("appStoreState")} & EDITABLE_STATES:
            continue
        for loc in api.request("GET", f"/appInfos/{info['id']}/appInfoLocalizations")["data"]:
            if loc["attributes"].get("locale") == "en-US":
                api.request("PATCH", f"/appInfoLocalizations/{loc['id']}", {"data": {
                    "type": "appInfoLocalizations", "id": loc["id"], "attributes": names}})

    # 6. Attach the build and submit the version for review.
    api.request("PATCH", f"/appStoreVersions/{version_id}/relationships/build",
                {"data": {"type": "builds", "id": build["id"]}})
    submissions = f"/reviewSubmissions?filter[app]={app_id}&filter[platform]={platform}"

    def version_item(submission_id: str) -> dict | None:
        items = api.request("GET", f"/reviewSubmissions/{submission_id}/items?include=appStoreVersion")["data"]
        return next((item for item in items
                     if (item.get("relationships", {}).get("appStoreVersion", {}).get("data") or {}).get("id")
                     == version_id), None)

    # A rejected submission keeps the version: Apple refuses to add it to any other
    # submission, so resubmit that one with the item marked resolved.
    for rejected in api.request("GET", f"{submissions}&filter[state]=UNRESOLVED_ISSUES&limit=10")["data"]:
        item = version_item(rejected["id"])
        if item:
            api.request("PATCH", f"/reviewSubmissionItems/{item['id']}", {"data": {
                "type": "reviewSubmissionItems", "id": item["id"], "attributes": {"resolved": True}}})
            api.request("PATCH", f"/reviewSubmissions/{rejected['id']}", {"data": {"type": "reviewSubmissions",
                        "id": rejected["id"], "attributes": {"submitted": True}}})
            log(f"Resubmitted {platform} {version} (build {build_number}) to App Store review")
            return rejected["id"]
    open_submissions = api.request("GET", f"{submissions}&filter[state]=READY_FOR_REVIEW&limit=1")["data"]
    if open_submissions:
        submission_id = open_submissions[0]["id"]
    else:
        submission_id = api.request("POST", "/reviewSubmissions", {"data": {"type": "reviewSubmissions",
            "attributes": {"platform": platform},
            "relationships": {"app": {"data": {"type": "apps", "id": app_id}}}}})["data"]["id"]
    # A reused submission may already hold other items (an in-app event, a product page).
    if version_item(submission_id) is None:
        api.request("POST", "/reviewSubmissionItems", {"data": {"type": "reviewSubmissionItems", "relationships": {
            "reviewSubmission": {"data": {"type": "reviewSubmissions", "id": submission_id}},
            "appStoreVersion": {"data": {"type": "appStoreVersions", "id": version_id}}}}})
    api.request("PATCH", f"/reviewSubmissions/{submission_id}", {"data": {"type": "reviewSubmissions",
                "id": submission_id, "attributes": {"submitted": True}}})
    log(f"Submitted {platform} {version} (build {build_number}) for App Store review")
    return submission_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bundle-id", required=True)
    parser.add_argument("--platform", required=True, choices=["IOS", "MAC_OS"])
    parser.add_argument("--version", required=True, help="Release tag or X.Y.Z")
    parser.add_argument("--build-number", required=True)
    parser.add_argument("--wait-minutes", type=int, default=300)
    args = parser.parse_args(argv)
    for name in ("ASC_KEY_ID", "ASC_ISSUER_ID", "ASC_KEY_PATH"):
        if not os.environ.get(name):
            print(f"::error::Missing {name}", file=sys.stderr)
            return 1
    version = marketing_version(args.version)
    api = AppStoreConnect(lambda: make_token(os.environ["ASC_KEY_ID"], os.environ["ASC_ISSUER_ID"], os.environ["ASC_KEY_PATH"]))
    submit(api, bundle_id=args.bundle_id, platform=args.platform, version=version,
           build_number=args.build_number, notes=whats_new(version), wait_seconds=args.wait_minutes * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
