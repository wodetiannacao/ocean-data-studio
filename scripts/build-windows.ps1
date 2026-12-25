$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
$version = "0.3.0"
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
$dist = (Resolve-Path "dist").Path
function Invoke-FrozenSmoke([string]$exe,[string]$report) {
  if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Packaged executable missing" }
  $proc=Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe) -ArgumentList @("--self-test",('"{0}"' -f $report)) -PassThru
  if (-not $proc.WaitForExit(120000)) { $proc.Kill(); throw "Frozen smoke test timed out" }
  if ($proc.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $report)) { throw "Frozen entrypoint test failed" }
  $msg=Get-Content -Raw -LiteralPath $report
  if ($msg -notlike "PASS*") { throw "Frozen test failed" }
  Write-Host $msg
}
$smoke=Join-Path $dist "frozen-smoke.txt"
Invoke-FrozenSmoke (Join-Path $dist "OceanDataStudio\OceanDataStudio.exe") $smoke
$portable=Join-Path $dist "OceanDataStudio-$version-Windows-x64-portable.zip"
Compress-Archive -Path (Join-Path $dist "OceanDataStudio") -DestinationPath $portable -Force
# The extracted portable package must run its real entrypoint with bundled files.
$testroot=Join-Path ([System.IO.Path]::GetTempPath()) ("OceanStudio-CI-"+[guid]::NewGuid().ToString("N"))
New-Item -Path $testroot -ItemType Directory | Out-Null
try {
  $unpacked=Join-Path $testroot "portable"
  Expand-Archive -LiteralPath $portable -DestinationPath $unpacked
  Invoke-FrozenSmoke (Join-Path $unpacked "OceanDataStudio\OceanDataStudio.exe") (Join-Path $dist "portable-smoke.txt")
  $iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue
  if ($iscc) { $compiler=$iscc.Source } else { $compiler=Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe' }
  if (-not (Test-Path $compiler)) { throw 'Portable ZIP done; install Inno Setup 6 first to build Setup.exe.' }
  & $compiler packaging\OceanDataStudio.iss
  if ($LASTEXITCODE) { throw "Installer build failed" }
  $setup=Join-Path $dist "OceanDataStudio-$version-Windows-x64-Setup.exe"
  if (-not (Test-Path -LiteralPath $setup -PathType Leaf)) { throw "Expected installer missing" }
  $sig=(Get-AuthenticodeSignature -FilePath $setup).Status.ToString()
  # Install only in a disposable hosted CI VM, never when a user runs the build locally.
  $installedSmoke="not run outside hosted CI"
  if ($env:GITHUB_ACTIONS -eq 'true') {
    $installed=Join-Path $testroot "installed"
    $ip=Start-Process -FilePath $setup -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-',('/DIR="{0}"' -f $installed)) -PassThru
    if (-not $ip.WaitForExit(180000)) { $ip.Kill(); throw "Inno installer timed out" }
    if ($ip.ExitCode -ne 0) { throw "Inno installation failed" }
    Invoke-FrozenSmoke (Join-Path $installed "OceanDataStudio.exe") (Join-Path $dist "installed-smoke.txt")
    $installedSmoke="PASS"
  }
  $files=@()
  foreach ($path in @($setup,$portable)) {
    $item=Get-Item -LiteralPath $path
    $hash=(Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLowerInvariant()
    $files+= [ordered]@{name=$item.Name;bytes=$item.Length;sha256=$hash}
    Write-Host ("PACKAGE "+$item.Name+" "+$item.Length+" bytes SHA256 "+$hash)
  }
  $files | ForEach-Object { "$($_.sha256)  $($_.name)" } | Set-Content -LiteralPath (Join-Path $dist "SHA256SUMS.txt") -Encoding ascii
  $manifest=[ordered]@{version=$version;platform='Windows x64';setup_authenticode=$sig;frozen_smoke='PASS';portable_smoke='PASS';installed_smoke=$installedSmoke;gui_webview2_test='not run';files=$files}
  $json=$manifest | ConvertTo-Json -Depth 5
  $json | Set-Content -LiteralPath (Join-Path $dist "package-manifest.json") -Encoding utf8
  Write-Host $json
} finally {
  # A unique temporary verification directory created by this invocation only.
  if (Test-Path -LiteralPath $testroot) { Remove-Item -LiteralPath $testroot -Force -Recurse -ErrorAction SilentlyContinue }
}
