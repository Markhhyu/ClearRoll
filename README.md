# SpektraLab Windows

[简体中文](README.zh-CN.md) · [Download for Windows x64](https://github.com/Markhhyu/SpektraLab-Windows/releases/latest) · [Release notes](RELEASES.md) · [How it is built](ARCHITECTURE.md)

Develop a camera RAW as a film exposure, then decide how to print it. Switch the film, push the development, change the paper, mask the subject, and carry the same settings through a batch of photographs.

[Markhhyu](https://github.com/Markhhyu) independently maintains this Windows edition. It began with [SpektraLab for Windows v1.3.4-beta.3](https://github.com/JamesQiu2005/SpektraLab/releases/tag/spektralab-windows-v1.3.4-beta.3). This repository has its own releases, with ongoing work on film response, RAW highlights and the Windows editing workflow.

## What you can do

| Stage | In this app |
| --- | --- |
| **Develop** | 35 films on 9 papers: colour negative and reversal, four black-and-white films printed on Ilford Multigrade IV RC, and the Polaroid / Instax family. Each stock carries its own characteristic curves, grain, halation and film edge. |
| **Print** | Kodak, Fujifilm and Ilford papers with print exposure, balance and tone controls, and a 3D LUT of the finished print. |
| **Local work** | Subject and background masks from an ISNet segmentation model, plus linear-gradient and radial masks — up to 16 layers of exposure, contrast, highlights, shadows, saturation, temperature, tint, feather and invert. |
| **Compose** | A crop you can finish (Enter commits, Esc cancels), auto level, before-and-after, half-frame pairs, instant print cards cropped to their real image window, rounded like the physical paper (PNG keeps the transparent cut-out; JPEG/TIFF export square) and limited to the print's 7–10 lp/mm resolution band, with 31 paper borders and a customizable handwritten foot (date, film, shutter, aperture, ISO, Chinese or your own template), and a collage of the picked prints. |
| **Library** | Import, rate, flag, label, sort by capture time, rename, browse the filmstrip, and batch-export through up to four render hosts. |
| **Export** | JPEG and PNG at 8 bits, TIFF at 8 or 16 bits with optional deflate, Cineon DI, and a `.cube` LUT of the print stock. |

Edits never touch your RAW files: they are kept in the app's own store, keyed to the file's path, and reopen with the photograph.

## Install and develop your first photo

1. Open the [latest Windows release](https://github.com/Markhhyu/SpektraLab-Windows/releases/latest) and download `SpektraLab-Windows-Markhhyu-<version>-x64-setup.exe`. The adjacent `.sha256` file contains its SHA-256 checksum.
2. Run the installer on Windows 10 or 11 x64 with a Vulkan 1.1-capable graphics driver. Setup can download Microsoft Edge WebView2 if needed. The installer is unsigned.
3. Open a RAW from the library and select a film stock. For a negative, pick a paper and adjust exposure. Inspect grain and highlight edges at 100%, then export a JPEG or a 16-bit TIFF. [Supported RAW formats and cameras](RAW-SUPPORT-20261029.md)

The installer carries the ONNX Runtime and the ISNet model the subject masks use. If either is missing, subject masking falls back to the colour-based matte; nothing else changes.

## Film and print stocks

**Colour negative**: Kodak Portra 160 / 400 / 800 (push 1 and push 2 included), Gold 200, Ektar 100, UltraMax 400, Verita 200D and the four VISION3 cinema stocks; Fujifilm C200, Pro 160S, Pro 400H, Pro 800Z, Reala Ace and X-TRA 400; CineStill 800T.

**Colour reversal**: Ektachrome 100, Kodachrome 64, Provia 100F and Velvia 100.

**Black and white**: Tri-X 400, T-Max 100, Neopan 100 Acros II and HP5 Plus 400, printed on Ilford Multigrade IV RC.

**Paper**: Kodak Portra, Supra and Ultra Endura, Endura Premier, Ektacolor Edge and the Vision 2383 / 2393 print films; Fujifilm Crystal Archive Type II.

The Polaroid 600, SX-70, i-Type and Spectra stocks and the Instax mini, SQUARE and WIDE stocks are **estimates** built from published layer order, ISO, Dmax/Dmin and dye peaks — not manufacturer sensitometry.

## What this edition changes

| When working on a photograph | What the Windows edition does |
| --- | --- |
| Placing exposure on 50D or E100 | The auto-exposure guard uses the selected stock’s characteristic curve. E100 layer exposure is checked against daylight grey-wedge densities. |
| Rendering lamps and signs on CineStill 800T | On supported Bayer RAWs, the renderer checks which sensor channels clipped before white balance when deciding where to reconstruct a light core. |
| Inspecting texture at 100% | VISION3 stocks have individual grain calibrations. On 50D, the spread of fine detail also follows Kodak’s published red, green and blue MTF curves. |
| Cutting a subject out | The mask comes from a segmentation model run on the cropped, rotated frame, so trunks, rocks and sky are no longer caught by a colour test. |
| Editing a shoot | Rate and flag photos in the library, apply mask layers, and batch-export a selection. Edits are stored separately from the original RAW. |

Calibration uses published film data and synthetic targets. For example, on daylight samples held out of the E100 fit, blue-layer density RMS error fell from 0.170 D to 0.041 D. A same-scene comparison with physical film is still pending. [Measurements and test conditions](RELEASES.md) · [Differences from upstream](DIFFERENCES.md)

## Build and contribute

The desktop app uses Tauri and React with a C++20/Vulkan render host. See the [Windows engine build guide](engine/WINDOWS.md) for the host and the [installer build guide](desktop/docs/WINDOWS-INSTALLER.md) for packaging. The [release guide](RELEASES.md) covers versioning and publishing.

For Windows bugs and feature requests, [open an issue here](https://github.com/Markhhyu/SpektraLab-Windows/issues). For a rendering issue, include the app version, GPU, input format, film stock and settings so someone else can reproduce the frame.

## Origins and licenses

- The desktop film and print simulator comes from [JamesQiu2005/SpektraLab](https://github.com/JamesQiu2005/SpektraLab). The code is licensed under [GPL-3.0-or-later](license/LICENSE).
- Andrea Volpato’s [spektrafilm](https://github.com/andreavolpato/spektrafilm) supplies the photographic process model and film/paper profiles. Its profiles, LUTs and direct derivatives are licensed under [CC BY-SA 4.0](license/SPEKTRAFILM_LICENSE.txt). Hanze Qiu contributed the black-and-white profiles.
- The subject-mask model is ISNet, run through ONNX Runtime; the handwriting face is Patrick Hand under the SIL OFL.
- Bundled Windows libraries have their own [third-party notices](license/windows-runtime-notices.json).
