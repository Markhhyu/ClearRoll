# setup-onnxruntime.ps1 — fetch the ONNX Runtime the Windows host loads.
#
#   pwsh engine/setup-onnxruntime.ps1 -DependencyDirectory E:\deepseekHerness\deps
#
# Writes <DependencyDirectory>\onnxruntime\win-x64\onnxruntime.dll, which
# engine/stage-host.sh copies beside spektralab-host.exe. The headers under
# engine/third_party/onnxruntime declare ORT_API_VERSION 20, i.e. 1.20.x, so the
# package is pinned to 1.20.1 and the extracted DLL is checked by SHA-256.
#
# engine/build-windows-cross.sh runs the .sh twin of this script; this one exists
# so a Windows build does not have to be the only path that can produce a host.
#
# This NuGet package is the CPU provider. The host tries DirectML
# (OrtSessionOptionsAppendExecutionProvider_DML) and then CUDA when the loaded
# DLL exports them, and falls back to this CPU session. To use the GPU, place a
# 1.20.1 Microsoft.ML.OnnxRuntime.DirectML build's onnxruntime.dll and
# DirectML.dll beside the host instead, or set SPEKTRALAB_ORT_EP=cpu to skip
# the probe. auto is the default.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$DependencyDirectory
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$version = '1.20.1'
$expected = '4cb41e89b8bf30578e1dd95e9c40292d61974a4bfcd666409302c4f0c5aa8ce0'
$targetDirectory = Join-Path $DependencyDirectory 'onnxruntime\win-x64'
$target = Join-Path $targetDirectory 'onnxruntime.dll'

if (Test-Path -LiteralPath $target) {
    if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant() -eq $expected) {
        Write-Host "onnxruntime: have $target"
        return
    }
    Write-Host "onnxruntime: $target has the wrong hash, replacing it"
}

$workspace = Join-Path ([IO.Path]::GetTempPath()) ("ort-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $workspace | Out-Null
try {
    $package = Join-Path $workspace 'ort.nupkg'
    $url = "https://www.nuget.org/api/v2/package/Microsoft.ML.OnnxRuntime/$version"
    Write-Host "fetch   $url"
    Invoke-WebRequest -Uri $url -OutFile $package -MaximumRetryCount 3
    Expand-Archive -LiteralPath $package -DestinationPath $workspace -Force
    $extracted = Join-Path $workspace 'runtimes\win-x64\native\onnxruntime.dll'
    if (-not (Test-Path -LiteralPath $extracted)) { throw "no runtimes/win-x64/native/onnxruntime.dll in the $version package" }
    New-Item -ItemType Directory -Force -Path $targetDirectory | Out-Null
    Copy-Item -LiteralPath $extracted -Destination $target -Force
}
finally {
    Remove-Item -LiteralPath $workspace -Recurse -Force -ErrorAction SilentlyContinue
}

$actual = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $expected) {
    Remove-Item -LiteralPath $target -Force
    throw "onnxruntime $version did not match the pinned SHA-256 (expected $expected, got $actual)"
}
Write-Host "onnxruntime: $version -> $target"
