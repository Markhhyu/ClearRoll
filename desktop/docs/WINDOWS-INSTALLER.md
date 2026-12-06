# Building and verifying the Windows installer

The NSIS installer (`ClearRoll-<version>-x64-setup.exe`) cross-builds on macOS.
CI builds it natively on `windows-latest` (MSVC) and installs it there. The
hosted runner does not verify rendering on a real Windows GPU.

New Windows installers do not assign default applications for RAW or TIFF.
Open images from inside ClearRoll. Linux file associations are unchanged.
This does not repair registry values left by older installers, and running
an older uninstaller (including during an upgrade) can still affect them.

## L1 acceptance without publishing

Use the requested branch locally. Save its commit and workspace status before
building, and record the installer digest against that source. If the
checkout has uncommitted changes, record that fact; the commit alone does not
identify the tested build. This procedure does not need a push, tag or release.

1. Stage the Windows host and resources from this checkout (not a release
   download). Follow [the Windows build instructions](../../engine/WINDOWS.md)
   or run `engine/build-windows-cross.sh` in the existing Linux/MinGW setup.
   Pull the LFS model in the build checkout and use the project's ONNX
   Runtime setup before staging. An already-staged host is suitable only if
   it was built from the same source being checked.
2. In an x64 MSVC Developer PowerShell with Rust stable and Node 24.23.0,
   run the following from the repository root. The GNU-only workstation
   can build the installer using the MinGW instructions below, but must not
   substitute a compile-only check for the MSVC test result.

   ```powershell
   rustup target add x86_64-pc-windows-msvc
   Push-Location desktop
   npm ci
   npm run build:web
   Push-Location src-tauri
   cargo test --locked --lib --target x86_64-pc-windows-msvc
   Pop-Location
   node scripts/package.mjs win --host-dir ..\build\host-win-x64
   Pop-Location
   ```

   Stop and investigate any nonzero exit. In particular,
   `STATUS_ENTRYPOINT_NOT_FOUND` or a missing test summary means **not
   executed**, even if compilation succeeded.
3. Check the SHA-256 of the exact installer against its adjacent
   `.exe.sha256`, then install on a Windows user account reserved for
   acceptance. The app shares its data identifier with older builds; do not
   run the uninstall scenarios on a production pack library. Launch the
   installed app with a Vulkan 1.1-capable driver and WebView2.
4. From the repository root, run
   `python desktop/scripts/make-pack-smoke-fixtures.py <dir>` (replace
   `<dir>` with a writable directory). It writes the installable archives
   `l1-smoke-profile.zip`, `l1-smoke-preset.zip`, `l1-smoke-border.zip`,
   `l1-smoke-border-2.0.0.zip`, `l1-smoke-preset-export.zip`, and
   `l1-smoke-watermark-template.zip`, and a separate `l1-smoke-source.tif`.
   Open two differently named copies of the TIFF as independent frames.
   The profile stock is `l1_smoke_gold_200` and the edit preset selects
   built-in stocks. The border's original version is blue and the second
   version is rose. Both deliberately share the same pack and style IDs.
   For other packs,
   verify the manifest hashes and that the `app` range includes the build's
   version (see [PACKS.md](PACKS.md)). The
   [example manifest](packs/example/README.md) is not installable.
   Record each tested pack id and version.

| Case | What to verify in the installed app |
| --- | --- |
| Profile | Install the pack in Settings, select its stock in Develop, render and export. Reopen the frame: the sidecar still pins the exact profile pack/version. Uninstall it: frame edits survive, the missing id/version is shown, the app does not substitute another stock, and the affected export is refused. |
| Edit preset | Install and apply it in the film panel, then reopen and confirm `packs.preset` in the sidecar. Uninstalling removes it from the picker but preserves the applied settings and the export. |
| Border | Select the pack style on one instant card and a different border on the second. Reopen both; export individual cards and a two-frame collage. Confirm each card still has the style of its own frame. Uninstall the pack: the affected frame names the missing pack, never falls back silently, and cannot export as if it still had the card. The other frame must still export. |
| Update, rollback and Re-link | Pin a frame to the blue 1.0.0 border. Install rose 2.0.0; new picks can select rose, but the old frame and its export must remain blue. Switch the active version back to 1.0.0 in settings; check the picker without rewriting either frame. When testing single-version removal, confirm the retained version still renders an exact pin, and that removing the active version does not activate another version. Then uninstall both versions, install only rose 2.0.0, and reopen the original frame. Export must not silently succeed. Explicitly Re-link and verify that the sidecar pin becomes 2.0.0 and the exported border turns rose. |
| Export preset | Copy L1 Smoke Export into a local recipe. Confirm PNG, 320-pixel long edge and local destination; export, uninstall the pack, then export again with the copied recipe. |
| Watermark | Apply the L1 template with Chinese brush font. Confirm the proof and exported PNG both show 验收 near the top left. Keep an unwatermarked export to compare; the watermark must change actual file pixels. |
| Install cancellation and recovery | On a verified fixture large enough to show progress, cancel before commit. Confirm no new version or files become active, the prior pack and its pinned export still work, and a retry can install successfully. After the commit stage the UI must not show a cancelled outcome. |

Record the Windows and GPU/driver versions, build and digest, pack ids,
test-log pass/fail counts, exported files, and the observed result for each
row. Hosted Windows CI only runs the MSVC Rust suite and packaging/host
startup checks; it does not replace the real-window steps above. There is no
new result until those checks run. When remote CI is authorized, the
existing `Desktop (Linux, Windows)` workflow can build a
`clearroll-windows-x64` Actions artifact with `publish_windows` left off.

### Recorded v4 installed-app run (2026-12-03)

The installed v4 candidate opened synthetic TIFFs. Profile install, selection,
render/export, missing-profile refusal, reinstall recovery, edit-preset
sidecar pin, border update and rollback were observed in the real window.
A 2400 × 3000 collage JPEG retained a factory-white card on the left and a
version-pinned blue card on the right; activating the newer border did not
change the blue card in a reopened collage. An imported export formula
produced PNG with a 320 px image long edge (before the instant border); a
single-frame export also included the Chinese watermark from a pack.

Two issues were observed on that build: the pack picker showed the
photograph filter, and a two-frame pool export wrote one image while
reporting `no session` for the other. The source changes add a ZIP-only
picker and keep interactive session IDs out of background-host requests.
The two fixes have automated regression coverage, but need a fresh Windows
installer retest. Explicit border Re-link, interactive install cancellation,
and the installed-app performance budget remain separate checks.

## Building on Windows itself (MinGW)

The same script runs natively on Windows when the toolchain is MinGW rather than MSVC:

```powershell
$env:PATH = "$env:USERPROFILE\.cargo\bin;C:\Program Files (x86)\NSIS;" + $env:PATH
$env:CLEARROLL_WIN_TOOLCHAIN = 'gnu'                                    # otherwise it asks for MSVC (legacy: SPEKTRALAB_WIN_TOOLCHAIN)
$env:CLEARROLL_NODE_RUNTIME = '...\node-v24.23.0-win-x64\node.exe'      # build-agent verifies this exact version (legacy: SPEKTRALAB_NODE_RUNTIME)
npm run package:win -- --host-dir ..\build\host-win-x64
```

`--host-dir` must hold `clearroll-host.exe`, `engine/`, `licenses/`,
`onnxruntime.dll` and `DirectML.dll` in the same directory. The Windows runtime
is Microsoft.ML.OnnxRuntime.DirectML 1.24.4 plus DirectML.dll from
Microsoft.AI.DirectML 1.15.4 (`engine/setup-onnxruntime.ps1` fetches both).
`onnxruntime.dll` imports `DirectML.dll` from its own directory, plus
`msvcp140.dll`, `msvcp140_1.dll`, `vcruntime140.dll` and `vcruntime140_1.dll`.
Put the VC++ DLLs next to the host as well, or package on Windows where Visual
Studio's x64 CRT redist is installed: the packager copies the missing names
from there. `d3d12.dll`, `dxgi.dll` and `dxcore.dll` are Windows system DLLs.
It does not copy a MinGW runtime. `clearroll-host.exe` is linked with
`-DSPEKTRALAB_STATIC_RUNTIME=ON` and imports only Windows system DLLs; v3.0.0's
host imported `libgcc_s_seh-1.dll`, `libstdc++-6.dll`, `libwinpthread-1.dll`,
`libgomp-1.dll` and `libdl.dll`, and the installer did not contain them.
Packaging reads every staged exe and dll and stops if one of them imports a
DLL that is neither a Windows system DLL nor a file already in the payload.
If esbuild stops with
`remove ...\Temp\esbuild-...: Access is denied` on Windows, point `TEMP` at a workspace
directory before running; the temporary esbuild binary can still be locked by a scanner.

## One-time setup

```bash
brew install rustup makensis mingw-w64 sevenzip     # sevenzip only for checking the result
rustup default stable                               # if rustup has no toolchain yet
rustup target add x86_64-pc-windows-gnu
cd desktop && npm ci
```

Homebrew's `rust` formula can be installed alongside, but it has no Windows
target. `scripts/package.mjs` puts rustup's proxies (`~/.cargo/bin`,
`/opt/homebrew/opt/rustup/bin`) first on `PATH` and stops if the `rustc` it
finds is not rustup's.

## Build

```bash
cd desktop
node scripts/package.mjs windows --host-dir <dir with clearroll-host.exe + engine/>
# or: CLEARROLL_HOST_DIR=<dir> npm run package:windows
# with no host argument it reads ../build/host-win-x64 (engine/build-windows-cross.sh output)
```

The output is `desktop/release/windows/ClearRoll-<version>-x64-setup.exe`
with a matching `.exe.sha256` file. The product name is `ClearRoll`, the main
binary is `clearroll.exe`, and the application identifier is `app.clearroll.desktop`
(with automatic first-launch migration from legacy `app.spektralab.desktop` data directories).
Because NSIS keys the install directory and the uninstall entry on the product name
while changing `mainBinaryName` (`spektralab.exe` → `clearroll.exe`), uninstall an older
SpektraLab/`spektralab.exe` build first before installing this unified ClearRoll build.
The script refuses to run without `clearroll-host.exe` and its `engine/`
resources. It also refuses if any tool is missing (`makensis`,
`x86_64-w64-mingw32-gcc`, `x86_64-w64-mingw32-windres`, or the rustup target)
and names the command that installs it.

It refuses, too, when the subject-mask payload is incomplete, because both
halves of it used to go missing without failing anything:

- `engine/segmentation/isnet-general-use.onnx` is tracked through **Git LFS**.
  A checkout that never ran `git lfs pull` carries a 134-byte pointer, and the
  installer then ships without AI masks. `actions/checkout` needs `lfs: true`.
- `onnxruntime.dll` and `DirectML.dll` are not tracked (they are under the
  `*.dll` rule). Run `engine/setup-onnxruntime.ps1` (or the `.sh` twin CI
  uses) before `build-windows-cross.sh`; `stage-host.sh` copies the pair
  beside the host and refuses to stage a Windows host without both. The
  packaged pair replaces the previous CPU-only `onnxruntime.dll` (11,569,696
  bytes, and a second copy under `engine/`). On disk the install gains the
  14,682,160-byte DirectML `onnxruntime.dll` and the 18,527,264-byte
  `DirectML.dll`, and loses the extra `engine/` copy: about +10.1 MB
  uncompressed. An LZMA stream of the new pair versus the old duplicated DLL
  (the compressor NSIS uses) is about +9.4 MB. That is an estimate of the
  setup exe; the installer was not rebuilt when it was measured.

v2.1.0 shipped with both missing: 44.7 MB against v2.0.0's 210.9 MB, every job
green, and the mask control silently falling back to its colour matte.

The first run downloads three things:
- crates;
- Tauri's NSIS plugin `nsis_tauri_utils.dll` (hash-checked by Tauri);
- Node v24.23.0's `win-x64/node.exe` for the bundled CLI, cached in
  `desktop/.cache/` and checked against the SHA-256 that nodejs.org publishes.
  A cross build cannot ship the Mac's own `node`, which the script used to do
  implicitly (`build-agent.mjs --target=win32`).

## Toolchain choice: `x86_64-pc-windows-gnu` (MinGW-w64)

This build uses MinGW-w64 rather than cargo-xwin/MSVC, for four reasons:

- **One toolchain.** The engine host (`engine/build-windows-cross.sh`) is
  already MinGW-built, and Homebrew's `mingw-w64` provides the linker and
  `windres` that `tauri-build` needs for the icon and manifest resource.
- **No Microsoft SDK download or licence step.** cargo-xwin fetches the MSVC
  CRT and the Windows SDK (about 1 GB) and accepts Microsoft's licence on your
  behalf at build time. The GNU path needs nothing beyond Homebrew and rustup.
- **No CRT redistributable for the shell or the host.** `spektralab.exe` on
  the GNU toolchain, and `spektralab-host.exe` from either build, import only
  Windows system DLLs: the Universal CRT `api-ms-win-crt-*` sets,
  kernel32/user32 and friends. `onnxruntime.dll` is the exception. It is the
  official MSVC build and imports the VC++ 2015–2022 runtime, which the
  installer ships beside the app. Nothing else needs installing besides
  WebView2. Packaging refuses a payload that would leave one of those imports
  unresolved.
- **Cost.** WebView2's static loader is MSVC-only, so on GNU
  `webview2-com-sys` links `WebView2Loader.dll` dynamically. Tauri's NSIS
  bundler installs that DLL beside `spektralab.exe` for `-gnu` targets
  (`installer.nsi`: `File /oname=WebView2Loader.dll`), and uninstall removes
  it.

`SPEKTRALAB_WIN_TOOLCHAIN=msvc` selects Tauri's documented cargo-xwin path
(`--runner cargo-xwin`, needs `cargo install --locked cargo-xwin` and
`brew install llvm`). It is wired up but was not run for this build.

## WebView2

`tauri.conf.json` sets `bundle.windows.webviewInstallMode` to
`downloadBootstrapper` (silent). At install time the installer checks the
registry for the WebView2 runtime. Only if the runtime is missing does it
download Microsoft's bootstrapper (`go.microsoft.com/fwlink/p/?LinkId=2124703`)
and run it. Windows 11 and current Windows 10 already have the runtime. An
offline machine without it needs `offlineInstaller` instead (about 127 MB
larger).

## Checking the result without Windows

```bash
I=release/windows/ClearRoll-2.3.0-x64-setup.exe  # replace 2.3.0 with the tested version
file "$I"                                # PE32 ... Nullsoft Installer self-extracting archive
7zz l "$I"                               # Type = Nsis; spektralab.exe, spektralab-host.exe,
                                         # WebView2Loader.dll, host/engine/**, agents/node.exe
7zz x -oout "$I" && file out/spektralab.exe          # PE32+ executable (GUI) x86-64
x86_64-w64-mingw32-objdump -p out/spektralab.exe | grep 'DLL Name'   # system DLLs + WebView2Loader.dll
x86_64-w64-mingw32-objdump -p out/spektralab-host.exe | grep 'DLL Name'  # system DLLs only
```

`scripts/package.mjs` already refused to build if `spektralab-host.exe`, or
any other staged exe or dll, imported a DLL that was neither a Windows system
DLL nor present in the payload. The objdump lines are the same check on the
installer that was produced. A host that lists `libstdc++-6.dll`,
`libgcc_s_seh-1.dll`, `libwinpthread-1.dll`, `libgomp-1.dll` or `libdl.dll`
is the v3.0.0 failure.

This only checks the installer's contents. Neither the installer nor the app
has been run here: there is no Windows machine and no wine. CI's
`package-windows` job is what installs it silently on Windows. The installer
is unsigned (`bundle.windows.signCommand` is unset).

## Record an evidence-only performance report

Use the installed-app timings in [PERFORMANCE.md](PERFORMANCE.md). If
`spk_audit` is unavailable, run the offline comparator:

```powershell
python engine/tools/desktop_acceptance_audit.py measurements.json acceptance-perf.json
```

The input JSON has a `source` object with full Git `commit` and
`patch_sha256` for an uncommitted candidate, a `system` object with `os`,
`gpu`, `driver`, frame `width`, `height` and `source_format`, and a
`measurements` map. Each recorded number needs a `value`, the relevant log
or binary reference in `evidence`, and its exact `scope`. Use
`installed-ui` for the interaction timings, `installer-file` for the
installer byte count, `installed-ui-device-peak` for measured peak device
memory, and `installed-ui-idle` for the idle render count. Metric names and
units are declared in the script. Do not substitute host-only timings,
scheduler estimates or a synthetic fixture for reference-device UI evidence;
they are useful diagnostics, not a passing acceptance result.
