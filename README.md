<h1 align="center">ClearRoll</h1>

<p align="center">
  <strong>A free, open-source film simulator for RAW and TIFF photos.</strong><br>
  Try different films on the same photo, compare papers side by side and export your favorite print.
</p>

<p align="center">
  <a href="https://github.com/Markhhyu/ClearRoll/releases/latest"><strong>Download for Windows</strong></a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="#your-first-print-with-50d">Quick start</a> ·
  <a href="#community">Community</a> ·
  <a href="docs/README.md">Docs</a>
</p>

<p align="center">
  <a href="screenshots/Screenshot_English.webp"><img src="screenshots/Screenshot_English.webp" width="800" alt="ClearRoll 3.2 editor showing a RAW photo with Kodak Portra 400 and Portra Endura paper"></a><br>
  <a href="screenshots/physically_accurate_grain.png">Portra 400 grain at 100%</a> ·
  <a href="screenshots/natural_halation.webp">CineStill 800T halation comparison</a>
</p>

## Install on Windows

You need **64-bit Windows 10 or 11** and a GPU driver that supports **Vulkan 1.1**. For Linux, see the [source build guide](engine/LINUX_WINDOWS.md).

In the [latest release](https://github.com/Markhhyu/ClearRoll/releases/latest), open **Assets** and download the files ending in `x64-setup.exe` and `x64-setup.exe.sha256`. Verify the installer before running it. Windows may show a SmartScreen warning because the installer is unsigned.

<details>
<summary>How to check the download</summary>

Open PowerShell in the download folder. Replace the example filename with the one you downloaded.

```powershell
Get-FileHash .\ClearRoll-4.0.0-x64-setup.exe -Algorithm SHA256
```

Compare the full hash with the one in the `.sha256` file. If they differ, discard the installer.

</details>

## Your first print with 50D

I like the colors of Kodak Vision3 50D. Try it on a daylight portrait and compare two print films.

1. **Open a photo.** Import a [supported RAW](RAW-SUPPORT-20261029.md) or TIFF into the library. Double-click it to edit.
2. **Choose your film.** Search for **50D** on the left. Select **Kodak Vision3 50D** and keep **Kodak Vision 2383** as print A.
3. **Compare colors.** Click **Compare films on this photo… → Compare papers · lock film**. Select **Kodak Vision Premier 2393** for B. Compare skin tones and shadows. Click **Apply B** to use 2393 or **Cancel** to keep 2383.
4. **Export.** Zoom to 100% to check grain. Choose JPEG for sharing or 16-bit TIFF for further editing. To export a batch, select several photos in the library.

Photos and edits stay on your computer. ClearRoll saves edits separately, so you can make virtual copies without duplicating the original.

In **Library → Creative projects**, plan a shoot, then choose a shot during import or link a selection. Open a project to see virtual copies, snapshots and exports. Search by an exported filename to find the original, or click an export to reveal it in its folder. **Post drafts** lets you sequence exports and draft captions for Xiaohongshu, Douyin, WeChat Official Accounts, Instagram and Zhihu. Drafts stay local. Check campaigns and music in the destination app.

## Common questions

<details>
<summary>Which films and papers can I try?</summary>

ClearRoll simulates how film and paper respond to light. Choose from 35 film options (including push variants) and 9 papers and print films. Try Tri-X 400 for black and white or Velvia 100 for color slides. Polaroid and Instax profiles are estimates.

[Film and paper list](docs/CREDITS.md#catalog) · [Profile sources](engine/resources_product/NOTICE.md)

</details>

<details>
<summary>What changes when I switch looks?</summary>

Switching between regular films keeps your adjustments. Applying, changing or leaving a **Curated Film Look** resets film, print, scan and global color settings. Crop, masks, object removal and RAW decoding settings stay in place. Save a snapshot first if you want to return to your adjustments.

</details>

<details>
<summary>How do I mask a subject or remove an object?</summary>

On Windows, open **Settings → Packs → Check signed repository**. Install **BiRefNet Lite** for subject and background masks. Only one segmentation model can be active at a time. For object removal, choose **Fast removal** or **Smart removal**.

You can also [download BiRefNet Lite](https://github.com/Markhhyu/ClearRoll/releases/download/v4.0.0/ClearRoll-model-birefnet-lite-fp16-1.0.1-win-x64.zip) and choose **Install or update from ZIP…** without unpacking it. [Pack guide](desktop/docs/PACKS.md)

</details>

<details>
<summary>Can I work offline?</summary>

Yes. Download any optional models you need first. Windows checks GitHub for updates at startup. Turn this off in **Settings → General → ClearRoll updates**. [Privacy and updates](SECURITY.md)

</details>

## Community

Scan with WeChat to join the photography group or with Douyin to follow my work. Click either image to enlarge it.

| WeChat group · 独爱小清新 | Douyin · 小新呀我是 |
| :---: | :---: |
| [<img src="screenshots/wechat-group-qr.png" width="240" alt="Scan with WeChat to join 独爱小清新">](screenshots/wechat-group-qr.png) | [<img src="screenshots/douyin-qr.jpg" width="240" alt="Scan with Douyin to follow 小新呀我是, ID 2122801514">](screenshots/douyin-qr.jpg) |
| Valid before Dec 21, 2026 | Douyin ID `2122801514` |

If the group code has expired, leave a comment on [Issue #2](https://github.com/Markhhyu/ClearRoll/issues/2) for a new one.

[Report a problem or suggest a feature](https://github.com/Markhhyu/ClearRoll/issues). For rendering issues, include your ClearRoll version, GPU, file format, film and settings.

## Build from source

Build the host for [Windows](engine/WINDOWS.md) or [Linux](engine/LINUX_WINDOWS.md). With Rust and Node.js installed, run `npm ci` and then `npm run dev` in `desktop/`.

[Contributing](CONTRIBUTING.md) · [Packaging](desktop/docs/WINDOWS-INSTALLER.md) · [CLI and MCP](desktop/AGENTS-CLI.md) · [Roadmap](docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md) · [Release notes](RELEASES.md)

## Credits and license

ClearRoll builds on Hanze Qiu’s [SpektraLab](https://github.com/JamesQiu2005/SpektraLab). The spectral film and print model and original measured profiles come from Andrea Volpato’s [spektrafilm](https://github.com/andreavolpato/spektrafilm).

[Code · GPL-3.0-or-later](license/LICENSE) · [Profiles and print LUTs · CC BY-SA 4.0](license/SPEKTRAFILM_LICENSE.txt) · [Full credits and licenses](docs/CREDITS.md#credits)
