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

$oldPath = $env:PATH
$oldHome = $env:ALIACINE_STUDIO_HOME
$oldUnbuffered = $env:PYTHONUNBUFFERED
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"   # proves nothing external is needed
$env:ALIACINE_STUDIO_HOME = $tmp
$env:PYTHONUNBUFFERED = "1"
$proc = $null
try {
  # 1. Import graph, bundled ffmpeg, ffprobe shim, every upstream module importable
  $ErrorActionPreference = "Continue"   # PS 5.1 turns native stderr lines into errors otherwise
  & $ExePath --check 2>&1 | Tee-Object -FilePath (Join-Path $tmp "check.txt") | ForEach-Object { Write-Host $_ }
  $checkExit = $LASTEXITCODE
  $ErrorActionPreference = "Stop"
  if ($checkExit -ne 0) { Fail "--check exited with $checkExit" }

  # 2. Real server start
  $out = Join-Path $tmp "out.txt"
  $err = Join-Path $tmp "err.txt"
  $proc = Start-Process -FilePath $ExePath -ArgumentList @("--no-browser", "--port", $Port) `
          -PassThru -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden
  $base = "http://127.0.0.1:$Port"
  $up = $false
  for ($i = 0; $i -lt 120 -and -not $up; $i++) {   # one-file builds unpack first: allow time
    Start-Sleep -Seconds 1
    if ($proc.HasExited) { break }
    foreach ($probe in @("/api/health", "/openapi.json")) {
      try {
        if ((Invoke-WebRequest "$base$probe" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200) {
          $up = $true
          break
        }
      } catch {}
    }
  }
  if (-not $up) { Fail "server did not answer /api/health or /openapi.json" }
  else {
    foreach ($p in @("/", "/favicon.ico")) {
      try {
        $r = Invoke-WebRequest "$base$p" -UseBasicParsing -TimeoutSec 10
        if ($r.StatusCode -ne 200) { Fail "GET $p -> $($r.StatusCode)" }
      } catch {
        Fail "GET $p failed: $($_.Exception.Message)"
      }
    }
    # 2b. Studio workspace: page, API, and an upload that must land in the data dir
    try {
      $page = Invoke-WebRequest "$base/studio/" -UseBasicParsing -TimeoutSec 10
      if ($page.StatusCode -ne 200 -or $page.Content -notmatch "AliaCineStudio") {
        Fail "/studio/ did not return the AliaCineStudio page"
      }
      if ($page.Headers["Content-Security-Policy"] -notmatch "default-src 'none'") {
        Fail "/studio/ is missing its Content-Security-Policy"
      }
      foreach ($asset in @("studio.css", "studio.js", "favicon.svg")) {
        $r = Invoke-WebRequest "$base/studio/$asset" -UseBasicParsing -TimeoutSec 10
        if ($r.StatusCode -ne 200) { Fail "GET /studio/$asset -> $($r.StatusCode)" }
      }
      $caps = Invoke-RestMethod "$base/api/studio/capabilities" -TimeoutSec 10
      if ($caps.brand -ne "AliaCineStudio") { Fail "capabilities brand was '$($caps.brand)'" }

      # Draw a 64x64 PNG with the built-in drawing library (nothing to corrupt, nothing to download).
      Add-Type -AssemblyName System.Drawing
      $bmp = New-Object System.Drawing.Bitmap 64, 64
      $gfx = [System.Drawing.Graphics]::FromImage($bmp)
      $gfx.Clear([System.Drawing.Color]::FromArgb(245, 165, 36))
      $gfx.Dispose()
      $ms = New-Object System.IO.MemoryStream
      $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
      $bmp.Dispose()
      $png = $ms.ToArray()
      $ms.Dispose()

      $hdr = @{ "X-AliaCine-Client" = "studio"; "X-Filename" = "smoke.png" }
      $ref = Invoke-RestMethod "$base/api/studio/references/start_frame" -Method Post -Body $png -ContentType "application/octet-stream" -Headers $hdr -TimeoutSec 15
      if ($ref.width -ne 64 -or $ref.aspect -ne "1:1") {
        Fail "upload metadata wrong: $($ref | ConvertTo-Json -Compress)"
      }
      $denied = $false
      try {
        Invoke-RestMethod "$base/api/studio/references/start_frame" -Method Post -Body $png -ContentType "application/octet-stream" -TimeoutSec 15 | Out-Null
      } catch {
        $denied = $true
      }
      if (-not $denied) { Fail "upload without the X-AliaCine-Client header was accepted" }
      if (-not (Get-ChildItem (Join-Path $tmp "references\start_frame") -Filter *.png -ErrorAction SilentlyContinue)) {
        Fail "uploaded frame not stored under ALIACINE_STUDIO_HOME\references"
      }
    } catch {
      Fail "Studio checks failed: $($_.Exception.Message)"
    }
    # 3. Data must live in the per-user data dir, never inside the app bundle
    foreach ($name in @(".working_dir", ".agnes_config", "references")) {
      if (-not (Test-Path (Join-Path $tmp $name))) { Fail "$name not created under ALIACINE_STUDIO_HOME" }
    }
    $bundles = @((Split-Path $ExePath)) + @(Get-ChildItem $env:TEMP -Directory -Filter "_MEI*" -ErrorAction SilentlyContinue | ForEach-Object FullName)
    foreach ($b in $bundles) {
      $leaks = @(Get-ChildItem $b -Recurse -Force -Directory -ErrorAction SilentlyContinue |
                 Where-Object { $_.Name -in @(".working_dir", ".agnes_config") })
      if ($leaks.Count -gt 0) {
        Fail ("data directory created inside the app bundle: " + (($leaks | ForEach-Object FullName) -join ", "))
      }
    }
  }
  # 4. Which ffmpeg did upstream resolve?
  Start-Sleep -Seconds 1
  $logSources = @($out, $err)
  $logsSubdir = Join-Path $tmp "logs"
  $studioLog = Join-Path $logsSubdir "studio.log"
  $crashLog = Join-Path $logsSubdir "crash.txt"
  foreach ($extraLog in @($studioLog, $crashLog)) {
    if (Test-Path $extraLog) { $logSources += $extraLog }
  }
  $log = ((Get-Content $logSources -Raw -ErrorAction SilentlyContinue) -join "`n")
  if ($log -notmatch "(ffmpeg resolved|FFmpeg:\s+\S+)") { Fail "upstream did not log 'ffmpeg resolved'" }
  if ($log -match "(ffmpeg NOT found|NOT usable)") { Fail "upstream could not find ffmpeg" }
}
finally {
  if ($proc -and -not $proc.HasExited) { & taskkill /PID $proc.Id /T /F | Out-Null }
  $env:PATH = $oldPath
  $env:ALIACINE_STUDIO_HOME = $oldHome
  $env:PYTHONUNBUFFERED = $oldUnbuffered
  New-Item -ItemType Directory -Force $LogDir | Out-Null
  Get-ChildItem $tmp -Filter *.txt -ErrorAction SilentlyContinue | Copy-Item -Destination $LogDir -ErrorAction SilentlyContinue
  $logsSubdir = Join-Path $tmp "logs"
  if (Test-Path $logsSubdir) { Copy-Item (Join-Path $logsSubdir "*") $LogDir -ErrorAction SilentlyContinue }
  foreach ($f in @($out, $err, (Join-Path $logsSubdir "studio.log"), (Join-Path $logsSubdir "crash.txt"))) {
    if ($f -and (Test-Path $f) -and ((Get-Item $f).Length -gt 0)) {
      Write-Host "--- $(Split-Path $f -Leaf) ---"
      Get-Content $f | ForEach-Object { Write-Host $_ }
    }
  }
}
if ($failures.Count -gt 0) {
  Write-Host "`nSMOKE TEST FAILED ($($failures.Count)); logs in $LogDir"; exit 1
}
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "`nSMOKE TEST PASSED"