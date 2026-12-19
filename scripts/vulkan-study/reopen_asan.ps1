# Run in an x64 MSVC developer shell. Only synthetic fixtures, no GPU or photo input.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Build,
    [Parameter(Mandatory)][string]$Deps
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$Build = [IO.Path]::GetFullPath($Build)
$Deps = (Resolve-Path -LiteralPath $Deps).Path
if (Test-Path -LiteralPath $Build) { throw 'Use a new build directory' }
$tools = 'spk_raw_camera','spk_raw_metadata_link','spk_raw_decoder_errors','spk_raw_headroom','spk_raw_threads'
cmake -S . -B $Build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=cl -DCMAKE_C_COMPILER=cl `
    "-DSPEKTRALAB_DEPS_DIR=$Deps" "-DSPEKTRALAB_VULKAN_HEADERS=$Deps/Vulkan-Headers/include" `
    "-DSPEKTRALAB_GLSLANG=$Deps/glslang-16.7.0/bin/glslang.exe" -DSPEKTRALAB_REQUIRE_VULKAN=ON `
    -DSPEKTRALAB_BUILD_NATIVE_RAW=ON -DSPEKTRALAB_BUILD_HOST=OFF -DSPEKTRALAB_BUILD_DESKTOP=OFF `
    -DSPEKTRALAB_ENABLE_LTO=OFF -DSPEKTRALAB_LIBRAW_OPENMP=ON -DBUILD_TESTING=ON `
    '-DCMAKE_C_FLAGS=/utf-8 /fsanitize=address' '-DCMAKE_CXX_FLAGS=/utf-8 /fsanitize=address'
cmake --build $Build --target @tools --parallel 4
foreach ($tool in $tools) {
    $imports = dumpbin /dependents "$Build/engine/$tool.exe"
    if (-not ($imports -match 'clang_rt\.asan')) {
        throw "Missing ASan runtime in $tool"
    }
}
$env:ASAN_OPTIONS = 'halt_on_error=1'
$env:PYTHONDONTWRITEBYTECODE = '1'
ctest --test-dir $Build -R '^spk_raw_' --no-tests=error --timeout 120 --output-on-failure --output-junit raw.xml
[xml]$report = Get-Content -LiteralPath "$Build/raw.xml" -Raw
$cases = @($report.testsuite.testcase | Where-Object { $_.status -eq 'run' -and -not $_.skipped })
foreach ($name in ($tools + 'spk_raw_sensor_clipping')) {
    if ($name -notin $cases.name) { throw "Missing ASan test $name" }
}
