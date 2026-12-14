# ClearRoll · 胶片、相纸与致谢 / Films, papers and credits

[中文首页](../README.zh-CN.md) · [English README](../README.md) · [来源与致谢](#来源与致谢) · [Credits](#credits)

## Catalog

内置的 35 种胶片选项包括两种 Portra 800 增感版本。9 种冲印材料包含 7 种相纸和 2 种电影印片。
拍立得和 Instax 的感光特性依据公开资料估算。完整名称见[内置清单](../assets/FilmStocks/StockCatalog.json)。

The 35 film options include two pushed versions of Portra 800. The 9 print materials include 7 papers and 2 motion picture print films.
Polaroid and Instax profiles are estimates based on published data. See the [built-in catalog](../assets/FilmStocks/StockCatalog.json) for exact names.

| 类别 / Type | 胶片与冲印材料 / Stocks |
| --- | --- |
| 彩色负片 / Color negative | Kodak Portra 160, 400, 800, 800 (Push 1), 800 (Push 2), Gold 200, Ektar 100, Ultramax 400, Verita 200D |
| 彩色负片 / Color negative | Fujifilm C200, Pro 160S, Pro 400H, Pro 800Z, Reala Ace, X-Tra 400 |
| 电影负片与 CineStill / Cinema and CineStill | Kodak Vision3 50D, 200T, 250D, 500T · CineStill 800T |
| 反转片 / Slide | Kodak Ektachrome 100, Kodachrome 64 · Fujifilm Provia 100F, Velvia 100 |
| 黑白片 / Black and white | Kodak Tri-X 400, T-Max 100 · Fujifilm Neopan 100 Acros II · Ilford HP5 Plus 400 |
| 即时成像 / Instant | Polaroid 600, SX-70, i-Type, Spectra · Fujifilm Instax mini, SQUARE, WIDE |
| 彩色相纸 / Color paper | Kodak Professional Portra Endura, Supra Endura, Ultra Endura, Endura Premier, Ektacolor Edge · Fujifilm Crystal Archive Type II |
| 黑白相纸 / Black-and-white paper | Ilford Multigrade IV RC |
| 电影印片 / Print film | Kodak Vision 2383, Vision Premier 2393 |

[数据来源 / Profile sources](../engine/resources_product/NOTICE.md) · [数据变更 / Profile changes](../assets/Licenses/Profiles-and-LUTs-CHANGELOG.txt) · [引用 / Citation](../CITATION.cff) · [第三方组件 / Third-party software](../engine/third_party/README.md)

## 来源与致谢

- Andrea Volpato（KTH）的 [spektrafilm](https://github.com/andreavolpato/spektrafilm) 提供胶片与相纸光谱模型、RA-4 冲印流程及原始实测数据。引用这些研究时，请引用 spektrafilm。
- Hanze Qiu 的 [SpektraLab](https://github.com/JamesQiu2005/SpektraLab)（v1.3.4-beta.3，`9ceca33`）是 ClearRoll 的起点。C++/Metal 引擎、节点图、参数、面板布局、C ABI 和黑白胶片配置均来自这个项目。
- ClearRoll 在此基础上开发了 Vulkan 移植、Windows 和 Linux 宿主、Tauri/React 桌面应用与 RAW 处理流程。三个项目的代码均采用 GPL-3.0-or-later。

### 配置与实测数据

| 数据 | 来源 | 许可 |
| --- | --- | --- |
| `engine/resources/` 里 28 份胶片与相纸 profile（20 片、8 纸） | spektrafilm 的实测数据集 | CC BY-SA 4.0，实测数组未改 |
| Tri-X 400、T-Max 100 | 柯达 F-4017（2016）、F-4016（2018），曲线从 PDF 矢量路径提取 | CC BY-SA 4.0 |
| Neopan 100 Acros II | 富士数据表 AF3-0258E | CC BY-SA 4.0 |
| HP5 Plus 400、Multigrade IV RC | HARMAN 技术资料（2018、2019），按 600 dpi 描图 | CC BY-SA 4.0 |
| Pro 160S、Pro 800Z、Reala Ace | 富士 AF3-207U（2005）与 013Ai158A（1996），曲线由 [Negs](https://github.com/noahhaasis/negs) 提取，用公开的 agx-emulsion / spektrafilm 方法建 profile | CC BY-SA 4.0 |
| Polaroid 600 / SX-70 / i-Type / Spectra、Instax mini / SQUARE / WIDE | 按公开层结构、ISO、Dmax/Dmin、染料峰位与 Land 的 US 3,415,644 建模——**估算** | CC BY-SA 4.0 |
| 部分片种的颗粒团簇统计 | [BlueNeg](https://huggingface.co/datasets/ttgroup/blueneg-release)（ICCV 2025），Copyrighted by Tien-Tsin Wong。仅使用[颗粒统计量](../engine/tests/GRAIN-COLOR-P1A.md)，不重分发 DNG | 自定义学术许可——必须署名并引用论文 |

28 份上游 profile 的实测数组没有改动。本仓库新增的内容都在每份 profile 的 `info` 块里
（ISO、颗粒结构、互易律），产品自己的 profile 放在 `engine/resources_product/`，两组数据保持可区分。

### 标准与论文

- **ISO 6** 给四款黑白片定 log 曝光轴的锚点。**ISO 6846** 是纬度显示判断相纸影调范围的依据。
- **Kodak Cineon** 对数编码（685 / 95 / 300 codes per decade、负片 gamma 0.6）是 DI 路径。
- **Hanatos 2025** 的光谱上采样用于构建 RGB→光谱表。CIE 1931 观察者、CAT02 色适应与 Mallett
  基来自公开的色度学数据。

### 算法参考

实现计算内核时参考了[darktable](https://github.com/darktable-org/darktable) 的
spektrafilm 移植、[vkdt](https://github.com/hanatos/vkdt) 的 `filmsim` 与
[Ansel](https://ansel.photos) 的 crystal grain，未复制这些项目的代码。两款相机的矩阵来自
[RawSpeed](https://github.com/darktable-org/rawspeed) `cameras.xml` 里的数据。

### 随包软件

| 组件 | 许可 |
| --- | --- |
| Tauri 2、React 19、Radix UI、zustand、d3-zoom、i18next、Vite | MIT / Apache-2.0。d3 为 ISC |
| LibRaw 0.22.3，附本仓库跟踪的 ARW 6 overlay | LGPL-2.1（LGPL-2.1 / CDDL-1.0 中选前者） |
| Vulkan-Headers 1.4.363.0、volk 1.4.350 | Apache-2.0 / MIT、MIT |
| libheif 1.23.7、libde265 1.1.3 | LGPL-3.0 |
| OpenEXR 3.5.5、Imath 3.2.3 | BSD-3-Clause |
| LittleCMS 2.20 | MIT |
| Lensfun 镜头标定 XML 数据库（原生 C++20 直接解析，不再链接外部 Lensfun / GLib 运行库） | CC BY-SA 3.0 |
| ONNX Runtime 1.24.4 / DirectML 1.15.4（内置 CPU 提供程序。默认精简 Windows 安装包按需通过 L1 模型包下发 DirectML 运行库） | MIT / Microsoft DirectML 再分发条款 |
| 按需签名 L1 模型包：BiRefNet Lite FP16（推荐）和 ISNet FP16（旧版备选）用于主体分割、Big-LaMa FP16（快速消除）、Smart Object Removal（SD 1.5 Inpaint Q8 + Vulkan 推理器） | MIT / Apache-2.0 / 对应上游模型与推理器许可（设置内按需安装） |
| stb_image、stb_image_write、stb_truetype | public domain 或 MIT |
| Patrick Hand、马善政毛笔体、Liberation Sans、DejaVu Sans Mono | SIL OFL 1.1、SIL OFL 1.1、SIL OFL 1.1、Bitstream Vera |
| WebView2 loader | Microsoft WebView2 条款 |

[许可目录](../license/) 收录 GPL 和 CC BY-SA 全文。[第三方许可](../license/third-party/README.txt)随 Windows 安装包放在 `host/licenses/`，涵盖 libheif、libde265、OpenEXR、Imath、Little CMS、zlib-ng、Lensfun XML 数据库与移植的 C++20 算法。这份清单早于目前的 npm 与 Cargo 锁文件，部分依赖可能已有变化。

### 许可

代码是 **GPL-3.0-or-later**——见 [license/LICENSE](../license/LICENSE)。胶片与相纸 profile、
放相 LUT 及其衍生数据是 **CC BY-SA 4.0**——见 [license/SPEKTRAFILM_LICENSE.txt](../license/SPEKTRAFILM_LICENSE.txt)。
柯达、Portra、Ektar、Tri-X、富士、依尔福、Polaroid、Instax 是各自所有者的商标。这里的名字
只说明某份 profile 是按哪份公开数据建的，不代表任何背书。

## Credits

- Andrea Volpato (KTH) created [spektrafilm](https://github.com/andreavolpato/spektrafilm). Its contributions include the spectral film and paper models, the RA-4 print process and the original measured profiles. Please cite spektrafilm for that research.
- Hanze Qiu’s [SpektraLab](https://github.com/JamesQiu2005/SpektraLab) (v1.3.4-beta.3, `9ceca33`) is the basis for ClearRoll’s C++ engine, node graph, parameters, panel layout and C ABI. Qiu also contributed the black-and-white profiles.
- ClearRoll adds the Vulkan port, Windows and Linux hosts, the Tauri/React desktop app and RAW pipeline work. All three projects use GPL-3.0-or-later for code.

### Profiles and measured data

| Data | Built from | Licence |
| --- | --- | --- |
| 28 film and paper profiles (20 films, 8 papers) in `engine/resources/` | spektrafilm's measured set | CC BY-SA 4.0, array data untouched |
| Tri-X 400, T-Max 100 | Kodak publications F-4017 (2016) and F-4016 (2018), curves digitised from the PDFs | CC BY-SA 4.0 |
| Neopan 100 Acros II | FUJIFILM data sheet AF3-0258E | CC BY-SA 4.0 |
| HP5 Plus 400, Multigrade IV RC | HARMAN technical information (2018, 2019), raster charts traced at 600 dpi | CC BY-SA 4.0 |
| Pro 160S, Pro 800Z, Reala Ace | Fujifilm AF3-207U (2005) and 013Ai158A (1996), curves extracted by [Negs](https://github.com/noahhaasis/negs), profiles built with the public agx-emulsion / spektrafilm method | CC BY-SA 4.0 |
| Polaroid 600 / SX-70 / i-Type / Spectra, Instax mini / SQUARE / WIDE | Modelled from published layer order, ISO, Dmax/Dmin, dye peaks and Land's US 3,415,644 — **estimated** | CC BY-SA 4.0 |
| Grain clump statistics for some stocks | [BlueNeg](https://huggingface.co/datasets/ttgroup/blueneg-release) (ICCV 2025), Copyrighted by Tien-Tsin Wong. Only [grain statistics](../engine/tests/GRAIN-COLOR-P1A.md) are used. No DNGs are redistributed. | custom academic licence — attribution and the paper citation are required |

The measured arrays in the 28 upstream profiles are unchanged. What this repository adds lives in
each profile's `info` block (ISO, grain structure, reciprocity), and the product's own profiles live
in `engine/resources_product/` so the two sets stay distinguishable.

### Standards and papers

- **ISO 6** anchors the log-exposure axis on the four black-and-white profiles. **ISO 6846** is the
  criterion the latitude readout uses for paper tone range.
- **Kodak Cineon** log encoding (685 / 95 / 300 codes per decade, negative gamma 0.6) is the DI path.
- **Hanatos 2025** spectral upsampling builds the RGB-to-spectrum table. The CIE 1931 observer,
  CAT02 adaptation and the Mallett basis come from the published colour-science data.

### Implementation references

The kernel authors consulted [darktable](https://github.com/darktable-org/darktable)'s
spektrafilm port, [vkdt](https://github.com/hanatos/vkdt)'s `filmsim` and [Ansel](https://ansel.photos)
crystal grain. No code was copied from these projects. Two camera matrices use data from
[RawSpeed](https://github.com/darktable-org/rawspeed)'s `cameras.xml`.

### Bundled software

| Component | Licence |
| --- | --- |
| Tauri 2, React 19, Radix UI, zustand, d3-zoom, i18next, Vite | MIT / Apache-2.0, d3 ISC |
| LibRaw 0.22.3, with a tracked ARW 6 overlay | LGPL-2.1 (chosen from LGPL-2.1 / CDDL-1.0) |
| Vulkan-Headers 1.4.363.0, volk 1.4.350 | Apache-2.0 / MIT, MIT |
| libheif 1.23.7, libde265 1.1.3 | LGPL-3.0 |
| OpenEXR 3.5.5, Imath 3.2.3 | BSD-3-Clause |
| LittleCMS 2.20 | MIT |
| Lensfun XML calibration database (parsed natively in C++20; no Lensfun or GLib runtime linked) | CC BY-SA 3.0 |
| ONNX Runtime 1.24.4 / DirectML 1.15.4 (CPU provider built in, Windows DirectML runtime & GPU delegates delivered on demand via signed L1 model packs) | MIT / Microsoft DirectML redistribution terms |
| On-demand signed L1 model packs: BiRefNet Lite FP16 (recommended) and ISNet FP16 (legacy) for subject masks, Big-LaMa FP16 (fast object removal), Smart Object Removal (SD 1.5 Inpaint Q8 + Vulkan runner) | MIT / Apache-2.0 / upstream model & runtime licences (installed on demand from Settings) |
| stb_image, stb_image_write, stb_truetype | public domain or MIT |
| Patrick Hand, Ma Shan Zheng, Liberation Sans, DejaVu Sans Mono | SIL OFL 1.1, SIL OFL 1.1, SIL OFL 1.1, Bitstream Vera |
| WebView2 loader | Microsoft WebView2 terms |

The [license directory](../license/) contains the GPL and CC BY-SA texts. The Windows installer ships the [third-party notices](../license/third-party/README.txt) in `host/licenses/` for libheif, libde265, OpenEXR, Imath, Little CMS, zlib-ng, the Lensfun XML database and ported C++20 algorithms. These notices predate the current npm and Cargo lockfiles and may omit recent dependency changes.

### License

The code is **GPL-3.0-or-later** — see [license/LICENSE](../license/LICENSE). Film and paper profiles,
the print LUTs and the data derived from them are **CC BY-SA 4.0** — see
[license/SPEKTRAFILM_LICENSE.txt](../license/SPEKTRAFILM_LICENSE.txt). Kodak, Portra, Ektar, Tri-X,
Fujifilm, Ilford, Polaroid and Instax are trademarks of their owners. Names identify the data sources used for each profile. No endorsement is implied.
