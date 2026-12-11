from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "mac-app-store.yml"


def load_workflow():
    return yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_workflow_is_manual_private_and_distribution_scoped():
    workflow = load_workflow()
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["on"]["workflow_dispatch"]["inputs"]["testflight"]["default"] == "false"
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["env"]["VOICESTUDIO_DISTRIBUTION"] == "mac-app-store"
    source = WORKFLOW.read_text(encoding="utf-8")
    assert "--publish never" in source
    assert "notarytool" not in source
    assert "Transporter" not in source
    # Only the opt-in upload and review-submission jobs talk to App Store Connect.
    for name, job in workflow["jobs"].items():
        if name not in {"testflight", "submit-for-review"}:
            assert "altool" not in yaml.dump(job), name
            assert "APP_STORE_CONNECT" not in yaml.dump(job), name


def test_testflight_upload_is_opt_in_main_only_and_arm64():
    job = load_workflow()["jobs"]["testflight"]
    assert job["needs"] == "package"
    assert job["if"] == "inputs.testflight && github.ref == 'refs/heads/main'"
    assert job["environment"] == "app-store-connect"
    assert job["steps"][0]["with"]["name"] == "mac-app-store-darwin-arm64"
    upload = next(step for step in job["steps"] if step.get("name") == "Upload to TestFlight")
    assert 'xcrun altool --upload-app --file "$PKG"' in upload["run"]
    assert "--type macos" in upload["run"]
    cleanup = job["steps"][-1]
    assert cleanup["if"] == "always()"
    assert ".appstoreconnect" in cleanup["run"]


def test_workflow_enforces_compliance_signing_and_provenance():
    workflow = load_workflow()
    validate = workflow["jobs"]["validate"]["steps"][-1]
    assert "--distribution=mac-app-store" in validate["run"]
    package = workflow["jobs"]["package"]
    names = [step.get("name") for step in package["steps"]]
    assert "Prepare App Store signing inputs" in names
    assert "Verify Apple Distribution signatures and sandbox" in names
    assert "Record artifact provenance" in names
    assert "Save private App Store handoff" in names
    build = next(step for step in package["steps"] if step.get("name") == "Build signed sandbox packages")
    assert set(build["env"]) == {
        "SUPERMETRY_APP_ID",
        "SUPERMETRY_INGEST_KEY",
        "SUPERMETRY_APP_HOST",
        "CSC_LINK",
        "CSC_KEY_PASSWORD",
        "CSC_INSTALLER_LINK",
        "CSC_INSTALLER_KEY_PASSWORD",
        "VOICESTUDIO_MAC_BUILD_NUMBER",
    }
    assert build["env"]["VOICESTUDIO_MAC_BUILD_NUMBER"] == "${{ github.run_number }}"


def test_mas_stages_frozen_executable_code_at_build_time_on_supported_macs():
    steps = load_workflow()["jobs"]["package"]["steps"]
    runtime = next(step for step in steps if step.get("name") == "Stage frozen Python and media tools")
    assert runtime["if"] == "matrix.arch == 'arm64'"
    assert "--frozen --no-dev --no-editable --no-install-project" in runtime["run"]
    assert "scripts/stage_mas_python.py" in runtime["run"]
    assert "scripts/stage_mas_media.py --download" in runtime["run"]
    gguf = next(step for step in steps if step.get("name") == "Build pinned Apple silicon GGUF runtime")
    assert gguf["if"] == runtime["if"]
    assert "runtime_commit_sha" in gguf["run"]
    assert "scripts/build-omnivoice-tts.sh" in gguf["run"]


def test_installed_files_stay_readable_by_every_user():
    # Build 0.6.0 (8) failed App Store processing with ITMS-90255: the provisioning
    # profile was written 0600 and embedded in the app with that mode.
    steps = load_workflow()["jobs"]["package"]["steps"]
    prepare = next(step for step in steps if step.get("name") == "Prepare App Store signing inputs")
    assert 'chmod 644 "$PROFILE_PATH"' in prepare["run"]
    assert "chmod 600" not in prepare["run"]
    verify = next(step for step in steps if step.get("name") == "Verify Apple Distribution signatures and sandbox")
    assert '! -perm -o+r' in verify["run"]


def test_published_releases_upload_to_every_store_test_track() -> None:
    # Owner decisions 2026-12-11: each published release reaches the Mac and iPhone
    # App Store and Google Play without a manual dispatch; Stable releases publish.
    release = (ROOT / ".github/workflows/electron-release.yml").read_text(encoding="utf-8")
    step = release[release.index("- name: Publish the release to the App Store, Google Play and Snap Store"):]
    step = step[: step.index("\n      - name:", 1)]
    assert "inputs.rehearsal != true" in step and "steps.publish_release.outcome == 'success'" in step
    for command in (
        'gh workflow run mac-app-store.yml --ref main -f release_tag="$TAG" -f testflight=true',
        'gh workflow run ios-testflight.yml --ref main -f release_tag="$TAG" -f audience="$audience"',
        'gh workflow run android-play-internal.yml --ref main -f release_tag="$TAG"',
    ):
        assert command in step
    # Stable submits for App Store review and uses Play production; betas stay on test tracks.
    assert 'if [[ "$TAG" == *-beta.* ]]; then submit=false; track=internal; audience=internal; else submit=true; track=production; audience=external; fi' in step
    assert step.count('-f submit_for_review="$submit"') == 2 and '-f track="$track"' in step
    # Stable releases build the Snap from the tag and publish it to stable. Like the
    # others it runs main's workflow, so tags older than a workflow change still publish.
    snap = 'gh workflow run snap-store.yml --ref main -f release_tag="$TAG" -f upload=true -f stable=true'
    assert snap in step and step.index('if [ "$submit" = true ]') < step.index(snap)
    # Each upload workflow builds the tag it is given, not main's tip.
    for name in ("mac-app-store.yml", "ios-testflight.yml", "android-play-internal.yml"):
        workflow = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
        assert "release_tag:" in workflow, name
        assert 'git checkout --detach "refs/tags/$RELEASE_TAG"' in workflow, name
        # Same shapes scripts/prepare_electron_release.py publishes (beta.0 included).
        assert r'^v[0-9]+\.[0-9]+\.[0-9]+(-beta\.[0-9]+)?$' in workflow, name


def test_stable_releases_are_submitted_for_review_after_processing() -> None:
    for name, bundle, platform in (("mac-app-store.yml", "sh.voicestudio.mac", "MAC_OS"),
                                   ("ios-testflight.yml", "sh.voicestudio.mobile", "IOS")):
        workflow = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
        assert "submit_for_review:" in workflow and "default: false" in workflow, name
        job = workflow[workflow.index("  submit-for-review:"):]
        assert "inputs.submit_for_review" in job and "github.ref == 'refs/heads/main'" in job, name
        assert "environment: app-store-connect" in job and "runs-on: ubuntu-24.04" in job, name
        assert f"--bundle-id {bundle} --platform {platform}" in job, name
        assert 'trap \'rm -f "$ASC_KEY_PATH"\' EXIT' in job, name
    android = (ROOT / ".github/workflows/android-play-internal.yml").read_text(encoding="utf-8")
    assert "options: [internal, production]" in android and "default: internal" in android
    assert "track: ${{ inputs.track || 'internal' }}" in android
