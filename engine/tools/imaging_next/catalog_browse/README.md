# Desktop browse experiment

[Design, limits and results](../../../../docs/imaging-next/CATALOG-BROWSE.md) · [independent controls](oracle/PREREGISTRATION.md) · [overlay](overlay/README.md)

Use a dedicated checkout. No change to the product entry points, database schema or packaged resources is required. The study build transforms three pinned modules in memory and observes the Tauri JS API call for `catalog_db_query`. The default arm is A. Run the ordinary build to remove the observation code. Never connect this harness to existing application data.

## Lightweight checks

Run in this directory with the repository Node version. Use a fresh temporary profile and npm cache. The simulated IPC checks exercise the transformed desktop modules. They cannot establish native timing or an actual export.

```powershell
$d = (Resolve-Path ../../../../desktop).Path
npm ci --prefix $d --ignore-scripts --no-audit --no-fund
node --test oracle/oracle.test.mjs study.test.mjs
node --test --test-isolation=none overlay/overlay.test.mjs
node "$d/node_modules/vitest/vitest.mjs" run --config oracle/vitest.config.mjs
$env:CR65F_MODE = 'overlay'
node "$d/node_modules/vitest/vitest.mjs" run --config oracle/vitest.config.mjs
node report.mjs replay pairs.json
node report.mjs csv pairs.json
```

## Windows x64

Use isolated process-level APPDATA, LOCALAPPDATA, TEMP, CARGO_TARGET_DIR, CLEARROLL_TEST_DATA_DIR and WEBVIEW2_USER_DATA_FOLDER. Build a fresh release [host and resources](../../../../engine/LINUX_WINDOWS.md) from the same revision with the locked dependencies. Set `$hostDir` to the isolated directory containing `clearroll-host.exe` and `engine/io/sRGB.icc`. Use Python with psutil (tested with 7.2.2) on PATH. Use a fresh empty absolute directory `$out` on a local disk with at least 12 GiB free. Each run creates its own output and refuses to reuse an existing directory. Keep the machine free of other builds and desktop tests.

```powershell
npm --prefix $d run build:web
node check-bundle.mjs
$buildArgs = @('build','--locked','--release','--manifest-path',"$d/src-tauri/Cargo.toml",'--bin','clearroll','--features','tauri/custom-protocol')
Remove-Item Env:TAURI_CONFIG -ErrorAction SilentlyContinue
cargo @buildArgs
$bin = Join-Path $env:CARGO_TARGET_DIR 'release'
Copy-Item "$bin/clearroll.exe" "$out/normal.exe"
# MinGW builds dynamically load this library.
if (Test-Path "$bin/WebView2Loader.dll") { Copy-Item "$bin/WebView2Loader.dll" $out }
node desktop.mjs normal "$out/control" "$out/normal.exe" $hostDir small

$config = node build.mjs
if ($LASTEXITCODE) { throw 'Study bundle failed' }
$env:TAURI_CONFIG = $config[-1]
try { cargo @buildArgs } finally { Remove-Item Env:TAURI_CONFIG }
if ($LASTEXITCODE) { throw 'Study build failed' }
Copy-Item "$bin/clearroll.exe" "$out/study.exe"
node desktop.mjs smoke "$out/pilot" "$out/study.exe" $hostDir small
node desktop.mjs aa "$out/repeat" "$out/study.exe" $hostDir primary
node desktop.mjs diagnostic "$out/diagnosis" "$out/study.exe" $hostDir
node desktop.mjs timing "$out/formal" "$out/study.exe" $hostDir
node report.mjs collect "$out/formal" > "$out/measurements.json"
node report.mjs diagnose "$out/diagnosis" "$out/formal" > "$out/diagnostics.json"
node report.mjs replay "$out/measurements.json"
# Additional diagnostic only. Match the absolute path length of the formal root.
node desktop.mjs diagnostic "$out/retest" "$out/study.exe" $hostDir primary
```

Check each exit status before continuing. The ordinary executable should expose the repository test bridge with no study probe. The pilot uses a fresh process for each arm and a further reopen to test a deliberately noncanonical metadata value. The full diagnostic run also checks the cursor and path of every response, observes process counters and exports three selected JPEGs per arm. Keep all raw files, native logs, process details, profiles and exports local. Only validated numeric summaries and synthetic basename digests belong in the portable replay.

A separate Windows Job Object owns each launched process tree. CDP must belong to its descendant WebView2 on loopback. The guard verifies the app exited, with a 15-minute maximum per launch. No installer, installed binary, screenshot, user photo or persistent server participates. If another workload intervenes, preserve the failed attempt separately and restart the affected group in a fresh directory under the same plan.

The WebView2 launch arguments suppress the startup update lookup by overriding resolution of `api.github.com` in that instance. A modal invalidates the frame check. Tauri embeds assets using a relative path from `desktop/src-tauri`. Each study web build has its own ignored `build/catalog-browse-*` directory in the dedicated checkout. Keep its path for cleanup after integration.
