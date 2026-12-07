# Cross-platform flow tests: network/process calls are mocked. Windows NSIS
# execution itself requires a Windows release smoke test.
$ErrorActionPreference = 'Stop'
$source = Get-Content "$PSScriptRoot/../../scripts/install.ps1" -Raw
$requiredVersionLines = @(
    '$vsVersion = $Version',
    '$vsVersion = (Get-Content',
    '$asset = "$prefix-$vsVersion-win-x64.exe"'
)
foreach ($line in $requiredVersionLines) {
    if (-not $source.Contains($line)) { throw "Installer version must be isolated from PowerShell's Version parameter: $line" }
}
$tokens = $null; $parseErrors = $null
$null = [Management.Automation.Language.Parser]::ParseInput($source, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw ($parseErrors | Out-String) }
# Remove only the platform check to exercise the Windows flow on macOS/Linux.
if ([Environment]::OSVersion.Platform -ne 'Win32NT') { $source = $source.Replace("if ([Environment]::OSVersion.Platform -ne 'Win32NT') { throw 'Use install.sh on macOS or Linux.' }", '') }
$installer = [scriptblock]::Create($source)
$env:PROCESSOR_ARCHITECTURE = 'AMD64'
$env:VOICESTUDIO_VERSION = ''
$env:VOICESTUDIO_INSTALL_MODE = ''
$script:urls = [Collections.Generic.List[string]]::new()
$script:launched = $false
$script:corrupt = $false
$script:cancel = $false
$script:rateLimited = $false
$script:legacyResponse = $false
$script:noArmAsset = $false
function Invoke-RestMethod($Uri) {
    $script:urls.Add($Uri)
    if ($script:rateLimited) { throw 'GitHub quota exceeded' }
    return @{ tag_name = 'v1.2.3' }
}
function Invoke-WebRequest($Uri, $OutFile, [switch]$UseBasicParsing) {
    $script:urls.Add($Uri)
    if ($script:noArmAsset -and $Uri -like '*win-arm64*') { throw '404 Not Found' }
    if ($Uri.EndsWith('/latest')) {
        $target = [uri]'https://github.com/VoiceStudio-Labs/VoiceStudio/releases/tag/v1.2.3'
        if ($script:legacyResponse) { return @{ BaseResponse = @{ ResponseUri = $target } } }
        return @{ BaseResponse = @{ RequestMessage = @{ RequestUri = $target } } }
    }
    if ($Uri.EndsWith('.exe')) {
        [IO.File]::WriteAllText($OutFile, 'fixture installer')
        $script:downloaded = $OutFile
    } else {
        $hash = (Get-FileHash $script:downloaded -Algorithm SHA256).Hash
        if ($script:corrupt) { $hash = '0' * 64 }
        [IO.File]::WriteAllText($OutFile, "$hash  $([IO.Path]::GetFileName($script:downloaded))")
    }
}
function Start-Process($FilePath, [switch]$Wait, [switch]$PassThru, $ArgumentList) {
    if (-not (Test-Path $FilePath)) { throw 'Installer missing' }
    $script:launched = $true
    $script:launchCount++
    $script:lastArguments = $ArgumentList
    return @{ ExitCode = $(if ($script:cancel) { 1 } else { 0 }) }
}
foreach ($version in @('', 'v1.0.0')) {
    $script:urls.Clear(); $script:launched = $false
    & $installer -Version $version
    if (-not $script:launched) { throw 'Setup was not launched' }
    $selected = if ($version) { '1.0.0' } else { '1.2.3' }
    if (-not ($script:urls -match "download/v$selected/VoiceStudio-$selected-win-x64.exe")) { throw 'Wrong package selected' }
    if ($version -and ($script:urls -match '/latest')) { throw 'Pinned version consulted latest' }
    if (Test-Path $script:downloaded) { throw 'Temporary installer not cleaned up' }
}
# Releases up to v0.5.7-beta.3 named their installers VoiceStudio-Electron-*.
foreach ($case in @(@('0.5.6', 'VoiceStudio-Electron'), @('0.5.7-beta.3', 'VoiceStudio-Electron'), @('0.5.7-beta.4', 'VoiceStudio'), @('0.5.7', 'VoiceStudio'))) {
    $script:urls.Clear(); $script:launched = $false
    & $installer -Version $case[0]
    if (-not $script:launched) { throw "Setup was not launched for $($case[0])" }
    if (-not ($script:urls -contains "https://github.com/VoiceStudio-Labs/VoiceStudio/releases/download/v$($case[0])/$($case[1])-$($case[0])-win-x64.exe")) { throw "Wrong package name for $($case[0])" }
}
# Windows on ARM prefers the native build and falls back to x64 (emulated) when a
# release has no ARM64 installer. PROCESSOR_ARCHITEW6432 covers an emulated x64
# PowerShell on ARM hardware.
foreach ($armEnv in @(@('ARM64', ''), @('AMD64', 'ARM64'))) {
    $env:PROCESSOR_ARCHITECTURE = $armEnv[0]; $env:PROCESSOR_ARCHITEW6432 = $armEnv[1]
    $script:noArmAsset = $false; $script:urls.Clear(); $script:launched = $false
    & $installer -Version '1.0.0'
    if (-not $script:launched) { throw 'ARM64 setup was not launched' }
    if (-not ($script:urls -match 'download/v1\.0\.0/VoiceStudio-1\.0\.0-win-arm64\.exe')) { throw 'ARM64 host must install the native build' }
    $script:noArmAsset = $true; $script:urls.Clear(); $script:launched = $false
    & $installer -Version '1.0.0'
    if (-not $script:launched) { throw 'ARM64 fallback did not launch setup' }
    if (-not ($script:urls -match 'download/v1\.0\.0/VoiceStudio-1\.0\.0-win-x64\.exe')) { throw 'ARM64 host must fall back to the x64 build' }
}
$script:noArmAsset = $false
$env:PROCESSOR_ARCHITECTURE = 'AMD64'; $env:PROCESSOR_ARCHITEW6432 = ''
$script:rateLimited = $true
foreach ($legacy in @($true, $false)) {
    $script:legacyResponse = $legacy
    $script:urls.Clear(); $script:launched = $false; $script:downloaded = $null; $script:launchCount = 0
    & $installer -Silent
    if (-not $script:launched -or $script:launchCount -ne 1) { throw 'Fallback must launch setup exactly once' }
    if (-not ($script:urls -match 'download/v1\.2\.3/VoiceStudio-1\.2\.3-win-x64\.exe')) { throw 'Rate-limit fallback selected wrong package' }
    if ($script:lastArguments -notcontains '/S') { throw 'Silent fallback lost its setup flag' }
    if (Test-Path $script:downloaded) { throw 'Fallback left its temporary installer behind' }
}
$script:rateLimited = $false
$script:corrupt = $true; $script:launched = $false
try { & $installer -Version '1.2.3'; throw 'Checksum accepted' } catch {
    if ($_.Exception.Message -notmatch 'Checksum mismatch') { throw }
}
if ($script:launched) { throw 'Corrupt installer launched' }
$script:corrupt = $false; $script:cancel = $true
try { & $installer -Version '1.2.3'; throw 'Cancellation accepted' } catch {
    if ($_.Exception.Message -notmatch 'cancelled') { throw }
}
Write-Output 'PASS: PowerShell latest, pinned version, checksum refusal, cancellation, and cleanup'
$uninstallRoot = Join-Path ([IO.Path]::GetTempPath()) ('vs-uninstall-test-' + [Guid]::NewGuid())
New-Item -ItemType Directory -Path $uninstallRoot | Out-Null
$script:uninstaller = Join-Path $uninstallRoot 'Uninstall VoiceStudio.exe'
[IO.File]::WriteAllText($script:uninstaller, 'fixture')
function Get-ItemProperty($Path, $ErrorAction) {
    return @(
        @{ DisplayName = 'VoiceStudio'; UninstallString = 'MsiExec.exe /X{legacy-tauri}' },
        @{ DisplayName = $script:displayName; UninstallString = '"' + $script:uninstaller + '" /currentuser' },
        @{ DisplayName = $script:displayName; UninstallString = '"' + $script:uninstaller + '" /allusers' },
        @{ DisplayName = 'VoiceStudio'; UninstallString = 'MsiExec.exe /X{other-legacy}' }
    )
}
try {
    $script:displayName = 'VoiceStudio 0.5.4'
    $script:cancel = $false; $script:launched = $false; $script:urls.Clear(); $script:launchCount = 0
    & $installer -Uninstall -Silent
    if ($script:launchCount -ne 1 -or $script:lastArguments -notcontains '/S' -or $script:lastArguments -notcontains '/currentuser') { throw 'Expected exactly one silent Electron uninstall' }
    if (-not $script:launched -or $script:urls.Count) { throw 'Uninstall must launch registered setup without downloading' }
    $script:displayName = 'VoiceStudio'
    $script:cancel = $true
    try { & $installer -Uninstall; throw 'Uninstall cancellation accepted' } catch {
        if ($_.Exception.Message -notmatch 'cancelled') { throw }
    }
    try { & $installer -Uninstall -Main; throw 'Conflicting modes accepted' } catch {
        if ($_.Exception.Message -notmatch 'cannot be combined') { throw }
    }
    Write-Output 'PASS: registered uninstall, no downloads, cancellation, conflicting modes'
} finally {
    Remove-Item -LiteralPath $uninstallRoot -Recurse -Force
}

# Exercise main's actual checkout path. MSVC rejected this exact dependency
# path at 265 characters with the previous GUID-prefixed scratch directory.
$script:cancel = $false
function git {
    param([Parameter(ValueFromRemainingArguments)] [string[]]$Arguments)
    if ($Arguments[0] -eq 'clone') {
        $checkout = $Arguments[-1]
        $leaf = Split-Path (Split-Path $checkout -Parent) -Leaf
        $windowsCheckout = "C:\Users\runneradmin\AppData\Local\Temp\$leaf\source"
        $library = "$windowsCheckout\native\desktop-bridge\target\x86_64-pc-windows-msvc\release\build\rustls-platform-verifier\8fcc12423317bf98\out\librustls_platform_verifier-8fcc12423317bf98.rlib"
        if ($library.Length -ge 260) { throw "MSVC cannot link the installer's dependency path ($($library.Length) characters)." }
        New-Item -ItemType Directory -Path (Join-Path $checkout 'electron/release') -Force | Out-Null
        [IO.File]::WriteAllText((Join-Path $checkout 'package.json'), '{"version":"1.2.3"}')
        [IO.File]::WriteAllText((Join-Path $checkout 'electron/release/VoiceStudio-1.2.3-win-x64.exe'), 'fixture')
    }
    $global:LASTEXITCODE = 0
}
function node { $global:LASTEXITCODE = 0 }
function bun { $global:LASTEXITCODE = 0 }
function cargo { $global:LASTEXITCODE = 0 }
function uv { $global:LASTEXITCODE = 0 }
$script:launched = $false
& $installer -Main -Silent
if (-not $script:launched) { throw 'Main build did not launch setup' }
Write-Output 'PASS: main build scratch directory stays within MSVC path limits'
