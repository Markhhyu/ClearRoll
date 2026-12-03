# Building the Windows installer on a Mac

The NSIS installer (`ClearRoll-<version>-x64-setup.exe`) cross-builds on macOS.
CI still builds it natively on `windows-latest` (MSVC) and installs it there;
this document covers the Mac path.

## Building on Windows itself (MinGW)

The same script runs natively on Windows when the toolchain is MinGW rather than MSVC:

```powershell
$env:PATH = "$env:USERPROFILE\.cargo\bin;C:\Program Files (x86)\NSIS;" + $env:PATH
$env:SPEKTRALAB_WIN_TOOLCHAIN = 'gnu'                                    # otherwise it asks for MSVC
$env:SPEKTRALAB_NODE_RUNTIME = '...\node-v24.19.0-win-x64\node.exe'      # build-agent verifies this exact version
npm run package:win -- --host-dir ..\build\host-win-x64
```

`--host-dir` must hold `spektralab-host.exe`, `engine/`, `licenses/` and the runtime DLLs
(`onnxruntime.dll`, `msvcp140*.dll`, `vcruntime140*.dll`). If esbuild stops with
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
node scripts/package.mjs windows --host-dir <dir with spektralab-host.exe + engine/>
# or: SPEKTRALAB_HOST_DIR=<dir> npm run package:windows
# with no host argument it reads ../build/host-win-x64 (engine/build-windows-cross.sh output)
```

The output is `desktop/release/windows/ClearRoll-<version>-x64-setup.exe`
with a matching `.exe.sha256` file. The product name is `ClearRoll`, while the application identifier
stays `app.spektralab.desktop` so that user data carries over. Because NSIS keys the install
directory and the uninstall entry on the product name, the first ClearRoll installer installs beside
an older SpektraLab build instead of upgrading it; uninstall the old build first.
The script refuses to run without `spektralab-host.exe` and its `engine/`
resources. It also refuses if any tool is missing (`makensis`,
`x86_64-w64-mingw32-gcc`, `x86_64-w64-mingw32-windres`, or the rustup target)
and names the command that installs it.

It refuses, too, when the subject-mask payload is incomplete, because both
halves of it used to go missing without failing anything:

- `engine/segmentation/isnet-general-use.onnx` is tracked through **Git LFS**.
  A checkout that never ran `git lfs pull` carries a 134-byte pointer, and the
  installer then ships without AI masks. `actions/checkout` needs `lfs: true`.
- `onnxruntime.dll` is not tracked (it is under the `*.dll` rule) and no build
  step fetched it. Run `engine/setup-onnxruntime.ps1` (or the `.sh` twin CI
  uses) before `build-windows-cross.sh`; `stage-host.sh` copies it beside the
  host and refuses to stage a Windows host without it.

v2.1.0 shipped with both missing: 44.7 MB against v2.0.0's 210.9 MB, every job
green, and the mask control silently falling back to its colour matte.

The first run downloads three things:
- crates;
- Tauri's NSIS plugin `nsis_tauri_utils.dll` (hash-checked by Tauri);
- Node v24.19.0's `win-x64/node.exe` for the bundled CLI, cached in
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
- **No CRT redistributable.** The app imports only Windows system DLLs: the
  Universal CRT `api-ms-win-crt-*` sets, kernel32/user32 and friends. Nothing
  needs installing besides WebView2.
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
I=release/windows/SpektraLab-Windows-Markhhyu-*-x64-setup.exe
file $I                                  # PE32 ... Nullsoft Installer self-extracting archive
7zz l $I                                 # Type = Nsis; spektralab.exe, spektralab-host.exe,
                                         # WebView2Loader.dll, host/engine/**, agents/node.exe
7zz x -oout $I && file out/spektralab.exe            # PE32+ executable (GUI) x86-64
x86_64-w64-mingw32-objdump -p out/spektralab.exe | grep 'DLL Name'   # system DLLs + WebView2Loader.dll
```

This only checks the installer's contents. Neither the installer nor the app
has been run here: there is no Windows machine and no wine. CI's
`package-windows` job is what installs it silently on Windows. The installer
is unsigned (`bundle.windows.signCommand` is unset).
