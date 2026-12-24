$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
if (-not (Test-Path .venv-win\Scripts\python.exe)) {
  python -m venv .venv-win
  if ($LASTEXITCODE) { throw "Python 3.12 x64 required" }
}
$python = ".\.venv-win\Scripts\python.exe"
& $python -m pip install -r requirements-windows.txt -r requirements-test.txt
if ($LASTEXITCODE) { throw "Dependency install failed" }
& $python scripts/make_samples.py
if ($LASTEXITCODE) { throw "Synthetic samples generation failed" }
& $python -m unittest discover -s tests -v
if ($LASTEXITCODE) { throw "Tests failed" }
& $python -m PyInstaller --noconfirm --clean OceanStudio.spec
if ($LASTEXITCODE) { throw "PyInstaller failed" }
& $python scripts/collect_licenses.py dist/OceanDataStudio/licenses
if ($LASTEXITCODE) { throw "License collection failed" }
Copy-Item THIRD_PARTY.md dist/OceanDataStudio/
$smoke=Join-Path (Resolve-Path "dist") "frozen-smoke.txt"
$proc=Start-Process -FilePath ".\dist\OceanDataStudio\OceanDataStudio.exe" -ArgumentList @("--self-test",('"{0}"' -f $smoke)) -PassThru
if (-not $proc.WaitForExit(120000)) { $proc.Kill(); throw "Frozen smoke test timed out" }
if ($proc.ExitCode -ne 0 -or -not (Test-Path $smoke)) { throw "Frozen entrypoint test failed" }
if ((Get-Content -Raw $smoke) -notlike "PASS*") { throw "Frozen test failed: $(Get-Content -Raw $smoke)" }
Compress-Archive -Path dist\OceanDataStudio -DestinationPath dist\OceanDataStudio-0.1.0-Windows-x64-portable.zip -Force
$iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue
if ($iscc) { $compiler=$iscc.Source } else { $compiler=Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe' }
if (-not (Test-Path $compiler)) { throw 'Portable ZIP done; install Inno Setup 6 first to build Setup.exe.' }
& $compiler packaging\OceanDataStudio.iss
if ($LASTEXITCODE) { throw "Installer build failed" }
