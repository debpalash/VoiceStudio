"""scripts/app_store_submit.py: token, release notes and the review-submission flow."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import jwt
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("app_store_submit", ROOT / "scripts/app_store_submit.py")
submit_mod = importlib.util.module_from_spec(spec)
sys.modules["app_store_submit"] = submit_mod
spec.loader.exec_module(submit_mod)


def test_token_is_a_valid_es256_app_store_connect_jwt(tmp_path):
    key = tmp_path / "AuthKey.p8"
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(tmp_path / "ec.pem")], check=True)
    subprocess.run(["openssl", "pkcs8", "-topk8", "-nocrypt", "-in", str(tmp_path / "ec.pem"), "-out", str(key)], check=True)
    public = subprocess.run(["openssl", "ec", "-in", str(key), "-pubout"], capture_output=True, check=True).stdout
    for _ in range(20):  # DER signatures vary in length; every one must convert
        token = submit_mod.make_token("KEY123", "issuer-uuid", str(key))
        claims = jwt.decode(token, public, algorithms=["ES256"], audience="appstoreconnect-v1")
        assert claims["iss"] == "issuer-uuid" and claims["exp"] - claims["iat"] == 1200
        assert jwt.get_unverified_header(token)["kid"] == "KEY123"


def test_marketing_version_accepts_tags_and_strips_betas():
    assert submit_mod.marketing_version("v0.6.1") == "0.6.1"
    assert submit_mod.marketing_version("0.6.1-beta.2") == "0.6.1"
    with pytest.raises(ValueError):
        submit_mod.marketing_version("v0.6.1-rc.1")


def test_whats_new_uses_the_versions_highlights_as_plain_text(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n## [Unreleased]\n\n## [1.2.0] — 2026-12-11\n\nIntro prose.\n\n**Highlights**\n\n"
        "- Faster **dubbing** with [Argos](https://example.com) (#12) — thanks @someone!\n"
        "- `Settings` remembers the palette\n\n### Fixed\n\n- A crash (#13)\n\n## [1.1.0] — 2026-11-01\n\n- Old\n",
        encoding="utf-8")
    assert submit_mod.whats_new("1.2.0", changelog) == "• Faster dubbing with Argos\n• Settings remembers the palette"
    assert submit_mod.whats_new("9.9.9", changelog) == "Improvements and fixes."


class FakeConnect:
    """Minimal App Store Connect: one app, one build that finishes processing on the second poll."""

    def __init__(self, versions, build_states=("PROCESSING", "VALID"), items=(), rejected=None):
        self.versions = versions
        self.items = list(items)
        self.rejected = rejected  # (submission id, its items) in UNRESOLVED_ISSUES
        self.build_states = list(build_states)
        self.calls = []

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.startswith("/apps?filter[bundleId]="):
            return {"data": [{"id": "APP"}]}
        if path.startswith("/builds?"):
            state = self.build_states.pop(0) if len(self.build_states) > 1 else self.build_states[0]
            return {"data": [{"id": "BUILD", "attributes": {"processingState": state, "usesNonExemptEncryption": None}}]}
        if path.startswith("/apps/APP/appStoreVersions"):
            return {"data": self.versions}
        if path == "/apps/APP/appInfos":
            return {"data": [{"id": "LIVE", "attributes": {"state": "READY_FOR_DISTRIBUTION"}},
                             {"id": "INFO", "attributes": {"state": "PREPARE_FOR_SUBMISSION"}}]}
        if path == "/appInfos/INFO/appInfoLocalizations":
            return {"data": [{"id": "ILOC", "attributes": {"locale": "en-US"}}]}
        if path.endswith("/appStoreVersionLocalizations"):
            return {"data": [{"id": "LOC"}]}
        if path.startswith("/reviewSubmissions?"):
            if "UNRESOLVED_ISSUES" in path and self.rejected:
                return {"data": [{"id": self.rejected[0]}]}
            return {"data": []}
        if self.rejected and path.startswith(f"/reviewSubmissions/{self.rejected[0]}/items"):
            return {"data": self.rejected[1]}
        if path == "/reviewSubmissions" and method == "POST":
            return {"data": {"id": "SUB"}}
        if path == "/appStoreVersions" and method == "POST":
            return {"data": {"id": "NEWVER"}}
        if "/items" in path:
            return {"data": self.items}
        return {}


def version(id_, string, state):
    return {"id": id_, "attributes": {"versionString": string, "appStoreState": state}}


def run(api, **kw):
    return submit_mod.submit(api, bundle_id="sh.voicestudio.mac", platform="MAC_OS", version="0.6.1",
                             build_number="12", notes="• Notes", sleep=lambda _: None, log=lambda _: None, **kw)


def test_first_submission_reuses_the_draft_version_attaches_the_build_and_submits():
    api = FakeConnect([version("V1", "0.6.0", "PREPARE_FOR_SUBMISSION")])
    assert run(api) == "SUB"
    sent = [(m, p) for m, p, _ in api.calls if m != "GET"]
    assert sent == [
        ("PATCH", "/builds/BUILD"),                          # export compliance
        ("PATCH", "/appStoreVersions/V1"),                   # 0.6.0 draft becomes 0.6.1, auto-release
        ("PATCH", "/appInfoLocalizations/ILOC"),             # name and subtitle
        ("PATCH", "/appStoreVersions/V1/relationships/build"),
        ("POST", "/reviewSubmissions"),
        ("POST", "/reviewSubmissionItems"),
        ("PATCH", "/reviewSubmissions/SUB"),
    ]
    # Never released before: no What's New, which App Store Connect refuses on a first version.
    assert not any("appStoreVersionLocalizations/" in p for _, p, _ in api.calls)
    assert api.calls[-1][2]["data"]["attributes"] == {"submitted": True}
    draft = next(b for m, p, b in api.calls if m == "PATCH" and p == "/appStoreVersions/V1")
    assert draft["data"]["attributes"] == {"versionString": "0.6.1", "releaseType": "AFTER_APPROVAL"}


def test_adds_the_version_to_a_submission_holding_only_other_items():
    other = {"id": "I1", "relationships": {"appEvent": {"data": {"type": "appEvents", "id": "E"}}}}
    api = FakeConnect([version("V1", "0.6.0", "PREPARE_FOR_SUBMISSION")], items=[other])
    run(api)
    assert any(m == "POST" and p == "/reviewSubmissionItems" for m, p, _ in api.calls)
    mine = {"id": "I2", "relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": "V1"}}}}
    api = FakeConnect([version("V1", "0.6.0", "PREPARE_FOR_SUBMISSION")], items=[mine])
    run(api)
    assert not any(p == "/reviewSubmissionItems" for _, p, _ in api.calls)


def test_sets_the_store_name_and_subtitle_on_the_editable_app_info_only():
    api = FakeConnect([version("V1", "0.6.0", "PREPARE_FOR_SUBMISSION")])
    run(api)
    names = submit_mod.listing_names()
    assert [b["data"]["attributes"] for m, p, b in api.calls if p.startswith("/appInfoLocalizations/")] == [names]
    assert not any(p.startswith("/appInfos/LIVE") for _, p, _ in api.calls)
    # App Store Connect caps both at 30 characters.
    assert names["name"] and len(names["name"]) <= 30 and names["subtitle"] and len(names["subtitle"]) <= 30


def test_resubmits_the_rejected_submission_that_still_holds_the_version():
    # v0.6.1 Mac: Apple's automated review rejected 0.6.0, whose submission kept the
    # version, so adding it to a new submission failed with ITEM_PART_OF_ANOTHER_SUBMISSION.
    mine = {"id": "I9", "relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": "V1"}}}}
    api = FakeConnect([version("V1", "0.6.0", "PREPARE_FOR_SUBMISSION")], rejected=("OLD", [mine]))
    assert run(api) == "OLD"
    sent = [(m, p, b["data"].get("attributes")) for m, p, b in api.calls if m != "GET"][-3:]
    assert sent == [
        ("PATCH", "/appStoreVersions/V1/relationships/build", None),
        ("PATCH", "/reviewSubmissionItems/I9", {"resolved": True}),
        ("PATCH", "/reviewSubmissions/OLD", {"submitted": True}),
    ]
    assert not any(p in {"/reviewSubmissions", "/reviewSubmissionItems"} for _, p, _ in api.calls)


def test_a_rejected_submission_for_other_items_is_left_alone():
    other = {"id": "I1", "relationships": {"appEvent": {"data": {"type": "appEvents", "id": "E"}}}}
    api = FakeConnect([version("V1", "0.6.0", "PREPARE_FOR_SUBMISSION")], rejected=("OLD", [other]))
    assert run(api) == "SUB"
    assert not any(p.startswith(("/reviewSubmissions/OLD", "/reviewSubmissionItems/")) and m == "PATCH"
                   for m, p, _ in api.calls)


def test_updates_create_a_version_with_whats_new_and_release_after_approval():
    api = FakeConnect([version("V1", "0.6.0", "READY_FOR_SALE")])
    run(api)
    create = next(b for m, p, b in api.calls if m == "POST" and p == "/appStoreVersions")
    assert create["data"]["attributes"] == {"platform": "MAC_OS", "versionString": "0.6.1", "releaseType": "AFTER_APPROVAL"}
    notes = next(b for m, p, b in api.calls if p == "/appStoreVersionLocalizations/LOC")
    assert notes["data"]["attributes"] == {"whatsNew": "• Notes"}


@pytest.mark.parametrize("versions, message", [
    ([version("V1", "0.6.0", "WAITING_FOR_REVIEW")], "WAITING_FOR_REVIEW"),
    ([version("V1", "0.6.1", "READY_FOR_SALE")], "already READY_FOR_SALE"),
])
def test_refuses_to_submit_over_a_version_in_review_or_already_released(versions, message):
    with pytest.raises(RuntimeError, match=message):
        run(FakeConnect(versions))


def test_stops_when_apple_rejects_the_build_during_processing():
    with pytest.raises(RuntimeError, match="rejected build 12"):
        run(FakeConnect([], build_states=("PROCESSING", "INVALID")))


def test_a_version_in_review_stops_the_submission_before_the_wait():
    api = FakeConnect([version("V1", "0.6.0", "WAITING_FOR_REVIEW")])
    with pytest.raises(RuntimeError, match="0.6.0 is WAITING_FOR_REVIEW"):
        run(api)
    assert not any(path.startswith("/builds") for _, path, _ in api.calls)


def test_a_version_that_enters_review_during_the_wait_still_stops_the_submission():
    api = FakeConnect([version("V1", "0.6.0", "PREPARE_FOR_SUBMISSION")])

    def enter_review(_seconds):
        api.versions = [version("V1", "0.6.0", "IN_REVIEW")]

    with pytest.raises(RuntimeError, match="0.6.0 is IN_REVIEW"):
        submit_mod.submit(api, bundle_id="sh.voicestudio.mac", platform="MAC_OS", version="0.6.1",
                          build_number="12", notes="• Notes", sleep=enter_review, log=lambda _: None)
    assert not any(method != "GET" and "appStoreVersions" in path for method, path, _ in api.calls)
