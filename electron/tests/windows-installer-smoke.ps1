# Installs the NSIS installer electron-builder just built, silently and per-user,
# into a scratch folder, then fails unless VoiceStudio.exe is there (#4700: the
# Windows on ARM installer finished without installing the app). The packaged
# smoke test runs the unpacked app, so only this step exercises the installer.
# CI only: it writes an uninstall entry for the current user and removes it.
param([string]$Release = (Join-Path $PSScriptRoot '../release'))
$ErrorActionPreference = 'Stop'
$installers = @(Get-ChildItem (Join-Path $Release 'VoiceStudio-*.exe') | Where-Object { $_.Name -notlike '*__uninstaller*' })
if ($installers.Count -ne 1) { throw "Expected one installer in $Release, found $($installers.Count)" }
$installer = $installers[0]
$target = Join-Path ([IO.Path]::GetTempPath()) "voicestudio-install-check-$PID"
$process = Start-Process $installer.FullName -ArgumentList '/S', '/currentuser', "/D=$target" -Wait -PassThru
if ($process.ExitCode -ne 0) { throw "$($installer.Name) exited with $($process.ExitCode)" }
$app = Join-Path $target 'VoiceStudio.exe'
if (-not (Test-Path $app)) {
    Get-ChildItem -Recurse -Depth 1 $target -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName }
    throw "$($installer.Name) finished but installed no VoiceStudio.exe into $target"
}
Write-Output "PASS: $($installer.Name) installed $app"
$uninstaller = Join-Path $target 'Uninstall VoiceStudio.exe'
if (Test-Path $uninstaller) { Start-Process $uninstaller -ArgumentList '/S', '/currentuser' -Wait | Out-Null }
