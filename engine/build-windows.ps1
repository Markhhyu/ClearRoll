# Reproducible MinGW/Vulkan validation gate. Paths can all be overridden.
[CmdletBinding()]
param(
    [string]$BuildDirectory,
    [string]$CMakeExecutable,
    [string]$CTestExecutable,
    [string]$Compiler,
    [string]$MakeExecutable,
    [string]$VulkanIncludeDirectory,
    [string]$VulkanLibrary,
    [string]$GlslangExecutable,
    [string]$LibRawSourceDirectory,
    [string]$InputCodecPrefix,
    [string]$LensPrefix,
    [switch]$HostBuild,
    [switch]$NativeRaw = $true,
    [switch]$Desktop = $true,
    [switch]$Fresh,
    # Clean-checkout compile gate only (hosted CI has no Vulkan device).
    [switch]$SkipTests,
    [ValidateRange(1, 64)][int]$Jobs = 4,
    # Extra -D... arguments forwarded to CMake configure (CI uses this to
    # disable OpenMP where a hosted runner's compiler cannot detect it).
    [string[]]$ExtraConfigureArguments = @()
)

$ErrorActionPreference = 'Stop'
$sourceDirectory = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$workspaceDirectory = Split-Path $sourceDirectory -Parent
if (-not $BuildDirectory) { $BuildDirectory = Join-Path $sourceDirectory 'build/windows' }
$BuildDirectory = [IO.Path]::GetFullPath($BuildDirectory)
$runId = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
New-Item -ItemType Directory -Path $BuildDirectory -Force | Out-Null
$manifestPath = Join-Path $BuildDirectory 'toolchain.json'
[ordered]@{ run_id = $runId; timestamp_utc = [DateTime]::UtcNow.ToString('o');
    source_directory = $sourceDirectory; build_directory = $BuildDirectory;
    status = 'preparing'; ctest_passed = $false } |
    ConvertTo-Json | Set-Content -LiteralPath $manifestPath -Encoding UTF8
trap {
    [ordered]@{ run_id = $runId; timestamp_utc = [DateTime]::UtcNow.ToString('o');
        source_directory = $sourceDirectory; build_directory = $BuildDirectory;
        status = 'failed'; ctest_passed = $false; error = $_.Exception.Message } |
        ConvertTo-Json | Set-Content -LiteralPath $manifestPath -Encoding UTF8
    throw $_
}

function Resolve-Tool([string]$Explicit, [string]$Name, [string[]]$Candidates) {
    if ($Explicit) {
        if (-not (Test-Path -LiteralPath $Explicit -PathType Leaf)) { throw "Missing $Name at $Explicit" }
        return (Resolve-Path -LiteralPath $Explicit).Path
    }
    $found = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.Source }
    foreach ($candidate in $Candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    throw "Cannot find $Name; pass its executable path explicitly."
}

function Test-StaticMinGwArchive([string]$CompilerPath, [string]$ArchiveName) {
    $printed = (& $CompilerPath "-print-file-name=$ArchiveName" | Out-String).Trim()
    if (-not $printed -or $printed -eq $ArchiveName) { return $false }
    return Test-Path -LiteralPath $printed -PathType Leaf
}

# Same expression as engine/build-windows-cross.sh. desktop/scripts/windows-imports.mjs
# repeats it and fails the package when any staged exe or dll imports something
# that is neither a Windows system DLL nor a file in the payload.
function Assert-SpektralabHostImports([string]$CompilerDirectory, [string]$HostExecutable) {
    if (-not (Test-Path -LiteralPath $HostExecutable -PathType Leaf)) {
        throw "No host executable at $HostExecutable"
    }
    $objdump = @('objdump.exe', 'x86_64-w64-mingw32-objdump.exe') |
        ForEach-Object { Join-Path $CompilerDirectory $_ } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
        Select-Object -First 1
    if (-not $objdump) {
        $found = Get-Command objdump.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { $objdump = $found.Source }
    }
    if (-not $objdump) { throw "objdump.exe not found next to the compiler; cannot check the host's imports" }
    $stdout = New-TemporaryFile
    $stderr = New-TemporaryFile
    try {
        $process = Start-Process -FilePath $objdump -ArgumentList @('-p', $HostExecutable) -Wait -PassThru -NoNewWindow `
            -RedirectStandardOutput $stdout.FullName -RedirectStandardError $stderr.FullName
        $text = Get-Content -LiteralPath $stdout.FullName -Raw
        if ($process.ExitCode -ne 0) {
            $errorText = Get-Content -LiteralPath $stderr.FullName -Raw
            throw "objdump exited $($process.ExitCode): $errorText"
        }
    } finally {
        Remove-Item -LiteralPath $stdout.FullName, $stderr.FullName -Force -ErrorAction SilentlyContinue
    }
    # Force an array. A single match would otherwise be a string, and -join
    # would walk its characters.
    $imports = @([regex]::Matches($text, '(?im)^\s*DLL Name:\s*(\S+)') | ForEach-Object { $_.Groups[1].Value })
    if ($imports.Count -eq 0) { throw "objdump reported no DLL imports for $HostExecutable; the check did not run" }
    Write-Host "host imports: $($imports -join ' ')"
    $forbidden = @($imports | Where-Object { $_ -match '(?i)libstdc|libgcc|libwinpthread|libgomp|vulkan-1' })
    if ($forbidden.Count -gt 0) {
        throw "spektralab-host.exe imports a non-system DLL: $($forbidden -join ', ')"
    }
    # Keep this expression identical to build-windows-cross.sh. A DLL nobody
    # added to the list fails the build too.
    $allow = '^(kernel32|shell32|shlwapi|winmm|ws2_32|msvcrt|ucrtbase|advapi32|user32|ole32|bcrypt|api-ms-win-crt-[a-z0-9-]+)\.dll$'
    $unexpected = @($imports | Where-Object { $_ -notmatch $allow })
    if ($unexpected.Count -gt 0) {
        throw "spektralab-host.exe imports DLLs outside the system allow-list: $($unexpected -join ', '). Imports: $($imports -join ', ')"
    }
}

$cmakeCandidates = @((Join-Path $workspaceDirectory 'deps\cmake-3.25.0-windows-x86_64\bin\cmake.exe'),
    (Join-Path $env:ProgramFiles 'CMake\bin\cmake.exe'))
$matlabDirectory = Join-Path $env:ProgramFiles 'MATLAB'
if (Test-Path -LiteralPath $matlabDirectory -PathType Container) {
    $cmakeCandidates += Get-ChildItem -LiteralPath $matlabDirectory -Directory |
        Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'bin\win64\cmake\bin\cmake.exe' }
}
$CMakeExecutable = Resolve-Tool $CMakeExecutable 'cmake.exe' $cmakeCandidates
$Compiler = Resolve-Tool $Compiler 'g++.exe' @()
$compilerDirectory = Split-Path $Compiler -Parent
$MakeExecutable = Resolve-Tool $MakeExecutable 'mingw32-make.exe' @((Join-Path $compilerDirectory 'mingw32-make.exe'))
$CTestExecutable = Resolve-Tool $CTestExecutable 'ctest.exe' @((Join-Path (Split-Path $CMakeExecutable -Parent) 'ctest.exe'))

$dependencyDirectory = Join-Path $workspaceDirectory 'deps'
if (-not $VulkanIncludeDirectory) {
    $includeCandidates = @((Join-Path $dependencyDirectory 'Vulkan-Headers\include'))
    if ($env:VULKAN_SDK) { $includeCandidates = @((Join-Path $env:VULKAN_SDK 'Include')) + $includeCandidates }
    $VulkanIncludeDirectory = $includeCandidates | Where-Object { Test-Path -LiteralPath (Join-Path $_ 'vulkan\vulkan.h') } | Select-Object -First 1
}
if (-not $VulkanIncludeDirectory -or -not (Test-Path -LiteralPath (Join-Path $VulkanIncludeDirectory 'vulkan\vulkan.h'))) {
    throw 'Vulkan headers are missing; pass -VulkanIncludeDirectory.'
}
$VulkanIncludeDirectory = (Resolve-Path -LiteralPath $VulkanIncludeDirectory).Path
if (-not $VulkanLibrary) { $VulkanLibrary = Join-Path $env:WINDIR 'System32\vulkan-1.dll' }
if (-not (Test-Path -LiteralPath $VulkanLibrary -PathType Leaf)) { throw "Missing Vulkan loader: $VulkanLibrary" }
$VulkanLibrary = (Resolve-Path -LiteralPath $VulkanLibrary).Path
$glslangCandidates = @((Join-Path $dependencyDirectory 'glslang-build\StandAlone\glslang.exe'))
if ($env:VULKAN_SDK) { $glslangCandidates = @((Join-Path $env:VULKAN_SDK 'Bin\glslangValidator.exe')) + $glslangCandidates }
$GlslangExecutable = Resolve-Tool $GlslangExecutable 'glslangValidator.exe' $glslangCandidates

# MinGW DLL dependencies must also be discoverable when CTest starts a process.
$previousPath = $env:PATH
try {
    $env:PATH = $compilerDirectory + [IO.Path]::PathSeparator + $previousPath
    New-Item -ItemType Directory -Path $BuildDirectory -Force | Out-Null
    $configureArguments = @('-S', $sourceDirectory, '-B', $BuildDirectory,
        '-G', 'MinGW Makefiles', '-DCMAKE_BUILD_TYPE=Release',
        "-DCMAKE_CXX_COMPILER=$($Compiler.Replace('\', '/'))", "-DCMAKE_MAKE_PROGRAM=$($MakeExecutable.Replace('\', '/'))",
        '-DBUILD_TESTING=ON', '-DSPEKTRALAB_REQUIRE_VULKAN=ON', '-DSPEKTRALAB_BUILD_TEST_DLL=ON',
        # libstdc++, libgcc, winpthread and (with OpenMP) libgomp.a. The host
        # must not import the MinGW runtime; v3.0.0 did, and the installer
        # did not ship those DLLs.
        '-DSPEKTRALAB_STATIC_RUNTIME=ON',
        "-DSPEKTRALAB_VULKAN_INCLUDE_DIR=$($VulkanIncludeDirectory.Replace('\', '/'))",
        "-DSPEKTRALAB_VULKAN_LIBRARY=$($VulkanLibrary.Replace('\', '/'))", "-DSPEKTRALAB_GLSLANG=$($GlslangExecutable.Replace('\', '/'))")
    if ($Fresh) { $configureArguments = @('--fresh') + $configureArguments }
    if ($ExtraConfigureArguments.Count -gt 0) { $configureArguments += $ExtraConfigureArguments }
    # Hosted CI cannot always detect OpenMP with a fresh MSYS2 toolchain;
    # the compile gate only needs the engine, so allow disabling it.
    # Without a static libgomp.a, FindOpenMP would select libgomp.dll.a and
    # the host would import libgomp-1.dll. Serial RAW decode instead, the
    # same choice as build-windows-cross.sh.
    $librawOpenMp = $env:SPEKTRALAB_CI_NO_OPENMP -ne '1'
    if (-not $librawOpenMp) {
        $configureArguments += '-DSPEKTRALAB_LIBRAW_OPENMP=OFF'
    } elseif (-not (Test-StaticMinGwArchive $Compiler 'libgomp.a')) {
        Write-Host "note: $Compiler has no static libgomp.a; LibRaw is built without OpenMP (serial RAW decode)"
        $configureArguments += '-DSPEKTRALAB_LIBRAW_OPENMP=OFF'
        $librawOpenMp = $false
    }
    Write-Host "cmake arguments: $($configureArguments -join ' ')"
    $configureArguments += "-DSPEKTRALAB_BUILD_DESKTOP=$(if ($Desktop -and $NativeRaw) { 'ON' } else { 'OFF' })"
    $configureArguments += "-DSPEKTRALAB_BUILD_HOST=$(if ($HostBuild) { 'ON' } else { 'OFF' })"
    if ($HostBuild) {
        if (-not $NativeRaw) { throw 'The host requires -NativeRaw.' }
        if (-not $InputCodecPrefix) { $InputCodecPrefix = Join-Path $dependencyDirectory 'input-codecs/install' }
        if (-not (Test-Path -LiteralPath (Join-Path $InputCodecPrefix 'include/lcms2.h'))) {
            throw 'Input codecs are missing; run engine/setup-input-codecs.py first, then pass -InputCodecPrefix.'
        }
        $configureArguments += "-DSPEKTRALAB_INPUT_CODEC_PREFIX=$($InputCodecPrefix.Replace('\', '/'))"
        if (-not $LensPrefix) { $LensPrefix = Join-Path $dependencyDirectory 'lens-codecs/install' }
        if (-not (Test-Path -LiteralPath (Join-Path $LensPrefix 'share/lensfun/version_2'))) {
            throw 'Lens calibration database is missing; run engine/setup-lens-codecs.py first, then pass -LensPrefix.'
        }
        $configureArguments += "-DSPEKTRALAB_LENS_PREFIX=$($LensPrefix.Replace('\', '/'))"
    }
    if ($NativeRaw) {
        if (-not $LibRawSourceDirectory) { $LibRawSourceDirectory = Join-Path $dependencyDirectory 'LibRaw-0.22.3' }
        if (-not (Test-Path -LiteralPath (Join-Path $LibRawSourceDirectory 'libraw\libraw.h'))) {
            throw 'LibRaw is missing; run engine/setup-libraw.ps1 first.'
        }
        $LibRawSourceDirectory = (Resolve-Path -LiteralPath $LibRawSourceDirectory).Path
        $configureArguments += @('-DSPEKTRALAB_BUILD_NATIVE_RAW=ON', "-DSPEKTRALAB_LIBRAW_SOURCE=$($LibRawSourceDirectory.Replace('\', '/'))")
    } else { $configureArguments += '-DSPEKTRALAB_BUILD_NATIVE_RAW=OFF' }
    & $CMakeExecutable @configureArguments 2>&1 | Tee-Object -FilePath (Join-Path $BuildDirectory 'configure.log')
    if ($LASTEXITCODE -ne 0) { throw "CMake configuration failed ($LASTEXITCODE)." }
    & $CMakeExecutable --build $BuildDirectory --parallel $Jobs 2>&1 | Tee-Object -FilePath (Join-Path $BuildDirectory 'build.log')
    if ($LASTEXITCODE -ne 0) { throw "Build failed ($LASTEXITCODE)." }
    if ($HostBuild) {
        Assert-SpektralabHostImports $compilerDirectory (Join-Path $BuildDirectory 'engine\host\spektralab-host.exe')
    }
    # Python 3.8+ does not use PATH to resolve DLL dependencies of the test
    # DLL and the tools that are not the shipped host. Those still link the
    # MinGW runtime dynamically. The host itself is static; stage-host.sh does
    # not package this directory.
    $runtimeManifest = @()
    $runtimeNames = @('libgcc_s_seh-1.dll', 'libstdc++-6.dll', 'libwinpthread-1.dll')
    if ($NativeRaw -and $librawOpenMp) { $runtimeNames += 'libgomp-1.dll' }
    # libgomp on this toolchain imports libdl; without it the RAW tests exit
    # with STATUS_DLL_NOT_FOUND unless the compiler bin directory is on PATH.
    if (Test-Path -LiteralPath (Join-Path $compilerDirectory 'libdl.dll') -PathType Leaf) {
        $runtimeNames += 'libdl.dll'
    }
    foreach ($runtimeName in $runtimeNames) {
        $runtimeSource = Join-Path $compilerDirectory $runtimeName
        if (-not (Test-Path -LiteralPath $runtimeSource -PathType Leaf)) {
            throw "Missing x64 MinGW runtime $runtimeSource"
        }
        Copy-Item -LiteralPath $runtimeSource -Destination (Join-Path $BuildDirectory "engine\$runtimeName") -Force
        $runtimeManifest += [ordered]@{ name = $runtimeName; source = $runtimeSource;
            sha256 = (Get-FileHash -LiteralPath $runtimeSource -Algorithm SHA256).Hash.ToLowerInvariant() }
    }
    if (-not $SkipTests) {
        & $CTestExecutable --test-dir $BuildDirectory --output-on-failure 2>&1 | Tee-Object -FilePath (Join-Path $BuildDirectory 'ctest.log')
        if ($LASTEXITCODE -ne 0) { throw "CTest failed ($LASTEXITCODE)." }
    }

    $sourceFiles = @('CMakeLists.txt', 'engine\CMakeLists.txt', 'engine\windows_exports.def', 'engine\build-windows.ps1', 'engine\setup-libraw.ps1') |
        ForEach-Object { Get-Item -LiteralPath (Join-Path $sourceDirectory $_) }
    foreach ($subdirectory in @('engine\src', 'engine\include', 'engine\resources', 'engine\resources_product', 'engine\third_party', 'engine\tests', 'engine\tools', 'engine\cmake')) {
        $sourceFiles += Get-ChildItem -LiteralPath (Join-Path $sourceDirectory $subdirectory) -File -Recurse |
            Where-Object { $_.FullName -notmatch '[\\/]__pycache__[\\/]' -and $_.Extension -ne '.pyc' }
    }
    $sourceManifest = $sourceFiles | Sort-Object FullName | ForEach-Object {
        [ordered]@{ path = $_.FullName.Substring($sourceDirectory.Length + 1).Replace('\', '/'); sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant() }
    }
    $shaderManifest = Get-ChildItem -LiteralPath (Join-Path $BuildDirectory 'engine\resources\vulkan') -Filter '*.spv' -File | Sort-Object Name | ForEach-Object {
        [ordered]@{ path = $_.Name; sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant() }
    }
    $manifest = [ordered]@{
        run_id = $runId
        status = 'passed'
        timestamp_utc = [DateTime]::UtcNow.ToString('o')
        source_directory = $sourceDirectory
        build_directory = $BuildDirectory
        cmake = $CMakeExecutable
        cmake_version = (& $CMakeExecutable --version | Select-Object -First 1)
        compiler = $Compiler
        compiler_version = (& $Compiler --version | Select-Object -First 1)
        make = $MakeExecutable
        vulkan_headers = $VulkanIncludeDirectory
        vulkan_loader = $VulkanLibrary
        vulkan_loader_sha256 = (Get-FileHash -LiteralPath $VulkanLibrary -Algorithm SHA256).Hash.ToLowerInvariant()
        glslang = $GlslangExecutable
        glslang_version = @(& $GlslangExecutable --version)
        glslang_sha256 = (Get-FileHash -LiteralPath $GlslangExecutable -Algorithm SHA256).Hash.ToLowerInvariant()
        dll = (Join-Path $BuildDirectory 'engine\spektrafilm_engine.dll')
        dll_sha256 = (Get-FileHash -LiteralPath (Join-Path $BuildDirectory 'engine\spektrafilm_engine.dll') -Algorithm SHA256).Hash.ToLowerInvariant()
        ctest_passed = (-not $SkipTests)
        tests = $(if ($SkipTests) { 'skipped (clean-checkout build only)' } else { 'ctest' })
        native_raw = [bool]$NativeRaw
        host = [bool]$HostBuild
        input_codec_prefix = $InputCodecPrefix
        desktop = [bool]($Desktop -and $NativeRaw)
        desktop_executable_sha256 = $(if ($Desktop -and $NativeRaw) { (Get-FileHash -LiteralPath (Join-Path $BuildDirectory 'engine\SpektraLab.exe') -Algorithm SHA256).Hash.ToLowerInvariant() } else { $null })
        native_raw_executable_sha256 = $(if ($NativeRaw) { (Get-FileHash -LiteralPath (Join-Path $BuildDirectory 'engine\spk_raw_render.exe') -Algorithm SHA256).Hash.ToLowerInvariant() } else { $null })
        libraw_source_directory = $LibRawSourceDirectory
        libraw_source_files = @($(if ($NativeRaw) { Get-ChildItem -LiteralPath $LibRawSourceDirectory -File -Recurse | Sort-Object FullName | ForEach-Object {
            [ordered]@{ path = $_.FullName.Substring($LibRawSourceDirectory.Length + 1).Replace('\', '/'); sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant() }
        } }))
        mingw_runtime = $runtimeManifest
        source_files = @($sourceManifest)
        spirv = @($shaderManifest)
    }
    $manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
    Write-Output "Windows validation build passed. Manifest: $(Join-Path $BuildDirectory 'toolchain.json')"
} finally {
    $env:PATH = $previousPath
}
