import importlib.util
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("workflow_name", ["electron-build.yml", "electron-release.yml"])
def test_electron_packaging_workflows_publish_store_provenance(workflow_name):
    import yaml

    workflow = yaml.load(
        (ROOT / ".github/workflows" / workflow_name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader
    )
    package = workflow["jobs"]["package"]
    build_step = next(
        step
        for step in package["steps"]
        if step.get("name") == "Package without publishing"
    )
    assert "create_store_artifact_manifest.mjs" in build_step["run"]
    upload_step = next(
        step
        for step in package["steps"]
        if step.get("name") == "Save installers and updater metadata for review"
    )
    assert "electron/release/store-artifact-manifest-*.json" in upload_step["with"]["path"]


def test_snap_store_workflow_builds_strict_snap_and_uploads_only_tags_to_candidate():
    import yaml

    serialized = (ROOT / ".github/workflows/snap-store.yml").read_text(encoding="utf-8")
    workflow = yaml.load(serialized, Loader=yaml.BaseLoader)
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["on"]) == {"push", "workflow_dispatch"}
    assert workflow["on"]["push"] == {"tags": ["v*"]}
    assert workflow["env"]["SNAP_NAME"] == "voicestudio"
    assert "linuxExecutableName: 'voicestudio'" in (
        ROOT / "electron/electron-builder.config.mjs"
    ).read_text(encoding="utf-8")

    jobs = workflow["jobs"]
    package = jobs["package"]
    assert package["env"]["VOICESTUDIO_DISTRIBUTION"] == "snap-store"
    assert "environment" not in package
    # Only write-only intake build metadata may enter the package step; Snap
    # upload/account credentials remain confined to the separate upload job.
    import re
    refs = set(re.findall(r"secrets\.([A-Za-z0-9_]+)", yaml.dump(package)))
    assert refs == {"SUPERMETRY_APP_ID", "SUPERMETRY_INGEST_KEY", "SUPERMETRY_APP_HOST"}
    assert "secrets." not in yaml.dump(package["env"])
    tag_guard = next(s for s in package["steps"] if s.get("name") == "Match the tag to the app version")
    assert '"v$version"' in tag_guard["run"]
    import os
    import re
    import subprocess

    import json

    version = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
    # A beta package version (X.Y.Z-beta.N) is never a Snap release: the job is
    # skipped for beta tags and this guard rejects them if it ever runs.
    is_final = re.fullmatch(r"\d+\.\d+\.\d+", version) is not None
    for tag, error in [
        (f"v{version}", None if is_final else "is not a final"),
        (f"v{version}-rc.1", "is not a final"),
        ("v0.5", "is not a final"),
        ("v999.0.0", "does not match package.json"),
    ]:
        result = subprocess.run(
            ["bash", "-e", "-c", tag_guard["run"]],
            cwd=ROOT, capture_output=True, text=True,
            env=dict(os.environ, SOURCE_TAG=tag),
        )
        assert (result.returncode == 0) == (error is None), (tag, result.stdout)
        if error:
            assert error in result.stdout, (tag, result.stdout)
    command = next(
        step["run"]
        for step in package["steps"]
        if step.get("name") == "Package without publishing"
    )
    assert "--linux snap --x64 --publish never" in command
    assert "verify_snap_artifact.mjs" in command
    assert "--distribution=snap-store --platform=linux --arch=x64" in command
    assert "applicationUpdates !== 'store'" in command

    # The release dispatches from main with `release_tag`, so main's workflow
    # (not the tag's older copy) runs and the job checks out and verifies the tag.
    assert workflow["env"]["SOURCE_TAG"] == (
        "${{ inputs.release_tag || (github.ref_type == 'tag' && github.ref_name) || '' }}"
    )
    assert workflow["on"]["workflow_dispatch"]["inputs"]["release_tag"]["default"] == ""
    assert "inputs.release_tag" in workflow["concurrency"]["group"]
    assert "contains(inputs.release_tag, '-beta.')" in package["if"]
    names = [s.get("name") for s in package["steps"]]
    assert names.index("Check out the release tag") < names.index("Match the tag to the app version")
    checkout_tag = package["steps"][names.index("Check out the release tag")]
    assert checkout_tag["if"] == "inputs.release_tag != ''"
    assert 'git checkout --detach "refs/tags/$SOURCE_TAG"' in checkout_tag["run"]
    assert tag_guard["if"] == "env.SOURCE_TAG != ''"
    # Anything but a final vX.Y.Z tag is refused before git touches it.
    for tag in ["v0.5.8-beta.1", "main", "v0.5.8;id", ""]:
        result = subprocess.run(
            ["bash", "-e", "-c", checkout_tag["run"]],
            cwd=ROOT, capture_output=True, text=True, env=dict(os.environ, SOURCE_TAG=tag),
        )
        assert result.returncode != 0 and "is not a final" in result.stdout, tag

    upload, promote = jobs["upload"], jobs["promote"]
    assert upload["needs"] == "package"
    assert upload["if"].startswith("(github.ref_type == 'tag' || inputs.release_tag != '') &&")
    assert upload["environment"] == promote["environment"] == "snap-store"
    upload_run = "\n".join(s.get("run", "") for s in upload["steps"])
    assert "set -o pipefail" in upload_run
    assert "concurrency" not in upload
    assert upload_run.index("snapcraft upload") < upload_run.index("newest=$(newest_tag)")
    assert upload_run.index("set -o pipefail") < upload_run.index("git ls-remote")
    assert 'if [ -z "$newest" ]' in upload_run
    promote_run = "\n".join(s.get("run", "") for s in promote["steps"])
    assert 'snapcraft release "$SNAP_NAME" "$REVISION" stable' in promote_run
    assert '"$GITHUB_TRIGGERING_ACTOR" != "$GITHUB_REPOSITORY_OWNER"' in promote["steps"][0]["run"]
    # Stable comes only from the promote dispatch or an explicit `stable` upload
    # (Stable releases, owner decision 2026-12-11), never from a plain tag push.
    assert "--release=stable" not in serialized
    assert workflow["on"]["workflow_dispatch"]["inputs"]["stable"]["default"] == "false"
    upload_step = next(s for s in upload["steps"] if s.get("name") == "Upload to candidate")
    assert upload_step["env"]["RELEASE_STABLE"] == "${{ inputs.stable && 'true' || 'false' }}"
    # Credentials appear only in the environment-protected store jobs.
    assert serialized.count("secrets.SNAPCRAFT_STORE_CREDENTIALS") == 2

@pytest.mark.parametrize(
    "tag,newest,released,stable",
    [
        ("v0.5.8", "v0.5.8", "candidate", "false"),
        ("v0.5.8", "v0.5.8", "candidate,stable", "true"),
        ("v0.5.8", "v0.5.10", None, "true"),
        ("v0.5.8", "", "error", "false"),
    ],
)
def test_snap_upload_releases_candidate_only_for_the_newest_tag(tmp_path, tag, newest, released, stable):
    """An older tag's build must never move candidate back (checked after upload)."""
    import os
    import subprocess
    import yaml

    workflow = yaml.load(
        (ROOT / ".github/workflows/snap-store.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader
    )
    step = next(s for s in workflow["jobs"]["upload"]["steps"] if s.get("name") == "Upload to candidate")
    (tmp_path / "artifact").mkdir()
    (tmp_path / "artifact" / "VoiceStudio-0.5.8-linux-x64.snap").write_text("")
    log = tmp_path / "calls"
    tags = "".join(f"abc\trefs/tags/{t}\n" for t in ["v0.5.7", newest] if t)
    stubs = {
        "sudo": "exit 0",
        "git": f"printf '{tags}'" if newest else "exit 0",
        "snapcraft": 'echo "snapcraft $*" >> "$LOG"; '
        'case "$1" in upload) echo "Revision 42 created for \'voicestudio\'";; esac',
    }
    for name, body in stubs.items():
        stub = tmp_path / name
        stub.write_text("#!/bin/bash\n" + body + "\n")
        stub.chmod(0o755)
    env = dict(
        os.environ,
        PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        LOG=str(log),
        SNAP_NAME="voicestudio",
        SNAPCRAFT_STORE_CREDENTIALS="x",
        RELEASE_STABLE=stable,
        SOURCE_TAG=tag,
        SOURCE_SHA="0" * 40,
        GITHUB_REPOSITORY="o/r",
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
    )
    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    calls = log.read_text(encoding="utf-8").splitlines()
    assert calls[0].startswith("snapcraft upload artifact/")
    assert "--release" not in calls[0]
    if released == "error":
        assert result.returncode != 0 and len(calls) == 1
        return
    assert result.returncode == 0, result.stderr
    # An older tag never moves a channel, even when asked to publish stable.
    assert calls[1:] == ([f"snapcraft release voicestudio 42 {released}"] if released else [])
    assert "Store revision: 42" in (tmp_path / "summary").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "tag,allowed,lookup",
    [
        ("", False, "present"),
        ("v0.5.4", False, "present"),
        ("v0.5.3", True, "present"),
        ("v0.5.3", True, "missing"),
        # Any other lookup failure (auth, rate limit, network) must not skip the feeds.
        ("v0.5.3", False, "error"),
    ],
)
def test_release_downloads_legacy_feeds_only_from_final_tauri_tag(tmp_path, tag, allowed, lookup):
    """A repository that never published v0.5.3 has no Tauri clients, so it skips the copy;
    only gh's confirmed "release not found" counts as never published."""
    import os
    import subprocess
    import yaml

    workflow = yaml.load((ROOT / ".github/workflows/electron-release.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    step = next(s for s in workflow["jobs"]["release"]["steps"] if s.get("name") == "Preserve the final Tauri updater feeds")
    capture = tmp_path / "downloads"
    gh = (
        'case "$*" in "release view"*) case "$SUNSET_LOOKUP" in'
        ' present) exit 0;;'
        ' missing) echo "release not found" >&2; exit 1;;'
        ' *) echo "HTTP 401: Bad credentials (https://api.github.com/graphql)" >&2; exit 1;;'
        ' esac;; esac; printf "%s\\n" "$*" >> "$CAPTURE_PATH"'
    )
    for name, body in [("gh", gh), ("python3", "exit 0")]:
        executable = tmp_path / name
        executable.write_text("#!/bin/sh\n" + body + "\n")
        executable.chmod(0o755)
    env = dict(os.environ, SUNSET_TAG=tag, TAG="v0.5.4", CAPTURE_PATH=str(capture), SUNSET_LOOKUP=lookup)
    env["PATH"] = str(tmp_path) + os.pathsep + env["PATH"]
    result = subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True)
    present = lookup == "present"
    assert (result.returncode == 0) == allowed, result.stdout + result.stderr
    assert capture.exists() == (allowed and present)
    if lookup == "error" and tag == "v0.5.3":
        assert b"Bad credentials" in result.stdout
    if allowed and present:
        assert capture.read_text(encoding="utf-8").splitlines() == [
            "release download v0.5.3 --pattern latest.json --dir release-assets",
            "release download v0.5.3 --pattern latest-user.json --dir release-assets",
        ]

def test_release_preserves_authored_announcement_and_contributors(monkeypatch, tmp_path):
    """Publishing must not bury the release's introduction under boilerplate."""
    import json
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("release_notes_test", ROOT / "scripts/prepare_electron_release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "verify_release", lambda *args, **kwargs: None)
    monkeypatch.chdir(tmp_path)
    Path("package.json").write_text(json.dumps({"version": "1.2.3"}))
    notes = "**A new desktop**\n\n![UI](https://example.com/ui.png)\n\n### Contributors\n\n- @contributor — thanks! ☃\n"
    Path("CHANGELOG.md").write_text("## [Unreleased]\n\n- Later\n\n## [1.2.3] — 2026-09-17\n\n" + notes + "\n## [1.2.2] — 2026-09-10\n\n- Older\n", encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    for suffix in ("mac-arm64.dmg", "mac-x64.dmg", "linux-x64.deb"):
        (assets / f"VoiceStudio-1.2.3-{suffix}").write_bytes(b"fixture")
    module.prepare(assets, "v1.2.3")
    assert (assets / "RELEASE_NOTES.md").read_text(encoding="utf-8") == notes

@pytest.fixture
def validate_sunset(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("release_helper_test", ROOT / "scripts/prepare_electron_release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.validate_sunset

def feed(url="https://github.com/debpalash/VoiceStudio/releases/download/v1.2.3/app.tar.gz"):
    return {"version": "1.2.3", "platforms": {"linux-x86_64": {"url": url, "signature": "signed"}}}

def test_sunset_feed_stays_on_immutable_tauri_release(validate_sunset):
    validate_sunset(feed(), "v1.2.3")

@pytest.mark.parametrize("url", [
    "https://github.com/debpalash/VoiceStudio/releases/latest/download/app.tar.gz",
    "https://example.com/debpalash/VoiceStudio/releases/download/v1.2.3/app.tar.gz",
    "https://github.com/debpalash/VoiceStudio/releases/download/v2.0.0/app.exe",
])
def test_sunset_rejects_redirecting_legacy_clients(url, validate_sunset):
    with pytest.raises(ValueError):
        validate_sunset(feed(url), "v1.2.3")

def test_sunset_requires_signed_payload_and_matching_version(validate_sunset):
    data = feed()
    data["platforms"]["linux-x86_64"]["signature"] = ""
    with pytest.raises(ValueError):
        validate_sunset(data, "v1.2.3")
    with pytest.raises(ValueError):
        validate_sunset(feed(), "v1.2.4")


def test_electron_release_scopes_signing_secrets_and_gates_unsigned_owner_dispatch():
    import yaml
    workflow = yaml.load((ROOT / ".github/workflows/electron-release.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    jobs = workflow["jobs"]
    assert "CSC_LINK" not in jobs["package"]["env"]
    assert "CSC_KEY_PASSWORD" not in jobs["package"]["env"]
    credentials = {"CSC_LINK", "CSC_KEY_PASSWORD"}
    scoped = [step for step in jobs["package"]["steps"] if credentials.intersection(step.get("env", {}))]
    assert [step["name"] for step in scoped] == ["Package without publishing"]
    assert credentials.issubset(scoped[0]["env"])
    guard = next(step for step in jobs["validate"]["steps"] if step.get("name") == "Require an exact version tag")
    # Who may publish unsigned is exercised in test_unsigned_publish_needs_owner_or_listed_publisher.
    assert 'may_publish_unsigned "$DISPATCH_ACTOR" && may_publish_unsigned "$RERUN_ACTOR"' in guard["run"]
    assert guard["env"]["OWNER"] == "${{ github.repository_owner }}"
    assert guard["env"]["DISPATCH_ACTOR"] == "${{ github.actor }}"
    assert guard["env"]["RERUN_ACTOR"] == "${{ github.triggering_actor }}"
    publish = next(step for step in jobs["release"]["steps"] if step.get("id") == "publish_release")
    assert publish["if"] == "github.event_name == 'workflow_dispatch' && inputs.publish == true && inputs.rehearsal != true"


@pytest.mark.parametrize('credentials,expected', [
    ({}, '|'),
    ({'CSC_LINK': '', 'CSC_KEY_PASSWORD': ''}, '|'),
    ({'CSC_LINK': 'fake-certificate', 'CSC_KEY_PASSWORD': 'fake-password'}, 'x|x'),
])
def test_packaging_omits_empty_signing_credentials(tmp_path, credentials, expected):
    import os
    import shutil
    import subprocess
    import yaml
    shutil.copy(ROOT / 'scripts/prepare-apple-notarization.sh', tmp_path)
    workflow = yaml.load((ROOT / '.github/workflows/electron-release.yml').read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    step = next(s for s in workflow['jobs']['package']['steps'] if s.get('name') == 'Package without publishing')
    for name, body in [('bun', 'printf "%s|%s" "${CSC_LINK+x}" "${CSC_KEY_PASSWORD+x}" > "$CAPTURE_PATH"'), ('node', 'exit 0')]:
        executable = tmp_path / name
        executable.write_text('#!/bin/sh\n' + body + '\n')
        executable.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(('CSC_', 'APPLE_'))}
    env.update(credentials)
    capture = tmp_path / 'signing-env'
    env.update(PATH=str(tmp_path) + os.pathsep + env['PATH'], CAPTURE_PATH=str(capture),
               RUNNER_TEMP=str(tmp_path), RUNNER_OS='macOS', PUBLISH='false')
    script = step['run'].replace('${{ matrix.flags }}', '--mac --arm64').replace('${{ matrix.platform }}', 'darwin').replace('${{ matrix.arch }}', 'arm64')
    subprocess.run(['bash', '-e', '-c', script], cwd=ROOT / 'electron', env=env, check=True)
    assert capture.read_text(encoding="utf-8") == expected


@pytest.mark.parametrize('workflow_ref,override,ref,head_matches,ok', [
    ('refs/heads/main', 'v1.2.3', 'refs/tags/v1.2.3', True, True),
    ('refs/tags/v1.2.3', '', 'refs/tags/v1.2.3', True, True),
    ('refs/heads/feature', 'v1.2.3', 'refs/tags/v1.2.3', True, False),
    ('refs/heads/main', 'v1.2.3', 'refs/tags/v1.2.3', False, False),
    ('refs/heads/main', 'v9.9.9', 'refs/tags/v9.9.9', True, False),
])
def test_release_tag_override_preserves_exact_tag_checkout(tmp_path, workflow_ref, override, ref, head_matches, ok):
    import os
    import subprocess
    import yaml
    workflow = yaml.load((ROOT / '.github/workflows/electron-release.yml').read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    for job in workflow['jobs'].values():
        for step in job.get('steps', []):
            if step.get('uses', '').startswith('actions/checkout@'):
                assert step['with']['ref'] == '${{ env.RELEASE_REF }}'
    for name, body in [('node', 'echo 1.2.3'), ('git', 'if [ "$2" = HEAD ]; then echo "$TEST_HEAD"; else echo tagged; fi')]:
        executable = tmp_path / name
        executable.write_text('#!/bin/sh\n' + body + '\n')
        executable.chmod(0o755)
    guard = next(s for s in workflow['jobs']['validate']['steps'] if 'run' in s)
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ['PATH'], REF=ref,
               WORKFLOW_REF=workflow_ref, RELEASE_TAG_OVERRIDE=override, ALLOW_UNSIGNED='false',
               TEST_HEAD='tagged' if head_matches else 'different')
    result = subprocess.run(['bash', '-e', '-c', guard['run']], env=env, capture_output=True)
    assert (result.returncode == 0) == ok, result.stderr


@pytest.mark.parametrize('publishers,dispatcher,rerunner,ok', [
    ('', 'owner', 'owner', True),
    ('', 'maintainer', 'maintainer', False),
    ('maintainer', 'maintainer', 'maintainer', True),
    (' other , maintainer ', 'maintainer', 'maintainer', True),
    ('maintainer', 'maintainer', 'stranger', False),
    ('maintainer', 'stranger', 'maintainer', False),
    ('maint', 'maintainer', 'maintainer', False),
    ('maintainer,', '', '', False),
])
def test_unsigned_publish_needs_owner_or_listed_publisher(tmp_path, publishers, dispatcher, rerunner, ok):
    import os
    import subprocess
    import yaml
    workflow = yaml.load((ROOT / '.github/workflows/electron-release.yml').read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    for name, body in [('node', 'echo 1.2.3'), ('git', 'echo tagged')]:
        executable = tmp_path / name
        executable.write_text('#!/bin/sh\n' + body + '\n')
        executable.chmod(0o755)
    guard = next(s for s in workflow['jobs']['validate']['steps'] if 'run' in s)
    assert guard['env']['UNSIGNED_PUBLISHERS'] == '${{ vars.UNSIGNED_RELEASE_PUBLISHERS }}'
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ['PATH'], REF='refs/tags/v1.2.3',
               WORKFLOW_REF='refs/tags/v1.2.3', RELEASE_TAG_OVERRIDE='', ALLOW_UNSIGNED='true',
               OWNER='owner', UNSIGNED_PUBLISHERS=publishers, DISPATCH_ACTOR=dispatcher, RERUN_ACTOR=rerunner)
    result = subprocess.run(['bash', '-e', '-c', guard['run']], env=env, capture_output=True)
    assert (result.returncode == 0) == ok, result.stderr
