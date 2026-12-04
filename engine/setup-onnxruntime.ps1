# setup-onnxruntime.ps1 — fetch the ONNX Runtime the Windows host loads.
#
#   pwsh engine/setup-onnxruntime.ps1 -DependencyDirectory <deps>
#
# Writes both of these, which engine/stage-host.sh copies beside spektralab-host.exe:
#   <DependencyDirectory>\onnxruntime\win-x64\onnxruntime.dll
#   <DependencyDirectory>\onnxruntime\win-x64\DirectML.dll
#
# The headers under engine/third_party/onnxruntime declare ORT_API_VERSION 24,
# i.e. 1.24.x. The package is Microsoft.ML.OnnxRuntime.DirectML 1.24.4. It
# exports OrtSessionOptionsAppendExecutionProvider_DML and still contains the
# CPU provider, so a machine without a usable GPU keeps subject masks.
# DirectML.dll is Microsoft.AI.DirectML 1.15.4, the version that package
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

$version = '1.24.4'
$ortSha = 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40'
$dmlVersion = '1.15.4'
$dmlSha = '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1'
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
