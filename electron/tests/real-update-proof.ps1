param([string]$Arch, [string]$Mode, [string]$Old, [string]$New, [string]$Data = 'all', [string]$Busy = 'none')
$ErrorActionPreference = 'Stop'
$repo = 'debpalash/VoiceStudio'
function Published([string]$version) {
  $name = "VoiceStudio-$version-win-$Arch.exe"
  $dir = Join-Path $env:RUNNER_TEMP "rel-$version"
  gh release download "v$version" -R $repo -p $name -D $dir
  if ($LASTEXITCODE) { throw "download $name" }
  $want = gh release view "v$version" -R $repo --json assets --jq ".assets[]|select(.name==`"$name`")|.digest"
  $got = 'sha256:' + (Get-FileHash (Join-Path $dir $name)).Hash.ToLower()
  if ($want -ne $got) { throw "checksum $name" }
  Join-Path $dir $name
}
$oldExe = Published $Old
if ($New -eq 'rehearsal') {
  $dir = Join-Path $env:RUNNER_TEMP 'rehearsal'
  gh run download $env:DRAFT_RUN -R $repo -n "electron-release-win32-$Arch" -D $dir
  if ($LASTEXITCODE) { throw 'download rehearsal' }
  $newExe = @(Get-ChildItem $dir -Recurse -Filter 'VoiceStudio-*.exe' | Where-Object Name -notlike '*__uninstaller*')[0].FullName
} else { $newExe = Published $New }
$app = 'C:\VoiceStudio'
function Run([string]$exe, [string[]]$with) {
  $t = Get-Date; $p = Start-Process $exe -ArgumentList $with -PassThru
  if (-not $p.WaitForExit(150000)) {
    Write-Host "HUNG $(Split-Path $exe -Leaf)"
    Add-Type 'using System;using System.Text;using System.Runtime.InteropServices;public class W{public delegate bool F(IntPtr h,IntPtr l);[DllImport("user32")]public static extern bool EnumWindows(F f,IntPtr l);[DllImport("user32")]public static extern bool EnumChildWindows(IntPtr p,F f,IntPtr l);[DllImport("user32",CharSet=CharSet.Unicode)]public static extern int GetWindowText(IntPtr h,StringBuilder s,int n);[DllImport("user32")]public static extern bool IsWindowVisible(IntPtr h);[DllImport("user32")]public static extern uint GetWindowThreadProcessId(IntPtr h,out uint p);public static string T(IntPtr h){var s=new StringBuilder(900);GetWindowText(h,s,900);return s.ToString();}public static void Dump(){EnumWindows((h,l)=>{if(IsWindowVisible(h)&&T(h)!=""){uint p;GetWindowThreadProcessId(h,out p);Console.WriteLine("WINDOW pid "+p+": "+T(h));EnumChildWindows(h,(c,m)=>{if(T(c)!="")Console.WriteLine("WINDOW    "+T(c));return true;},IntPtr.Zero);}return true;},IntPtr.Zero);}}'
    [W]::Dump()
    Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'VoiceStudio|old-uninst|Un_|nsis' } | ForEach-Object { Write-Host "PROCESS $($_.ProcessId) $($_.Name) $($_.CommandLine)" }
    Write-Host "STATE app exe present: $(Test-Path "$app\VoiceStudio.exe"); top: $((Get-ChildItem $app -ErrorAction SilentlyContinue | Select-Object -First 12).Name -join ', ')"
    if ($names) { Survey 'while hung' | Out-Null }
    throw "$exe did not finish"
  }
  Write-Output ("  exit {0} after {1:n0}s: {2} {3}" -f $p.ExitCode, ((Get-Date) - $t).TotalSeconds, (Split-Path $exe -Leaf), ($with -join ' '))
  if ($p.ExitCode) { throw "exit $($p.ExitCode)" }
}
Run $oldExe @('/S', "/$Mode", "/D=$app")
function Build { (Get-FileHash "$app\resources\app.asar").Hash.Substring(0, 12) }
$before = Build
$folder = "$app\Environment\VoiceStudio"
$names = @('data\omnivoice.db', 'data\voices\Leo voice.wav', "data\voices\$([char]0x58F0)$([char]0x97F3).wav", 'data\outputs\take 1.wav', 'project\.venv\Scripts\python.exe', 'models\hub\blobs\big.bin', ('data\' + ('deep-folder-name-for-a-long-path\' * $(if ($Data -eq 'all') { 5 } else { 1 })) + 'note.txt')) + (1..3000 | ForEach-Object { "project\.venv\Lib\site-packages\pkg$($_ % 60)\file$_.py" })
if ($Data -eq 'none') { $names = @() }
foreach ($n in $names) { $f = Join-Path $folder $n; [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($f)) | Out-Null; [IO.File]::WriteAllText($f, "user data $n") }
if ($names) { [IO.File]::WriteAllBytes("$folder\models\hub\blobs\big.bin", [byte[]]::new(300MB))
[IO.File]::WriteAllText("$app\my notes.txt", 'user data at the top') }
function Survey([string]$when) {
  $kept = 0; $lost = @()
  foreach ($n in $names) {
    $f = Join-Path $folder $n
    $ok = [IO.File]::Exists($f) -and $(if ($n -like '*big.bin') { ([IO.FileInfo]$f).Length -eq 300MB } else { [IO.File]::ReadAllText($f) -eq "user data $n" })
    if ($ok) { $kept++ } else { $lost += $n }
  }
  $top = Test-Path "$app\my notes.txt"
  Write-Host "RESULT $when ($Arch $Mode $Old -> $New): kept $kept of $($names.Count), top-level note kept: $top"
  if ($lost) { Write-Host "  lost e.g. $($lost[0..4] -join ', ')" }
  $lost.Count -eq 0 -and ($top -or -not $names)
}
$lock = $null; $server = $null
if ($Busy -eq 'app') { Start-Process "$app\VoiceStudio.exe"; Start-Sleep 25 }
if ($Busy -eq 'server') {
  Copy-Item "$env:SystemRoot\System32\PING.EXE" "$folder\project\.venv\Scripts\server.exe"
  $server = Start-Process "$folder\project\.venv\Scripts\server.exe" -ArgumentList '-n', '9999', '127.0.0.1' -WorkingDirectory "$folder\project" -PassThru
  Start-Sleep 3
}
if ($Busy -eq 'locked') { $lock = [IO.File]::Open("$folder\data\voices\Leo voice.wav", 'Open', 'Read', 'Read') }
Write-Host "BUSY $Busy; app processes: $(@(Get-Process VoiceStudio -ErrorAction SilentlyContinue).Count); server running: $($server -and -not $server.HasExited)"
if ($Busy -eq 'locked') {
  $p = Start-Process $newExe -ArgumentList '--updated', '/S' -PassThru
  $done = $p.WaitForExit(150000)
  Write-Host "LOCKED finished: $done, exit $(if ($done) { $p.ExitCode }), app version now $((Get-Item "$app\VoiceStudio.exe" -ErrorAction SilentlyContinue).VersionInfo.ProductVersion)"
  $ok = Survey 'with a file in use'
  $lock.Dispose()
  if (-not $done -or -not $ok -or -not (Test-Path "$app\VoiceStudio.exe")) { throw 'a file in use broke the update' }
}
# Exactly what electron-updater runs when a downloaded update installs on quit: no folder, no scope.
Run $newExe @('--updated', '/S')
Write-Host "AFTER $Busy; app processes: $(@(Get-Process VoiceStudio -ErrorAction SilentlyContinue).Count); server running: $($server -and -not $server.HasExited)"
$after = Build
Write-Host "app version $before -> $after (Windows shows $((Get-Item "$app\VoiceStudio.exe").VersionInfo.ProductVersion))"
if ($before -eq $after) { throw 'the app was not updated' }
$kept = Survey 'after the update'
if ($New -eq '0.6.2') {
  if ($kept -and $names) { throw 'control: expected the released installer to lose the data' }
  Write-Host 'CONTROL: the released installer loses the data'; exit 0
}
if (-not $kept) { throw 'data lost by the update' }
Run "$app\Uninstall VoiceStudio.exe" @('/S', "/$Mode")
foreach ($i in 1..120) { if (-not (Test-Path "$app\VoiceStudio.exe") -and -not (Test-Path "$app\Uninstall VoiceStudio.exe")) { break }; Start-Sleep 1 }
Start-Sleep 15
if (Test-Path "$app\VoiceStudio.exe") { throw 'the app was not uninstalled' }
if (-not (Survey 'after the uninstall')) { throw 'data lost by the uninstall' }
Write-Host 'PASS'
