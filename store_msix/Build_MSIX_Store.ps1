<#
.SYNOPSIS
  Packs the staged `store_msix` directory into an official Microsoft Store `.msix` package
  using Windows 10/11 SDK `makeappx.exe`, and prints the WACK certification command.
.NOTES
  1. Before submitting to Microsoft Store Partner Center, update Identity Name / Publisher /
     DisplayName in `store_msix\AppxManifest.xml` to match Partner Center -> Product Identity.
  2. Microsoft Store automatically signs your uploaded `.msix` for FREE (no paid EV cert needed).
#>
param(
    [string]$OutputMsix = "..\release\Vi_PDF_v2.4.0_x64.msix"
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$manifest = Join-Path $scriptDir "AppxManifest.xml"
$appExe = Join-Path $scriptDir "App\Vi_PDF.exe"

if (-not (Test-Path $manifest)) { throw "Missing AppxManifest.xml at $manifest" }
if (-not (Test-Path $appExe)) {
    throw "Missing App\Vi_PDF.exe. Build first via: pyinstaller --clean --noconfirm Vi_PDF_Store.spec"
}

$makeappx = @(
    (Get-Item "C:\Program Files (x86)\Windows Kits\10\bin\*\x64\makeappx.exe" -ErrorAction SilentlyContinue),
    (Get-Item "$env:LOCALAPPDATA\ViPDF_Tools\WindowsSDKBuildTools\bin\*\x64\makeappx.exe" -ErrorAction SilentlyContinue)
) | Where-Object { $_ } | Sort-Object FullName -Descending | Select-Object -First 1

if (-not $makeappx) {
    Write-Host "Windows 10/11 SDK (makeappx.exe) is not installed on this PC." -ForegroundColor Yellow
    Write-Host "Install free Windows SDK via: winget install Microsoft.WindowsSDK.10.0.26100" -ForegroundColor Cyan
    Write-Host "Or download from: https://developer.microsoft.com/windows/downloads/windows-sdk/" -ForegroundColor Cyan
    exit 2
}

$outFull = [System.IO.Path]::GetFullPath((Join-Path $scriptDir $OutputMsix))
$outDir = Split-Path -Parent $outFull
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Path $outDir | Out-Null }

$stageDir = Join-Path $env:TEMP ("vipdf_msix_stage_" + [guid]::NewGuid().ToString("N").Substring(0,8))
New-Item -ItemType Directory -Path $stageDir | Out-Null
try {
    Copy-Item (Join-Path $scriptDir "AppxManifest.xml") $stageDir
    Copy-Item (Join-Path $scriptDir "Assets") $stageDir -Recurse
    Copy-Item (Join-Path $scriptDir "App") $stageDir -Recurse

    # Remove unused OPC-illegal files inside third-party Python packages (e.g. python-docx's
    # unused unpacked `default-docx-template/[Content_Types].xml` & `.gitkeep`) that MakeAppx rejects.
    $badDocxDir = Join-Path $stageDir "App\_internal\docx\templates\default-docx-template"
    if (Test-Path $badDocxDir) { Remove-Item $badDocxDir -Recurse -Force }
    Get-ChildItem -Path (Join-Path $stageDir "App") -Recurse -Force -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name.StartsWith(".") } |
        Remove-Item -Force -ErrorAction SilentlyContinue

    Write-Host "Packing MSIX with $($makeappx.FullName) ..." -ForegroundColor Cyan
    & $makeappx.FullName pack /d $stageDir /p $outFull /o
    if ($LASTEXITCODE -ne 0) { throw "makeappx pack failed with ExitCode $LASTEXITCODE" }

    Write-Host "SUCCESS: Built Microsoft Store MSIX at $outFull" -ForegroundColor Green
    Write-Host ""
    Write-Host "Next steps before Partner Center upload:" -ForegroundColor White
    Write-Host "  1. (Optional local test) Run Windows App Certification Kit (WACK):"
    Write-Host "     appcert.exe test -appxpackagepath `"$outFull`" -reportoutputpath `"$outDir\wack_report.xml`""
    Write-Host "  2. Upload `"$outFull`" to Microsoft Partner Center (Store signs it automatically for free)."
} finally {
    Remove-Item $stageDir -Recurse -Force -ErrorAction SilentlyContinue
}
