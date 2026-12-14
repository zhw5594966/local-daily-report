param(
    [string]$OcrTool = 'D:\indra-ocr-tool',
    [Parameter(Mandatory)][string]$InnoCompiler,
    [Parameter(Mandatory)][string]$OcrModelLicense,
    [Parameter(Mandatory)][string]$QtLicenseDir,
    [string]$Version = '1.0.0'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$build = Join-Path $root 'build/windows'
$payload = Join-Path $build 'ocr'
$runtime = Join-Path $OcrTool 'runtime'
$python = Join-Path $runtime 'python.exe'
$site = 'Lib/site-packages'
$runtimeTarget = Join-Path $payload 'runtime'
$packages = @('indra_ocr', 'onnxruntime', 'cv2', 'numpy', 'numpy.libs', 'pypdfium2',
    'pypdfium2_raw', 'pypdfium2_cfg', 'packaging', 'flatbuffers', 'google', 'coloredlogs',
    'humanfriendly', 'sympy', 'mpmath', 'win32ctypes')
$models = @((Get-Content (Join-Path $OcrTool 'models/config.json') -Raw | ConvertFrom-Json).files)
if ($models.Count -eq 0) { throw 'OCR model manifest is empty.' }
if (Test-Path -LiteralPath $build) { throw "Use a clean build directory: $build" }
New-Item -ItemType Directory -Path (Join-Path $runtimeTarget $site), (Join-Path $payload 'models') -Force | Out-Null
Get-ChildItem -LiteralPath $runtime -File | Where-Object {
    $_.Extension -in '.dll', '.pyd' -or $_.Name -in 'python.exe','python312.zip','LICENSE.txt'
} | Copy-Item -Destination $runtimeTarget
@('python312.zip', '.', 'Lib/site-packages') | Set-Content (Join-Path $runtimeTarget 'python312._pth') -Encoding ascii
foreach ($package in $packages) {
    Copy-Item -LiteralPath (Join-Path (Join-Path $runtime $site) $package) -Destination (Join-Path $runtimeTarget $site) -Recurse
}
Get-ChildItem (Join-Path $runtime $site) -Directory -Filter '*.dist-info' | Where-Object {
    $_.Name -match '^(indra_ocr|onnxruntime|opencv_python_headless|numpy|pypdfium2|packaging|flatbuffers|protobuf|coloredlogs|humanfriendly|sympy|mpmath|pywin32_ctypes)-'
} | Copy-Item -Destination (Join-Path $runtimeTarget $site) -Recurse
$runtimeRoot = (Resolve-Path -LiteralPath $runtimeTarget).Path
Get-ChildItem -LiteralPath $runtimeRoot -Directory -Recurse -Filter '__pycache__' |
    ForEach-Object {
        $cache = (Resolve-Path -LiteralPath $_.FullName).Path
        if (-not $cache.StartsWith($runtimeRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Python cache path outside the staged runtime.'
        }
        Remove-Item -LiteralPath $cache -Recurse -Force
    }
foreach ($model in @('config.json') + $models) {
    Copy-Item -LiteralPath (Join-Path $OcrTool "models/$model") -Destination (Join-Path $payload 'models')
}
Copy-Item -LiteralPath $OcrModelLicense -Destination (Join-Path $payload 'models/LICENSE.txt')
Copy-Item -LiteralPath (Join-Path $root 'backend/ocr/indra_worker.py') -Destination $payload
Push-Location (Join-Path $root 'frontend')
try {
    pnpm build
    if ($LASTEXITCODE) { throw 'Frontend build failed.' }
} finally { Pop-Location }
Push-Location $root
try {
    & $python -m PyInstaller --noconfirm --onedir --windowed --name LocalDailyReport `
        --distpath (Join-Path $build 'dist') --workpath (Join-Path $build 'work') --specpath $build `
        --add-data "$(Join-Path $root 'frontend/dist'):frontend/dist" --add-data "${payload}:ocr" `
        --exclude-module cv2 --exclude-module indra_ocr --exclude-module onnxruntime --exclude-module numpy `
        --exclude-module pypdfium2 run_desktop.py
    if ($LASTEXITCODE) { throw 'Desktop build failed.' }
    $notices = Join-Path $build 'dist/LocalDailyReport/licenses'
    New-Item -ItemType Directory -Path $notices | Out-Null
    foreach ($license in @('LGPL-3.0-only.txt', 'GPL-3.0-only.txt')) {
        Copy-Item -LiteralPath (Join-Path $QtLicenseDir $license) -Destination $notices
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'third-party.md') -Destination $notices
    & $InnoCompiler "/DAppVersion=$Version" "/DPayload=$(Join-Path $build 'dist/LocalDailyReport')" "/O$build" (Join-Path $PSScriptRoot 'windows.iss')
    if ($LASTEXITCODE) { throw 'Installer build failed.' }
} finally { Pop-Location }
