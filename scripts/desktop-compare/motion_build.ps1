# Run from the dedicated, patched 40974fa7 tree. No downloads or product install.
param(
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][string]$Dependencies,
    [Parameter(Mandatory)][string]$CodecInstall
)
$ErrorActionPreference = 'Stop'
if ((git rev-parse HEAD) -ne '40974fa7322e2cfb81c2849a37859375f6cd5892') { throw 'Unexpected base' }
git apply --check --reverse (Join-Path $PSScriptRoot 'motion-live.patch')
if ($LASTEXITCODE) { throw 'Apply motion-live.patch in the dedicated worktree first' }
$deps = (Resolve-Path -LiteralPath $Dependencies).Path.Replace('\','/')
$archive = (Resolve-Path -LiteralPath $CodecInstall).Path
if (Test-Path -LiteralPath $Output) { throw 'Use a fresh private build directory' }
$Here = (New-Item -ItemType Directory -Path $Output).FullName
New-Item -ItemType Directory -Path (Join-Path $Here 'tmp') | Out-Null
$tools = Split-Path -Parent (Get-Command g++.exe).Source
$env:TMP = $env:TEMP = (Resolve-Path "$Here/tmp").Path
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:CMAKE_BUILD_PARALLEL_LEVEL = '6'
$b = "$Here/build"
$dest = "$b/engine/host/codec-install"
if (!(Test-Path "$dest/lib")) {
    New-Item -ItemType Directory -Path $dest -Force | Out-Null
    foreach ($part in 'include','lib') { Copy-Item -LiteralPath "$archive/$part" -Destination $dest -Recurse }
}
foreach ($name in 'jpeg','webp','webpmux','sharpyuv','png16','z','avif','jxl','jxl_cms','hwy','brotlienc','brotlidec','brotlicommon') {
    $lib = "lib/lib$name.a"
    if((Get-FileHash "$archive/$lib").Hash -ne (Get-FileHash "$dest/$lib").Hash) { throw "codec $name" }
}
cmake -S . -B $b -G 'MinGW Makefiles' "-DCMAKE_MAKE_PROGRAM=$tools/mingw32-make.exe" "-DCMAKE_CXX_COMPILER=$tools/g++.exe" "-DCMAKE_C_COMPILER=$tools/gcc.exe" -DCMAKE_BUILD_TYPE=Release -DSPEKTRALAB_ENABLE_LTO=OFF -DSPEKTRALAB_BUILD_NATIVE_RAW=ON -DSPEKTRALAB_BUILD_HOST=ON -DSPEKTRALAB_BUILD_DESKTOP=OFF -DSPEKTRALAB_BUILD_TEST_DLL=OFF -DSPEKTRALAB_STATIC_RUNTIME=ON -DSPEKTRALAB_REQUIRE_VULKAN=ON "-DSPEKTRALAB_DEPS_DIR=$deps" "-DSPEKTRALAB_VULKAN_HEADERS=$deps/Vulkan-Headers/include" "-DSPEKTRALAB_LIBRAW_SOURCE=$deps/LibRaw-0.22.3" "-DSPEKTRALAB_GLSLANG=$deps/glslang-16.7.0/bin/glslang.exe" "-DCLEARROLL_HOST_VERSION=0.1.0+v4.1.0" -DBUILD_TESTING=ON
if($LASTEXITCODE){exit $LASTEXITCODE}
foreach ($target in 'spektralab_engine','spk_image_io','spk_host_ai','clearroll-host/fast') {
    cmake --build $b --parallel 6 --target $target
    if($LASTEXITCODE){exit $LASTEXITCODE}
}
Get-FileHash "$b/engine/host/clearroll-host.exe"
