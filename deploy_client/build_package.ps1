# Run on the VENDOR machine: assemble client deploy package at dist\hwishai_client_deploy\
# Prereq: run 00_prepare_vendor.ps1 first (vendor\ = Python installer / NSSM / offline wheels).
param([string]$PythonExe = "")

$ErrorActionPreference = "Stop"
$deployDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $deployDir
$distRoot = Join-Path $repo "dist"
$dist = Join-Path $distRoot "hwishai_client_deploy"
$python = if ($PythonExe) { $PythonExe } else { Join-Path $deployDir "vendor\py312\python.exe" }

if (-not (Test-Path (Join-Path $deployDir "vendor\nssm\nssm.exe"))) {
    Write-Error "vendor folder not ready. Run deploy_client\00_prepare_vendor.ps1 first."
}

if (-not (Test-Path -LiteralPath $python)) {
    throw "Build Python missing. Run deploy_client\00_prepare_vendor.ps1 first."
}
& $python (Join-Path $deployDir "verify_offline_dependencies.py") `
    --wheels (Join-Path $deployDir "vendor\wheels") `
    --requirements (Join-Path $repo "requirements-client.txt")
if ($LASTEXITCODE -ne 0) { throw "Offline client dependencies are incomplete; existing package was preserved" }

New-Item -ItemType Directory -Force -Path $distRoot | Out-Null
$publishedDist = $dist
$dist = Join-Path $distRoot ("hwishai_client_deploy.build-" + [guid]::NewGuid().ToString("N"))
$previousDist = Join-Path $distRoot ("hwishai_client_deploy.previous-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $dist | Out-Null

function Assert-DistChild($Path) {
    if ((Split-Path -Parent ([System.IO.Path]::GetFullPath($Path))) -ne (Resolve-Path -LiteralPath $distRoot).Path) {
        throw "Refusing to move or clean a path outside the dist directory: $Path"
    }
}

try {

Write-Host "Copying app code (excluding caches, upload/result dirs, model weights and vendor-only/dev-only files) ..."
$excludedDirs = @("__pycache__", "weights", "uploads", "results", "maldi_uploads", "maldi_results", "downloade", "instance")
# The same basename can occur in both routes and services. These modules and
# assets belong only to features that are never registered on the client.
$excludedFiles = @(
    "*.pyc", ".env", ".env.*", "jpg_blob.py",
    "recognition.py", "yolo_service.py", "tile_selection.py", "crop_plate_batch.py",
    "maldi_matching.py", "spectrum_plot.py", "knowledge_catalog.py",
    "card.py", "card_alignment.py", "card_analysis.py",
    "card_analysis.html", "card_analysis.css", "card_analysis.js"
)
robocopy (Join-Path $repo "app") (Join-Path $dist "app") /E /XJ /XD @excludedDirs /XF @excludedFiles | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Error "robocopy app failed" }

New-Item -ItemType Directory -Force -Path (Join-Path $dist "app\static\uploads"), (Join-Path $dist "app\static\results") | Out-Null

Write-Host "Copying entrypoint and requirements ..."
Copy-Item (Join-Path $repo "run_client.py") $dist
Copy-Item (Join-Path $repo "requirements-client.txt") $dist

Write-Host "Copying deploy scripts, database SQL and checklist ..."
foreach ($name in @("01_install_python.bat", "02_create_venv.bat", "03_init_mysql.py",
                    "04_configure.py", "05_install_service.bat", "06_install_backup_task.bat",
                    "backup_db.py", "mysql_credentials.py", "verify_offline_dependencies.py", "service_stop.bat",
                    "service_uninstall.bat", "init_empty_db.sql")) {
    Copy-Item (Join-Path $deployDir $name) $dist
}
Copy-Item (Join-Path $deployDir "CHK_DEPLOY.md") $dist
Copy-Item (Join-Path $deployDir "migrations") -Destination $dist -Recurse

Write-Host "Copying vendor payloads ..."
robocopy (Join-Path $deployDir "vendor") (Join-Path $dist "vendor") /E /XD py312 .wheels-* | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Error "robocopy vendor failed" }

& $python (Join-Path $dist "verify_offline_dependencies.py") `
    --wheels (Join-Path $dist "vendor\wheels") `
    --requirements (Join-Path $dist "requirements-client.txt")
if ($LASTEXITCODE -ne 0) { throw "Staged package dependency validation failed; existing package was preserved" }

Assert-DistChild $publishedDist
Assert-DistChild $previousDist
Assert-DistChild $dist
if (Test-Path -LiteralPath $publishedDist) {
    Move-Item -LiteralPath $publishedDist -Destination $previousDist
}
try {
    Move-Item -LiteralPath $dist -Destination $publishedDist
} catch {
    if (Test-Path -LiteralPath $previousDist) {
        Move-Item -LiteralPath $previousDist -Destination $publishedDist
    }
    throw
}
if (Test-Path -LiteralPath $previousDist) {
    Remove-Item -LiteralPath $previousDist -Recurse -Force
}
$dist = $publishedDist
} finally {
    # Only an unpublished build directory may be removed on failure.
    if ($dist -ne $publishedDist -and (Test-Path -LiteralPath $dist)) {
        Assert-DistChild $dist
        Remove-Item -LiteralPath $dist -Recurse -Force
    }
}

$sizeMB = [math]::Round(((Get-ChildItem $dist -Recurse | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host ""
Write-Host "[done] Deploy package: $dist  (about $sizeMB MB)"
Write-Host "No model / no knowledge data inside. Copy to client machine and follow CHK_DEPLOY.md."
