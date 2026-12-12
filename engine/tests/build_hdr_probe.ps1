# WP-3J research only. Link a second MinGW host without changing the source
# tree, CMake cache, existing objects, shipping executable or IPC contract.
param(
    [Parameter(Mandatory)][string]$Build,
    [Parameter(Mandatory)][string]$Output
)
$ErrorActionPreference = 'Stop'
$buildDir = (Resolve-Path -LiteralPath $Build).Path
$hostDir = Join-Path $buildDir 'engine/host'
$objects = Join-Path $hostDir 'CMakeFiles/clearroll-host.dir'
$pipeline = Join-Path $buildDir 'engine/CMakeFiles/spektralab_pipeline.dir'
$cache = Get-Content -LiteralPath "$buildDir/CMakeCache.txt"
$compiler = (($cache | Select-String '^CMAKE_CXX_COMPILER:[^=]+=') -split '=', 2)[1]
$sourceRoot = (($cache | Select-String '^CMAKE_HOME_DIRECTORY:INTERNAL=') -split '=', 2)[1]
if (!$sourceRoot -or (Resolve-Path -LiteralPath $sourceRoot).Path -ne (Resolve-Path "$PSScriptRoot/../..").Path) {
    throw 'Rebuild the host in this checkout before compiling the probe'
}
if (!(Test-Path "$objects/objects.a") -or !(Test-Path "$objects/linkLibs.rsp") -or
    !(Test-Path $compiler) -or $cache -notcontains 'CMAKE_BUILD_TYPE:STRING=Release' -or
    $cache -notcontains 'CMAKE_GENERATOR:INTERNAL=MinGW Makefiles') {
    throw 'Expected a complete Windows MinGW Makefiles Release host build'
}
$src = (Resolve-Path "$PSScriptRoot/../src/pipeline").Path
$unit = Get-Content "$src/view_process.cpp" -Raw
$anchor = 'if(apply_gamut){'
if ([regex]::Matches($unit, [regex]::Escape($anchor)).Count -ne 1) { throw 'Check the PV2 conversion boundary' }
# At this point current is already graded, transformed and converted to
# linear target primaries. Read in strips so no extra full CPU plane is needed.
$readback = @'
if (working_linear && req.export_intent && req.tier == "full" &&
    req.target_space == "sRGB" && !req.linear_output && !req.proof_long_edge &&
    req.output_channels == 3 && !req.rgba16 && apply_gamut &&
    std::getenv("CLEARROLL_TEST_HDR_CAPTURE")) {
    // The test runner uses an empty private working directory per export.
    const auto path = "pre-gamut.rgb32f";
    if (std::filesystem::exists(path)) throw std::runtime_error("HDR capture already exists");
    std::ofstream out(path, std::ios::binary);
    out.exceptions(std::ios::badbit | std::ios::failbit);
    std::vector<float> rows(size_t(w) * 3 * 64);
    for (uint32_t y = 0; y < h; y += 64) {
        const size_t bytes = size_t(w) * 3 * std::min(64u, h - y) * sizeof(float);
        if (!gpu->read(current.buf.get(), size_t(y) * w * 3 * sizeof(float),
                       rows.data(), bytes, error)) return false;
        out.write(reinterpret_cast<const char*>(rows.data()), bytes);
    }
    out.close();
}
'@
$dir = (New-Item -ItemType Directory -Path $Output -ErrorAction Stop).FullName
$file = Join-Path $dir 'hdr-view.cpp'
$exe = Join-Path $dir 'hdr-probe-host.exe'
$object = Join-Path $dir 'hdr-view.obj'
@('#include <filesystem>', '#include <fstream>', $unit.Replace($anchor, $readback + [Environment]::NewLine + $anchor)) |
    Set-Content -LiteralPath $file -Encoding utf8
$originalPath = $env:PATH
Push-Location $dir
try {
    $env:PATH = (Split-Path $compiler) + [IO.Path]::PathSeparator + $originalPath
    & $compiler -O3 -DNDEBUG -std=gnu++20 '-msse4.2' -DSPK_VULKAN_BACKEND=1 "-I$src" "@$pipeline/includes_CXX.rsp" -c $file -o $object
    if ($LASTEXITCODE) { throw 'Probe compile failed' }
    # Link the test unit first so the archive's view_process object is not selected.
    # The CMake library list uses paths relative to the host build directory.
    Set-Location $hostDir
    $linkFlags = if ($cache -contains 'SPEKTRALAB_ENABLE_LTO:BOOL=ON') { @('-flto=2') } else { @() }
    & $compiler -O3 @linkFlags -static-libstdc++ -static-libgcc -static '-Wl,--whole-archive' "$objects/objects.a" '-Wl,--no-whole-archive' $object "@$objects/linkLibs.rsp" -o $exe
    if ($LASTEXITCODE) { throw 'Probe link failed' }
    Get-FileHash -LiteralPath $exe
} finally {
    $env:PATH = $originalPath
    Pop-Location
}
