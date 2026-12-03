# L1 content packs (v1)

> 1. 给项目所有者的八行摘要：本规格定义 L1 内容包 v1 —— 纯数据，安装时不执行任何代码、不联网、不写原图。
> 2. 五种包：profile、lut、preset、border、watermark-template；一个包只有一种类型。
> 3. zip 布局固定：manifest.json 在根，payload 全在 files/ 下；拒绝绝对路径、..、符号链接和超限体积。
> 4. 每个包必须写 provenance（source / status / method）；measured、estimated、community、unsourced 四档决定 UI 徽章。
> 5. 安装是事务：校验 → 暂存 → 原子切换 → 写索引；失败回滚，旧版本继续可用，索引是唯一的提交点。
> 6. 安装位置 `%AppData%\app.spektralab.desktop\Packs\<id>\<version>\`，本地索引是同目录的 index.json。
> 7. 缺包时提示并保留原编辑，绝不静默换成别的 profile；sidecar 记录 pack id + version。
> 8. 仍是开放问题：签名、索引托管、内置 profile 冲突、LUT 色彩空间、GPL 边界（需法务）。

## 0. Status

Draft v1 for the Windows desktop product (`desktop/`). This is the contract for
the installer, the schema beside it (`manifest.schema.json`) and the review of
the pack repository. **Nothing in it is implemented yet**; the implementation
task is `l1-packs`.

Two properties decide most of what follows.

- **A pack is data.** v1 has no field that names an executable, no script, no
  font and no network call at install time. The installer reads a zip, checks
  hashes and writes files under `%AppData%`.
- **The app's own data stays authoritative.** A pack is appended beside the
  built-in profiles, never over them, and a missing pack never turns into a
  different one.

The app is 2.3.0 (`desktop/package.json`). Packs are planned for 2.4, so the
examples declare `>=2.4 <3`: a build that cannot read a pack refuses it by
range instead of by symptom, and no example installs on today's build.

## 1. Terms

| Term | Meaning |
|---|---|
| pack | one `.zip`: one `manifest.json`, one kind, one id + version |
| payload | the files under `files/` inside the pack |
| local index | `Packs/index.json`, this machine's installed state (`9`) |
| repository index | `index.json` in the `spektralab-packs` repository (`12`) |
| built-in | data shipped in the app: `engine/resources/**`, `engine/resources_product/**`, `StockCatalog.json` |
| provenance | where a pack's numbers came from and how far to trust them (`11`) |
| stock | a film or paper id such as `kodak_portra_400`, the id the engine resolves |

## 2. Goals and non-goals

### 2.1 Goals

- **G1** A new film or paper profile can reach an installed app without a new
  build.
- **G2** Provenance is part of the format, not a convention a reviewer has to
  remember: a manifest without it does not parse.
- **G3** Installing is boring and reversible: one transaction, one commit
  point, a previous version that still works afterwards.
- **G4** A pack is inspectable with a text editor and a hash. No opaque
  container, no compiled artefact.
- **G5** Forward compatible: a 2.4 app reads a 2.6 manifest, ignores what it
  does not know, and does not refuse the pack for being newer.
- **G6** The built-ins win every conflict. An update can never be silently
  replaced by a download.

### 2.2 Non-goals (v1)

| # | Not doing | Why |
|---|---|---|
| N1 | executing code | no `.exe`, `.dll`, `.ps1`, `.js`, `.wasm`, macro, font or script is accepted, and there is no field to name one. L2 is where code would live, and L2 is not this document. |
| N2 | network access at install | a pack never phones home. The only request is the one the user starts: fetching a zip by URL or checking the repository index. |
| N3 | writing the user's originals | packs touch `%AppData%` only; the app already writes nothing into a photo folder except the export the user chose. |
| N4 | choosing for the user | a pack never selects a film for a frame and is never applied implicitly. |
| N5 | signatures | v1 authenticates against the repository index's `sha256` only. Signing is Q1. |
| N6 | new rendering | this document installs and validates a LUT; applying one is an implementation follow-up (Q4). Same for raster borders (Q6) and token watermarks (Q7). |
| N7 | composition | one pack never patches another's files. A preset that needs a profile declares `requires`, and the app shows the edge. |
| N8 | sync or accounts | no cloud, no pack telemetry, no per-user catalogue. |

## 3. Pack types

One pack, one kind. A pack that needs a profile *and* a border is two packs
with a `requires` edge: it keeps the licence, the badge and the uninstall unit
per artefact instead of per bundle.

| kind | payload | lands at | consumed by |
|---|---|---|---|
| `profile` | one profile JSON in the engine's existing shape | `Packs/<id>/<version>/files/<stock>.json` | the engine's profile loader |
| `lut` | one `.cube` + `lut.json` descriptor | `files/` | nothing yet, see 3.2 |
| `preset` | `preset.json`, an edit or an export recipe | `files/` | the film panel / the export dialog |
| `border` | `border.json`, a paper style, plus optional `preview.png` | `files/` | the instant-paper picker |
| `watermark-template` | `watermark.json` | `files/` | the export dialog's watermark |

### 3.1 `profile`

**Payload.** Exactly one JSON file, `files/<stock>.json`, in the shape the
engine already loads from `engine/resources/profiles/` and
`engine/resources_product/profiles/`: top-level `metadata`, `info`, `data`.
`info.stock` is the id used everywhere else — `film_stock` on the wire, in the
sidecar, in the catalog. Cap: **4 MiB**, because the loader reads a profile
with a 4 MiB ceiling (`read_bytes(..., 4 << 20)` in
`engine/src/core/minilab.cpp`) and a larger file would be accepted by the
installer and then refused by the engine.

**Placement.** It stays inside the pack. It is **not** copied into the bundled
`Resources/engine/profiles`, which lives under Program Files, is replaced by
an update, and carries the CC BY-SA attribution of the profiles already in it.

**How it reaches the engine.** Today a stock is a file name:
`<resources>/profiles/<stock>.json` (`load_profile` in
`engine/src/pipeline/engine.cpp`; `engine/src/core/minilab.cpp` builds the
same path for the print LUTs).

**How it reaches the engine (decided 2026-12-02).** A stock resolves through
an ordered root list: the bundled `profiles/` first, then
`%AppData%\app.spektralab.desktop\Packs\<id>\<version>\profiles\`, and the
host reports which root answered. `film_stock` stays a bare id on the wire and
in the sidecar, so a project opened on another machine names the same stock.
`load_profile` already takes a `resources_dir`, so the host walks the roots and
the first hit wins: a call-site change, not a new engine ABI. The pack root is
read-only and is never written back into the bundle.

**Relationship to the catalog.** Pack stocks are appended to the in-memory
`StockCatalog` (`desktop/src/shared/stocks.ts`) from the profile's `info`
block: `id` <- `stock`, `name`, `stage`, `type`, `monochrome` <-
`channel_model == "bw"`, `targetPrint` <- `target_print`. That file needs no
change: `newPhotoStocks` and `normalizeStockPair` already resolve an unknown
id to a built-in default rather than to another stock, which is exactly the
behaviour `10.3` asks for. The on-disk `StockCatalog.json` is never rewritten;
pack rows are built at startup from the local index (`9.2`).

**Conflict.** A pack stock id equal to a built-in stock id is refused at
install. Renaming a stock is a sidecar migration, not an install-time merge
(Q3).

### 3.2 `lut`

**Payload.** One Resolve/Adobe CUBE, `*.cube`, 3D only (`LUT_3D_SIZE` 17, 33
or 65; a 1D table is refused), plus `files/lut.json`:
`{ "schemaVersion": 1, "kind": "lut", "title": string, "input": string, "output": string, "domainMin": [r,g,b], "domainMax": [r,g,b] }`.
`input` and `output` are required and take one of `srgb`, `display-p3`,
`prophoto`, `linear`, `cineon`, `log3` (decided 2026-12-02). A `.cube` carries
no encoding and a look LUT applied in the wrong space is a plausible wrong
picture, so a descriptor outside the enum is refused at install. Where a look
LUT sits in the render pipeline is deferred until a consumer exists; v1 only
installs, validates and lists (below).

**Why a descriptor at all.** A `.cube` carries no colour-space metadata. The
one LUT the engine ships encodes it in the file name
(`DI/SpektraLab DI view, Cineon to ProPhoto RGB.cube`), which is not a
mechanism a third party can rely on.

**Consuming surface: none for user LUTs today.** The engine reads exactly that
one file, from a hard-coded path (`engine/src/pipeline/engine.cpp:1728`), and
`debug.lut_mode` is the DI view, not a general look stage. v1 therefore
*installs, validates and lists* LUT packs and does not claim they can be
applied. Saying otherwise here would make the spec the source of a bug.

### 3.3 `preset`

**Payload.** One `files/preset.json`:

```json
{ "schemaVersion": 1, "kind": "edit", "name": "Warm negative",
  "params": { "filmStock": "kodak_portra_400", "printStock": "kodak_portra_endura" },
  "adjustments": {} }
```

- `kind: "edit"` carries `params`, the fields `desktop/src/shared/params.ts`
  stores in a sidecar, and optionally `adjustments`
  (`desktop/src/shared/adjustments.ts`). No geometry, no crop, no masks: a
  preset is a look, and a crop is a property of the frame.
- `kind: "export"` carries `recipe`, an `ExportRecipe`
  (`desktop/src/export/recipes.ts`) **minus** `id`, `name` and `folder`. A
  preset cannot name a folder on someone else's machine.

**Placement and consumer.** `files/`; the film panel (edit) and the export
dialog (export), both of which already decode these shapes, gain a user list
beside the built-ins. A preset naming a stock that is not installed still
installs and is listed as blocked; selecting it does nothing until the stock
resolves (`10.3`).

### 3.4 `border`

**Payload.** `files/border.json`: one paper style in the shape of
`INSTANT_PAPER_STYLES` (`desktop/src/shared/instantFrame.ts`) — `{ "id", "name": { "en", "zh" }, "group", "base": [r,g,b], "accent": [r,g,b], "ink": [r,g,b], "pattern", "frequency", "duty" }`
— plus an optional `files/preview.png` (<= 1 MiB, <= 1024 px on the long
edge) used only by the picker.

**Why a style and not a bitmap.** The instant card is drawn from numbers by
the host (`engine/host/instant_frame.hpp`, `kPapers`) and painted in CSS from
the same table (`INSTANT_PAPER_STYLES`, and the two are kept in step by hand).
An arbitrary bitmap needs a compositing path that does not exist, so v1 keeps
the data model the host already has. Raster borders are Q6.

**Not a photo.** A border pack must not contain a reference photograph or a
pre-composed card; that is an export, not a border.

### 3.5 `watermark-template`

**Payload.** `files/watermark.json` — exactly `WatermarkSettings`
(`desktop/src/export/recipes.ts`): `{ "text", "position", "opacity", "size" }`,
with `position` one of `bottom-right`, `bottom-left`, `top-right`, `top-left`,
`center`, `opacity` 0.05–1 and `size` 0.01–0.20 of the short edge.

**No placeholders in v1.** `text` is literal. `{filmStock}`-style substitution
needs a token pass in the exporter, and the exporter writes what the host
drew; Q7.

**Consumer.** The export dialog's watermark section; applying a template
writes the four fields into the recipe.

## 4. Archive layout

```
<id>-<version>.zip
+-- manifest.json
+-- files/
    +-- <payload>.json
    +-- ...
```

| # | Rule |
|---|---|
| R1 | `manifest.json` at the root, exactly one, exactly that name. |
| R2 | every payload file under `files/`; at least one; nothing else at the root. |
| R3 | no absolute path, drive letter, UNC prefix, `..` segment, symbolic or hard link, NTFS alternate data stream (`:`), reserved device name (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`) and no name ending in `.` or space. |
| R4 | `/` separates; `\` is **refused, not normalised**. A zip full of backslashes was built by a tool that already got the layout wrong, and guessing hides it. |
| R5 | directory entries are optional; when present only `files/` and `files/<dir>/` may appear. |
| R6 | no empty directory lands in the installed tree. |
| R7 | payload paths are ASCII (`[A-Za-z0-9._-]`). A `name` field may be Chinese; a path may not, because the same pack is installed on Windows, read in CI and reviewed on macOS, and three filesystems disagree about normalisation. |
| R8 | stored or deflated only; no encrypted entry; no zip comment carrying instructions. |

`files/` depth is capped at 4 and a path at 180 characters (section 7.2).

## 5. Manifest

`manifest.json` is UTF-8, one object, at the root of the zip. The schema is
`manifest.schema.json` in this directory (JSON Schema 2020-12). Its `$id` is a
URN because the schema ships with the app and is never fetched; every `$ref`
in it is a local pointer, so validation cannot touch the network.

### 5.1 Fields

| field | type | required | rule |
|---|---|---|---|
| `schemaVersion` | integer | yes | `1`. Read **before** schema validation so a newer pack gets a "needs a newer SpektraLab" message instead of a schema error. |
| `id` | string | yes | reverse-domain, lowercase ASCII: one or more dot-separated labels, each `[a-z0-9]+(-[a-z0-9]+)*`, 3–128 characters, e.g. `org.example.portra160`. Must equal the installed directory name and the local index key. `app.spektralab.*` is reserved for first-party packs; `org.example.*` never ships. |
| `name` | string | yes | 1–80 characters, shown in the UI without qualification. No version number in it; the UI prints `name` and `version` separately. |
| `version` | string | yes | semver 2.0.0. Build metadata is allowed and ignored for ordering. |
| `kind` | string | yes | `profile`, `lut`, `preset`, `border` or `watermark-template`. One value, never a list. |
| `app` | string | yes | an app range (6.2), e.g. `>=2.4 <3`. |
| `license` | string | yes | one SPDX id from the allowlist — `CC-BY-SA-4.0`, `CC-BY-4.0`, `CC0-1.0`, `MIT`, `Apache-2.0`, `GPL-3.0-or-later`, `GPL-3.0-only` — or `LicenseRef-<name>` with a `licenseFile`. One licence per pack: a compound `A OR B` is not accepted in v1, and a bare `proprietary` is refused because it is not a licence. |
| `licenseFile` | string | no | a path inside `files/` holding the licence text. **Required** when `license` is a `LicenseRef-*`. |
| `author` | object | yes | `{ name, url?, email? }`; `name` 1–120 characters. An object, not a string, so one pack can credit a person *and* a project. |
| `homepage` | string | no | `https://` only. Where the pack and its source live. |
| `description` | string | yes | 1–2000 characters, plain text (no HTML, no markdown links). Shown in the pack list and in the missing-pack banner. |
| `provenance` | object | yes | `{ source, status, method, notes? }` — see 5.2 and section 11. |
| `files` | array | yes | 1–64 objects `{ path, sha256, size }`. `path` is relative to the pack root, starts `files/`; `sha256` is 64 lowercase hex; `size` is bytes. Every file in the archive is listed, and every listed file exists. |
| `requires` | array | no | up to 16 `{ id, version? }`. `version` is an app-style range. v1 does not auto-install a requirement; the app shows the missing edge and refuses to *activate* the dependent pack. |
| `keywords` | array | no | up to 8 strings of 1–32 characters, search only. |

`id` and `version` are the identity. Two zips that declare the same `id` +
`version` but different bytes are a mistake, not an update; the second install
is refused (8.4).

### 5.2 `provenance`

| field | type | required | rule |
|---|---|---|---|
| `source` | string | yes | the citation: publication, section/table/page, or a URL. The literal `none` is allowed **only** with `status: unsourced`. |
| `status` | string | yes | `measured`, `estimated`, `community` or `unsourced` (11.1). |
| `method` | string | yes | how the numbers got from the source to this file: which chart was digitised at what dpi, which model was fitted, which table was copied. For `unsourced`, why there is no source. |
| `notes` | string | no | what the badge cannot say in one word: a known divergence, a range that was extrapolated, a second source that disagrees. |

`status: unsourced` is allowed only for `preset`, `border` and
`watermark-template`. A `profile` or `lut` pack that changes pixels must name
a source or an estimate; the schema says so and the installer says so again
(11.4).

### 5.3 Example

The example manifest in `packs/example/manifest.json` is reproduced here
verbatim, because a format document that only describes its fields is a
document nobody can check:

```json
{
  "schemaVersion": 1,
  "id": "org.example.portra-warm",
  "name": "Example: warm negative preset",
  "version": "1.0.0",
  "kind": "preset",
  "app": ">=2.4 <3",
  "license": "CC-BY-SA-4.0",
  "author": {
    "name": "SpektraLab documentation",
    "url": "https://github.com/Markhhyu/SpektraLab-Windows"
  },
  "homepage": "https://github.com/Markhhyu/SpektraLab-Windows",
  "description": "Example only. A demonstration preset pack for the L1 format; it ships no payload and cannot be installed. It is not a film measurement and claims nothing about how any stock renders.",
  "provenance": {
    "status": "unsourced",
    "source": "none",
    "method": "Example only: the values are placeholders written for this document. No publication was measured, digitised or modelled.",
    "notes": "Documentation fixture. Its files entry is a placeholder, so the installer stops at the hash check by design."
  },
  "keywords": [
    "example",
    "preset"
  ],
  "files": [
    {
      "path": "files/preset.json",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
      "size": 0
    }
  ]
}
```

It is **example only**: it ships no payload, its `files` entry is a
placeholder, and installing it fails at the hash check by design. Its
`description` and `provenance.method` say so in the pack itself, so the claim
survives being copied out of this repository.

## 6. Version and compatibility

### 6.1 Pack versions

Strict semver 2.0.0. Ordering is the standard one: `1.9.0 < 1.10.0 < 2.0.0`;
a prerelease sorts below its release (`2.0.0-rc.1 < 2.0.0`); build metadata is
ignored, so `1.0.0+build2` and `1.0.0+build3` are the *same* version and the
second one is a duplicate (8.4).

### 6.2 App ranges

| Syntax | Meaning |
|---|---|
| `>=`, `>`, `<=`, `<`, `=` | comparators; `=` may be omitted |
| `2.4.0` | exactly 2.4.0 |
| `=2.4` or `2.4` | any 2.4.x |
| `=2` or `2` | any 2.x |
| `>=2.4` | 2.4.0 and above |
| `<3` | below 3.0.0 |
| `>2.4` | 2.5.0 and above |
| a space | AND: `>=2.4 <3` |
| `\|\|` | OR: `>=2.4 <3 \|\| >=3.1 <4` |

`^`, `~`, `*`, `x` and prerelease ranges are **not** in the grammar and the
installer refuses them. The parser is the security boundary; a small total
grammar cannot be satisfied by accident.

**The app drops its own prerelease before comparing.** `2.4.0-beta.3`
evaluates as `2.4.0`. This is a deliberate divergence from npm semver: under
the standard rule a beta of the first pack-aware release would see zero packs,
and no pack author could opt back in, because prerelease ranges are not in the
grammar either. The alternative is a beta that cannot load the packs it ships
with.

**Unparsable is refused, not ignored.** A range the installer cannot parse is
a manifest error and the pack does not install; a range silently treated as
`*` is how an incompatible pack gets loaded on the wrong build.

### 6.3 `schemaVersion`

`1` today. A manifest with `schemaVersion: 2` is refused with *this pack needs
a newer SpektraLab* and is not read further. That is not the same as an
unknown field: a version 1 manifest may carry fields this build has never
heard of, and those are ignored (G5). The distinction is deliberate — a new
*field* is additive, a new *version* means a rule changed.

### 6.4 Compatibility as the user sees it

- Installing: the `app` range must be satisfied by the running build, or the
  pack is refused with both versions printed.
- Running: a pack already installed keeps working across an app update that
  still satisfies its range. An update outside the range does not delete the
  pack; it disappears from the pickers and the local index marks it
  `outOfRange` (10.3). Deleting a user's data because a version number moved
  is not an update.
- Updating a pack: same `id`, higher version, range satisfied, not withdrawn.
  v1 never proposes a prerelease version.

## 7. Security

### 7.1 Threats and the answer to each

| # | Threat | Answer |
|---|---|---|
| T1 | path traversal, `files/../../Startup/x.lnk` | every entry name is checked before extraction (4/R3), and the joined path is re-checked against the canonical staging root afterwards. Never extract, then check. |
| T2 | symlink or hardlink entry pointing at `C:\Windows` | entries carrying link mode bits are refused; so are entries whose stored type is neither file nor directory. |
| T3 | zip bomb, 1 KiB expanding to 4 GiB | per-entry ratio cap (100:1) measured while inflating, a running total cap, and the per-file cap; the stream is aborted, not buffered. |
| T4 | payload swapped after review | each file's `sha256` and `size` are checked against the manifest, and the zip's own `sha256` against the repository index entry when one exists. |
| T5 | two entries with the same name | central-directory names are compared case-insensitively before extraction; a collision refuses the pack. Windows cannot represent the result, so guessing which one wins is not an option. |
| T6 | reserved device name, trailing dot, ADS | name rules in 4/R3, checked on the normalised name. |
| T7 | manifest lies about a file (extra file, missing file) | the file sets must be equal, not merely overlapping (7.3 step 4). |
| T8 | compromised index or account | v1 cannot defend this; the index's hash is what it is. Q1. |
| T9 | partial install activated | the index write is the only commit point (8.2); an unreferenced directory is inert. |

### 7.2 Limits (v1 numbers)

| Limit | Value | Why this number |
|---|---:|---|
| total uncompressed | 64 MiB | a 65^3 cube is about 7 MiB of text at 26 bytes a line, a border preview about 1 MiB, an existing profile 80–123 KiB. 64 MiB leaves room and still fits a disk budget a user would accept. |
| one file | 32 MiB | a cube at 65^3 as float text is the largest legitimate artefact. |
| one `profile` file | 4 MiB | the engine's own read cap (`4 << 20`); larger is accepted by the installer and refused by the renderer, which is the worst of both. |
| `manifest.json` | 256 KiB | 64 files with 64-character hashes is about 16 KiB; 256 KiB is generous by an order of magnitude. |
| files per pack | 64 | a pack is an artefact, not an archive of a film library. |
| zip entries incl. directories | 128 | the file count plus directory entries. |
| payload path | 180 characters | below the Windows 260-character limit once `%AppData%` is prefixed. |
| depth under `files/` | 4 | two levels cover `files/luts/...`; more is a sign of a pack that should be several. |
| compression ratio | 100:1 per entry | text JSON and PNGs sit well under it. |
| download | 64 MiB | and the bytes fetched must equal the `size` in the index entry. |

### 7.3 Validation order

Each step refuses before the next one runs, so a failure never leaves a
half-written tree:

1. **Container** — zip readable, entry count, entry names (4/R1–R8), no
   encryption, no links, ratios.
2. **Manifest bytes** — `manifest.json` present, <= 256 KiB, valid UTF-8, JSON
   parses, `schemaVersion` read first.
3. **Schema** — `manifest.schema.json`.
4. **Semantics the schema cannot express** — file set equality, case-insensitive
   path collisions, extension must match `kind` (`.json` for `profile`, at
   least one `.cube` for `lut`, ...), `requires` has no cycle and no self-edge,
   `id` + `version` not already installed with different bytes.
5. **Payload** — each JSON parses; a profile has `metadata`/`info`/`data` and
   `info.stock` equals the file stem; a cube declares `LUT_3D_SIZE` 17/33/65 and
   its data line count matches `size^3`; a preset's `kind` is `edit` or
   `export`; a border style has three 0–255 triples and a known `pattern`; a
   watermark's opacity and size are inside the ranges in 3.5.
6. **Hashes** — every file's `sha256` and `size` against the manifest.
7. **Write** — into the staging directory only.

## 8. Install transaction

### 8.1 Steps

```
1 prepare   resolve the source (file / URL / index id), take Packs/.lock
2 fetch     copy or download to %TEMP%, cap 64 MiB
3 verify    sha256 of the zip against the index entry, when there is one
4 inspect   steps 1-6 of 7.3 into Packs/.staging/<id>-<version>-<rand>/
5 stage     the validated tree, plus the manifest that was validated
6 commit    rename staging -> Packs/<id>/<version>/   (same volume)
7 publish   write Packs/index.json, setting active (temp + write_atomic)
8 cleanup   drop the staging dir and the temp zip; GC unreferenced dirs
```

**Step 7 is the commit point.** Nothing before it changes what the app reads,
and a directory that the index does not name is never opened. That is why a
crash between 6 and 7 costs a directory and nothing else: the next start
garbage-collects it (8.5).

The primitives already exist: `write_atomic` and the `store_read`/`store_write`
pattern in `desktop/src-tauri/src/files.rs` and `catalog.rs`. The installer
belongs beside them as `desktop/src-tauri/src/packs.rs`.

### 8.2 Update

Same steps. The new version lands as its own directory, and step 7 flips
`active` from the old version to the new one in a single write. The old
directory stays, which makes rollback a second flip rather than a reinstall:
`Packs/index.json` keeps the two newest versions per id and the app offers
**Go back to 1.0.0** for as long as the directory exists.

An update never touches user state: sidecars name a pack by `id` + `version`
and keep working after a newer version is active, because the frame still
finds the version it was edited with.

### 8.3 Uninstall

1. write the index without the entry (this is the commit point),
2. delete `Packs/<id>/`,
3. if another installed pack `requires` this one, the dependents are marked
   `blocked` and the dialog says which ones before the user confirms.

A sidecar that references the removed pack is not rewritten. It keeps naming
`id` + `version` and the frame degrades exactly as it does for a pack that was
never installed (10.3).

### 8.4 Reinstall, duplicates, idempotence

- Same `id`, same `version`, same zip `sha256` as the installed copy: success,
  no work (*already installed*).
- Same `id`, same `version`, **different** bytes: refused. Two different
  artefacts must not share a version number; bump it.
- Same `id`, different `version`: an update.
- A version already installed and selected again: no-op, and the user is told
  which version is active.
- The local index is keyed by `id`, so one id cannot appear twice; a second
  *version* under the same id is an update, not a duplicate. Two index files
  that disagree are resolved in favour of the installed directory whose
  `manifestSha256` matches, and the disagreement is reported (9.4).

### 8.5 Garbage collection

At start, and after every install/uninstall: a `Packs/<id>/<version>/` that
the index does not name is deleted; so is a `.staging` directory older than
one hour. Two versions per id are kept (active + previous); older ones are
deleted. Nothing is collected while an install holds the lock.

### 8.6 Concurrency

`Packs/.lock` is created with `create_new`, and holds the pid and a timestamp.
Installs are serialised; a second install reports *another install is running*
rather than queueing behind a download the user cannot see. A lock older than
10 minutes is taken over, because a crashed installer cannot be told from a
slow one and refusing forever is worse than a redundant inspect.

A second instance of the app sees the same lock file, so two windows cannot
install the same pack twice.

A read while an install is committing is safe by construction: the index file
is replaced with a rename, so a reader sees the old document or the new one,
never a half-written one.

## 9. Storage

### 9.1 Layout

```
%AppData%\app.spektralab.desktop\
+-- Packs\
    +-- index.json              the local index: the only commit record
    +-- .lock                   one install at a time
    +-- .staging\               transient; the app never reads it
    +-- org.example.portra-warm\
        +-- 1.0.0\
        |   +-- manifest.json
        |   +-- files\
        +-- 0.9.0\              previous version, kept so rollback is free
```

The Windows app never writes into the bundled `Resources/engine`. When an
active `profile` pack exists it builds `%AppData%\app.spektralab.desktop\EngineOverlay\`:
the bundled resources copied once, plus that pack's profile JSON in
`EngineOverlay/profiles/`, with a built-in profile winning any name collision.
The host is launched against the overlay and the copy is rebuilt only when the
active pack set or the bundled resources change. With no profile pack the
bundled path is used unchanged.

Nothing else in `%AppData%` moves. `Catalog/` (`catalog.json`, `thumbs/`) and
`Sidecars/` are untouched by an install, an update or an uninstall.

### 9.2 The local index

```json
{
  "schemaVersion": 1,
  "packs": {
    "org.example.portra-warm": {
      "active": "1.0.0",
      "installed": [
        {
          "version": "1.0.0",
          "installedAt": "2026-12-02T09:14:00Z",
          "source": {
            "kind": "file",
            "path": "C:\\Users\\me\\Downloads\\org.example.portra-warm-1.0.0.zip"
          },
          "sha256": "…zip hash, from the repository index when the source was one…",
          "manifestSha256": "…hash of the manifest that was validated…",
          "size": 30211,
          "provenance": "unsourced",
          "license": "CC-BY-SA-4.0",
          "stocks": []
        }
      ],
      "ignoredVersions": []
    },
    "org.example.portra160": {
      "active": "1.0.0",
      "installed": [
        {
          "version": "1.0.0",
          "installedAt": "2026-12-01T18:02:00Z",
          "source": {
            "kind": "repository",
            "index": "https://…/spektralab-packs/index.json"
          },
          "sha256": "…",
          "manifestSha256": "…",
          "size": 981,
          "provenance": "measured",
          "license": "CC-BY-SA-4.0",
          "stocks": [
            {
              "id": "kodak_portra_160",
              "name": "Kodak Portra 160",
              "stage": "filming",
              "type": "negative",
              "monochrome": false,
              "targetPrint": "kodak_portra_endura"
            }
          ],
          "outOfRange": false
        }
      ],
      "ignoredVersions": [
        "0.9.0"
      ]
    }
  }
}
```

| field | meaning |
|---|---|
| `active` | the version the app uses for this id; absent means installed but not selectable (out of range, or a missing `requires`) |
| `installed[]` | every version on disk, newest first |
| `installed[].source` | where it came from: `file` with the chosen path, `repository` with the index URL, `url` with the URL. Never leaves the machine. |
| `installed[].sha256` | the zip hash, when the source had one |
| `installed[].manifestSha256` | the hash of the manifest that was validated, so a later edit is detectable |
| `installed[].stocks` | a cache of the profile's `info` block, so the picker builds without opening every profile at startup. The profile file stays the source; a disagreement is reported, not repaired. |
| `installed[].outOfRange` | the app moved past this pack's `app` range; the pack stays on disk, is not selectable, and is not deleted |
| `ignoredVersions` | versions the user said not to offer again |

The values above are illustrative: the second id is in `org.example.*` and no
such pack exists. Its `stocks` entry is what a real profile pack would have
extracted at install, and `measured` is the status that pack's manifest would
have declared, not a claim made by this document.

The local index is device state. The repository index is published state. They
share a name because the task asks for `Packs/index.json`; they never share a
file, and nothing copies one into the other.

### 9.3 Atomicity

The index is written to `index.json.tmp`, flushed, then renamed over
`index.json` — the same pattern as `write_atomic` in
`desktop/src-tauri/src/files.rs`. A reader therefore sees the old document or
the new one. The commit point of every install, update and uninstall is one
such rename.

### 9.4 Recovery

If `index.json` is missing or unparsable, the app rebuilds it by scanning
`Packs/<id>/<version>/manifest.json` and marks every rebuilt entry
`adopted: true`. The pack list shows *recovered from disk* for those, and the
user can reinstall from a known source to clear the mark. Refusing to start
because a state file broke would strand packs the user can see on disk.

## 10. Catalog and sidecars

### 10.1 What does not change

`Catalog/catalog.json` is the photograph library (`desktop/src-tauri/src/catalog.rs`):
paths, ratings, keywords, thumbs. Packs are not photographs and do not appear
there. No pack field is added to it.

### 10.2 The stock catalog

`StockCatalog.json` (frontend: `desktop/src/shared/stocks.ts`) stays the
built-in list, read-only. At startup the app appends one `Stock` per installed
profile pack from the local index cache: `id` <- `info.stock`, `name` <-
`info.name`, `stage` <- `info.stage`, `use` <- `info.use`, `type` <-
`info.type`, `monochrome` <- `info.channel_model == "bw"`, `targetPrint` <-
`info.target_print`. Built-ins sort first; a pack id that collides with a
built-in is refused at install, so the overlay can never shadow one.

### 10.3 When a pack is missing

This is the rule the whole format exists to make boring: **a missing pack never
silently becomes a different one.**

| what is missing | the frame | the render | the export |
|---|---|---|---|
| film or paper profile | opens, all edits intact, the stored stock id stays in the sidecar | the last successful render stays on screen, marked stale; Develop is disabled with the reason | refused, with *install \<name\> \<version\>* in the message |
| LUT | opens, the LUT slot shows *missing* | unchanged (v1 does not apply LUTs, 3.2) | unaffected |
| preset | opens; the look it applied is already in the frame's parameters, so the picture is unchanged | unchanged | unaffected |
| border | opens; the card is absent and a chip names the pack | unchanged | asks before exporting without the card; silent omission is exactly the failure this rule forbids |
| watermark template | opens; the watermark is absent and a chip names the pack | unchanged | same as border |

Two things the app must **not** do: map a missing stock to a built-in by name
or by `targetPrint` (a plausible picture of the wrong film is the exact failure
the source discipline in `AGENTS.md` exists to prevent), and rewrite the
sidecar to the substitute. The sidecar keeps `id` + `version`; installing the
pack makes the frame whole again with no edit.

A version mismatch is not a missing pack: the previous version is still on
disk (8.2), so a frame edited with 0.9.0 keeps using 0.9.0. When that version
is gone, the app offers **re-link to 1.2.0** as a click. It is a click because
the picture changes.

### 10.4 What the sidecar records

`Sidecars/<file>-<sha256(path)[:16]>.spektra.json` gains one optional object:

```json
"packs": {
  "film":    { "id": "org.example.portra160",   "version": "1.0.0" },
  "print":   { "id": "org.example.endura",       "version": "1.0.0" },
  "preset":  { "id": "org.example.portra-warm", "version": "1.0.0" },
  "lut":     { "id": "org.example.look",        "version": "1.0.0" },
  "border":  { "id": "org.example.instax",      "version": "1.0.0" },
  "watermark": { "id": "org.example.sig",       "version": "1.0.0" }
}
```

- **No `schemaVersion` bump.** `sidecar.ts` keeps `schemaVersion: 3`; `packs`
  is an optional key, and absent means built-in. The current decoder carries
  unmodelled keys through in `raw`, so a 2.3 build opening a 2.4 sidecar
  preserves the object instead of deleting it.
- Only the keys the frame actually uses are written. A frame on built-ins gets
  no `packs` key at all, so existing files do not change.
- `id` alone is not enough: two versions of a profile render differently, and
  the sidecar names the version.

## 11. Provenance and badges

### 11.1 The four tiers

| `status` | what has to be true | badge |
|---|---|---|
| `measured` | a manufacturer publication, a standard or a measurement on this machine; the citation names the document, the table or figure, and the page. `method` says how the chart became numbers. | Measured |
| `estimated` | no publication for these numbers; a named model, fit, or transfer from a neighbouring stock. `method` says what was modelled from what. | Estimated |
| `community` | a third party published the numbers: a person, a forum, a blog, another open-source project. `source` is a URL. It is not the manufacturer. | Community |
| `unsourced` | nothing. `source` is the literal `none` and `method` says why. Allowed only for `preset`, `border`, `watermark-template`. | Unsourced |

`measured` is not a synonym for *good*: a digitised chart carries tracing error,
and `provenance.notes` is where that goes. `estimated` is not a synonym for
*bad*: `polaroid_600` and the three instant formats are estimates by
construction (`AGENTS.md`, *Sources first*), and they are honest pack data.

### 11.2 What a reviewer asks

Four questions, in order. A `no` to any of them is either a better source or a
lower tier:

1. Does the cited page exist, and does it contain *these* numbers?
2. Does `method` close the gap between the chart and the file — which axis,
   which curve, which digitising resolution, which fit?
3. Are the axes and units explicit, including anything that was assumed
   (a neutral channel model, a flat base density, an omitted adaptation)?
4. Does the pack claim more than the source does? A `measured` badge on one
   measured number and twenty assumed ones is a false claim.

### 11.3 Where the badge is shown

| surface | what it shows |
|---|---|
| pack list / repository view | the badge on every row, with `status` and the first line of `source` |
| stock picker | a badge on the pack's row, after the name |
| frame info panel | *Film: Kodak Portra 160 · org.example.portra160 1.0.0 · Measured* |
| About -> Installed packs | every installed pack, its badge, licence and author |
| missing-pack banner | the badge, so the user knows what they are missing |

**Not on the canvas.** The badge is metadata about a choice, not part of the
picture, and the interface already spends its canvas chrome on the frame
(`ARCHITECTURE.md` section 7.7).

### 11.4 A missing `provenance`

Refused at install: the field is required by the schema and the installer
names it in the error. The alternative — defaulting to `unsourced` — was
rejected because it turns *the author forgot* into *the author states there is
no source*; the first is a bug report, the second is a claim, and they need
different fixes.

Inside the four tiers, the *kind* decides what is allowed: a `profile` or `lut`
pack with `status: unsourced` is refused (`5.2`). A border has no curve, so it
may say `unsourced` and be shown as such.

## 12. Repository and index

### 12.1 The repository

```
spektralab-packs/
+-- index.json                  generated by CI; never hand-edited
+-- schema/manifest.schema.json a vendored copy of this directory
+-- packs/
|   +-- <id>/
|       +-- <version>/
|           +-- manifest.json
|           +-- files/...
|           +-- NOTICE.md       attribution; required for measured/community
+-- .github/workflows/
    +-- validate.yml
    +-- publish.yml
```

The reviewed unit is the **unpacked directory**, and the zip is a build
artefact. A zip is opaque in review; a directory diffs.

### 12.2 CI

| job | what it does |
|---|---|
| `validate` | every `packs/*/*/` against the schema; layout, limits, name rules; hashes recomputed from the files and compared with the manifest; no executable extension anywhere; licence present and, for `LicenseRef-*`, the `licenseFile` present; `NOTICE.md` present for `measured`/`community`; `id` + `version` unique |
| `publish` | on merge, zip each new version, upload it to a release, compute `sha256` and `size`, regenerate `index.json` deterministically (sorted by id then version, two-space JSON, trailing newline) |
| `immutable` | recomputes the hash of every already-published version and fails if it moved; a fix is a new version, never an edited old one |

The index is checked in rather than generated at request time, because a
client fetches one file and that file has to be the same one a reviewer
approved. Regeneration is deterministic, so a re-run produces no diff; that
property is itself testable (A21).

### 12.3 The pull request

1. Add `packs/<id>/<version>/` — manifest, payload, `NOTICE.md`.
2. CI validates what a program can check.
3. A reviewer checks what it cannot: the four provenance questions (11.2), the
   licence against the source, the naming (nominative use, Q8), and that the
   pack is not another id's version under a new name.
4. Merge. `publish` runs, `index.json` changes, the version becomes immutable.

### 12.4 Withdrawal

| field on the index entry | meaning |
|---|---|
| `status: withdrawn` | no new installs; installed copies are shown as withdrawn with the reason and can be removed; the update checker never proposes it |
| `withdrawn.reason`, `withdrawn.date`, `withdrawn.replacement` | what the user is told |
| `yanked: true` | a security problem: the app refuses to *use* the pack (frames degrade per 10.3) but keeps the bytes until the user removes them |

Nothing is deleted remotely. A pack under a sidecar is a reference a user can
see; deleting it turns a degraded frame into an unexplained one. A legal
takedown removes the files and leaves a tombstone entry (`status: withdrawn`,
`url: null`) so a client holding a cached index learns why rather than a 404.

### 12.5 Where a pack can come from

| source | rules | what is trusted |
|---|---|---|
| local file | file picker; validated like any other zip | the user's choice; the hash comes from the zip itself |
| URL | `https` only; the host is shown before the download; redirects only within the same host; no credentials in the URL; 64 MiB cap | the bytes at that URL; the index is not consulted |
| repository id | the index names the newest compatible, non-withdrawn version | the index (Q1) |

### 12.6 Checking for updates

User-initiated, one `GET` of the index, on demand. V1 does not poll in the
background: a pack install that phones home on its own would contradict N2,
and a check the user started is a check whose failure they can see.

The result is cached with the time it was fetched and shown as *not checked*
until the first check. A version the user ignored is stored in
`ignoredVersions`, and the row says *ignored* rather than disappearing.

## 13. Licensing

- The application is **GPL-3.0-or-later** (`license/LICENSE`).
- The profiles already shipped are **CC BY-SA 4.0**
  (`license/SPEKTRAFILM_LICENSE.txt`, and `engine/resources_product/NOTICE.md`
  for the product's own).
- A pack carries its **own** licence in `license`, and exactly one. Recommended:
  `CC-BY-SA-4.0`, which matches the profiles already in the tree. Also accepted:
  `CC-BY-4.0`, `CC0-1.0`, `MIT`, `Apache-2.0`, `GPL-3.0-or-later`,
  `GPL-3.0-only`, and `LicenseRef-<name>` with a `licenseFile`. A compound
  `A OR B` expression is not accepted in v1: a pack with two licences is a
  question for the repository, not something the installer can apply.
- The repository and the app both redistribute pack bytes, so the licence must
  permit redistribution. Attribution and share-alike are not optional
  decoration: the app shows them (below).

### 13.1 What v1 does with a pack, mechanically

It opens a file and reads numbers: JSON through the same decoder the built-ins
use, a PNG through the image loader, a `.cube` through a text parser. No symbol
is resolved, no code is loaded, nothing is linked, and there is no plugin
entry point to link to.

### 13.2 The GPL boundary (decided 2026-12-02)

This is a personal open-source project, not a commercial distribution, and v1
packs are **data**: a JSON file, a PNG, a `.cube` text table. No code is
linked, loaded or executed, so the GPL-3.0-or-later application and a data
pack under another licence are aggregated, not combined. The project does not
give a legal opinion and does not need one for v1: it keeps the licence
whitelist above, records the pack's own licence, and shows it in About ->
Installed packs.

The boundary that does need a decision later is L2/L3: a script or panel pack
is code. It runs out of process behind the same command/ports surface, is
never linked into the binary, and takes only GPL-compatible licences. Until
then the whitelist and the data-only rule are the whole policy.

### 13.3 Attribution

| where | what |
|---|---|
| manifest | `author`, `homepage`, `license`, and `licenseFile` for a custom licence |
| repository | `NOTICE.md` per version: the source, the author and any upstream project, in the shape of `engine/resources_product/NOTICE.md` |
| app | About -> Installed packs: name, version, author, licence and the licence text |

## 14. Acceptance tests

Every row is a test someone can write against the installer or the schema. The
column *where* is where it belongs: `schema` needs only a JSON parser,
`frontend` runs in `vitest` under `desktop/src/**`, `installer` is a Rust unit
test beside `packs.rs`.

| # | test | given | expected | where |
|---|---|---|---|---|
| A1 | the schema accepts the example | `packs/example/manifest.json` | valid | schema |
| A2 | provenance is required | a manifest without `provenance` | invalid, error names `provenance` | schema |
| A3 | unknown fields are ignored | the example plus `"futureField": 1` | valid | schema |
| A4 | a profile pack may not be unsourced | `kind: profile`, `status: unsourced` | invalid | schema |
| A5 | ids | `org.example.portra160` valid; `Portra160`, `org..x`, `example` invalid | as stated | schema |
| A6 | semver ordering | `1.9.0 < 1.10.0`, `2.0.0-rc.1 < 2.0.0`, `1.0.0+a == 1.0.0+b` | as stated | frontend |
| A7 | app range | `2.4.0` satisfies `>=2.4 <3`; `2.3.9` does not; `3.0.0` does not; `2.4.0-beta.1` satisfies it (6.2) | as stated | frontend |
| A8 | zip slots | a zip with `manifest.json` at the root and one file under `files/` | accepted | installer |
| A9 | traversal | `files/../../x`, `/etc/x`, `C:\\x`, `..\\x` | refused, nothing written | installer |
| A10 | links | an entry with the symlink mode bit | refused | installer |
| A11 | duplicate names | `files/A.json` and `files/a.json` | refused | installer |
| A12 | limits | 65 MiB total, a 65th file, a 1000:1 entry | each refused, staging removed | installer |
| A13 | hash mismatch | one payload byte changed | refused at step 6, previous state intact | installer |
| A14 | rollback | the index write fails after the rename | the old `active` survives; the new dir is collected | installer |
| A15 | concurrency | two installs at once | the second reports *another install is running*; no interleaved tree | installer |
| A16 | GC | an orphan directory, a stale `.staging` | removed at next start; a name the index knows is kept | installer |
| A17 | recovery | an unparsable `index.json` | rebuilt from disk, entries marked `adopted` | installer |
| A18 | missing pack | a sidecar naming an absent pack | frame opens, no substitution, Develop disabled, banner names id + version | frontend |
| A19 | duplicate version | same id + version, different bytes | refused | installer |
| A20 | withdrawn | an installed pack withdrawn in the index | listed as withdrawn, no update offered, no deletion | frontend |
| A21 | deterministic index | regenerate `index.json` twice | byte-identical | CI |
| A22 | LUT descriptor encodings | `lut.json` with `input: "adobe-rgb"` or a missing `input` | refused; only the six names accepted | installer |
| A23 | pack profile root | a pack profile with a unique id | opens through the pack root; `film_stock` is still the bare id | host |

## 15. Decisions and open questions

| # | question | why it blocks | a recommendation |
|---|---|---|---|
| Q1 | Signing | v1 trusts a hash that came from the index, so a compromised index or account is undefended, and every claim about provenance rests on review that a signature cannot replace but can at least localise | sign `index.json` with an ed25519 key shipped in the binary; no PKI, no per-pack key, one signature over the whole document |
| Q2 | How a pack profile reaches the engine | the engine resolves `<resources>/profiles/<stock>.json`; a pack has to arrive some other way | **Decided 2026-12-02:** ordered root list (bundled first, pack second); `film_stock` stays a bare id and the host reports the root. |
| Q3 | Built-in vs pack id conflict | v1 refuses a pack that shadows a built-in, but an app *update* can add a built-in with an id a pack already uses | the update wins, the pack is displaced to `blocked`, and the pack list says *superseded by the app*, never silent |
| Q4 | LUT colour space | a `.cube` carries no encodings, so a look LUT cannot be applied safely | **Decided 2026-12-02:** `input`/`output` required from the enum (`srgb`, `display-p3`, `prophoto`, `linear`, `cineon`, `log3`); pipeline placement deferred until a consumer exists. |
| Q5 | `requires` | v1 shows the edge and refuses to activate; auto-fetching a dependency is a download the user did not ask for | no auto-fetch in v1; revisit together with Q1 |
| Q6 | raster borders | needs a compositing path in the host and a printable-area rule; v1 borders are styles | defer to v2, after the host takes a border table at all |
| Q7 | watermark tokens and colour | `{filmStock}` needs a token pass in the exporter, and `WatermarkSettings` has no colour | defer; v1 templates are literal text and placement |
| Q8 | pack naming and trademarks | a pack named *Kodak Portra 160* is nominative use; a name that implies endorsement is not, and the repository's review is the only gate | a reviewer checklist item, not a schema rule |
| Q9 | GPL boundary for data packs | whether a proprietary data pack next to a GPL app is aggregated or combined | **Decided 2026-12-02:** v1 packs are data and are aggregated, not linked; keep the whitelist and show each pack's licence. Code packs (L2+) run out of process under GPL-compatible licences. No legal opinion is claimed. |
| Q10 | Where the index lives | a hard-coded URL is the one network dependency a no-unsolicited-network v1 still has, and mirrors/offline need a story | host on GitHub Releases + Pages for v1, ship no default URL until the user adds one |
| Q11 | Windows long paths | `%AppData%` can be redirected deep enough to pass 260 characters even with the 180-character cap | handle `\\?\` prefixes in the installer, and keep the cap as the first defence |

## Appendix A — a worked install

```
> Install pack...  org.example.portra160-1.0.0.zip
  container      ok    1 manifest, 1 payload file, 0 links, 0 duplicates
  manifest       ok    schemaVersion 1, app >=2.4 <3 (this app 2.4.0)
  schema         ok
  file set       ok    1 declared, 1 present, 0 extra
  payload        ok    profile kodak_portra_160, 81 130 bytes
  hashes         ok    9f2c...c41e == declared
  staged         Packs/.staging/org.example.portra160-1.0.0-7f3a
  committed      Packs/org.example.portra160/1.0.0/
  index          active 1.0.0; 1.0.0 installed; provenance measured
```

The same run with one payload byte changed stops at *hashes*: the staging
directory is deleted, `index.json` is not written, and a previous version of
the same id, if one was installed, is still the active one.

## Appendix B — what this document is anchored to

| file | what it pins |
|---|---|
| `desktop/src-tauri/src/catalog.rs` | `Catalog/catalog.json`, `Catalog/thumbs/` |
| `desktop/src-tauri/src/files.rs` | sidecar path and key, `write_atomic` |
| `desktop/src/shared/stocks.ts` | `StockCatalog`, the fields a pack stock must supply |
| `desktop/src/shared/newPhotoDefaults.ts` | how an unknown or removed profile resolves today |
| `desktop/src/shared/sidecar.ts` | `schemaVersion: 3`, and unknown keys carried in `raw` |
| `desktop/src/export/recipes.ts` | `ExportRecipe`, `WatermarkSettings` |
| `desktop/src/shared/instantFrame.ts` | `INSTANT_PAPER_STYLES`, the border payload shape |
| `engine/host/instant_frame.hpp` | `kPapers`, the host's copy of that table |
| `engine/src/pipeline/engine.cpp` | `load_profile`, and the one hard-coded `.cube` |
| `engine/src/core/minilab.cpp` | `<resources>/profiles/<stock>.json`, the 4 MiB read cap |
| `engine/resources_product/profiles/*.json` | the profile shape a pack must match |
| `engine/resources_product/NOTICE.md` | the attribution table this format copies |
| `AGENTS.md` | sources first; an estimate is labelled, not hidden |
| `license/LICENSE` | GPL-3.0-or-later |
| `license/SPEKTRAFILM_LICENSE.txt` | CC BY-SA 4.0 for the profiles already shipped |
