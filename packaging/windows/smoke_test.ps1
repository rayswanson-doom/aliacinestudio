# Launch the built exe the way a user would, with NO ffmpeg/python/node on PATH, and verify it.
param(
  [Parameter(Mandatory = $true)][string]$ExePath,
  [int]$Port = 18765,
  [string]$LogDir = "smoke-logs"
)
$ErrorActionPreference = "Stop"
$ExePath = (Resolve-Path $ExePath).Path
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("aliacine-smoke-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
$failures = @()
function Fail($msg) { $script:failures += $msg; Write-Host "FAIL: $msg" -ForegroundColor Red }

$oldPath, $oldHome = $env:PATH, $env:ALIACINE_STUDIO_HOME
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"   # proves nothing external is needed
$env:ALIACINE_STUDIO_HOME = $tmp
$proc = $null
try {
  # 1. Import graph, bundled ffmpeg, ffprobe shim, every upstream module importable
  $ErrorActionPreference = "Continue"   # PS 5.1 turns native stderr lines into errors otherwise
  & $ExePath --check 2>&1 | Tee-Object -FilePath (Join-Path $tmp "check.txt") | ForEach-Object { Write-Host $_ }
  $checkExit = $LASTEXITCODE
  $ErrorActionPreference = "Stop"
  if ($checkExit -ne 0) { Fail "--check exited with $checkExit" }

  # 2. Real server start
  $out = Join-Path $tmp "out.txt"; $err = Join-Path $tmp "err.txt"
  $proc = Start-Process -FilePath $ExePath -ArgumentList @("--no-browser", "--port", $Port) `
          -PassThru -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden
  $base = "http://127.0.0.1:$Port"
  $up = $false
  for ($i = 0; $i -lt 120 -and -not $up; $i++) {   # one-file builds unpack first: allow time
    Start-Sleep -Seconds 1
    if ($proc.HasExited) { break }
    try { $up = (Invoke-WebRequest "$base/api/health" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch {}
  }
  if (-not $up) { Fail "server did not answer /api/health" }
  else {
    foreach ($p in @("/", "/favicon.ico")) {
      try { $r = Invoke-WebRequest "$base$p" -UseBasicParsing -TimeoutSec 10
            if ($r.StatusCode -ne 200) { Fail "GET $p -> $($r.StatusCode)" } }
      catch { Fail "GET $p failed: $($_.Exception.Message)" }
    }
    # 3. Data must live in the per-user data dir, never inside the app bundle
    foreach ($name in @(".working_dir", ".agnes_config")) {
      if (-not (Test-Path (Join-Path $tmp $name))) { Fail "$name not created under ALIACINE_STUDIO_HOME" }
    }
    $bundles = @((Split-Path $ExePath)) + @(Get-ChildItem $env:TEMP -Directory -Filter "_MEI*" -ErrorAction SilentlyContinue | ForEach-Object FullName)
    foreach ($b in $bundles) {
      $leak = Get-ChildItem $b -Recurse -Force -Directory -ErrorAction SilentlyContinue |
              Where-Object { $_.Name -in @(".working_dir", ".agnes_config") }
      if ($leak) { Fail "data directory created inside the app bundle: $($leak[0].FullName)" }
    }
  }
  # 4. Which ffmpeg did upstream resolve?
  Start-Sleep -Seconds 1
  $log = (Get-Content $out, $err -Raw -ErrorAction SilentlyContinue) -join "`n"
  if ($log -notmatch "ffmpeg resolved") { Fail "upstream did not log 'ffmpeg resolved'" }
  if ($log -match "ffmpeg NOT found") { Fail "upstream could not find ffmpeg" }
}
finally {
  if ($proc -and -not $proc.HasExited) { & taskkill /PID $proc.Id /T /F | Out-Null }
  $env:PATH, $env:ALIACINE_STUDIO_HOME = $oldPath, $oldHome
  New-Item -ItemType Directory -Force $LogDir | Out-Null
  Get-ChildItem $tmp -Filter *.txt -ErrorAction SilentlyContinue | Copy-Item -Destination $LogDir -ErrorAction SilentlyContinue
  if (Test-Path (Join-Path $tmp "logs")) { Copy-Item (Join-Path $tmp "logs\*") $LogDir -ErrorAction SilentlyContinue }
}
if ($failures.Count -gt 0) {
  Write-Host "`nSMOKE TEST FAILED ($($failures.Count)); logs in $LogDir"; exit 1
}
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "`nSMOKE TEST PASSED"
