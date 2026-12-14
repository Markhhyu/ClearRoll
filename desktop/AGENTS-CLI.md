# User command line and local agents

Windows installers and portable builds include the native `clearroll-cli.exe`
console launcher and `clearroll-cli.cmd` alias. Linux packages install
`clearroll-cli` beside the application. Both launch the bundled engine and use
the same app data, opt-in settings and workspace lease as the editor.

The Settings page shows the exact command and MCP configuration. “Install
command” writes the owned wrapper to `~/.local/bin/clearroll.cmd`; it does not
change PATH or overwrite another program. Run the displayed full path or add
that directory to PATH yourself. After moving the app, reinstall the wrapper.

```
clearroll-cli.cmd status
clearroll-cli.cmd schema
clearroll-cli.cmd stocks
clearroll-cli.cmd info "D:\Photos\frame.ARW"
clearroll-cli.cmd process "D:\Photos\frame.ARW"
clearroll-cli.cmd edit "D:\Photos\frame.ARW" --patch @edit.json --preview "D:\Output\preview.jpg"
clearroll-cli.cmd latitude "D:\Photos\frame.ARW"
clearroll-cli.cmd place "D:\Photos\frame.ARW" --highlight 1 --shadow 0
clearroll-cli.cmd export "D:\Photos\frame.ARW" --recipe "TIFF 16-bit — ProPhoto" --to "D:\Output"
```

`edit.json` contains only the edited fields, for example
`{"params":{"filmStock":"kodak_portra_160"},"adjustments":{"exposure":0.2}}`.
The schema lists permitted values. Unknown fields, read-only fields, invalid
ranges and malformed curves are refused without saving. Scene Placement goes
through the engine Fit. Decode changes use the same LibRaw/Lensfun path, and
exports use the same immutable snapshot, ProPhoto/GPU processing and native
encoders as the window. JPEG previews are sRGB; actual export follows its recipe.

For single photographs, preview, analysis, comparison and export apply the
saved pre-film retouch stack in order. Clone and heal keep their sampled source
coordinates. As in the desktop, a sampled stroke with an invalid donor is
skipped. The native agent resolves active inpainting packs for the current
operation. If required inpainting is unavailable the render fails before
writing an output. Half-frame pairs do not use single-photo retouch stacks.

The native CLI and MCP use the Look LUT selected in the desktop for PV2
previews, pixel analysis, comparisons and ordinary exports. Inspect
`adjustments.lookLut` with `get` or `get_edit`. Select the look and strength
in the desktop. Other edits retain the exact version and strength. Reset
clears the look along with the other adjustments.

An active look needs the exact installed repository version. If unavailable,
restore it or bypass the look in the desktop before rendering. PV1, disabled
adjustments and zero strength do not load the table. Cineon DI exports the
PV1 negative without the look. The engine does not support PV2 Cineon DI.

For the eight-band HSL mixer, use `adjustments.hsl.hue` (hue),
`adjustments.hsl.sat` (saturation) or `adjustments.hsl.lum` (luminance).
Each supplied channel replaces all eight values in this order — red, orange,
yellow, green, cyan, blue, purple, magenta. Values range from -100 to 100
inclusive and may be fractional. Zero is neutral. The CLI `schema` and MCP
`get_schema` report this order in `bands` for fields of type `hsl_bands`.

```json
{"adjustments":{"hsl":{"sat":[0,0,0,28,0,0,0,0]}}}
```

This patch sets green saturation to 28 and resets the other seven saturation
bands to neutral. Hue and luminance stay unchanged. To change only one band,
read the channel with `get` or `get_edit`, replace that entry and send the full
array. An invalid length or value rejects the entire patch before saving.

CLI stdout contains one JSON response. Exit codes are 0 success, 1 processing
failure, 2 refused request (including disabled access). `--patch -` reads JSON
from stdin; `get`, `reset`, `preview -o` and `recipes` are also available.
Explicit preview destinations are never overwritten. Export collision handling
follows the saved recipe, and the original photograph is always protected.

`mcp` serves newline JSON-RPC 2.0 over stdio with
`tools/list`, `tools/call`, `prompts/list` and the `edit_photo` prompt. It handles
one call at a time and retains only one engine session. Returned previews are
small JPEGs or project PNG contact sheets. Full exports stay in the backend. A tool error is `isError: true`.
Temporary MCP previews are removed after their image payload is read.

Sidecar reads and writes run through the app executable's narrow file service,
using the exact GUI `SidecarStore` identity, move recovery and atomic writes.
No sidecar is written beside the original. An OS-owned workspace lock excludes
GUI batches and concurrent agent operations and releases on process exit.
External edits produce a small app journal, while optimistic GUI save checks
prevent an unsaved editor from silently overwriting them.
The journal retains the last 64 unique paths and an overflow flag. The window
checks it on focus and every two seconds, invalidates affected thumbnails and
reloads clean selected snapshots. Dirty edits are retained with an explicit
reload/conflict choice. A batch holds its lease from frozen snapshot capture
through completion, cancellation or failure.

The two pixel-affecting app preferences, effect scale after crop and DI blue
compensation, are mirrored atomically from GUI settings. Each tool freezes that
pair of flags once. A missing first-use file uses the same GUI defaults; an
unreadable or malformed existing file is an error, never a silent alternate
render. Partial pairs may be inspected, but image processing requires both
source holes; pair-hole edits remain in the window.

A photo saved by the desktop with an L1 film or paper pin can be developed,
analyzed, previewed and exported by both CLI and MCP. The exact installed
version must be usable, including retained versions behind the active release.
Missing or disabled pins produce an error before rendering. `stocks` and
`list_stocks` include active L1 films and papers. Select one by its stock ID
in an edit patch to pin the active version to the photograph. Use the desktop
stock picker to re-link a photo to a newer version of the same stock ID.
If film and paper come from the same pack, re-link both to the same version
so the host can resolve each stock without ambiguity.
Edits preserve unrelated pack versions, including preset, watermark and
border references. Changing or clearing the border drops its previous pack
reference. A LUT reference alone does not enable a look. Reset clears the pins.

## Build and validation

The Rust binaries expose all 25 tools. Run `clearroll-cli --mcp` for MCP over
stdio (`mcp` still works). The desktop binary also accepts `--mcp` when launched
by an MCP client with stdio pipes. On upgrade, opening ClearRoll refreshes a
managed shell wrapper that points into the same installation. Replace any
saved MCP configuration using the current command from Settings > Agents.

Build the Node reference with `npm run build:agent` and run
`agent/native-parity.py` against `clearroll --agent-native` to compare client
contracts, sidecars, and rendered files in isolated app data. The LUT checks
use two synthetic packs with the native client and a LUT-capable host. Regenerate
`agent/native-contract.json` with `node scripts/gen-native-agent-contract.mjs`
after changing photo tool descriptors, edit fields or built-in export choices.
Both runtimes read the project descriptors directly from `agent/project-tools.json`.
Run the same command with `--check` to verify the snapshot without rewriting it.
Desktop CI checks the snapshot and runs the CLI/MCP parity suite against
the Linux release binary on lavapipe with a generated Bayer DNG. For local
camera validation, pass a RAW to `--raw`. The suite works on a temporary copy
and compares white balance edits, JPEG output and the restored baseline.
The generated DNG covers the missing camera matrix refusal instead.

The mask parity test checks four snapshots of the same image with local
grading and optical dodge/burn independently on and off. It compares JPEG
bytes and pixel statistics, including older recipes with missing geometry.
Vitest and Cargo both check the saved and wire forms in
`agent/fixtures/retouch-wire.json`. The parity test compares clone and heal on a synthetic ramp, clears the stack
on a live MCP session and checks for missing inpainting models. To test native
pack activation, set `CLEARROLL_ORT_DIR` to the ONNX Runtime directory and run
`python agent/retouch-model.py --exe <desktop-exe> --host <host-exe> --resources <engine-dir>`
from `desktop/`. Its synthetic ONNX graph subtracts the brush mask to verify
dispatch, checksum changes and pack removal. It does not measure image quality.

For acceptance, use `agent/smoke.py --launcher <installed/clearroll-cli.exe>`
with the installed app, host and resources directories. The launcher discovers
the bundled host without environment overrides. The smoke needs a real Vulkan
device and verifies opt-in, revocation, Unicode paths, L1 pins, source
protection, output formats, and process-death lock recovery.

## Desktop creative projects

Enable Settings → Agents. The CLI and MCP share the desktop catalogue, sidecars
and workspace lock. They work with ClearRoll open or closed. Open the desktop
once first if upgrading a legacy JSON library. Use a matching build of the GUI
and CLI. Do not run an older editor against the same catalogue during writes.

The commands below accept the MCP arguments as `--json @file.json`, inline JSON,
or `--json -` on stdin. Run `schema` for `creativeTools` and all argument types.

| Command | MCP tool | Result |
| --- | --- | --- |
| `projects` | `list_projects` | IDs, names and counts |
| `project` | `get_project` | Brief, ordered shots, revision and channel drafts |
| `project-save` | `save_project` | Create or revise a plan. Keep IDs of populated shots |
| `project-link` | `link_project` | Import explicit photo paths or move members to a shot |
| `project-media` | `project_media` | Page through `sources` or `outputs`, optionally by shot |
| `project-preview` | `preview_project` | Ordered PNG contact sheet for 1–9 paths from that project |
| `project-review` | `review_project` | Batch library rating (0–5) and flag (pick, reject, none) |
| `versions` | `photo_versions` | Current photo revision, active variant and snapshots |
| `version-save` | `save_photo_version` | `copy` or `snapshot` with a name, `select` or `restore` by ID |
| `post-save` | `save_post_draft` | Patch a local channel draft. The first media item is the cover |
| `post-status` | `set_publication_status` | Mark or undo a confirmed publication on one platform for exact project exports |

### Example session

Send the following arguments in order, substituting returned IDs and revisions.

1. Call `save_project` with `{"name":"After class","brief":"Window light","shots":[{"title":"Back row"}]}`.
2. Call `link_project` with `{"projectId":"P","revision":"R","shotId":"S","paths":["D:\\Photos\\A.ARW"]}`.
   Supply absolute paths. Ratings and flags belong to the library and are visible in every project using the source.
3. Read `project_media` with `{"projectId":"P","kind":"sources"}`. Use `nextOffset` as `offset` until null.
   Pass selected paths in the desired order to `preview_project` with the same project ID, kind and current revision.
   Cells run left to right, then down. MCP returns an image block, CLI returns base64 `contactSheet`.
   Source thumbnails show camera previews. Use `preview_image` for the active edit and `outputs` for actual finished files.
4. Read `photo_versions` with `{"photo":"D:\\Photos\\A.ARW"}`. To experiment independently, call
   `save_photo_version` with `{"photo":"D:\\Photos\\A.ARW","revision":"V","action":"copy","name":"Warm"}`.
   Edit the now active copy via `edit_image`. Check it with `compare_preview` or `preview_image`.
   Restoring a snapshot replaces its variant's current settings. Save a snapshot first to keep the previous edit.
5. On request, use `export_image` as usual. A successful write records the active grade and dimensions
   in all linked projects. A skipped export adds nothing. If `projectWarning` is returned, the file was written
   but tracking failed. Check the destination before retrying. Read `project_media` with `kind:"outputs"` again.
6. Use exact path and timestamp pairs from that result. For example, pass
   `{"projectId":"P","revision":"R2","channel":"douyin","draft":{"title":"After class","body":"One more take","music":"106 BPM, cut every four beats","media":[{"path":"D:\\Out\\A.jpg","exportedAt":1797200000000}]}}`.
   Omitted fields and other channels are preserved. Supported channels are `rednote`, `douyin`, `wechat`, `instagram`, `zhihu`.
   Music and timing are private notes, excluded from copied text. No social account access, music licensing check, upload or publication is performed.

7. After the user confirms an external post, record it with `set_publication_status` and
   `{"projectId":"P","revision":"R3","channel":"douyin","status":"published","media":[{"path":"D:\\Out\\A.jpg","exportedAt":1797200000000}]}`.
   Read `project_media` for outputs. Each `publishedOn` lists recorded channels in this project.
   An empty array means no publication recorded. Use `unpublished` to undo only that channel.
   Changing drafts leaves these marks alone. Replacing an export starts a new, unmarked version.
   These local records never create or delete posts on any platform.

Read the latest revision before changing an existing project or photo. Project and photo tokens are separate.
Re-read after conflicts or exports. Replacing a file at the same path removes its old draft references.
The desktop refreshes clean library snapshots in the background. Finish or close open forms before agent edits.
The agent tools return local paths and requested previews to the calling client. Only use a remote client
when the user permits sharing those photos.

### Verification

In the desktop test bridge,
use `createProject(name, brief, shots)` and `getProjects()` to get the stable
project and shot IDs. Pass `{projectId, shotId}` as the third argument of
`libraryImport`, or call `linkProject(target, paths)` for existing entries.
`createPhotoVariant` and `savePhotoSnapshot` operate on the active photo.
Check `getFullSidecar()` for versions and `getProjects()` for written paths.

Run `node desktop/scripts/live-verify.mjs --suite projects --exe <desktop-exe> --photo <RAW>`
against the matching desktop build. The suite uses a temporary copy, exports
a virtual copy, skips an existing file, restarts, and checks the saved links. It also previews both finished files, changes their
order and verifies two platform drafts after a second restart. Read saved drafts
with `getProjects()[i].project.drafts`. Drafting and copying are local actions.
