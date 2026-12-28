# Developer check (run elevated): installs PawnIO if missing, then tests on the real hardware with the app stopped:
#   1) app\smu.py: read, set 30 W, read back, restore      2) this folder's service for ~20 s
#   3) with -Install, and only if both passed: installs the built setup of this version (dist\) with /update
# Results: %TEMP%\rx16-pawnio-test.json, rx16-service-test.json, rx16-pawnio-test.log
param([switch]$Install)
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$tmp = Join-Path $env:LOCALAPPDATA 'Temp'
$out = Join-Path $tmp 'rx16-pawnio-test.json'; $svcOut = Join-Path $tmp 'rx16-service-test.json'
Remove-Item $out, $svcOut -ErrorAction SilentlyContinue
Start-Transcript (Join-Path $tmp 'rx16-pawnio-test.log') -Force | Out-Null
if (-not (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO')) {
    winget install --id namazso.PawnIO --exact --source winget --accept-source-agreements --accept-package-agreements
    "winget exit: $LASTEXITCODE"
}
$api = 'http://127.0.0.1:47816/api'
function Stop-App { try { Invoke-RestMethod -Method Post "$api/quit" -ContentType 'application/json' -Body '{}' -TimeoutSec 3 | Out-Null } catch {}; Start-Sleep 3 }
$ok = $false; $installed = $false
try {
    Stop-App      # up to 1.5.0 the app uses WinRing0 on the same registers
    & "$root\app\python\python.exe" "$root\app\smu.py" --test $out
    $t = Get-Content $out -Raw | ConvertFrom-Json
    "smu test: set=$($t.set_30W) restored=$($t.restored) error=$($t.read_error)"
    if ($t.set_30W -and $t.restored) {
        $p = Start-Process "$root\app\python\pythonw.exe" "`"$root\app\x16power.pyw`" --background --no-tray" -PassThru
        Start-Sleep 8
        for ($i = 0; $i -lt 6; $i++) { try { $s = Invoke-RestMethod "$api/state" -TimeoutSec 5 } catch { "state: $_" }; Start-Sleep 2 }
        $s | Select-Object version, admin, effective, smu_error, ryzen, pm_ms, hw, config | ConvertTo-Json -Depth 5 | Set-Content $svcOut -Encoding UTF8
        $want = $s.config.tdp.($s.effective)
        $ok = $s.ryzen -and $s.pm_ms -ne $null -and (-not $s.config.tdp_enabled -or [Math]::Abs($s.ryzen.'STAPM LIMIT' - $want) -lt 0.5)
        "service test: ok=$ok version=$($s.version) mode=$($s.effective) want=$want limit=$($s.ryzen.'STAPM LIMIT')"
        Stop-App
        if (-not $p.HasExited) { $p.Kill() }
    }
    if ($ok -and $Install) {
        $ver = [regex]::Match((Get-Content "$root\app\x16power.pyw" -Raw), 'VERSION = "([\d.]+)"').Groups[1].Value
        "installing $ver"
        Start-Process "$root\dist\RX16 Control Center Setup $ver.exe" '/update' -Wait
        $installed = $true
    }
} finally {
    if (-not $installed) { Start-ScheduledTask -TaskName 'RX16 Control Center' }
    "finished ok=$ok installed=$installed"
    Stop-Transcript | Out-Null
}
