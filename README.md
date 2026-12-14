<p align="center">
  <a href="screenshots/Screenshot_English.webp"><img src="screenshots/Screenshot_English.webp" width="100%" alt="ClearRoll 3.2.0 developing a 33 MP RAW frame in Darkroom Dark mode: Kodak Portra 400 printed on Kodak Portra Endura with modeled Noritsu HS-1800 scanner separation"></a>
</p>

<h1 align="center">ClearRoll</h1>

<p align="center"><b>Develop a camera RAW as a film exposure, then decide how it is printed.</b><br>
A desktop darkroom: spectral film, paper and scan rendering on the GPU, for Windows and Linux.</p>

<p align="center">
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="../../releases/latest">Download</a> ·
  <a href="../../releases">Release notes</a> ·
  <a href="#roadmap">Roadmap</a> ·
  <a href="docs/README.md">Docs</a> ·
  <a href="../../issues">Issues</a> ·
  <a href="#community">Community</a>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/Markhhyu/ClearRoll?style=flat-square&label=release" alt="Latest release">
  <img src="https://img.shields.io/github/downloads/Markhhyu/ClearRoll/total?style=flat-square" alt="Downloads">
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-blue?style=flat-square" alt="GPL-3.0-or-later">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-lightgrey?style=flat-square" alt="Windows and Linux">
</p>

## What this is

ClearRoll takes the light a digital sensor recorded and runs it through a virtual film and a virtual
print. Pick a stock — Portra, Ektar, Tri-X, Ektachrome, VISION3, CineStill, Polaroid — choose the
paper it is enlarged onto, then work on the print the way a darkroom does: exposure, colour balance,
development, local masks, crop, and finally a file.

**The film response is computed, not looked up.** A "film pack" multiplies an image by a curve;
ClearRoll pushes scene light through the film's measured spectral sensitivity across 81 wavelengths,
integrates it into dye densities, develops the negative, exposes RA-4 paper through a modelled
enlarger, and scans the print. Grain comes from the stock's published RMS granularity, halation from
a back-reflection model, and a `.cube` LUT is the *output* of the print rather than the look that
was applied to it. That is why the highlight roll-off follows the shoulder the datasheet draws,
rather than a generic soft clip.

ClearRoll is an independent project. It started from the Windows beta of
[SpektraLab](https://github.com/JamesQiu2005/SpektraLab), Hanze Qiu's macOS app, whose engine is a C++
port of Andrea Volpato's [spektrafilm](https://github.com/andreavolpato/spektrafilm). The film
science is theirs and stays credited; the Vulkan port, the desktop application and the work listed
under [what this build adds](#what-this-build-adds) are this repository's.
[Sourcing and credits](#credits-and-origins) names every contribution.

## What’s new in ClearRoll 4.0

- **Cull a shoot in the library.** Filter by lens, ISO or film stock. Open a large preview, compare frames, then return to the grid. Virtual copies and snapshots let you try different prints from one original.
- **Develop in four tabs.** Use the histogram and clipping warnings, compare papers under the same film, or test several print exposures side by side. PV2 adds a linear grading path for curves, colour wheels, HSL, masks and verified look LUTs.
- **Apply removal once.** Fast and Smart Removal wait for full-resolution RAW data. When you export, ClearRoll can reuse those results after changing photos or restarting. Input changes and cache eviction can require another pass.
- **Check before exporting.** Soft-proof the selected recipe and follow each photo’s progress in a batch. The host reports which output formats are available.

**Changing looks.** Applying a curated look, including switching between looks, resets film, print, scan and global colour settings before applying the new recipe. Returning to a regular stock clears those settings too. Crop, masks, object removal and RAW decode settings stay with the photo. Switching directly between regular stocks keeps your manual adjustments.

See the [release history](RELEASES.md), [pack guide](desktop/docs/PACKS.md) and [documentation index](docs/README.md).

## About

I'm a photographer. I shoot film, and I like the light, airy side of it: clean skin on Portra, the
halation around a bright window, paper white, instant prints with a real border. ClearRoll started as
something I wanted for my own frames — I would rather develop a negative than apply a filter to it.

It is a personal project, free and open source. If you shoot film too, I would like to hear from
you: what works, what looks wrong, which stock you want next. A frame with its settings says more
than a verdict, so [Issues](../../issues) is the place to start.

Photos and edits stay on your machine. On Windows, ClearRoll checks GitHub for stable releases once at startup. Turn this off under **Settings → General → ClearRoll updates**. Choose **Download now** to download in the background. After size and SHA-256 verification, you can start the installer or install later. Downloads from a configured signed pack repository require a separate action.

## Install (Windows)

1. Open the [latest release](../../releases/latest) and download the `*-x64-setup.exe` together with
   its `.sha256`. Releases up to v2.3.0 were packaged under the previous name,
   `SpektraLab-Windows-Markhhyu-<version>-x64-setup.exe`.
2. Check the file against the checksum before running it:

   ```powershell
   certutil -hashfile .\ClearRoll-<version>-x64-setup.exe SHA256
   ```

3. Run the installer after checking its source and checksum. It is **unsigned**, so Windows may show a SmartScreen warning. Setup installs Microsoft Edge WebView2 if needed.
4. Launch ClearRoll from the Start menu. For an existing ClearRoll installation, close the app and use the same install location. Older SpektraLab-branded builds may appear as separate installations. Your library and edits live in app data, not in the program folder. The Windows installer does not make ClearRoll the default app for RAW or TIFF.

The release download above is for Windows x64. Linux users can [build from source](#build-from-source); CI can build a `.deb` and an AppImage.

| | |
| --- | --- |
| OS | Windows 10 or 11, x64 |
| GPU | a driver with Vulkan 1.1; validated on NVIDIA, with Intel and AMD on the same path but less testing |
| WebView2 | installed by setup if it is missing |
| RAW | [the cameras LibRaw decodes](RAW-SUPPORT-20261029.md) |

Live editing and export run on the GPU; a 45 MP frame is too large for a CPU path, which is why
there is none.

### Display cache on disk

On Windows, ClearRoll stores rebuildable previews in `%LOCALAPPDATA%\app.clearroll.desktop\Frames-v1` by default.
In **Settings → Display cache on disk**, you can see the active folder, move future writes, clear previews or change the 16 GiB default limit. Set it to 0 to disable disk caching.
ClearRoll checks the active folder against the saved limit at startup, including after migration. Clearing previews leaves originals and edits intact.

### Subject and background masks

In **Settings → Packs → Check signed repository**, choose **BiRefNet Lite** (Recommended) and click **Install**. The optional Windows x64 download is about 93 MiB. You can also install the [model ZIP](https://github.com/Markhhyu/ClearRoll/releases/download/v4.0.0/ClearRoll-model-birefnet-lite-fp16-1.0.1-win-x64.zip) from disk. Keep the ZIP intact. BiRefNet Lite and ISNet can both stay installed. Enabling one disables the other. To switch back, open **Manage** on the ISNet card and choose **Enable this version**.

## Your first frame

1. **Open** a RAW or TIFF from the Library. A quick preview can appear while full RAW decoding and rendering finish.
2. **Choose the film**, and for a negative choose the paper. Portra 400 on Portra Endura is one starting point for a light, clean look.
3. **Place the exposure** with the latitude display at the top right: it shows how many stops above
   and below mid-grey the frame currently holds on that stock. Then set print exposure and balance
   in *Print*.
4. **Inspect at 100%** for grain and highlight edges. On the Export page, pick a file format and optionally apply an export preset or watermark.

Edits are never written into the RAW. A frame's settings live in the app's own store, keyed to the
file's path and reopened with it.

## What you can do

| Stage | In the app |
| --- | --- |
| **Develop** | 35 films on 9 papers: colour negative, colour reversal, four black-and-white films printed on Ilford Multigrade IV RC, and the Polaroid / Instax family. Push and pull in ⅓ stops, developer temperature, scan and viewing light. |
| **Print** | Kodak, Fujifilm and Ilford papers with print exposure, balance and tone controls, pre-flash, tone masking, an 11-pair 65³ Minilab LUT catalog, modeled Noritsu HS-1800 / Frontier SP-3000 scanners (`0%–100%`), and a 3D LUT of the finished print |
| **Retouch** | Non-destructive pre-film Object Removal: clone and healing brushes, **Fast Removal** (Big-LaMa) and **Smart Removal** (isolated SD 1.5 Inpaint worker) with eraser, stroke undo, `↻` seed regeneration, optional subject-edge protection, and automatic film bypass while painting |
| **Local work** | Subject and background masks from **BiRefNet Lite / ISNet** segmentation (preserving small and multi-person subjects with **on-canvas add/erase brush refinement**), plus linear-gradient, **rotatable radial**, luminance and colour range, brush and composite masks — up to 16 layers of exposure, contrast, highlights, shadows, saturation, temperature, tint, feather and invert |
| **Compose** | Fixed-ratio crop (`Original`, `1:1`, `3:2`, `4:3`, `16:9`, `5:4`, `7:5` + Portrait toggle right on the canvas toolbar; Enter commits, Esc cancels), auto level, before-and-after, half-frame pairs, instant print cards cropped to their real image window and rounded like the paper, 31 paper borders, a customisable handwritten foot, and a collage of the picked prints |
| **Library** | Folder tree, filters, loupe, review modes, ratings, flags, colour labels, virtual copies, snapshots, manual XMP metadata import/export and batch export |
| **Export & automation** | JPEG, 8/16-bit PNG and TIFF, WebP, AVIF, JPEG XL, OpenEXR and Cineon where supported, print-stock `.cube` export, and a local [native CLI and MCP server](desktop/AGENTS-CLI.md) |

## Films and papers

**Colour negative** — Kodak Portra 160 / 400 / 800 (push 1 and 2 included), Gold 200, Ektar 100,
UltraMax 400, Verita 200D and the four VISION3 cinema stocks; Fujifilm C200, Pro 160S, Pro 400H,
Pro 800Z, Reala Ace and X-TRA 400; CineStill 800T.

**Colour reversal** — Ektachrome 100, Kodachrome 64, Provia 100F, Velvia 100.

**Black and white** — Tri-X 400, T-Max 100, Neopan 100 Acros II and HP5 Plus 400, printed on Ilford
Multigrade IV RC with its grade table.

**Paper** — Kodak Portra, Supra and Ultra Endura, Endura Premier, Ektacolor Edge and the Vision 2383 /
2393 print films; Fujifilm Crystal Archive Type II.

The Polaroid 600, SX-70, i-Type and Spectra stocks and the Instax mini, SQUARE and WIDE stocks are
**estimates** built from published layer order, ISO, Dmax/Dmin and dye peaks, not manufacturer
sensitometry. Their profile metadata says so, and
[`engine/resources_product/NOTICE.md`](engine/resources_product/NOTICE.md) records what each one was
built from. [RAW formats and cameras](RAW-SUPPORT-20261029.md).

## What this build adds

| When you are… | What this build does |
| --- | --- |
| Placing exposure on 50D or E100 | The auto-exposure guard uses the selected stock's characteristic curve; E100 layer exposure is checked against daylight grey-wedge densities |
| Rendering lamps and signs on CineStill 800T | On supported Bayer RAWs, the renderer checks which sensor channels clipped before white balance when deciding where to reconstruct a light core |
| Inspecting texture at 100 % | VISION3 stocks carry individual grain calibrations; on 50D the spread of fine detail also follows Kodak's published red, green and blue MTF curves |
| Cutting a subject out | The mask comes from an **BiRefNet Lite / ISNet** segmentation model run on the cropped, rotated frame (keeping small/distant and multi-person subjects) with fine add/erase brush refinement, so trunks, rocks and sky are no longer caught by a colour test |
| Editing a shoot | Rate and flag photos, stack mask layers, and batch-export a selection; edits are stored separately from the RAW |
| Printing an instant photo | Real image windows, rounded paper, 31 borders and a handwritten foot, with the print band limited to its physical 7–10 lp/mm resolution |
| Removing objects without breaking film grain | Pre-film Fast (Big-LaMa) and Smart (isolated SD 1.5 Inpaint) brush removal runs before emulsion exposure so healed spots inherit real film color and grain; film effects bypass automatically while painting, and optional AI packs install in one click with Ed25519 + SHA-256 checks |
| Composing and shaping local light | Cropping locks to fixed aspect ratios (`Original` by default) with a ratio & Portrait bar on the canvas; radial masks rotate directly on the canvas with `Shift` 15° snap and a live angle readout |
| High-acutance & physical darkroom rendering | Dual-radius DIR + 2-step spatial Picard acutance, Callier Q-factor & warm/cool/selenium B&W silver spectra, an **11-pair** 65³ Minilab LUT catalog, camera SSF spectral adaptation (`sony_a7m4`, Canon, Nikon, Fuji, Leica, Panasonic, ARRI), Fujifilm 4th cyan-layer model, and optional Newson-Delon-Galerne Boolean random-disc grain |
| Choosing Noritsu or Frontier scanning | Phase 1 physical scanner models simulate Noritsu HS-1800 (narrowband LED separation & open shadows) or Fujifilm Frontier SP-3000 (Hyper-Tone latitude compression & grain-cored Hyper-Sharpness) with `0%–100%` intensity control, working-space invariant and B&W neutral |

Calibration uses published film data and synthetic targets. On daylight samples held out of the E100
fit, blue-layer density RMS error fell from 0.170 D to 0.041 D. A same-scene comparison against
physical film is still pending — see [what is measured](RELEASES.md) and
[differences from the macOS app](DIFFERENCES.md).

## Grain and halation, at 1:1

<p align="center"><img src="screenshots/natural_halation.webp" width="520" alt="CineStill 800T before-and-after comparison on a bright sky and dark concrete cross/parapet edge: red back-reflection halation spills across high-contrast boundaries"></p>

<p align="center"><i>Halation is a back-reflection through the base, not a bloom filter: it is tinted by the stock's own anti-halation layer, and CineStill's missing rem-jet is why it glows red.</i></p>

The grain is the same claim at 1:1 — [open `physically_accurate_grain.png`](screenshots/physically_accurate_grain.png)
(1248 × 1248, 3.0 MB, unresampled full-resolution Portra 400 on Portra Endura). Each stock's grain is
calibrated to its published diffuse RMS granularity, so red, green and blue grain are not the same size.

## How it works

```
RAW ──► scene-linear light ──► film: 81-band spectral exposure ──► dye densities
    ──► development (time, temperature, push/pull) ──► enlarger ──► RA-4 paper
    ──► print densitometry ──► scan / display ──► JPEG · TIFF · Cineon · .cube
```

Every stage is a Vulkan compute pass on the GPU, and the whole image is held to the Python
reference at a 3 × 10⁻⁵ bar by 22 whole-image parity cases. [ARCHITECTURE.md](ARCHITECTURE.md) is
the map; [WINDOWS-PORT.md](WINDOWS-PORT.md) records what the port had to change.

Earlier measurements on the development machine (RTX 5070 Ti, 32.95 MP RAW); performance varies with hardware and settings:

| | |
| --- | --- |
| First live frame | ~180 ms |
| Open to a visible frame | ~0.45 s (half decode first, then the full one) |
| 16-bit TIFF export | 217 ms |
| Batch of three 32.95 MP TIFFs | 18.1 s → 5.8 s (3.1×) with the render pool |

## Roadmap

The [engineering roadmap](docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md) records completed work alongside experiments. Use the [verification checklist](docs/VERIFY-CHECKLIST.md) to reproduce a specific result. A successful HDR readback test does not establish the brightness or colour accuracy of a physical monitor. The [negative inversion study](docs/superpowers/specs/2026-12-12-wp-3j-negative-inversion.md) is an offline experiment.

## Build from source

The engine is C++20 + Vulkan; the desktop app is Tauri 2, React 19 and a Rust shell. Python is not
a runtime dependency.

```powershell
# engine (Windows): MinGW GCC, CMake >= 3.20, Vulkan SDK, LibRaw built from source
$build = Join-Path (Get-Location) 'build/windows'
& .\engine\build-windows.ps1 -BuildDirectory $build
```

```bash
# desktop shell and installer
cd desktop && npm ci
npm run dev          # tauri dev
npm run package:win  # NSIS installer with a matching .sha256
```

On Windows, the debug app can launch the CMake host from `build/windows/engine/host/`
with resources from `build/windows/engine/resources/`. `CLEARROLL_HOST_DIR`
still selects an explicitly staged host.

Details: [engine/WINDOWS.md](engine/WINDOWS.md) for the host and its dependencies,
[engine/LINUX_WINDOWS.md](engine/LINUX_WINDOWS.md) for the Linux and cross build,
[desktop/docs/WINDOWS-INSTALLER.md](desktop/docs/WINDOWS-INSTALLER.md) for packaging.
`npm run check` runs type checking, lint, architecture checks and unit tests. `npm run test:e2e` runs the browser regressions. The engine's CTest and parity harnesses live under `engine/tests/`.

## Known limits

- **Colour latitude is narrower than tone.** Below about −3.5 EV the print renders as a dark grey;
  the usable colour window is about 4.2–4.4 stops while the tonal window is ~5.7 stops. The local
  panel says so rather than pretending to recover colour the emulsion did not record.
- **Instant film & Phase 1 lab scanners are modelled.** Polaroid/Instax profiles are estimated from published parameters; the Noritsu HS-1800 and Frontier SP-3000 scanner backends are Phase 1 physical models rather than measured commercial machine LUTs, and are labelled `(modeled)` in the UI.
- **No physical-film comparison yet.** Calibration is measured against datasheets, published
  measurements and synthetic targets. A same-scene comparison with developed film is the next step,
  and until it exists no claim here rests on it.
- **The installer is unsigned.** There is no code-signing certificate, so SmartScreen warns; the
  SHA-256 file is the only integrity check.
- **Windows and Linux only.** The macOS application lives upstream; this repository ships the
  desktop app for the other two platforms.

## Credits and origins

This is a derivative work, and saying so is part of the licence. Every contribution below can be
traced to a file in this repository; the long form is in [CITATION.cff](CITATION.cff),
[engine/resources_product/NOTICE.md](engine/resources_product/NOTICE.md),
[engine/third_party/README.md](engine/third_party/README.md) and [license/](license/).

### The lineage

- **[spektrafilm](https://github.com/andreavolpato/spektrafilm)** — Andrea Volpato (KTH Royal
  Institute of Technology). The spectral film and print model, the RA-4 print chain and the measured
  profiles: everything about *how film responds to light* here is that project's contribution.
  Code GPL-3.0-or-later; profiles and LUTs CC BY-SA 4.0. **If you are citing the science, cite
  spektrafilm, not this app.**
- **[SpektraLab](https://github.com/JamesQiu2005/SpektraLab)** — Hanze Qiu. The macOS application and
  the C++/Metal engine this work started from (tag `9ceca33`, v1.3.4-beta.3). The Metal node graph,
  the parameter surface, the panel layout and the C ABI descend from it, as do the black-and-white
  profiles Hanze Qiu contributed. Code GPL-3.0-or-later.
- **This repository** — the Vulkan port, the Tauri/React desktop shell, the Windows/Linux host, the
  RAW pipeline work and the features in [what this build adds](#what-this-build-adds).

### Profiles and measured data

| Data | Built from | Licence |
| --- | --- | --- |
| 28 film and paper profiles (20 films, 8 papers) in `engine/resources/` | spektrafilm's measured set | CC BY-SA 4.0, array data untouched |
| Tri-X 400, T-Max 100 | Kodak publications F-4017 (2016) and F-4016 (2018), curves digitised from the PDFs | CC BY-SA 4.0 |
| Neopan 100 Acros II | FUJIFILM data sheet AF3-0258E | CC BY-SA 4.0 |
| HP5 Plus 400, Multigrade IV RC | HARMAN technical information (2018, 2019), raster charts traced at 600 dpi | CC BY-SA 4.0 |
| Pro 160S, Pro 800Z, Reala Ace | Fujifilm AF3-207U (2005) and 013Ai158A (1996), curves extracted by [Negs](https://github.com/noahhaasis/negs), profiles built with the public agx-emulsion / spektrafilm method | CC BY-SA 4.0 |
| Polaroid 600 / SX-70 / i-Type / Spectra, Instax mini / SQUARE / WIDE | Modelled from published layer order, ISO, Dmax/Dmin, dye peaks and Land's US 3,415,644 — **estimated, not measured** | CC BY-SA 4.0 |
| Grain clump statistics for some stocks | [BlueNeg](https://huggingface.co/datasets/ttgroup/blueneg-release) (ICCV 2025, Tien-Tsin Wong's group): statistics only, no DNGs redistributed | custom academic licence — attribution and the paper citation are required |

The measured arrays in the 28 upstream profiles are unchanged. What this repository adds lives in
each profile's `info` block (ISO, grain structure, reciprocity), and the product's own profiles live
in `engine/resources_product/` so the two sets stay distinguishable.

### Standards and papers

- **ISO 6** anchors the log-exposure axis on the four black-and-white profiles; **ISO 6846** is the
  criterion the latitude readout uses for paper tone range.
- **Kodak Cineon** log encoding (685 / 95 / 300 codes per decade, negative gamma 0.6) is the DI path.
- **Hanatos 2025** spectral upsampling builds the RGB-to-spectrum table; the CIE 1931 observer,
  CAT02 adaptation and the Mallett basis come from the published colour-science data.

### Neighbours we read

For kernels and approach the port read — without copying code — [darktable](https://github.com/darktable-org/darktable)'s
spektrafilm port, [vkdt](https://github.com/hanatos/vkdt)'s `filmsim` and [Ansel](https://ansel.photos)
crystal grain. Two camera matrices follow the data in
[RawSpeed](https://github.com/darktable-org/rawspeed)'s `cameras.xml`.

### Bundled software

| Component | Licence |
| --- | --- |
| Tauri 2, React 19, Radix UI, zustand, d3-zoom, i18next, Vite | MIT / Apache-2.0; d3 ISC |
| LibRaw 0.22.3, with a tracked ARW 6 overlay | LGPL-2.1 (chosen from LGPL-2.1 / CDDL-1.0) |
| Vulkan-Headers 1.4.363.0, volk 1.4.350 | Apache-2.0 / MIT; MIT |
| libheif 1.23.7, libde265 1.1.3 | LGPL-3.0 |
| OpenEXR 3.5.5, Imath 3.2.3 | BSD-3-Clause |
| LittleCMS 2.20 | MIT |
| Lensfun XML calibration database (parsed natively in C++20; no Lensfun or GLib runtime linked) | CC BY-SA 3.0 |
| ONNX Runtime 1.24.4 / DirectML 1.15.4 (CPU provider built in; Windows DirectML runtime & GPU delegates delivered on demand via signed L1 model packs) | MIT / Microsoft DirectML redistribution terms |
| On-demand signed L1 model packs: BiRefNet Lite FP16 (recommended) and ISNet FP16 (legacy) for subject masks, Big-LaMa FP16 (fast object removal), Smart Object Removal (SD 1.5 Inpaint Q8 + Vulkan runner) | MIT / Apache-2.0 / upstream model & runtime licences (installed on demand from Settings) |
| stb_image, stb_image_write, stb_truetype | public domain or MIT |
| Patrick Hand, Ma Shan Zheng, Liberation Sans, DejaVu Sans Mono | SIL OFL 1.1; SIL OFL 1.1; SIL OFL 1.1; Bitstream Vera |
| WebView2 loader | Microsoft WebView2 terms |

`license/` holds the GPL text, the CC BY-SA text for the profiles and LUTs, and the runtime notice
bundle audited for the Windows installer. The codec and lens-correction licences bundled with the host
— libheif, libde265, OpenEXR, Imath, Little CMS, zlib-ng, the Lensfun XML database and ported
C++20 algorithms — are verbatim in [license/third-party/](license/third-party/README.txt)
and ship in the installer's `host/licenses/`. That bundle predates the current npm and Cargo
locks, so it is a snapshot rather than a statement about this release; bringing the shipped notices
up to the current dependencies is tracked in [license/](license/), not claimed here.

## License

The code is **GPL-3.0-or-later** — see [license/LICENSE](license/LICENSE). Film and paper profiles,
the print LUTs and the data derived from them are **CC BY-SA 4.0** — see
[license/SPEKTRAFILM_LICENSE.txt](license/SPEKTRAFILM_LICENSE.txt). Kodak, Portra, Ektar, Tri-X,
Fujifilm, Ilford, Polaroid and Instax are trademarks of their owners; the names here identify the
published data a profile was built from, not an endorsement.

## Feedback

Bugs and feature requests: [open an issue](../../issues). For a rendering problem, include the app
version, GPU, input format, film stock and settings so someone else can reproduce the frame.

## Community

Scan with WeChat to join the photography group or with Douyin to follow my work. Click either image to enlarge it.

| WeChat group · 独爱小清新 | Douyin · 小新呀我是 |
| :---: | :---: |
| [<img src="screenshots/wechat-group-qr.png" width="240" alt="Scan with WeChat to join 独爱小清新">](screenshots/wechat-group-qr.png) | [<img src="screenshots/douyin-qr.jpg" width="240" alt="Scan with Douyin to follow 小新呀我是, ID 2122801514">](screenshots/douyin-qr.jpg) |
| Valid before Dec 21, 2026 | Douyin ID `2122801514` |

If the group code has expired, leave a comment on [Issue #2](https://github.com/Markhhyu/ClearRoll/issues/2) for a new one.
