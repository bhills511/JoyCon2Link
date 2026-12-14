r"""Scripts for Steam-friendly Joy-Con hiding with HidHide.

Changing HidHide's configuration needs administrator rights (its control
device refuses a normal token). JoyCon2Link runs as a normal user, so a
one-time elevated setup installs:

* %ProgramFiles%\JoyCon2Link\HidHide\hidhide-helper.ps1 (admin-only folder)
* a scheduled task \JoyCon2Link\HidHide helper that runs it with highest
  privileges for the current user, started on demand with schtasks /run.

The helper takes one request from %LOCALAPPDATA%\JoyCon2Link\hidhide\request.json
(apply, restore, release_vendor, dryrun, dryrun_release or dryrun_scripts), validates it, and writes result.json. What it
changed is kept in %ProgramData%\JoyCon2Link\hidhide-saved.json so a crash can
be undone on the next start. It only ever hides Nintendo Switch 2 controller
HID nodes and only allow-lists JoyCon2Link.exe (or python.exe for source runs).
"""

HELPER_PS1 = r'''
param([string]$StateDir = (Join-Path $env:LOCALAPPDATA 'JoyCon2Link\hidhide'))
$ErrorActionPreference = 'Stop'
$cli = Join-Path $env:ProgramFiles 'Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe'
$saveDir = Join-Path $env:ProgramData 'JoyCon2Link'
$saved = Join-Path $saveDir 'hidhide-saved.json'
$reqPath = Join-Path $StateDir 'request.json'
$resPath = Join-Path $StateDir 'result.json'
$pattern = '(?i)(VID_057E&PID_(2066|2067|2069|2073))|(VID&0002057E_PID&(2066|2067|2069|2073))'
$vendorPrefix = 'USB\VID_057E&PID_'
$vendorMid = '&MI_01\'
$helperVersion = 2
function Get-VendorPid($instanceId) {
  # Joy-Con vendor interface (MI_01) instance id -> product id, else $null. Plain string
  # comparison, no regex, so no backslash escaping can go wrong.
  $id = [string]$instanceId
  if (-not $id.StartsWith($vendorPrefix, [StringComparison]::OrdinalIgnoreCase)) { return $null }
  $rest = $id.Substring($vendorPrefix.Length)
  $at = $rest.IndexOf($vendorMid, [StringComparison]::OrdinalIgnoreCase)
  if ($at -lt 0) { return $null }
  $hex = $rest.Substring(0, $at)
  if ($hex -notmatch '^[0-9A-Fa-f]{4}$') { return $null }
  return [Convert]::ToInt32($hex, 16)
}
function Get-VendorTargets($products) {
  $allowed = @(0x2066, 0x2067, 0x2069, 0x2073)
  $want = @($products | ForEach-Object { [int]$_ } | Where-Object { $allowed -contains $_ })
  $found = @()
  foreach ($d in @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue)) {
    $pid_ = Get-VendorPid $d.InstanceId
    if (($null -ne $pid_) -and ($want -contains $pid_)) { $found += [string]$d.InstanceId } }
  return $found
}
function Write-Result($ok, $msg, $hidden, $id, $cloak) {
  $o = [ordered]@{ id = $id; ok = [bool]$ok; message = $msg; hidden = @($hidden); cloak = $cloak; time = (Get-Date).ToString('o') }
  $o | ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 -LiteralPath $resPath
}
function Invoke-Cli([string[]]$a) { $o = & $cli @a 2>&1; return ,@($o | ForEach-Object { "$_" }) }
function Get-Quoted($lines, $flag) { foreach ($l in $lines) { if ($l -match ('^' + [regex]::Escape($flag) + ' "(.*)"\s*$')) { $Matches[1] } } }
function Get-Targets() {
  $json = (Invoke-Cli @('--dev-all')) -join "`n"
  $t = @()
  foreach ($g in ($json | ConvertFrom-Json)) { foreach ($d in $g.devices) {
    $p = [string]$d.deviceInstancePath
    if ($p -match $pattern) { $t += $p } } }
  return ,@($t | Select-Object -Unique)
}
$id = ''
try {
  $req = Get-Content -Raw -LiteralPath $reqPath | ConvertFrom-Json
  $id = [string]$req.id
  if (-not (Test-Path -LiteralPath $cli)) { Write-Result $false 'HidHide is not installed' @() $id ''; exit 2 }
  $cloakNow = ((Invoke-Cli @('--cloak-state')) -join '').Trim()
  switch ([string]$req.action) {
    'dryrun' {
      $all = @()
      foreach ($p in 0x2066, 0x2067, 0x2069, 0x2073) { $all += @(Get-VendorTargets @($p)) }
      Write-Result $true ("dry run; helper version " + $helperVersion + "; vendor nodes: " + ($all -join ' | ')) (Get-Targets) $id $cloakNow
    }
    'apply' {
      $exe = [string]$req.exe
      $leaf = [IO.Path]::GetFileName($exe).ToLowerInvariant()
      if (-not (Test-Path -LiteralPath $exe -PathType Leaf) -or ($leaf -notin @('joycon2link.exe', 'python.exe', 'pythonw.exe'))) {
        Write-Result $false ("refusing to allow-list " + $exe) @() $id $cloakNow; exit 3 }
      New-Item -ItemType Directory -Force -Path $saveDir | Out-Null
      if (Test-Path -LiteralPath $saved) { $state = Get-Content -Raw -LiteralPath $saved | ConvertFrom-Json }
      else {
        $state = [pscustomobject]@{ cloak = $cloakNow; apps = @(Get-Quoted (Invoke-Cli @('--app-list')) '--app-reg');
          devs = @(Get-Quoted (Invoke-Cli @('--dev-list')) '--dev-hide'); added_apps = @(); added_devs = @() }
        $state | ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 -LiteralPath $saved
      }
      $apps = @(Get-Quoted (Invoke-Cli @('--app-list')) '--app-reg')
      if ($apps -notcontains $exe) {
        Invoke-Cli @('--app-reg', $exe) | Out-Null
        if (@($state.added_apps) -notcontains $exe) { $state.added_apps = @($state.added_apps) + $exe } }
      $hiddenNow = @(Get-Quoted (Invoke-Cli @('--dev-list')) '--dev-hide')
      $targets = Get-Targets
      $new = @()
      foreach ($p in $targets) {
        if ($hiddenNow -notcontains $p) {
          Invoke-Cli @('--dev-hide', $p) | Out-Null
          $new += $p
          if (@($state.added_devs) -notcontains $p) { $state.added_devs = @($state.added_devs) + $p } } }
      Invoke-Cli @('--cloak-on') | Out-Null
      $state | ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 -LiteralPath $saved
      if ($req.restart_new -and $new.Count) { foreach ($p in $new) { & pnputil.exe /restart-device "$p" | Out-Null } }
      Write-Result $true ("hiding {0} Joy-Con HID node(s), {1} newly hidden; helper version {2}" -f $targets.Count, $new.Count, $helperVersion) $targets $id '--cloak-on'
    }
    'restore' {
      if (-not (Test-Path -LiteralPath $saved)) { Write-Result $true 'nothing to restore' @() $id $cloakNow; exit 0 }
      $state = Get-Content -Raw -LiteralPath $saved | ConvertFrom-Json
      foreach ($p in @($state.added_devs)) { if (@($state.devs) -notcontains $p) { Invoke-Cli @('--dev-unhide', $p) | Out-Null } }
      foreach ($a in @($state.added_apps)) { if (@($state.apps) -notcontains $a) { Invoke-Cli @('--app-unreg', $a) | Out-Null } }
      if ([string]$state.cloak -match 'off') { Invoke-Cli @('--cloak-off') | Out-Null } else { Invoke-Cli @('--cloak-on') | Out-Null }
      Remove-Item -LiteralPath $saved -Force
      Write-Result $true 'restored the previous HidHide settings' @() $id ([string]$state.cloak)
    }
    'release_vendor' {
      # Restart only the Joy-Con vendor (MI_01, WinUSB) interface of the named hand so a program
      # that grabbed it first lets go. Not a driver change; the HID interface is untouched.
      $targets = @(Get-VendorTargets $req.products)
      $n = 0; $bad = 0
      foreach ($t in $targets) {
        & pnputil.exe /restart-device "$t" 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) { $n++ } else { $bad++ } }
      Write-Result (($n -gt 0) -and ($bad -eq 0)) ("restarted {0} Joy-Con vendor interface(s), {1} failed; helper version {2}" -f $n, $bad, $helperVersion) $targets $id $cloakNow
    }
    'dryrun_release' {
      # Same matching as release_vendor, but nothing is restarted.
      $targets = @(Get-VendorTargets $req.products)
      Write-Result $true ("dry run: {0} Joy-Con vendor interface(s) would be restarted; helper version {1}" -f $targets.Count, $helperVersion) $targets $id $cloakNow
    }
    'dryrun_scripts' {
      Write-Result $true ("helper version " + $helperVersion) @() $id $cloakNow
    }
    default { Write-Result $false ("unknown action " + $req.action) @() $id $cloakNow; exit 4 }
  }
} catch { Write-Result $false ("helper failed: " + $_.Exception.Message) @() $id ''; exit 1 }
'''

RUN_HIDDEN_VBS = r'''Set sh = CreateObject("WScript.Shell")
dir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
WScript.Quit sh.Run("powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & dir & "\hidhide-helper.ps1""", 0, True)
'''

INSTALL_PS1 = r'''
param([string]$Source, [string]$User, [switch]$Remove)
$ErrorActionPreference = 'Stop'
$dest = Join-Path $env:ProgramFiles 'JoyCon2Link\HidHide'
$out = Join-Path $Source 'install-result.txt'
try {
  if ($Remove) {
    Unregister-ScheduledTask -TaskPath '\JoyCon2Link\' -TaskName 'HidHide helper' -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force -LiteralPath $dest -ErrorAction SilentlyContinue
    'removed' | Set-Content -LiteralPath $out; exit 0 }
  New-Item -ItemType Directory -Force -Path $dest | Out-Null
  Copy-Item -LiteralPath (Join-Path $Source 'hidhide-helper.ps1') -Destination $dest -Force
  Copy-Item -LiteralPath (Join-Path $Source 'run-hidden.vbs') -Destination $dest -Force
  $pd = Join-Path $env:ProgramData 'JoyCon2Link'
  New-Item -ItemType Directory -Force -Path $pd | Out-Null
  & icacls.exe $pd /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
  $vbs = Join-Path $dest 'run-hidden.vbs'
  $a = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('"' + $vbs + '"')
  $p = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Highest
  $s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -MultipleInstances Queue
  Register-ScheduledTask -TaskPath '\JoyCon2Link\' -TaskName 'HidHide helper' -Action $a -Principal $p -Settings $s -Force | Out-Null
  'ok' | Set-Content -LiteralPath $out
} catch { ('failed: ' + $_.Exception.Message) | Set-Content -LiteralPath $out; exit 1 }
'''
