# setup-onnxruntime.ps1 — fetch the ONNX Runtime the Windows host loads.
#
#   pwsh engine/setup-onnxruntime.ps1 -DependencyDirectory E:\deepseekHerness\deps
#
# Writes both of these, which engine/stage-host.sh copies beside spektralab-host.exe:
#   <DependencyDirectory>\onnxruntime\win-x64\onnxruntime.dll
#   <DependencyDirectory>\onnxruntime\win-x64\DirectML.dll
#
# The headers under engine/third_party/onnxruntime declare ORT_API_VERSION 20,
# i.e. 1.20.x. The package is Microsoft.ML.OnnxRuntime.DirectML 1.20.1. It
# exports OrtSessionOptionsAppendExecutionProvider_DML and still contains the
# CPU provider, so a machine without a usable GPU keeps subject masks.
# DirectML.dll is Microsoft.AI.DirectML 1.15.2, the version that package
# depends on, and it has to sit in the same directory as onnxruntime.dll.
# Both files are checked by SHA-256.
#
# engine/build-windows-cross.sh runs the .sh twin of this script. Linux and
# macOS do not load this runtime. SPEKTRALAB_ORT_EP=dml|cuda|cpu|auto selects
# the attempt (auto is the default). A failed DirectML session or first run
# falls back to CPU.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$DependencyDirectory
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$version = '1.20.1'
$ortSha = '903c92c54acc57caa77d44d4c856c829eb82f5cf6755b47367a8153bd3fabeb6'
$dmlVersion = '1.15.2'
$dmlSha = '18c82a9c06141f7e96241adad1a35bebf4780a72d8eeeb107ec12f748391b3f5'
$targetDirectory = Join-Path $DependencyDirectory 'onnxruntime\win-x64'
$ort = Join-Path $targetDirectory 'onnxruntime.dll'
$dml = Join-Path $targetDirectory 'DirectML.dll'

function Test-Pinned([string]$Path, [string]$Sha) {
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() -eq $Sha
}

if ((Test-Pinned $ort $ortSha) -and (Test-Pinned $dml $dmlSha)) {
    Write-Host "onnxruntime: have $ort and $dml"
    return
}
if ((Test-Path -LiteralPath $ort) -or (Test-Path -LiteralPath $dml)) {
    Write-Host 'onnxruntime: pinned DirectML runtime is missing or has the wrong hash, replacing it'
}

Add-Type -AssemblyName System.IO.Compression.FileSystem

function Expand-ZipEntry([string]$ZipPath, [string]$EntryName, [string]$Destination) {
    $zip = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        $entry = $zip.GetEntry($EntryName)
        if (-not $entry) { throw "no $EntryName in $ZipPath" }
        $parent = Split-Path -Parent $Destination
        if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
        [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $Destination, $true)
    }
    finally {
        $zip.Dispose()
    }
}

$workspace = Join-Path ([IO.Path]::GetTempPath()) ("ort-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $workspace | Out-Null
try {
    $ortPackage = Join-Path $workspace 'ort.nupkg'
    $dmlPackage = Join-Path $workspace 'directml.nupkg'
    $ortUrl = "https://www.nuget.org/api/v2/package/Microsoft.ML.OnnxRuntime.DirectML/$version"
    $dmlUrl = "https://www.nuget.org/api/v2/package/Microsoft.AI.DirectML/$dmlVersion"
    Write-Host "fetch   $ortUrl"
    Invoke-WebRequest -Uri $ortUrl -OutFile $ortPackage -MaximumRetryCount 3
    Write-Host "fetch   $dmlUrl"
    Invoke-WebRequest -Uri $dmlUrl -OutFile $dmlPackage -MaximumRetryCount 3
    $extractedOrt = Join-Path $workspace 'onnxruntime.dll'
    $extractedDml = Join-Path $workspace 'DirectML.dll'
    Expand-ZipEntry $ortPackage 'runtimes/win-x64/native/onnxruntime.dll' $extractedOrt
    Expand-ZipEntry $dmlPackage 'bin/x64-win/DirectML.dll' $extractedDml
    New-Item -ItemType Directory -Force -Path $targetDirectory | Out-Null
    Copy-Item -LiteralPath $extractedOrt -Destination $ort -Force
    Copy-Item -LiteralPath $extractedDml -Destination $dml -Force
}
finally {
    Remove-Item -LiteralPath $workspace -Recurse -Force -ErrorAction SilentlyContinue
}

$ortActual = (Get-FileHash -LiteralPath $ort -Algorithm SHA256).Hash.ToLowerInvariant()
$dmlActual = (Get-FileHash -LiteralPath $dml -Algorithm SHA256).Hash.ToLowerInvariant()
if ($ortActual -ne $ortSha -or $dmlActual -ne $dmlSha) {
    Remove-Item -LiteralPath $ort -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $dml -Force -ErrorAction SilentlyContinue
    throw "onnxruntime DirectML ${version} did not match the pinned SHA-256 (onnxruntime.dll expected $ortSha got $ortActual; DirectML.dll expected $dmlSha got $dmlActual)"
}
Write-Host "onnxruntime: DirectML $version + DirectML.dll $dmlVersion -> $targetDirectory"
