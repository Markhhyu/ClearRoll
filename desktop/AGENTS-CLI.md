# User command line and local agents

With desktop access enabled and the library open, use `live-plan` / `live_plan`
with action `list`, `export` (projectId), or `import` (Markdown text, optional
fallback name and restoreLinks). Import creates a new project. Only known
sample IDs can be linked. No files are opened from the Markdown.
Use `live-samples` / `live_samples` to list by projectId, tag or query, or
add, tag, untag, link, unlink and remove explicit catalog paths. Removing
sample metadata leaves the original, rating and source assignments intact.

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

### Bound compare previews and write outcomes

`compare_preview` / `compare` is non-destructive and returns `token`,
`previewToken` and a compact `binding`. The binding covers the canonical source
identity and revision (including both holes of a half-frame pair), the active
variant, the complete base sidecar revision and file stamp, the validated
candidate patch/effective recipe/resolved pack pins, agent access, rendering
preferences, and resolved profile, Look LUT and retouch pack material.
Material binding covers only the packs actually used by the frame (pinned
film/paper, active profile packs supplying selected stocks, active Look LUT and
required retouch models), validates pack ids/versions and installed manifests,
rejects traversal or link escapes, and hashes the manifest-listed payload files;
an unverifiable dependency refuses the binding. Equivalent empty pack pins,
leaf ordering and integer process versions normalize identically in both
runtimes so explicit compare tokens can cross between the Node and Rust CLIs.
`edit_image` / `edit` accepts `previewToken` or `token` (`--token` or
`--preview-token` on the CLI). Within one MCP session, a later edit on a photo
that has a `compare_preview` binding is verified implicitly even when no token
is passed; changing the patch, a stale sidecar or source, switching the active
variant, swapping, disabling or tampering with a pack, changing rendering
preferences or revoking access fails closed. Once `compare_preview` has been
attempted on a photo in the session, a failure (including invalid arguments
with a known path or an unreadable second image) blocks implicit edits on that
photo. A consumed binding also rejects later implicit edits, even with a
different patch or key order or after an intervening version switch. Run a new
successful `compare_preview` before retrying an implicit edit. Direct edits
in a fresh session with no prior `compare_preview` on that photo, and standalone
CLI edits without a token, remain supported. The implicit session state is not
shared between OS processes: a separate CLI `edit` must pass the explicit token
to bind a previous compare, and without it is a direct edit against the current
disk state. Tokens are verified again under the workspace write lock immediately
before the sidecar commit and are not persisted. The base snapshot is frozen
before reading rendering preferences, starting the renderer or reading the pack
catalogue and old sidecar; the candidate dependency binding is computed before
the baseline and candidate renders, then verified again after rendering. Pack or
preference changes during the comparison window reject the comparison and leave
the photo blocked.

Write tools (`edit_image`, `reset_edit`, `process_image`, `place_scene`,
`save_photo_version`) return a structured `write` object with `state` equal to
`saved`, `not_written` or `unknown`, plus separate `sidecar`, `journal` and
`preview` states. A committed sidecar whose journal or follow-up preview fails
still reports `saved` and the specific failure. `save_photo_version` returns
the updated revision and a retry with the old revision is refused. Refusals
before a write, including invalid patches, unsupported schema versions,
disabled access, missing packs and source overwrite protection, report
`not_written` with no sidecar or journal change. A transport or readback
failure across the write boundary reports `unknown`; read back with `get` /
`get_edit` or `photo_versions` before retrying. If the file service exits,
unconfirmed sidecar/journal results are `unknown` while a confirmed `saved`
result is preserved; later calls fail immediately and ask to reconnect instead
of waiting on the dead channel. When the renderer host itself is lost, only the
dead renderer reference and its session/session-key/retouch caches are cleared;
preview bindings and consumed tokens are retained, and the next explicit user
request starts a new renderer through the existing lazy start path without
automatic restart or replay.

`export_image` reports the file write as `export.state` (`written`, `skipped`,
`not_written` or `unknown`) with the exact path when written, and project
registration separately as `registration.state` (`recorded`, `not_applicable`,
`failed` or `unknown`). `readBack.export` and `readBack.registration` are
independent; the legacy `files`, `outcome` and `projectWarning` fields remain.
Every candidate target, including suffix retries and Cineon DI, is checked
against the photograph, pair document and both pair holes using canonical
paths, case/slash normalization and file identity; conflicts or unsafe checks
refuse `not_written` without registration, while authorized overwrite of other
targets remains allowed. With `overwrite`, only a target that already exists
when the name is chosen can be replaced. If another writer takes a free name
during export, `overwrite` stops with `not_written` and no registration,
`skip` reports `skipped`, and only `addSuffix` tries a different name.
A lost host reply or a missing, empty or unexpected destination gives `unknown`
with the attempted path for inspection. Registration compares the actual local
file against the SHA-256 receipt from the writer before updating linked
projects. The digest stays in the project record and is omitted from tool
results. When registration is `not_applicable`, a verified export readback
checks only the destination and file metadata and omits `contentStatus`.
For linked projects, a successful write may have an unconfirmed registration.
Check `readBack.export.contentStatus` and the registration readback. A failed
post-commit readback makes the registration `unknown`.
When the file is written but registration fails, inspect the reported path and
catalog instead of blindly retrying into a suffixed duplicate. Retries are
per-operation; inspect the reported state before repeating an export.

### Comparison previews and diffs

`compare_preview` resolves one `long_edge` (default 512) for baseline and
candidate analytics, diff, and previews. Both sides are rendered under the same
conditions; the engine encodes the compared pixel buffers directly when
`write_image` is available, otherwise both sides use the same preview render
configuration. MCP returns both JPEG blocks in `previewOrder` (candidate,
baseline) with dimensions in `previews`. With `preview: false` and no output
paths, a successful comparison still returns a binding but no images. Either
`output` or `baseline_output` requests the image pair even with `preview: false`.
A binding alone does not confirm that anyone saw the images.

Only retained files get path fields. CLI `-o` or `--output` sets `preview` and
`previews.candidate.path`. `--baseline-output` sets `baselinePreview` and
`previews.baseline.path`. `--preview` saves a candidate copy and sets `preview`.
The nested candidate path points to `-o` if supplied, otherwise to that copy.
Temporary images are cleaned up after use or on error.

`diff` reports `comparable`,
`reason`, baseline and candidate dimensions, and `sampleCount`. Different
dimensions, zero samples, invalid or truncated buffers, invalid dimensions or
stride, and format mismatch are incomparable and emit `null` diff metrics
instead of numeric zeroes.
Explicit preview destinations always use `overwrite: false`; an existing source
photograph, hard-link or alias, or half-frame hole is refused without changing
its bytes.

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
MCP `initialize.instructions` and the `edit_photo` prompt start read-only and
direct users to `describe_image`, `get_edit`, `get_schema`, `analyze_image`,
`preview_image`, `compare_preview` and `measure_latitude`. `process_image` is a
mutating write that develops, solves the print filter pack, saves the sidecar,
sets `solvedEV` and clears `Y/M` offsets; MCP prompts explicitly forbid running
it automatically during read-only inspection and call it only on an explicit
user request. Both runtimes expose the same instructions, prompt text and
35-tool schema.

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

## Control the running desktop

Use the matching desktop and CLI with Settings → Agents enabled. The ten
`live_*` MCP tools run in the active desktop over the local app-data directory.
They require no test bridge, remote debugging port, network service or new
project. The existing headless tools remain available when the GUI is closed.
For CLI calls use the hyphenated command and `--json @file.json` or `--json -`.
MCP returns images directly. The CLI returns a base64 PNG in `contactSheet`.

1. Read `live_state` for filters, selection, current editor photo, grade and
   visible paths. Use `findFolder` to look up imported folders by substring.
   `live_focus` accepts `{"view":"library","folder":"…","flag":"all"}` or
   `{"view":"library","paths":["…"]}`. Other active filters stay in effect.
2. Run `live_cull` with `{"scope":"visible","seconds":15,"mode":"balanced"}`
   or use `selection`. Up to 2000 entries per pass. Strict, balanced and loose
   compare 32×32 RGB blocks with extra weight on the center. Each candidate
   must match both the seed and the keeper within the capture window and
   folder. Detail and clipping break ties. Ratings, labels, prior flags and
   edits are protected. Check skipped files and missing capture times. These
   heuristics cannot judge blinks, emotion or intentional motion blur.
3. Inspect source photos with `live_sheet` using up to 36 visible paths in
   reading order. A detail crop uses `size` as a percent of the short side
   and optional `centerX` and `centerY` percentages. For explicit overrides,
   `live_mark` creates a plan for changed flags and/or ratings on listed paths.
   An entirely unchanged request returns a null token and does not write.
4. `live_apply` takes the latest plan's token. A cull may specify a subset
   of suggested paths. The desktop checks each marked source and all
   members of each selected burst, including the keeper. If one has changed
   or disappeared, the whole selection stays untouched. Preview again.
   Undo checks only the written photos and preserves later manual changes.
   Use `live_focus` with `{"view":"library","flag":"none"}`
   to see unflagged photos. Previously picked photos use their own filter.
5. Open a visible photo with `live_focus` and `{"view":"edit","target":"…"}`.
   Wait for `live_state.ready`. Call `live_grade` with absolute paths, for example
   `{"references":["/looks/one.jpg","/looks/two.jpg"],"personal":["/my/print.jpg"],"personalWeight":30,"strength":75}`.
   Use finished sRGB prints for references. The two sets each have equal
   weight per photo within the set. The personal set contributes 30% in this
   example. The match estimates tone percentiles, chroma and color cast.
   Check the before/after render and the reported distance to the target.
   Distance describes global statistics only. No identity or persistent
   style model is learned. Manual slider offsets are also supported, e.g.
   `{"exposure":-20,"temperature":6}` means −0.20 EV and +6 warmth.
   Applying updates the open editor's Layer 2 settings and saves through
   the standard sidecar flow. It preserves other controls and masks.
6. Read back with `live_state`. `live_undo` accepts the latest available
   `undoToken` in the `token` field while the desktop is running.
   Keep the same photo open for grade undo. A later user change invalidates
   conflicting actions.

Turning Agent access off invalidates queued calls, plans and undo tokens.
Single-photo grade apply and undo recheck the original grant after reading
the photo revision, before changing the editor or its undo history.
After re-enabling access, read `live_state` and preview again. If access
changed during an apply or undo, or a call timed out, check the saved edits
before retrying. A write already in progress may have completed. For a
portrait batch, check each photo before selecting any remaining work.

### Reference samples and plans

Use `live_samples` with action `list` to find references by tag, project ID or
search text. In the open library, supply exact catalog paths to add, remove,
tag, untag, link or unlink samples. These changes are saved immediately.
References are excluded from All Photographs, folder counts and library
search. Removing a reference clears its sample metadata and returns it to
All Photographs. Original files and existing shot assignments are preserved.
Use `live_plan` to list projects or export a project as Markdown.
Import creates a new project. Set `restoreLinks` to true only to reconnect
known local sample IDs. Review the returned project and linked sample count.

### Portrait fill

In Grade → Portrait lighting, click the face center in the small
preview and fit the oval to one face. Preview, compare, then apply. The mask
panel exposes the individual layers. A new application replaces the previous
portrait layers, including manual changes to those layers.

The same `live_grade` request can combine a reference look and face lighting.
For lighting alone, use for example
`{"portrait":{"x":50,"y":35,"width":24,"style":"fresh","amount":70,"window":"protect"}}`.
Measure x/y from the top left of the final cropped print in percent and width
as a percentage of its shorter side. Styles are `fresh`, `natural`, `backlight`.
Use `window:"keep"` to skip the background highlight layer. The preview reports
before/after sRGB measurements, effective strength and editable layers. It
reduces strength on excessive brightening and refuses unsafe previews. PV1
scales the local sliders directly. PV2 uses opacity and luminance ranges.

### Automatic face lighting

The build copies only the local inference runtimes. Automatic detection
requires the optional YuNet + MediaPipe Face Landmarker pack. In Settings →
Content Packs, check for available packs and install it once. Re-enable it
there if disabled. Manual placement needs no pack. The desktop runs the
[OpenCV YuNet detector](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)
(MIT, included notice) with ONNX Runtime Web, then checks one cropped face
using [MediaPipe Face Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker).
No face recognition database, image upload or JavaScript eval is needed.
The desktop WebView permits WebAssembly compilation for local inference.

Choose multiple photos in the library and open them in the editor, or select
multiple filmstrip frames. Under Portrait lighting choose a look and strength,
preview the batch, compare the face crops (left before, right after), uncheck
unwanted results and apply. The latest batch can be undone in that panel while
the app is open. A disk revision check prevents overwriting subsequent edits.
Detection may miss small, occluded or profile faces. Multiple detections,
failed checks, existing portrait lighting, active retouch, pinned profiles,
unfinished placement and pairs are skipped. The automatic face and shadow
fills are editable brush masks with eye, brow and lip exclusions. Background
protection uses an inverted radial mask. No skin smoothing is applied.

For the current photo use `live_grade` with `{"autoPortrait":{"style":"fresh","amount":75}}`.
This also works with reference/personal grades. For batch preview add
`paths` (1–24 visible photo paths per request) and omit the global grade.
The result contains per-photo measurements, skipped reasons and a contact
sheet of the first six successful pairs in `previews` order. Compare each
pair before confirming. A token identifies the plan, not who reviewed it.

With more than six successful measurements, `live_apply` requires explicit
`paths` drawn only from those six pairs. Omitting the list or including even
one unseen photo rejects the entire request and consumes the token. Request a
fresh `live_grade` for the remaining photos. With six or fewer successful pairs,
omitting `paths` applies all of them. Use an explicit list for a subset.
This restriction concerns live portrait previews. It does not change standalone
direct edits.

If at least one photo changes, `live_apply` returns a new `undoToken` for
the changed photos only. If every photo is skipped, it returns
`undoToken: null` and consumes the plan. Any previous undo token stays
available in `live_state` under the same access grant. Pass that token to
`live_undo` only to revert the earlier changes. Check changed and restored
counts and skipped reasons on both calls.

## Build and validation

The Rust binaries expose all 35 tools. Run `clearroll-cli --mcp` for MCP over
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
Run `agent/safety.py --exe <clearroll-exe> --reference <agent.mjs> --host <host-exe>
--resources <engine-dir> --node <node>` to exercise the compare binding negatives,
pack/variant/source staleness, real journal and preview faults, export/registration
readback, skipped exports, dual-preview alignment and incomparable diffs against
both runtimes in isolated synthetic app data.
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
6. Use exact path and timestamp pairs from outputs whose `contentStatus` is `matched`. For example, pass
   `{"projectId":"P","revision":"R2","channel":"douyin","draft":{"title":"After class","body":"One more take","music":"106 BPM, cut every four beats","media":[{"path":"D:\\Out\\A.jpg","exportedAt":1797200000000}]}}`.
   Omitted fields and other channels are preserved. Supported channels are `rednote`, `douyin`, `wechat`, `instagram`, `zhihu`.
   Music and timing are private notes, excluded from copied text. No social account access, music licensing check, upload or publication is performed.

7. After the user confirms an external post, record it with `set_publication_status` and
   `{"projectId":"P","revision":"R3","channel":"douyin","status":"published","media":[{"path":"D:\\Out\\A.jpg","exportedAt":1797200000000}]}`.
   Read `project_media` for outputs. Each `publishedOn` lists recorded channels in this project.
   For a matched file, an empty array means no publication recorded. Use `unpublished` to undo only that channel.
   Changing drafts leaves these marks alone.
   These local records never create or delete posts on any platform.

Read the latest revision before changing an existing project or photo. Project and photo tokens are separate.
Re-read after conflicts or exports. A revision covers the catalog only. The output
state is checked against disk on each read, before and after contact sheet generation,
and before accepting draft media or a publication change.

- `matched` means the bytes checked at that instant agree with the original writer.
- `changed` means a different file occupies the path, even with identical size and timestamp.
- `unknown` includes legacy records without a receipt, missing or unreadable files
  and unsupported paths such as links. Never infer ownership from the current file.

Only matched exports are usable. Otherwise `project_media` shows `publishedOn: []`
and keeps earlier marks in `historicalPublishedOn`. `get_project` separates those
draft references into `historicalMedia` with their status. Neither observation
changes the saved project. A new registered version starts unmarked and moves
the previous record to `outputHistory`, including `draftChannels` and previous
publication marks. The project summary returns the most recent 50 history rows,
their total and a truncation flag. Repeating a registration for the same file,
source, grade and dimensions preserves its timestamp, marks and draft links.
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
