# Build the Windows executable (single self-contained .exe by default).
#   pwsh packaging/windows/build.ps1            -> dist\aliacinestudio.exe
#   pwsh packaging/windows/build.ps1 -Folder    -> dist\aliacinestudio\aliacinestudio.exe (+ _internal)
param([switch]$Folder)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $root

python scripts/fetch_upstream.py
if ($LASTEXITCODE -ne 0) { throw "fetch_upstream failed" }
python -m pip install --upgrade pip
python -m pip install -r backend/upstream/requirements.txt -r backend/requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw "dependency install failed" }

$env:ONEFILE = if ($Folder) { "0" } else { "1" }
python -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging/windows/aliacinestudio.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$exe = if ($Folder) { "dist\aliacinestudio\aliacinestudio.exe" } else { "dist\aliacinestudio.exe" }
if (-not (Test-Path $exe)) { throw "Expected build output not found: $exe" }
$size = if ($Folder) { (Get-ChildItem "dist\aliacinestudio" -Recurse -File | Measure-Object Length -Sum).Sum } else { (Get-Item $exe).Length }
"{0}  ({1:N1} MB)" -f (Resolve-Path $exe), ($size / 1MB)
