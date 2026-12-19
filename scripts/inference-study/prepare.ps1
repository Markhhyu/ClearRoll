# Only consumes local artifacts. Build in a new external directory, never install or register an EP.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$StudyDir,
    [Parameter(Mandatory)][string]$WinMLPackage,
    [Parameter(Mandatory)][string]$Runtime
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path
$work = (Resolve-Path -LiteralPath $StudyDir).Path
if ($work -eq $root -or $work.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Use an external study directory'
}
if ((Get-FileHash -LiteralPath $WinMLPackage).Hash -ne '219bd7862a617f63f95e598c1c7e3b7c21c1e0fa28bf54ff9e6484d72ff6eba6') {
    throw 'Expected Microsoft.Windows.AI.MachineLearning 2.6.93'
}
foreach ($name in 'probe.exe','ort','winml') {
    if (Test-Path -LiteralPath (Join-Path $work $name)) { throw "Existing output $name" }
}
New-Item -ItemType Directory -Path "$work/ort","$work/winml" | Out-Null
foreach ($name in 'onnxruntime.dll','DirectML.dll') {
    Copy-Item -LiteralPath (Join-Path $Runtime $name) -Destination "$work/ort"
}
$package = [IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $WinMLPackage).Path)
try {
    foreach ($key in 'runtimes/win-x64/native/onnxruntime.dll','runtimes/win-x64/native/DirectML.dll',
        'runtimes/win-x64/native/Microsoft.Windows.AI.MachineLearning.dll','license.txt',
        'include/WinMLAsync.h','include/WinMLEpCatalog.h') {
        $entry = $package.GetEntry($key)
        if (!$entry) { throw "Missing $key" }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, "$work/winml/$($entry.Name)")
    }
} finally { $package.Dispose() }

# The vendored ORT headers redefine SAL macros under MinGW.
& g++ -std=c++20 -O2 -Wall -Wextra -Werror "-I$root/engine/host" -isystem "$root/engine/third_party/onnxruntime/include" `
    "-I$work/winml" "$PSScriptRoot/native.cpp" "$root/engine/host/ai/ort_session.cpp" -o "$work/probe.exe" -lole32 -lpsapi
if ($LASTEXITCODE) { throw 'Native probe compilation failed' }
