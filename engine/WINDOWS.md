# Windows build and validation

The Windows port uses the existing C++20 film/print pipeline with a Vulkan
compute backend. It includes a native RAW-to-TIFF command-line host and a
minimal Win32 viewer. Both run without Python. The current desktop app
uses Tauri and the same Vulkan host. The optional `build.sh` script builds
the Metal engine for reference comparisons.

The port began at `8a3187434ced21253940f84c746b94128860a2f8` and is integrated
with the author's `Windows_Port` starting point, `61bfc49a38e92b9d7915754982de3af13245403f`.
Capabilities that have not been explicitly ported remain unsupported. Passing the local
tests does not establish whole-image equivalence with Metal or the external
Python film-model reference.

- [Native RAW and TIFF contracts](WINDOWS_NATIVE_RAW.md)
- [Minimal Win32 viewer](WINDOWS_DESKTOP.md)
- [ClearRoll Tauri desktop build and packaging](../docs/RELEASE-RUNBOOK.md)
- [Implemented and tested feature coverage](../docs/archive/WINDOWS_FEATURE_COVERAGE.md)
- [ProPhoto preview, parallel RAW and direct-export validation](../docs/archive/WINDOWS_WIDE_GAMUT.md)

## Requirements and build

The validated toolchain is 64-bit MinGW GCC 15.2 and CMake/CTest 3.25.0 on
Windows, with an NVIDIA GeForce RTX 5070 Ti. MSVC and other GPU vendors have
not completed the same acceptance tests.

Install a C++20 MinGW compiler, CMake/CTest and Vulkan development tools. Put
the compiler and CMake tools on `PATH`; the build wrapper can find
`mingw32-make.exe` beside the compiler. Vulkan needs headers, a shader compiler
(`glslangValidator`) and an installed GPU driver. An installed Vulkan SDK can
be selected through `VULKAN_SDK`; every tool path can also be supplied
explicitly. With MinGW, the Windows Vulkan loader DLL can be used as linker
input when no SDK import library is supplied.

Run commands from the repository root:

```powershell
$build = Join-Path (Get-Location) 'build/windows'
$deps = Join-Path (Split-Path (Get-Location) -Parent) 'deps'
& .\engine\setup-libraw.ps1 -DependencyDirectory $deps
& .\engine\build-windows.ps1 `
    -BuildDirectory $build `
    -LibRawSourceDirectory (Join-Path $deps 'LibRaw-0.22.3')
```

`setup-libraw.ps1` downloads and verifies a fixed official source archive,
applies the tracked Sony ARW 6 / A7 V overlay from
`engine/third_party/libraw-arw6/`, and does not install a system-wide library.
It also upgrades an existing pristine 0.22.3 tree by applying the overlay;
CMake and the setup script reject a plain or locally patched LibRaw tree.
CMake itself does not download it. The wrapper builds, deploys adjacent MinGW
runtime DLLs, runs CTest, and writes `toolchain.json` containing source,
shader, dependency and executable hashes. A failed run records failure instead
of leaving an old success manifest.

The wrapper defaults to this checkout's `build/windows` directory. Use a
different `-BuildDirectory` when preserving an earlier baseline or building
another checkout. Do not reuse a CMake directory configured for another
source tree. `-Fresh` requires CMake 3.24 or newer; the project itself requires
CMake 3.20 or newer.

Useful options:

| Option | Effect |
|---|---|
| `-Desktop:$false` | Build the native RAW CLI and engine without the Win32 viewer |
| `-NativeRaw:$false` | Build the pixel-input engine and its tests; also disables the viewer |
| `-Compiler`, `-MakeExecutable` | Select the MinGW compiler and make program |
| `-CMakeExecutable`, `-CTestExecutable` | Select the configure/build and test tools |
| `-VulkanIncludeDirectory`, `-VulkanLibrary`, `-GlslangExecutable` | Select Vulkan development tools explicitly |
| `-LibRawSourceDirectory` | Use an already extracted, verified LibRaw 0.22.3 tree |

Direct CMake configuration supports `SPEKTRALAB_BUILD_NATIVE_RAW`,
`SPEKTRALAB_BUILD_DESKTOP` and `SPEKTRALAB_LIBRAW_SOURCE`.
`SPEKTRALAB_REQUIRE_VULKAN=ON` makes missing Vulkan tools a configuration
failure; without it, CMake can build only the portable core. The wrapper
always requires Vulkan. Generated SPIR-V and binaries stay in the build
directory; tracked baked resources do not need regeneration.

### Export, input and lens dependencies

The host links three further static dependency sets. Each is fetched and
verified by its own script; CMake never downloads them, and each script
refuses to overwrite a modified source tree. They install under `build/deps`
by default (`SPEKTRALAB_DEPS_DIR`), which is what the CMake cache uses.

```powershell
# Export codecs: libjpeg-turbo 3.2.1, libpng 1.6.59, zlib-ng 2.3.3, nasm 2.16.03
& .\engine\setup-codecs.ps1 -DependencyDirectory .\build\deps\export-codecs

# Input codecs: OpenEXR 3.5.5, Imath 3.2.3, libheif 1.23.7, libde265 1.1.3, Little CMS 2.20
python .\engine\setup-input-codecs.py `
    --sources .\build\deps\input-codecs `
    --build .\build\deps\input-codecs-build `
    --install .\build\deps\input-codecs\install `
    --generator "MinGW Makefiles" --cc gcc --cxx g++ --make mingw32-make --jobs 8

# Lens correction: Lensfun on a static GLib 2.86.5 (needs Meson 1.12.1 and Ninja)
python .\engine\setup-lens-codecs.py `
    --sources .\build\deps\lens-codecs `
    --build .\build\deps\lens-codecs-build `
    --install .\build\deps\lens-codecs\install `
    --generator "MinGW Makefiles" --cc gcc --cxx g++ --make mingw32-make --jobs 8
```

`setup-lens-codecs.py` also needs the PCRE2/zlib wrap archives in the GLib
`subprojects/packagecache` and two pinned subprojects (`libffi`,
`proxy-libintl`) cloned under `subprojects/`. It downloads and verifies them
itself; on a machine that cannot reach GitHub or gitlab.freedesktop.org, place
the verified archives and clones there first — the script reuses both instead
of fetching.

CMake finds the installations through their default paths
(`<deps>/export-codecs`, `<deps>/input-codecs/install`,
`<deps>/lens-codecs/install`); override with `SPEKTRALAB_CODECS_DIR`,
`SPEKTRALAB_INPUT_CODEC_PREFIX` and `SPEKTRALAB_LENS_PREFIX`.

`build-windows.ps1` passes `-DSPEKTRALAB_STATIC_RUNTIME=ON`. That links
libstdc++, libgcc and winpthread into `spektralab-host.exe`, and it makes
LibRaw use this compiler's `libgomp.a` instead of `libgomp.dll.a`. WinLibs
GCC 16.2's static `libgomp.a` references `dlopen`/`dlsym`;
`engine/cmake/LibRaw.cmake` links `libdl.a` after libgomp when the compiler
ships that archive. A final `-static` cannot undo an explicit
`libgomp.dll.a`, which is why the static archive is selected first. v3.0.0
did not pass the flag, so the host imported `libgcc_s_seh-1.dll`,
`libstdc++-6.dll`, `libwinpthread-1.dll`, `libgomp-1.dll` and `libdl.dll`,
and the installer did not ship them.

If this compiler has no `libgomp.a`, the script builds LibRaw without OpenMP
(serial RAW decode, the same choice as `build-windows-cross.sh`) rather than
importing `libgomp-1.dll`. After the host links, the script runs `objdump -p`
and fails if the exe imports anything outside the system allow-list shared
with `build-windows-cross.sh`.

The MinGW DLLs copied into `build/windows/engine/` are for the test DLL and
the tools that are not the shipped host. `stage-host.sh` does not package
that directory. Python 3.8+ does not search `PATH` for those test binaries.

A hand-configured directory that does not go through the script needs the
same `-DSPEKTRALAB_STATIC_RUNTIME=ON`. Passing only
`-DCMAKE_CXX_STANDARD_LIBRARIES=-ldl` resolves `dlopen` when libgomp was
already the static archive; it does not stop CMake from picking
`libgomp.dll.a`. Putting `-ldl` in `CMAKE_EXE_LINKER_FLAGS` is not enough
either: CMake emits it before the archives, where it resolves nothing.

To inspect the host after a build:

```powershell
objdump -p build\windows\engine\host\spektralab-host.exe | findstr "DLL Name"
```

Every name there is a Windows system DLL (`kernel32`, `user32`, the
`api-ms-win-crt-*` forwarders, and the rest of the allow-list). The
packaging script repeats the check for every staged exe and dll and fails
if one imports a DLL that is neither a system DLL nor a file in the payload.

### Packaging the desktop installer

`desktop/scripts/build-agent.mjs` stages the agent CLI and requires the pinned
Node **v24.23.0** runtime. Point packaging at one before running it:

```powershell
$env:SPEKTRALAB_NODE_RUNTIME = 'D:\path\to\node-v24.23.0-win-x64\node.exe'
npm run package:win   # from desktop/
```

Without it packaging stops at `Packaging needs the verified Node v24.23.0
runtime (SPEKTRALAB_NODE_RUNTIME)`. The installer is built from the staged host
in `build/host-win-x64`, so rebuild and restage that host after engine changes
(`engine/stage-host.sh` needs Git Bash on Windows and
`SPEKTRALAB_DEPS_DIR` pointing at the LibRaw and Vulkan-Headers trees).

### TypeScript desktop shell

The current Windows/Linux editor is the Tauri application under `desktop/`;
follow [its build instructions](../desktop/README.md) and build its web assets
before compiling with `tauri/custom-protocol`. Its Rust library is an `rlib`
used by the desktop executable and unit tests. It has no public Rust C ABI or
mobile library target, so the template's unused `staticlib`/`cdylib` outputs
are omitted. In particular, this prevents older MinGW linkers from attempting
to auto-export more than 65,535 symbols from an unused DLL when linking newer
Rust dependencies. No environment-specific export suppression flag is needed.

Host requests retain their workspace lease until the native response or a
confirmed child-process exit, even after the interface times out. Cancel and
ping remain available. Restart terminates and reaps the previous process
before launching its replacement; a late reply from an old host generation
cannot complete a new request or release that request's lease.
Pipe writes share the request's timeout budget and are bounded to 30 seconds;
a stalled or partial write terminates and reaps the matching host, so it
cannot indefinitely block the restart command or release a still-running job.

## Runtime and result ownership

Build outputs are in `build/windows/engine`. The native CLI is
`spk_raw_render.exe`, the minimal viewer is `SpektraLab.exe`, and regression
tools use `spektrafilm_engine.dll`. Keep each of those tools' adjacent MinGW
runtime DLLs, complete `resources` directory and licence notices when moving
it. `spektralab-host.exe` does not need them: it is linked with the static
runtime. The shared engine DLL is still needed by tools that explicitly load
it. Vulkan comes from the GPU driver.

On Windows, `spk_result.rgba16` points to an independently owned CPU RGBA16
result. `texture` is its opaque ownership handle, **not a drawable Vulkan
image**. Respect `row_stride_px` and release with `spk_result_free`. Previously
returned results remain valid after further renders and after their session
or engine is destroyed. Existing public C API signatures are unchanged; the
three additional upstream entry points are exported, bringing the total to 28.

Compute planes and caches use device-local GPU memory. Explicit upload,
device-copy and readback operations use staging buffers; readback prefers
host-cached memory. Transfers and dispatches remain synchronous with explicit
dependencies. The original per-node flush policy remains in place. Staging
capacity is tracked separately from the engine's pool ledger; neither ledger
is a measurement of physical peak VRAM.

The October 18 memory follow-up bounds staging at 64 MiB per direction,
reclaims idle scratch, releases LibRaw earlier, streams TIFF output and saves
inactive editor caches exactly during private batch exports. See
[WINDOWS_MEMORY.md](WINDOWS_MEMORY.md) for lifetime rules, measured savings,
the disk-I/O tradeoff and regression commands.

## Reproduce the local gates

The integrated Win32 build passed **33 CTest tests** and the native RAW build
without desktop **45**; the backend-only configuration defines 26. These cover
schema, setup, GPU math and transfers, geometry, LUT/DI, C ABI ownership, TIFF,
RAW error handling, headroom math, metadata-only LibRaw linkage and desktop
conversion/viewport boundaries. The default desktop CTest does not open a
visible window or require a private RAW fixture.

```powershell
ctest --test-dir build/windows --output-on-failure
```

Python 3.11 or newer is optional test tooling. With NumPy and Pillow available, run the
portable tool tests and a generated deterministic engine fixture:

```powershell
python -m unittest discover -s engine/tests -p 'test_*.py'
python engine/tools/windows_fixture.py generate `
    --output-dir build/validation/fixture --size 180
python engine/tools/windows_fixture.py run `
    --driver build/windows/engine/spk_render_fixture.exe `
    --resources build/windows/engine/resources `
    --fixture-dir build/validation/fixture `
    --output-dir build/validation/fixture-run
python engine/tools/windows_features.py `
    --library build/windows/engine/spektrafilm_engine.dll `
    --resources build/windows/engine/resources `
    --output build/validation/features
```

The recorded Python tool gate passed 47 tests. Test outputs must use fresh
paths: the fixture and integration tools intentionally refuse overwrites.
Generated manifests bind inputs, resolved parameters, binaries, resources and
outputs by hash. Their reports explicitly distinguish local execution from
external parity.

For camera-input tests, supply your own supported RAW and follow
[WINDOWS_NATIVE_RAW.md](WINDOWS_NATIVE_RAW.md). Private RAWs and full-size
developer render outputs are not distributed with this repository.

## Correctness and performance boundaries

The Vulkan port contains 34 registered kernels, including two diagnostic
probes. The independent IIR, resample, geometry and LUT/DI tests compare with
analytic or float64 references. Grain tests check exact Philox integers and
distribution moments; they do not establish equality of every seeded Metal
Poisson draw. Exact repeated-image comparisons disable stochastic effects.
Default-effect rendering is exercised separately with grain, glare and
automatic exposure enabled.

A FIR boundary repair avoids GLSL signed remainder on negative coordinates.
The old implementation produced incorrect edge values in both whole frames
and stripes. Its output is deliberately **not** the current pixel baseline.
The corrected shader passes 144 exact boundary cases, 35 deterministic
whole/stripe/reprint combinations and a full-size ARW stripe comparison.
Material data and baked LUTs were unchanged. Stochastic stripe combinations
and external whole-image parity still need broader validation.

Recorded developer measurements on 2026-10-03 used a 4688×7028 (32.95 MP)
decoded ARW and default effects, across three processes with one first full
render, five warm full renders and five cached reprints each:

| Complete render call | Median | Range |
|---|---:|---:|
| First full | 871.41 ms | 864.83–873.88 ms |
| Warm full | 229.30 ms | 227.10–232.89 ms |
| Cached reprint | 66.72 ms | 65.33–73.46 ms |

These calls include negative-cache handling and owned CPU RGBA16 delivery.
They exclude RAW decoding, engine creation, input upload and file export.
They are historical measurements for that input and GPU, not a portable
performance guarantee or a matched 45 MP Nikon/Mac comparison. Use
`tools/windows_performance.py --help` to repeat the protocol on your own
decoded fixture. Native RAW timing is covered separately in the RAW guide.
Do not replace complete-call timing with a sum of GPU node measurements.

Formal timing disables verbose diagnostics. For a separate diagnostic run,
`SPEKTRAFILM_TRANSFER_TIMINGS=1` logs memory types, transfer byte counts,
elapsed time and staging capacity. It is disabled by default.

The existing parity entry points accept `--resources`; ctypes-based entry
points also accept `--library` (`--dylib` is an alias). Environment overrides
are `SPEKTRAFILM_ENGINE_LIBRARY` and `SPEKTRAFILM_ENGINE_RESOURCES`. External
Metal/Python film-model parity requires a matching reference checkout or
independently produced outputs; the local gates do not provide that oracle.
