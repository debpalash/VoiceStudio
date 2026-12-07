param([Parameter(Mandatory)][string]$Tag, [Parameter(Mandatory)][string]$Downloads, [Parameter(Mandatory)][string]$Output)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
if ($Tag -cnotmatch '^v(\d+)\.(\d+)\.(\d+)(?:-beta\.([1-9]\d*))?$') { throw "Invalid release tag" }
# Keep the Store-reserved revision at zero and order betas before their stable release.
$stage = if ($Matches[4]) { [int]$Matches[4] } else { 99 }
if ($Tag.Contains('-beta.') -and $stage -ge 99) { throw "Beta number exceeds Store version range" }
$version = [version]::new(1 + [int]$Matches[1], [int]$Matches[2], 100 * [int]$Matches[3] + $stage, 0)
if ($version.Major -gt 65535 -or $version.Minor -gt 65535 -or $version.Build -gt 65535) { throw "Version exceeds MSIX limits" }
$makeappx = (Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\makeappx.exe" |
    Sort-Object { [version]$_.Directory.Parent.Name } -Descending | Select-Object -First 1).FullName
$checksums = Get-Content (Join-Path $Downloads 'SHA256SUMS.txt')
$root = New-Item -ItemType Directory (Join-Path $env:RUNNER_TEMP ([guid]::NewGuid()))
$packages = New-Item -ItemType Directory (Join-Path $root 'packages')
New-Item -ItemType Directory -Force $Output | Out-Null
Add-Type -AssemblyName System.Drawing
foreach ($arch in 'x64','arm64') {
    $filename = "VoiceStudio-$($Tag.Substring(1))-win-$arch.exe"
    $installer = Join-Path $Downloads $filename
    if (!(Test-Path $installer) -and $arch -eq 'arm64') { continue }
    $expected = @(foreach ($line in $checksums) {
        if ($line -cmatch ('^([0-9a-fA-F]{64})\s+\*?' + [regex]::Escape($filename) + '$')) { $Matches[1] }
    })
    if ($expected.Count -ne 1 -or (Get-FileHash $installer).Hash -ne $expected[0]) { throw "Checksum mismatch for $filename" }
    $outer = Join-Path $root "$arch-nsis"
    $payload = Join-Path $root "$arch-app"
    & 7z x -y "-o$outer" $installer '$PLUGINSDIR/app*.7z'
    $archives = @(Get-ChildItem -LiteralPath (Join-Path $outer '$PLUGINSDIR') -Filter 'app*.7z')
    if ($archives.Count -ne 1) { throw "Expected one Electron payload in $filename" }
    & 7z x -y "-o$payload" $archives[0].FullName
    if (!(Test-Path "$payload/VoiceStudio.exe") -or !(Test-Path "$payload/resources/app.asar")) { throw "Incomplete Electron package" }
    # The updater checks for this file before allowing any direct-download update.
    Remove-Item -LiteralPath "$payload/resources/app-update.yml" -ErrorAction Stop
    [xml]$manifest = Get-Content -Raw "$PSScriptRoot/../store/windows/AppxManifest.xml"
    $manifest.Package.Identity.Version = $version.ToString()
    $manifest.Package.Identity.ProcessorArchitecture = $arch
    $manifest.Save("$payload/AppxManifest.xml")
    New-Item -ItemType Directory -Force "$payload/Assets" | Out-Null
    $logo = [Drawing.Image]::FromFile("$payload/resources/brand/icon.png")
    try {
        foreach ($asset in @{StoreLogo=50; Square150=150; Square44=44}.GetEnumerator()) {
            $bitmap = [Drawing.Bitmap]::new($logo, [int]$asset.Value, [int]$asset.Value)
            try { $bitmap.Save("$payload/Assets/$($asset.Key).png", [Drawing.Imaging.ImageFormat]::Png) } finally { $bitmap.Dispose() }
        }
    } finally { $logo.Dispose() }
    & $makeappx pack /d $payload /p "$packages/VoiceStudio-$arch.msix" /o
}
$bundle = Join-Path $root "VoiceStudio-$version.msixbundle"
& $makeappx bundle /d $packages.FullName /p $bundle /bv $version.ToString() /o
Compress-Archive -LiteralPath $bundle -DestinationPath "$root/upload.zip"
Move-Item "$root/upload.zip" "$Output/VoiceStudio-$version.msixupload"
