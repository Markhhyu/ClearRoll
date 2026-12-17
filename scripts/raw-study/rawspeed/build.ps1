# Build the native rawspeed_probe from pinned upstream sources.
# Requires an explicit brand-new external OutDir; never deletes or reuses data.
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string]$OutDir,
  [int]$Jobs = 4,
  [switch]$SkipTests
)
$ErrorActionPreference = "Stop"
if ($Jobs -lt 1 -or $Jobs -gt 4) { throw "Jobs must be 1..4 (this task caps CPU concurrency at 4)" }
$Here = $PSScriptRoot
$Repo = [IO.Path]::GetFullPath((Join-Path $Here "..\..\.."))
if ([string]::IsNullOrWhiteSpace($OutDir)) {
  throw "OutDir is required and must be a brand-new directory outside the repository"
}
$OutDirFull = [IO.Path]::GetFullPath($OutDir)
$separator = [IO.Path]::DirectorySeparatorChar
$repoTrim = $Repo.TrimEnd('\', '/')
$outTrim = $OutDirFull.TrimEnd('\', '/')
if ($outTrim.Equals($repoTrim, [StringComparison]::OrdinalIgnoreCase) -or
    $outTrim.StartsWith($repoTrim + $separator, [StringComparison]::OrdinalIgnoreCase)) {
  throw "OutDir must be outside the repository/worktree: $OutDirFull"
}
if ($outTrim -eq [IO.Path]::GetPathRoot($OutDirFull).TrimEnd('\', '/')) {
  throw "OutDir cannot be a filesystem root"
}

# Refuse existing paths, sentinel-marked directories and any link/junction in
# the target path chain. Never remove, reset or overwrite existing data.
$existing = Get-Item -LiteralPath $OutDirFull -Force -ErrorAction SilentlyContinue
if ($null -ne $existing) {
  $isLink = ($null -ne $existing.LinkType -and "$($existing.LinkType)" -ne "") -or
            (($existing.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0)
  if ($isLink) { throw "OutDir must not be a link or junction: $OutDirFull" }
  $sentinelAtTarget = Join-Path $OutDirFull ".rawspeed-out-sentinel"
  if (Test-Path -LiteralPath $sentinelAtTarget) {
    throw "OutDir already contains the rawspeed sentinel; refusing to reuse or modify: $OutDirFull"
  }
  throw "OutDir must be brand-new; refusing to overwrite existing path: $OutDirFull"
}
$ancestor = Split-Path -Parent $OutDirFull
while ($ancestor -and $ancestor -ne [IO.Path]::GetPathRoot($ancestor)) {
  $item = Get-Item -LiteralPath $ancestor -Force -ErrorAction SilentlyContinue
  if ($null -ne $item) {
    $isLink = ($null -ne $item.LinkType -and "$($item.LinkType)" -ne "") -or
              (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0)
    if ($isLink) { throw "OutDir path contains a link or junction: $ancestor" }
  }
  $ancestor = Split-Path -Parent $ancestor
}

New-Item -ItemType Directory -Path $OutDirFull -ErrorAction Stop | Out-Null
if (-not (Test-Path -LiteralPath $OutDirFull -PathType Container)) {
  throw "Failed to create fresh OutDir: $OutDirFull"
}
$sentinelPath = Join-Path $OutDirFull ".rawspeed-out-sentinel"
$sentinelText = "rawspeed_probe fresh out`ncreated_at_utc=$((Get-Date).ToUniversalTime().ToString('o'))`n"
[IO.File]::WriteAllText($sentinelPath, $sentinelText)

$Deps = Join-Path $OutDirFull "deps"
$Build = Join-Path $OutDirFull "build"
$Logs = Join-Path $OutDirFull "logs"
$Prefix = Join-Path $OutDirFull "prefix"
foreach ($d in @($Deps, $Build, $Logs, $Prefix)) {
  if (Test-Path -LiteralPath $d) { throw "Fresh OutDir unexpectedly already contains: $d" }
  New-Item -ItemType Directory -Path $d -ErrorAction Stop | Out-Null
}

$pins = @{
  rawspeed = @{ Url = "https://github.com/darktable-org/rawspeed.git"; Commit = "fbddb2f4ffdcd55096a70040924372dd3d0483a0" }
  libraw   = @{ Url = "https://github.com/LibRaw/LibRaw.git";           Commit = "cf02d66eb5c19d4e46df7aee0582e47a4918509a" }
  pugixml  = @{ Url = "https://github.com/zeux/pugixml.git";            Commit = "c8033ce9d039e7f9d134877c363397b3cfe20816" }
  zlib     = @{ Url = "https://github.com/madler/zlib.git";             Commit = "51b7f2abdade71cd9bb0e7a373ef2610ec6f9daf" }
}

function Invoke-Checked([string]$Label, [scriptblock]$Block) {
  & $Block
  if ($null -ne $LASTEXITCODE -and $LASTEXITCODE -ne 0) {
    throw "$Label failed with exit code $LASTEXITCODE"
  }
}

function Get-Sha256([string]$Path) {
  (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Ensure-Repo([string]$Name) {
  $pin = $pins[$Name]
  $dir = Join-Path $Deps $Name
  if (Test-Path -LiteralPath $dir) {
    throw "$Name source directory already exists; refusing to reuse: $dir"
  }
  Invoke-Checked "clone $Name" {
    git clone --no-checkout --filter=blob:none $pin.Url $dir
  }
  # A no-checkout clone can already have HEAD == pin with an empty worktree.
  # Fetch only when the pinned object is absent, then ALWAYS check out and
  # verify the full clean source tree at the pinned commit.
  $hasCommit = & git -C $dir rev-parse --verify --quiet "$($pin.Commit)^{commit}" 2>$null
  if ($LASTEXITCODE -ne 0 -or -not $hasCommit) {
    Invoke-Checked "fetch $Name" {
      git -C $dir fetch --depth 1 origin $pin.Commit
    }
  }
  Invoke-Checked "checkout $Name" {
    git -C $dir checkout -q --force --detach $pin.Commit
  }
  $head = (& git -C $dir rev-parse HEAD).Trim()
  if ($LASTEXITCODE -ne 0 -or $head -ne $pin.Commit) {
    throw "$Name commit mismatch: $head != $($pin.Commit)"
  }
  $status = @(& git -C $dir status --porcelain)
  if ($LASTEXITCODE -ne 0 -or $status.Count -ne 0) {
    throw "$Name working tree is not clean after checkout"
  }
  $tracked = @(& git -C $dir ls-files)
  if ($LASTEXITCODE -ne 0 -or $tracked.Count -lt 20) {
    throw "$Name checkout is incomplete (tracked files: $($tracked.Count))"
  }
  $required = switch ($Name) {
    "rawspeed" { @("CMakeLists.txt", "data/cameras.xml", "src/librawspeed/RawSpeed-API.h") }
    "libraw"   { @("Makefile.am", "COPYRIGHT", "libraw/libraw.h", "src/decoders/dng.cpp") }
    "pugixml"  { @("CMakeLists.txt", "src/pugixml.hpp", "src/pugixml.cpp") }
    "zlib"     { @("CMakeLists.txt", "zlib.h", "zconf.h") }
  }
  foreach ($rel in $required) {
    $p = Join-Path $dir $rel
    if (-not (Test-Path -LiteralPath $p -PathType Leaf)) {
      throw "$Name missing required source file after checkout: $rel"
    }
  }
  Write-Host "$Name @ $head (clean checkout, $($tracked.Count) tracked files verified)"
  $script:verifiedHeads[$Name] = $head
}

Write-Host "Toolchain:"
$v = & cmake --version; Write-Host $v[0]; if ($LASTEXITCODE -ne 0) { throw "cmake missing" }
$v = & g++ --version; Write-Host $v[0]; if ($LASTEXITCODE -ne 0) { throw "g++ missing" }
$v = & ninja --version; Write-Host "ninja $($v | Select-Object -First 1)"; if ($LASTEXITCODE -ne 0) { throw "ninja missing" }
$v = & python --version; Write-Host $v; if ($LASTEXITCODE -ne 0) { throw "python missing" }

$verifiedHeads = [ordered]@{}
foreach ($name in @("rawspeed", "libraw", "pugixml", "zlib")) {
  Ensure-Repo $name
}

# Fresh LibRaw reference copy with the tracked third-party ARW6 overlay so it
# matches the product's fixed 0.22.3 source (no product code is modified).
# Refuse to reuse any pre-existing libraw-ref directory.
$librawSrc = Join-Path $Deps "libraw"
$librawRef = Join-Path $Deps "libraw-ref"
if (Test-Path -LiteralPath $librawRef) {
  throw "Refusing to reuse existing libraw-ref directory: $librawRef"
}
Copy-Item -LiteralPath $librawSrc -Destination $librawRef -Recurse -ErrorAction Stop
if (-not (Test-Path -LiteralPath (Join-Path $librawRef "libraw\libraw.h") -PathType Leaf)) {
  throw "Fresh LibRaw reference copy is incomplete"
}
$overlay = Join-Path $Repo "engine\third_party\libraw-arw6\files"
if (-not (Test-Path -LiteralPath $overlay -PathType Container)) {
  throw "Missing tracked LibRaw ARW6 overlay: $overlay"
}
$overlayFiles = [ordered]@{}
Get-ChildItem -LiteralPath $overlay -File -Recurse | ForEach-Object {
  $rel = $_.FullName.Substring($overlay.Length + 1)
  $dst = Join-Path $librawRef $rel
  $parent = Split-Path -Parent $dst
  if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
    New-Item -ItemType Directory -Path $parent -ErrorAction Stop | Out-Null
  }
  Copy-Item -LiteralPath $_.FullName -Destination $dst -Force -ErrorAction Stop
  if ((Get-Sha256 $dst) -ne (Get-Sha256 $_.FullName)) {
    throw "LibRaw overlay copy hash mismatch: $rel"
  }
  $overlayFiles[$rel.Replace("\", "/")] = Get-Sha256 $_.FullName
}
if (-not (Test-Path -LiteralPath (Join-Path $librawRef "src\decoders\sony_arw6.cpp") -PathType Leaf)) {
  throw "LibRaw ARW6 overlay was not applied to the fresh reference copy"
}

# 1. zlib static library for RawSpeed DNG Deflate support.
$zlibBuild = Join-Path $Build "zlib"
$zlibPrefix = Join-Path $Prefix "zlib"
$zlibDir = Join-Path $Deps "zlib"
if (-not (Test-Path -LiteralPath (Join-Path $zlibDir "zconf.h")) -and
    (Test-Path -LiteralPath (Join-Path $zlibDir "zconf.h.included"))) {
  Move-Item -LiteralPath (Join-Path $zlibDir "zconf.h.included") -Destination (Join-Path $zlibDir "zconf.h")
}
Invoke-Checked "configure zlib" {
  cmake -G Ninja -S "$zlibDir" -B "$zlibBuild" `
    "-DCMAKE_BUILD_TYPE=Release" "-DCMAKE_C_COMPILER=gcc" `
    "-DCMAKE_INSTALL_PREFIX=$zlibPrefix" `
    "-DZLIB_BUILD_EXAMPLES=OFF" 2>&1 |
    Tee-Object -FilePath (Join-Path $Logs "zlib-configure.log")
}
Invoke-Checked "build zlib" {
  cmake --build "$zlibBuild" -j $Jobs 2>&1 |
    Tee-Object -FilePath (Join-Path $Logs "zlib-build.log")
}
Invoke-Checked "install zlib" {
  cmake --install "$zlibBuild" 2>&1 |
    Tee-Object -FilePath (Join-Path $Logs "zlib-install.log")
}

# 2. RawSpeed static library (OpenMP on, pugixml in-tree, zlib system).
$rsBuild = Join-Path $Build "rawspeed"
$zlibInclude = (Join-Path $Prefix "zlib\include").Replace("\", "/")
$zlibLibrary = (Join-Path $Prefix "zlib\lib\libzlibstatic.a").Replace("\", "/")
$rsSrc = (Join-Path $Deps "rawspeed").Replace("\", "/")
$pugiSrc = (Join-Path $Deps "pugixml").Replace("\", "/")
Invoke-Checked "configure rawspeed" {
  cmake -G Ninja -S "$rsSrc" -B "$rsBuild" `
    "-DCMAKE_BUILD_TYPE=Release" "-DCMAKE_C_COMPILER=gcc" "-DCMAKE_CXX_COMPILER=g++" `
    "-DCMAKE_CXX_FLAGS_RELEASE=-O2 -DNDEBUG" `
    "-DCMAKE_CXX_FLAGS=-isystem $zlibInclude" `
    "-DBUILD_TESTING=OFF" "-DBUILD_TOOLS=OFF" "-DBUILD_BENCHMARKING=OFF" `
    "-DBUILD_FUZZERS=OFF" "-DBUILD_DOCS=OFF" "-DWITH_OPENMP=ON" `
    "-DWITH_PUGIXML=ON" "-DUSE_BUNDLED_PUGIXML=ON" "-DPUGIXML_PATH=$pugiSrc" `
    "-DWITH_ZLIB=ON" "-DUSE_BUNDLED_ZLIB=OFF" "-DZLIB_INCLUDE_DIR=$zlibInclude" `
    "-DZLIB_LIBRARY=$zlibLibrary" "-DHAVE_ZLIB_UNCOMPRESS=1" "-DHAVE_ZLIB_ZERROR=1" `
    "-DWITH_JPEG=OFF" "-DUSE_XMLLINT=OFF" "-DRAWSPEED_ENABLE_WERROR=OFF" `
    "-DRAWSPEED_ENABLE_DEBUG_INFO=OFF" 2>&1 |
    Tee-Object -FilePath (Join-Path $Logs "rawspeed-configure.log")
}
Invoke-Checked "build rawspeed" {
  cmake --build "$rsBuild" --target rawspeed -j $Jobs 2>&1 |
    Tee-Object -FilePath (Join-Path $Logs "rawspeed-build.log")
}

# 3. Native probe (compiles LibRaw reference arm from pinned sources).
$probeBuild = Join-Path $Build "probe"
$probeSrc = $Here.Replace("\", "/")
$pugiLib = (Join-Path $rsBuild "src\external\pugixml\build\libpugixml.a").Replace("\", "/")
$rsLib = (Join-Path $rsBuild "librawspeed.a").Replace("\", "/")
$rsBuildFwd = $rsBuild.Replace("\", "/")
$librawRefFwd = $librawRef.Replace("\", "/")
$camerasXml = (Join-Path $Deps "rawspeed\data\cameras.xml").Replace("\", "/")
Invoke-Checked "configure probe" {
  cmake -G Ninja -S "$probeSrc" -B "$probeBuild" `
    "-DCMAKE_BUILD_TYPE=Release" "-DCMAKE_C_COMPILER=gcc" "-DCMAKE_CXX_COMPILER=g++" `
    "-DCMAKE_CXX_FLAGS_RELEASE=-O2 -DNDEBUG" `
    "-DRAWSPEED_SOURCE_DIR=$rsSrc" "-DRAWSPEED_BUILD_DIR=$rsBuildFwd" `
    "-DRAWSPEED_LIBRARY=$rsLib" "-DPUGIXML_LIBRARY=$pugiLib" `
    "-DZLIB_LIBRARY=$zlibLibrary" "-DLIBRAW_SOURCE_DIR=$librawRefFwd" `
    "-DRAWSPEED_CAMERAS_XML=$camerasXml" 2>&1 |
    Tee-Object -FilePath (Join-Path $Logs "probe-configure.log")
}
Invoke-Checked "build probe" {
  cmake --build "$probeBuild" --target rawspeed_probe -j $Jobs 2>&1 |
    Tee-Object -FilePath (Join-Path $Logs "probe-build.log")
}

$exe = Join-Path $probeBuild "rawspeed_probe.exe"
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Probe binary missing: $exe" }

$manifest = [ordered]@{
  fresh_out = $true
  sentinel = ".rawspeed-out-sentinel"
  verified_heads = $verifiedHeads
  rawspeed_commit = $pins.rawspeed.Commit
  libraw_commit = $pins.libraw.Commit
  pugixml_commit = $pins.pugixml.Commit
  zlib_commit = $pins.zlib.Commit
  libraw_ref_fresh_copy = $true
  libraw_overlay_sha256 = $overlayFiles
  cameras_xml_sha256 = (Get-Sha256 (Join-Path $Deps "rawspeed\data\cameras.xml"))
  probe_sha256 = (Get-Sha256 $exe)
  compiler = (& g++ --version | Select-Object -First 1)
  cmake = (& cmake --version | Select-Object -First 1)
  built_at_utc = (Get-Date).ToUniversalTime().ToString("o")
}
$manifestPath = Join-Path $Logs "build-manifest.json"
$manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $manifestPath -Encoding utf8
Write-Host "Manifest: $manifestPath"
Write-Host "Probe: $exe"

$env:OMP_NUM_THREADS = "4"
$env:RAWPROBE_THREADS = "4"
$selftest = & $exe selftest
$selftestCode = $LASTEXITCODE
$selftest | Tee-Object -FilePath (Join-Path $Logs "selftest.json")
if ($selftestCode -ne 0) { throw "probe selftest failed" }

if (-not $SkipTests) {
  $fixtures = Join-Path $OutDirFull "tests\fixtures"
  $testsLog = Join-Path $Logs "run_tests.log"
  if (Test-Path -LiteralPath $fixtures) { throw "Fixture workdir must be fresh: $fixtures" }
  $testLines = & python -B (Join-Path $Here "tests\run_tests.py") --bin $exe --workdir $fixtures --cameras (Join-Path $Deps "rawspeed\data\cameras.xml") 2>&1
  $testCode = $LASTEXITCODE
  $testLines | Tee-Object -FilePath $testsLog
  if ($testCode -ne 0) { throw "probe tests failed" }
  $guardRoot = Join-Path $OutDirFull "tests\guards"
  $guardLog = Join-Path $Logs "test_guards.log"
  $guardLines = & python -B (Join-Path $Here "tests\test_guards.py") --bin $exe --script-dir $Here --root $guardRoot 2>&1
  $guardCode = $LASTEXITCODE
  $guardLines | Tee-Object -FilePath $guardLog
  if ($guardCode -ne 0) { throw "probe guard tests failed" }
}
Write-Host "Build complete."
