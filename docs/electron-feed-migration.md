# Recovering the VoiceStudio-Labs Electron update feed

The shipped 0.5.10 Electron packages read the previous repository's feed. The
canonical 0.6.0 installers already point at `debpalash/VoiceStudio` (#4689).
Changing or rebuilding the canonical release is not needed to recover older
clients. The normal publication workflow now verifies the packaged
`resources/app-update.yml` (or its macOS bundle equivalent) against the release
repository before a package can be published. A nonpublishing rehearsal in
the canonical repository runs the same check; a fork rehearsal is not required
to point at the fork's feed unless it is publishing.

## One-time bridge (previous repository maintainers only)

1. Confirm the previous repository serves the 0.5.10 Stable manifests and there
   is no existing bridge. Record all five manifest names. Preserve any immutable
   Tauri sunset files already served there; never point `latest.json` or
   `latest-user.json` at Electron payloads. Do not copy upstream Tauri feeds into
   this repository if it did not serve them.
2. Stage the final **canonical** v0.6.0 feeds and their corresponding installer
   bytes in an empty directory. Copy the feeds as-is: their URLs are relative,
   so an old client will download the mirrored assets from the old repository.
   Use the release checksum list to confirm every selected file, and check each
   manifest's SHA-512 and size against the staged payload. Do not rebuild,
   repackage, or re-sign the mirrors.

   ```sh
   mkdir -p staged
   gh release download v0.6.0 --repo debpalash/VoiceStudio --dir staged \
     --pattern 'electron-stable-*.yml' --pattern 'VoiceStudio-0.6.0-win-*.exe*' \
     --pattern 'VoiceStudio-0.6.0-mac-*.zip*' --pattern 'VoiceStudio-0.6.0-mac-*.dmg*' \
     --pattern 'VoiceStudio-0.6.0-linux-x64.AppImage*' \
     --pattern 'VoiceStudio-0.6.0-linux-x64.deb' --pattern 'SHA256SUMS.txt'
   (cd staged && sha256sum --ignore-missing --check SHA256SUMS.txt)
   ```

   The five feeds are `electron-stable-win32-x64.yml`,
   `electron-stable-win32-arm64.yml`, `electron-stable-darwin-x64-mac.yml`,
   `electron-stable-darwin-arm64-mac.yml`, and
   `electron-stable-linux-x64-linux.yml`. Keep the old tagged releases and
   their blockmaps available for existing installs that request differential
   downloads. Generate a bridge checksum list covering exactly the copied files
   before publication, rather than advertising unrelated canonical assets there.
3. On the old repository create a **draft** Stable bridge for tag `v0.6.0`
   referencing the same canonical source commit, using assets staged above.
   Link the canonical release in its notes and explain that the previous repo
   serves this release only for migration. Inspect the draft manifest and size
   checks before marking it latest. Do not dispatch a new build or publish
   different binaries with the same tag. Keep the existing 0.5.10 release
   available. Publishing and making the bridge latest require that repository's
   release authority.
4. Verify the old latest/download URLs and the GitHub release API return the
   bridge feeds, then exercise a packaged legacy Stable and Beta client on at
   least Windows x64, macOS Apple Silicon and Linux x64 (Windows Arm64 and
   Intel macOS where available). Beta discovery may use the newest applicable
   stable manifest; confirm rather than publish a beta alias. Check that the
   newly installed app uses the canonical feed and preserves its data.
   Also test a Linux deb install and an AppImage external-update path;
   a beta AppImage's embedded external zsync lookup can remain bound to its old
   tag until the in-app update or manual reinstall.
5. If the bridge is not published or a legacy installer refuses it, use the
   [canonical release](https://github.com/debpalash/VoiceStudio/releases/tag/v0.6.0)
   and verify its checksum. Do not disable any signature or checksum check.

## Other distribution paths

- Shipped 0.5.10 install scripts and desktop fallback API looked at
  VoiceStudio-Labs. Use the current canonical install scripts; links embedded in
  the old copies do not track moves by themselves.
- Mobile GitHub release downloads and old support links are separate from the
  desktop manifests. Use the new release for direct downloads; store updates
  remain store-managed. An old support link alone is not evidence that the
  mobile app has a stranded in-app updater.
- Existing GHCR users on an old image namespace need to verify the current
  image name and repin in their compose files; a GitHub Release bridge does not
  retarget Docker pulls. Follow the [Docker install guide](install/docker.md).
- Homebrew uses its own tap and cask version/checksum. Track the tap separately
  in [#4698](https://github.com/debpalash/VoiceStudio/issues/4698).
- Archived `latest.json` and `latest-user.json` are frozen Tauri compatibility
  feeds, not the Electron update manifests. Keep them unchanged.
