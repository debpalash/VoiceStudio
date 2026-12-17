# Mac App Store runbook

Status: signing credentials are provisioned and the compliance gate passes;
signed sandbox validation of the Apple silicon build is next. No package has
been submitted.

App Store Connect: [VoiceStudio for Mac](https://appstoreconnect.apple.com/apps/6845800088/distribution/macos/version/inflight),
the open-source app's own record (created 2026-12-11). VoiceStudio Pro for Mac
(`sh.voicestudio.pro`) is a separate product; open-source builds never upload to it.

Bundle identifier: `sh.voicestudio.mac` (team `CR8M2NTH2K`), recorded in
`store/metadata.json` → `identity.macAppStore`. Only MAS packages use this
identifier; other distribution targets retain `com.voicestudio.desktop`.
Provisioning profiles must authorize the MAS identifier.

The MAS signature carries `com.apple.application-identifier`
(`CR8M2NTH2K.sh.voicestudio.mac`), `com.apple.developer.team-identifier` and
the team-prefixed `com.apple.security.application-groups` entry Electron's
sandboxed IPC needs; the MAS Info.plist adds `ElectronTeamID` and
`ITSAppUsesNonExemptEncryption = false` (HTTPS and OS cryptography only).
`electron/tests/packaging-contract.mjs` keeps all of them equal to the store
metadata, so a team or bundle change fails before signing.

The manual `mac-app-store.yml` workflow prepares private, signed MAS packages
for arm64 and x64. It has read-only repository permissions. Run from `main` with
`testflight` ticked, a separate `testflight` job uploads the Apple silicon package
to App Store Connect for TestFlight with the `app-store-connect` environment's API
key (`APP_STORE_CONNECT_KEY_ID`, `APP_STORE_CONNECT_ISSUER_ID`,
`APP_STORE_CONNECT_API_KEY`), using the workflow run number as the build number.
Intel Macs keep the remote-backend direct download. With `submit_for_review`
also ticked (every Stable release), the `submit-for-review` job then submits that
build for App Store review once Apple has processed it; see
[`RELEASING.md`](../docs/RELEASING.md#store-uploads). It never creates the listing
or edits its screenshots, privacy answers or review details. Direct Developer ID
DMG/ZIP builds retain their existing configuration, updater and notarization.

## Current blockers

`validate_store_foundation.mjs --distribution=mac-app-store` passes since the
2026-12-10 licensing decision below. It fails again if any component that ships
in this build is a runtime download or is not `approved` in
`store/compliance.json`; CI runs it for every distribution. Remaining before
submission:

- complete signed sandbox validation of the relocatable Apple silicon Python
  runtime, including model generation and offline restart. Intel Macs retain
  their existing remote-backend UI and do not bundle an arm64 interpreter;
- finish security-scoped access for imported media and persistent user-selected
  directories; export writes already use scoped bookmarks;
- validate the native dictation helper, microphone, accessibility, local
  backend listener and child processes in a signed sandbox build;
- resolve any user-visible scope difference consistently across platforms with
  owner approval before changing the shared metadata.

## Terminal command

The bundled `voicestudio` command ships in the App Store build too, signed as
its own sandboxed tool (`electron/build/entitlements.mas.cli.plist`, identifier
`sh.voicestudio.mac.cli`). It cannot inherit the app's sandbox: macOS kills an
inheriting tool started from Terminal. It may only reach loopback HTTP and the
team-prefixed group container `CR8M2NTH2K.sh.voicestudio.mac`, where it keeps
its configuration and cache and reads the app's `backend.json` record. The
sandboxed app publishes the record there instead of in its own container.

Differences from the direct download, all caused by the sandbox:

- the app cannot link the command into `~/.local/bin` or edit shell profiles,
  so Settings hides that panel; users run
  `/Applications/VoiceStudio.app/Contents/Resources/cli/voicestudio` or add
  that folder to `PATH` themselves;
- the command can only open files inside its sandbox. Pass `-` and let the
  shell redirect instead, for example
  `voicestudio speak --voice Narrator --text-file - --output - < script.txt > speech.wav`;
- `--user-data-dir` profiles outside the group container are not reachable.

`packaging-contract.mjs` checks the command's signature, entitlements and
manifest in the signed artifact. macOS will not run code signed for App Store
distribution outside the store, so running the command (and the app) is part
of testing a development-signed build.

## Licensing

Owner decision (2026-12-10): the Mac App Store build ships the locked runtime
as-is, including third-party copyleft components: GPL-3.0 `pedalboard`,
`phonemizer-fork` and espeak-ng, AGPL-3.0 `minisbd`, and FFmpeg builds linked
with GPL x264/x265 (PyAV, `imageio-ffmpeg` and the staged media tools). They
are distributed under the custom licence agreement in
[`mac-app-store-eula.md`](mac-app-store-eula.md), set in App Store Connect →
App Information → License Agreement. It lets the component licences prevail over
App Store terms and offers corresponding source for three years.

Residual risk, accepted by the owner: Apple's standard terms restrict use in ways
the GPL forbids, and a custom agreement does not bind Apple. A copyright holder
of a bundled component could request removal, as happened to VLC in 2011. If
that happens, stop sale, then remove or replace that component in the MAS
profile.

Obligations that follow from the decision:

- submit only builds of a published release tag, so the source promise in
  section 3 of the agreement points at real source;
- keep the licence notices the staging scripts collect inside the runtime;
- answer source requests from the issue tracker within the agreement's terms;
- record any new copyleft runtime component in `store/compliance.json` before
  it ships.

Do not change the `bundled-only` runtime policy or mark a downloaded executable
as approved merely to make the gate pass.

The MAS build stages Python and media tools before signing; it does not ship
`uv`, launch a user-selected interpreter or install a managed `.venv`. Runtime
code comes from the signed resources. Model weights remain explicit downloads
into the sandbox container. Optional engines that normally install sidecars or
execute model-supplied Python still need packaged code and sandbox validation;
do not silently remove those capabilities or declare that catalogue ready.

The private development candidate has passed deep/strict signature validation
and an offline backend startup from its own `sh.voicestudio.mac` container on
2026-11-01. An explicit KittenTTS weight download followed by UI generation
produced a finite, non-silent 9.14-second WAV at 24 kHz. This does not establish
Apple Distribution signing, receipt
validation, microphone/accessibility behavior or persistent external-folder
access. Those checks remain separate release evidence.

Folder authorization is process-specific. Electron persists private opaque
bookmark records, restores its own access before startup, and passes the journal
location to bundled Python. Python resolves and starts the grants independently
through Core Foundation before reading configured data. A newly consumed native
path capability refreshes the already-running backend's scopes; choosing a new
models directory does not rely on inherited Powerbox access or interrupt work.
Resetting the models directory to the container default needs no external grant,
so an unavailable external drive cannot prevent that reset.
The media-tool file picker also retains its bookmark before issuing a path
capability; file access does not relax the bundled-code execution policy.

## Apple requirements checked

Checked 2026-10-14 against Apple documentation:

- [App Sandbox is required for Mac App Store distribution](https://developer.apple.com/documentation/security/app-sandbox).
- [Open and save panels grant access to user-selected files; persistent access uses security-scoped bookmarks](https://developer.apple.com/documentation/security/accessing-files-from-the-macos-app-sandbox).
- [Builds are associated with the App Store Connect record by bundle ID and version](https://developer.apple.com/help/app-store-connect/manage-builds/upload-builds/).

Re-check these pages immediately before submission because Apple can change
upload, SDK and review requirements.

## Build and validation

The manual workflow stages a fresh, frozen Python 3.11 environment on Apple
silicon and builds the GGUF helper at the pinned source revision. For an
equivalent private local runtime input:

```bash
export UV_PROJECT_ENVIRONMENT=/private/tmp/voicestudio-mas-python
export UV_PYTHON_PREFERENCE=only-managed
uv python install 3.11
uv sync --frozen --no-dev --no-editable --no-install-project --python 3.11
"$UV_PROJECT_ENVIRONMENT/bin/python" scripts/mas_openblas_wheels.py --lock uv.lock > /private/tmp/mas-openblas.txt
uv pip install --no-config --python "$UV_PROJECT_ENVIRONMENT/bin/python" \
  --no-deps --reinstall --require-hashes -r /private/tmp/mas-openblas.txt
"$UV_PROJECT_ENVIRONMENT/bin/python" scripts/stage_mas_python.py \
  --python "$UV_PROJECT_ENVIRONMENT/bin/python" --lock uv.lock \
  --output electron/build/python-runtime
"$UV_PROJECT_ENVIRONMENT/bin/python" scripts/stage_mas_media.py \
  --download --output electron/build/media-tools
```

Both staging commands refuse to overwrite existing outputs. They inventory
bytes and preserve licence notices; their manifests record inventory, not
clearance (`redistributionApproved: false`). Clearance lives only in
`store/compliance.json`; no staging result overrides the compliance gate.

App Review rejects binaries that reference non-public symbols (guideline
2.5.1). SciPy's macOS 14 wheels link Accelerate's private BLAS symbols, so the
build installs SciPy's locked macOS 12 wheel, which bundles a prefixed OpenBLAS.
The stager drops Tcl/Tk (it links a private AppKit symbol and the backend never
uses it) and fails if any staged binary still imports a symbol App Review has
rejected (`REJECTED_SYMBOLS` in `scripts/stage_mas_python.py`; add new ones
there when Apple reports them).

The sandboxed backend listens on `127.0.0.1` for the app window, which needs
the `com.apple.security.network.server` entitlement. Keep that explanation in
the App Review Information notes; automated review otherwise reports the
entitlement as unused (guideline 2.4.5).

Phonemizer's pinned espeak adapter normally copies a native library into a
temporary directory, which the Mac sandbox refuses to load. The MAS stager
records a source-hash-checked SDK patch and provides 128 separately signed
library images inside the runtime. Each live wrapper leases its own native
state; cleanup terminates that instance before it can be reused. No native
code is created or copied at runtime. A changed upstream SDK fails staging
until the adapter is reviewed again. Direct downloads retain their upstream
phonemizer behavior.

A local `electron-builder --mac mas` run needs raised open-file limits
(`sudo sysctl -w kern.maxfiles=524288 kern.maxfilesperproc=524288` then
`ulimit -n 524288`): signing opens every runtime file at once, and lower
limits fail with `EMFILE`.

Local checks that do not require Apple credentials:

```bash
node scripts/validate_store_foundation.mjs --distribution=mac-app-store
bun run --cwd electron typecheck
VOICESTUDIO_DISTRIBUTION=mac-app-store node electron/tests/packaging-contract.mjs
uv run pytest tests/test_mac_app_store_workflow.py -q
uv run pytest tests/test_mas_python_runtime.py tests/test_mas_openblas_wheels.py tests/test_mas_media_runtime.py \
  tests/test_bundled_code_policy.py tests/test_bundled_espeak.py \
  tests/test_sandbox_bookmarks.py tests/test_path_authorization.py -q
```

A successful signed workflow must retain:

- `VoiceStudio-MacAppStore-<version>-mac-<arch>.pkg`;
- `apple-signing-darwin-<arch>.json`;
- `store-artifact-manifest-darwin-<arch>.json`.

The provenance manifest must identify `mac-app-store`, `store` updates,
`bundled-only` runtime code, `sandbox-scoped` file access and valid Apple
Distribution evidence. Record TestFlight receipt and launch evidence separately
after owner-approved upload; build-time signature evidence is not receipt proof.

`packaging-contract.mjs --artifact` also verifies the complete signed Python
inventory against `uv.lock` and the target architecture, rejects unrecorded
files, and checks the signed media binaries against their acquisition record.
Native signing refreshes only the affected hashes before sealing the app.

## Owner actions

Before a private build, the owner provides repository secrets for the App Store
application certificate, installer certificate and provisioning profile. They
were provisioned on 2026-12-10 (Mac App Distribution and Mac Installer
Distribution certificates; App Store profile "VoiceStudio Mac App Store
2026-12" for `sh.voicestudio.mac`, replaced 2026-12-11); all three expire on 2027-12-09/10 and must be renewed, and the
secrets replaced, before then:

- `ELECTRON_MAC_APP_STORE_CSC_LINK`
- `ELECTRON_MAC_APP_STORE_CSC_KEY_PASSWORD`
- `ELECTRON_MAC_APP_STORE_INSTALLER_LINK`
- `ELECTRON_MAC_APP_STORE_INSTALLER_KEY_PASSWORD`
- `ELECTRON_MAC_APP_STORE_PROVISIONING_PROFILE`

The owner must also reserve the App Store Connect record, approve seller/legal
details, privacy answers, age rating, territories and any scope reduction. Never
place credentials or provisioning files in the repository.

TestFlight uploads (`testflight` input) are owner-approved since 2026-12-10, so
the signed sandbox build can be tested on real Macs. Since 2026-12-11 every
published release uploads automatically: `electron-release.yml` dispatches this
workflow from `main` with `release_tag` and `testflight`, and it builds that tag. Request separate owner
approval before submitting for review, scheduling or publishing.

## Rollback and delisting

Before publication, discard the private workflow artifacts and fix the branch.
After publication, stop sale in App Store Connect if immediate removal is
required. Otherwise fix or revert the code, obtain approval for a higher patch
version and submit that version; never move or recreate an existing version or
alter the direct-download update feed.

Lifecycle: `built -> validated -> submitted -> approved -> scheduled -> published -> verified`.
