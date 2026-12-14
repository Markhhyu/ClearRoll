<p align="center">
  <a href="screenshots/Screenshot_ZH_HANS.webp"><img src="screenshots/Screenshot_ZH_HANS.webp" width="100%" alt="ClearRoll 3.2.0 在暗室深色主题下处理 3300 万像素 RAW：Kodak Portra 400 配 Portra Endura 相纸与诺日士 HS-1800 物理建模扫描后端"></a>
</p>

<h1 align="center">ClearRoll</h1>

<p align="center"><b>把一张相机 RAW 当作胶片曝光来冲洗，再决定怎么放大成照片。</b><br>
一个桌面暗房：胶片、相纸与扫描的光谱模拟，跑在 GPU 上，支持 Windows 与 Linux。</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="../../releases/latest">下载</a> ·
  <a href="../../releases">版本记录</a> ·
  <a href="#后续更新计划">后续计划</a> ·
  <a href="docs/README.md">文档导航</a> ·
  <a href="../../issues">问题反馈</a> ·
  <a href="#交流">交流</a>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/Markhhyu/ClearRoll?style=flat-square&label=release" alt="最新版本">
  <img src="https://img.shields.io/github/downloads/Markhhyu/ClearRoll/total?style=flat-square" alt="下载次数">
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-blue?style=flat-square" alt="GPL-3.0-or-later">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-lightgrey?style=flat-square" alt="Windows 与 Linux">
</p>

## 这是什么

ClearRoll 把传感器记录下来的光送进一层虚拟胶片和一次虚拟放大。你挑一款片种——Portra、Ektar、
Tri-X、Ektachrome、VISION3、CineStill、拍立得——再挑它放大到哪种相纸，然后像在暗房里一样工作：
曝光、配光、显影、局部蒙版、裁切，最后得到一个文件。

**胶片的响应是算出来的，不是查表查出来的。** 市面上多数「胶片预设」是把画面乘上一条曲线；
ClearRoll 让场景光穿过该胶片实测的光谱感光度（81 个波长），积分成染料密度，显影成负片，
再经过建模的放大机在 RA-4 相纸上曝光，最后扫描成片。颗粒来自片种公开的 RMS 颗粒度，
光晕来自背反射模型；导出的 `.cube` 是**放相的结果**，而不是拿来套在画面上的 LUT。
正因如此，高光的肩部是数据表画的那条肩部，而不是一条通用的软裁切。

ClearRoll 是一个独立项目。它的起点是 Hanze Qiu（JamesQiu2005）的 macOS 应用
[SpektraLab](https://github.com/JamesQiu2005/SpektraLab) 的 Windows beta，而那套引擎又是
Andrea Volpato 的 [spektrafilm](https://github.com/andreavolpato/spektrafilm) 的 C++ 移植。
成像科学是他们的，署名也留在这里；Vulkan 移植、桌面应用，以及
[这个仓库做了什么](#这个仓库做了什么) 里列的那些，是本仓库的。
[来源与致谢](#来源与致谢) 逐项写清了每一份贡献。

## 3.5 与近期进展

- **主体蒙版升级（BiRefNet + 多主体保留 + 笔刷增减修边）：** 主体分割同时支持 **ISNet** 与 **BiRefNet** 模型自动识别，修复远景小主体与多人场景漏抠问题；新增画布**精细笔刷补画 / 擦除修边**（支持极细笔刷与零渲染抖动的视口裁剪 2D Canvas 涂抹），放大后调节局部曝光更跟手。
- **Lightroom 风格右侧停靠 RGB 直方图与宽容度图升级：** 直方图现停靠于右侧「参数」顶部，不再遮挡照片画布，采用柔和实心叠色、5 影调分区线与高光/暗部裁切角标；宽容度 EV 分布图同步重绘提升可读性。
- **内容包按用途重排与一键签名安装：** 「设置 → 内容包」按**主体分割 / 快速移除 / 智能移除**清晰呈现用途与运行环境，支持一键流式下载并校验（Ed25519 + SHA-256）签名 AI 模型包（ISNet FP16、Big-LaMa FP16、SD 1.5 Inpaint Q8），也可直连本地 `sd-cli` / `.gguf` / `.safetensors` 权重，支持自动 / DirectML / CUDA / TensorRT / OpenVINO / CPU 后端切换与一键释放 AI 显存。
- **大图库流畅度、老显卡防 TDR 与全链路稳定性加固：** 图库启动分页加载、记忆上次分组并虚拟化长胶卷条；Vulkan 管线按实测提交耗时自适应切分 GPU 批次，避免低显存或老显卡全尺寸显影触发 Windows 2s TDR 设备丢失；全子进程绑定 Windows Job Object / Linux `PR_SET_PDEATHSIG` 杜绝孤儿进程，画布与滑块/曲线/色轮热路径合帧防卡顿，磁盘缓存改为有界 LRU（消除 1 GiB / 缩略图 512 MiB）。
- **核心暗房与物理建模能力：** 非破坏性胶片前涂抹消除（快速 Big-LaMa & 隔离进程智能 SD 1.5 Inpaint，涂抹时自动跳过胶片效果）、双半径 DIR 偶合器、黑白 Callier Q 与冷/暖/硒调银盐光谱、**11 组** 65³ Minilab LUT、AMPAS 相机 SSF 校准、富士第四青色感光层、Saunderson 相纸表面、CTA/PET 光晕、布尔随机圆盘颗粒（`boolean_disc`）、**诺日士 HS-1800 / 富士 Frontier SP-3000** 物理建模扫描后端（`0%–100%`）、固定比例裁剪与可旋转径向蒙版，以及可选的本地 **Agent CLI / MCP** 接口。详见[内容包指南](desktop/docs/PACKS.md)、[文档导航](docs/README.md)与[版本记录](RELEASES.md)。

## 关于

我是摄影师，拍胶片，也喜欢小清新那一类干净、透亮的照片：Portra 的肤色、亮窗边的光晕、
相纸的白、带真实纸边的拍立得。ClearRoll 是自己用着顺手才一点点做出来的——与其给照片套一个滤镜，
我更想把它当成一次真正的冲洗和放大。

这是个人项目，免费开源。如果你也拍胶片，欢迎来聊聊：哪里好用、哪里看着不对、想加哪款片种。
贴一张原图带上参数，比一句「不好看」有用得多，[Issue](../../issues) 里说就行。

RAW 处理和图库数据都留在本机。Windows 版默认在启动时向 GitHub 检查一次正式版更新。你可以在「设置 → 常规 → ClearRoll 更新」中关闭「启动时检查更新」。应用不会自动下载安装包。只有主动使用已配置的签名仓库，才会请求内容包索引或下载包。

## 安装（Windows）

1. 打开[最新版本](../../releases/latest)，下载 `*-x64-setup.exe` 和同名的 `.sha256`。
   v2.3.0 及更早的发布仍沿用旧名打包：`SpektraLab-Windows-Markhhyu-<版本号>-x64-setup.exe`。
2. 运行前先核对校验值：

   ```powershell
   certutil -hashfile .\ClearRoll-<版本号>-x64-setup.exe SHA256
   ```

3. 核对来源和校验值后再运行安装程序。安装包**没有代码签名**，Windows 可能弹出 SmartScreen 提示；缺少 Microsoft Edge WebView2 时，安装程序会补装。
4. 从开始菜单启动 ClearRoll。升级已有的 ClearRoll 时，先退出旧程序，再安装到原位置；旧名 SpektraLab 可能仍是一套单独安装。图库和编辑记录保存在应用数据里，不在程序安装目录。3.0 安装包不会把 RAW 或 TIFF 的默认打开方式改成 ClearRoll。

上面的发布下载适用于 Windows x64。Linux 可以[从源码构建](#从源码构建)，CI 可构建 `.deb` 和 AppImage。

| | |
| --- | --- |
| 系统 | Windows 10 / 11，x64 |
| 显卡 | 支持 Vulkan 1.1 的驱动；在 NVIDIA 上做过验收，Intel 与 AMD 走同一条路径但测试较少 |
| WebView2 | 缺失时由安装程序补装 |
| RAW | [LibRaw 支持的机型](RAW-SUPPORT-20261029.md) |

预览、编辑与导出都在 GPU 上完成；4500 万像素的画面没有 CPU 回退路径，所以它不存在。

### 显示磁盘缓存

Windows 默认把可重新生成的预览存放在 `%LOCALAPPDATA%\app.clearroll.desktop\Frames-v1`。
在**设置 → 显示磁盘缓存**中可以查看当前目录、选择新目录、清空预览或调整容量上限。默认上限为 16 GiB，设为 0 可关闭磁盘缓存。
每次启动（包括迁移后首次启动）都会按已保存的上限检查当前目录。清空预览不会删除原片或编辑记录。

## 第一张照片

1. **打开**图库里的 RAW 或 TIFF。RAW 完整解码和渲染前，可能先看到一张快速预览。
2. **选胶片**；负片还要选相纸。想试干净、透亮的色调，可以从 Portra 400 + Portra Endura 开始。
3. **放置曝光**：右上角的纬度显示会告诉你这张画面在该片种上还剩多少档高光与暗部，
   然后在「放相」里调相纸曝光与配光。
4. **放大到 100%** 看颗粒和明暗交界。到「导出」页选择文件格式，也可以套用导出预设或加水印。

编辑不会写进你的 RAW。每张照片的设置都保存在应用自己的目录里，按文件路径对应，下次打开一起读回来。

## 能做什么

| 环节 | 应用里提供的 |
| --- | --- |
| **冲洗** | 35 款胶片配 9 款相纸：彩色负片、彩色反转片、四款黑白片（放大到 Ilford Multigrade IV RC），以及拍立得与 Instax 全系。支持 ⅓ 档增减感、显影温度、扫描光与观看光。 |
| **放相** | 柯达、富士、依尔福相纸，配相纸曝光、配光与影调、预闪、影调蒙版、11 组 65³ Minilab 查表、诺日士 HS-1800 / 富士 SP-3000 物理建模扫描（`0%–100%`），以及成片的 3D LUT。 |
| **涂抹消除** | 胶片前非破坏性物体移除：**快速消除**（Big-LaMa）与 **智能消除**（隔离进程 SD 1.5 Inpaint），支持橡皮擦、撤销单笔、`↻` 换一个结果、主体边缘保护与涂抹期间自动暂时关闭胶片效果。 |
| **局部** | 用 **ISNet / BiRefNet** 分割模型生成主体 / 背景蒙版（支持小主体与多人保留及画布**精细笔刷补画/擦除修边**），另有线性渐变、**可旋转径向**与画笔蒙版——最多 16 层，每层可调曝光、对比、高光、阴影、饱和、色温、色调、羽化与反转。 |
| **构图** | 默认固定比例裁剪（画布底部工具栏直接选 `原始比例`、`1:1`、`3:2`、`4:3`、`16:9`、`5:4`、`7:5` 与 `竖向`；Enter 确认、Esc 取消）、自动水平、前后对比、半格拼接；拍立得按真实像区裁切、按相纸圆角，31 款相纸边框、可自定义的手写底边，以及把选中的成片拼成一张。 |
| **图库** | 分页索引虚拟图库、记忆上次分组、窗口化长胶卷条、导入、评星、标旗、色标、按拍摄时间排序、就地重命名，并通过流水线宿主池高效批量导出。 |
| **导出与自动化** | 8 位 JPEG / PNG，8 / 16 位 TIFF（可选 deflate），Cineon 数字中间片，带清单与 OCIO NamedTransform 的相纸 `.cube` LUT，以及在设置中按需开启的本地 **CLI / MCP Agent** 接口。 |

## 胶片与相纸

**彩色负片**：柯达 Portra 160 / 400 / 800（含 push 1、push 2）、Gold 200、Ektar 100、UltraMax 400、
Verita 200D 与四款 VISION3 电影负片；富士 C200、Pro 160S、Pro 400H、Pro 800Z、Reala Ace、X-TRA 400；
CineStill 800T。

**彩色反转片**：Ektachrome 100、Kodachrome 64、Provia 100F、Velvia 100。

**黑白片**：Tri-X 400、T-Max 100、Neopan 100 Acros II、HP5 Plus 400，放大到 Ilford Multigrade IV RC，
连同它的分号表。

**相纸**：柯达 Portra / Supra / Ultra Endura、Endura Premier、Ektacolor Edge，以及 Vision 2383 / 2393
印刷片；富士 Crystal Archive Type II。

拍立得 600、SX-70、i-Type、Spectra 与 Instax mini、SQUARE、WIDE 是按公开层结构、ISO、Dmax/Dmin
和染料峰位构造的**估算**，不是厂商实测的感光测定数据。每份 profile 的元数据都标了这一点，
[`engine/resources_product/NOTICE.md`](engine/resources_product/NOTICE.md) 记录了每一份「Built from」。
[RAW 格式与相机支持](RAW-SUPPORT-20261029.md)。

## 这个仓库做了什么

| 你在做什么 | 这个仓库的处理 |
| --- | --- |
| 给 50D 或 E100 定曝光 | 自动曝光保护采用所选片种的特性曲线；E100 还用日光灰阶的分层密度校验曝光响应 |
| 用 CineStill 800T 处理路灯与霓虹 | 对支持的 Bayer RAW，先看白平衡之前哪些传感器通道已经饱和，再决定恢复哪一块灯芯 |
| 放大看细节 | VISION3 各款分别校准颗粒；50D 的细节扩散还参考柯达公开的红、绿、蓝 MTF 曲线 |
| 把主体抠出来 | 蒙版由 **ISNet / BiRefNet** 分割模型在裁切、旋转后的画面上推理（保留远景小主体与多人主体），并支持用极细画笔直接补画或擦除边缘，树干、岩石、天空不再被颜色判断当成主体 |
| 处理一整组照片 | 评星标旗、蒙版分层、批量导出；编辑记录与 RAW 分开保存 |
| 做拍立得相纸 | 真实像区、圆角相纸、31 款边框与手写底边，并按 7–10 lp/mm 的物理分辨率带限制成片 |
| 消除杂物同时不破坏胶片颗粒 | 胶片前快速（Big-LaMa）与智能（隔离 SD 1.5 Inpaint）消除在乳剂曝光前执行，修补处自然长出胶片色彩与颗粒；涂抹时自动跳过胶片模拟以便精确下笔，签名模型包可在线一键校验安装 |
| 精确构图与径向旋转布光 | 裁剪默认锁定固定比例并在画布底部工具栏快捷切换横竖向；径向蒙版支持画布旋转手柄与外环拖拽（`Shift` 15° 吸附与角度提示） |
| 高精细边缘锐度与暗房物理 | 双半径 DIR + 2 步空间不动点迭代、黑白 Callier Q 因子与冷/暖/硒调银盐吸收谱、**11 组** 65³ 彩扩查表、相机 SSF 光谱校准（Sony/Canon/Nikon/Fuji/Leica/Panasonic/ARRI）、富士第四青色感光层与可选布尔随机圆盘颗粒 |
| 选择诺日士或富士彩扩扫描 | 第一阶段物理建模扫描后端模拟诺日士 HS-1800（窄带 LED 分色与通透暗部）或富士 Frontier SP-3000（Hyper-Tone 宽容度映射与颗粒抑噪 Hyper-Sharpness），支持 `0%–100%` 强度调节，保持黑白中性与色彩工作空间一致 |

校准依据是厂商资料与合成测试图。在未参与 E100 拟合的日光灰阶上，蓝通道密度的均方根误差从
0.170 D 降到 0.041 D；与实拍胶片的同场景对照仍在待办——见[测了什么](RELEASES.md)与
[和 macOS 版的差异](DIFFERENCES.md)。

## 颗粒与光晕，1:1

<p align="center"><img src="screenshots/natural_halation.webp" width="520" alt="亮天与深色建筑十字架交界处的 CineStill 800T 前后对比：真实乳剂背反射产生的红色光晕溢进暗部边缘"></p>

<p align="center"><i>光晕是穿过片基的背反射，不是泛光滤镜：它被片种自己的防光晕层染色，CineStill 少了 rem-jet，所以晕出来是红的。</i></p>

颗粒是同一件事的 1:1 证据——[打开 `physically_accurate_grain.png`](screenshots/physically_accurate_grain.png)
（1248 × 1248，3.0 MB，Portra 400 + Portra Endura 原生无重采样全尺寸切片）。每个片种的颗粒都按它公开的漫射 RMS 颗粒度校准，所以红、绿、蓝三层的颗粒大小并不相同。

## 它是怎么工作的

```
RAW ──► 场景线性光 ──► 胶片：81 个波段的光谱曝光 ──► 染料密度
    ──► 显影（时间、温度、增减感）──► 放大机 ──► RA-4 相纸
    ──► 相纸密度 ──► 扫描 / 显示 ──► JPEG · TIFF · Cineon · .cube
```

每一段都是 GPU 上的 Vulkan compute pass；整幅画面由 22 个整图对照用例压在 Python 参考实现的
3 × 10⁻⁵ 之内。[ARCHITECTURE.md](ARCHITECTURE.md) 是地图，
[WINDOWS-PORT.md](WINDOWS-PORT.md) 记录了这次移植改了什么。

以下是开发机上的历史实测（RTX 5070 Ti，32.95 MP RAW），不是 3.0 的性能承诺：

| | |
| --- | --- |
| 首帧实时预览 | 约 180 ms |
| 打开到可见画面 | 约 0.45 s（先半幅解码，再补全幅） |
| 16 位 TIFF 导出 | 217 ms |
| 三张 32.95 MP TIFF 批量导出 | 18.1 s → 5.8 s（3.1×，渲染池） |

## 后续更新计划

ClearRoll 将坚持保留 **「Tauri 2 + React / Rust 壳层 / C++20 Vulkan 81 波段光谱引擎」** 核心架构，分三个阶段持续向更流畅、更可信、更顺手的长期主力数字暗房演进（完整工程规格、并行工作包与验收台账见 [长期架构演进路线图](docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md)）：

### 阶段一：可信色彩基线与零风险止血
- **显影画布实时软打样与中性灰审片背景**：在编辑主画布直接切换交付目标软打样（与导出共享同一 CAM16-UCS 色域压缩路径），支持独立锁定的中性灰画布衬底，避免界面主题影响色彩判断。
- **读数透明化与输入校准提示**：直方图升级为 Lightroom 式分通道 RGB 溢出角标；无内嵌 ICC 的深位 TIFF 显式标注色彩解释并允许单图覆盖。
- **编辑配方健壮性与性能修补**：抽出统一作品准备边界修复试片台漏传前胶片消除；剪贴板补全「成片调色」分组与拍立得单图配置；引入成像算法版本 `processVersion` 隔离保护旧照片并支持高版本 Sidecar 只读保护；修复 Vulkan 管线缓存退出落盘、消除帧传输冗余拷贝、复用 WebGPU 纹理与 SQLite 持久连接、完善画布 GPU 丢失重建。

### 阶段二：顶配渲染与工程底座平滑换心（每步保持 22 组上游数值 parity 全绿）
- **Vulkan 1.2 + 声明式 `RenderGraph` 与视口 ROI**：升级 Push Constants、`VkImage` 硬件 LUT 采样与双缓冲异步传输；将命令式管线拆迁为节点级自动缓存的声明式渲染图，颗粒改按原图绝对物理坐标确定性生成，配合 1600 px 全局代理实现 **100%–400% 缩放仅算可见视口（ROI）**，大幅降低 45–100 MP 显存与耗时。
- **单源着色器（`Slang` / 保底 `WGSL + naga`）+ 前端 WebGPU 实时 Layer 2 + 显示器 ICC 校色**：后期调色与局部蒙版只维护一份着色器源码（同时编译为 Vulkan SPIR-V 与 WebGPU WGSL，消灭预览/导出漂移），`processVersion: 2` 将局部蒙版迁回统一线性 ProPhoto 工作空间不截断高光；接入 LittleCMS 2 读取系统当前显示器 ICC 生成 33³ 3D LUT 挂入前端 WebGPU。
- **运行时瘦身与跨平台收敛**：用 Rust 原生承载 CLI / MCP 卸载约 91 MB 打包 `node.exe`（收敛为 WebView2 + Rust + C++ 三套运行时）；参数 Schema 单源生成、样式纯语义 Token 化、在 `assets/` 维护共享运行资源，并补齐 Linux ONNX Runtime 与 `ggml-vulkan` 内存直传推理。

### 阶段三：专业暗房创作力与 RAW 画质全面跃升
- **专业调色与暗房交互**：右侧面板按「底片准备 → 胶片与冲印 → 调色精修 → 蒙版与画幅」重整为 4 标签页（配 Solo Mode 与 `L` 关灯/`J` 裁切警示）；试片台新增**锁胶片比相纸**与**印放曝光试条**；支持**虚拟副本**、**持久化快照**与**放大机物理级局部加光/减淡**；补齐线性渐变画布手柄、`O` 键蒙版叠加、**亮度/颜色范围蒙版**、**8 通道 HSL 混色器**、三向同屏色轮与参数化曲线/吸管拖拽。
- **RAW 前置画质与现代输出**：GPU **RCD 去马赛克**、GPU **Guided-Laplacian / Inpaint-Opposed 高光恢复**、轻量 GPU 色度降噪与去紫边、传统源→目标修复画笔与污点视图；**DNG 双光源 + Adobe `.dcp`** 相机校准、无反内嵌镜头校正 Opcode 与手动选镜；Mitchell/Lanczos3 缩图与 **16-bit PNG / WebP / AVIF / JPEG XL / OpenEXR** 导出。
- **图库 DAM 与前沿探索**：SQLite EXIF 全字段索引（相机/镜头/焦段/光圈/ISO/胶卷）、免完整显影秒开 **Loupe（`E`）** / 并排对比（`C`）/ 定调参考视图、显式触发的标准 `.xmp` 元数据互操作；激活已验签 L1 3D LUT 包；探索基于 81 波段实测染料光谱的**真实胶片底片翻拍反转暗房**。

## 从源码构建

引擎是 C++20 + Vulkan，桌面端是 Tauri 2、React 19 加一个 Rust 外壳；Python 不是运行时依赖。

```powershell
# 引擎（Windows）：MinGW GCC、CMake >= 3.20、Vulkan SDK，LibRaw 从源码构建
$build = Join-Path (Get-Location) 'build/windows'
& .\engine\build-windows.ps1 -BuildDirectory $build
```

```bash
# 桌面外壳与安装包
cd desktop && npm ci
npm run dev          # tauri dev
npm run package:win  # NSIS 安装包，附同名 .sha256
```

细节见 [engine/WINDOWS.md](engine/WINDOWS.md)（宿主与依赖）、
[engine/LINUX_WINDOWS.md](engine/LINUX_WINDOWS.md)（Linux 与交叉编译）、
[desktop/docs/WINDOWS-INSTALLER.md](desktop/docs/WINDOWS-INSTALLER.md)（打包）。
`npm run check` 运行类型检查、代码规范、架构检查和单元测试；`npm run test:e2e` 跑浏览器回归。引擎的 CTest 与对照脚本在 `engine/tests/` 下。

## 已知限制

- **彩色纬度比影调纬度窄。** 低于约 −3.5 EV，画面会渲染成深灰：彩色可用范围约 4.2–4.4 档，
  影调范围约 5.7 档。局部调整面板会标出这一点，而不是假装能把乳剂没记录下的颜色找回来。
- **拍立得与第一阶段扫描仪属于物理建模/估算。** Polaroid 与 Instax 的 profile 是按公开层结构、ISO、Dmax/Dmin 与染料峰位构造的估算；诺日士 HS-1800 与富士 Frontier SP-3000 为第一阶段物理建模（尚未针对真机机器采点标定 3D LUT），界面已统一标为`（物理建模）`。
- **还没有实拍对照。** 校准依据是数据表、公开测量与合成图；与真实冲洗胶片的同场景对照是下一步，
  在它完成之前，这里的任何说法都不建立在这上面。
- **安装包没有签名。** 没有代码签名证书，SmartScreen 会拦；`.sha256` 是唯一的完整性校验。
- **只有 Windows 与 Linux。** macOS 应用在上游；本仓库只发布另外两个平台的桌面版。

## 来源与致谢

这是一个衍生作品，写清这一点是许可的一部分。下面每一条都能在仓库里找到对应文件；
更完整的记录在 [CITATION.cff](CITATION.cff)、
[engine/resources_product/NOTICE.md](engine/resources_product/NOTICE.md)、
[engine/third_party/README.md](engine/third_party/README.md) 与 [license/](license/)。

### 血缘

- **[spektrafilm](https://github.com/andreavolpato/spektrafilm)**——Andrea Volpato（瑞典皇家理工
  学院 KTH）。光谱胶片 / 相纸模型、RA-4 放相链路与实测 profile：这个应用里「胶片如何响应光」
  的全部内容都是这个项目的贡献。代码 GPL-3.0-or-later；profile 与 LUT 是 CC BY-SA 4.0。
  **引用科学工作请引 spektrafilm，不要引这个应用。**
- **[SpektraLab](https://github.com/JamesQiu2005/SpektraLab)**——Hanze Qiu（JamesQiu2005）。本仓库的起点是
  这个 macOS 应用及其 C++/Metal 引擎（tag `9ceca33`，v1.3.4-beta.3）。Metal 节点图、参数面、
  面板布局与 C ABI 都源自它，他贡献的黑白片 profile 也是。代码 GPL-3.0-or-later。
- **本仓库**——Vulkan 移植、Tauri/React 桌面外壳、Windows/Linux 宿主、RAW 处理流程，以及
[这个仓库做了什么](#这个仓库做了什么) 里列出的功能。

### 配置与实测数据

| 数据 | 来源 | 许可 |
| --- | --- | --- |
| `engine/resources/` 里 28 份胶片与相纸 profile（20 片、8 纸） | spektrafilm 的实测数据集 | CC BY-SA 4.0，实测数组未改 |
| Tri-X 400、T-Max 100 | 柯达 F-4017（2016）、F-4016（2018），曲线从 PDF 矢量路径提取 | CC BY-SA 4.0 |
| Neopan 100 Acros II | 富士数据表 AF3-0258E | CC BY-SA 4.0 |
| HP5 Plus 400、Multigrade IV RC | HARMAN 技术资料（2018、2019），按 600 dpi 描图 | CC BY-SA 4.0 |
| Pro 160S、Pro 800Z、Reala Ace | 富士 AF3-207U（2005）与 013Ai158A（1996），曲线由 [Negs](https://github.com/noahhaasis/negs) 提取，用公开的 agx-emulsion / spektrafilm 方法建 profile | CC BY-SA 4.0 |
| Polaroid 600 / SX-70 / i-Type / Spectra、Instax mini / SQUARE / WIDE | 按公开层结构、ISO、Dmax/Dmin、染料峰位与 Land 的 US 3,415,644 建模——**估算，不是实测** | CC BY-SA 4.0 |
| 部分片种的颗粒团簇统计 | [BlueNeg](https://huggingface.co/datasets/ttgroup/blueneg-release)（ICCV 2025，Tien-Tsin Wong 团队）：只取统计量，不重分发 DNG | 自定义学术许可——必须署名并引用论文 |

28 份上游 profile 的实测数组没有改动；本仓库新增的内容都在每份 profile 的 `info` 块里
（ISO、颗粒结构、互易律），产品自己的 profile 放在 `engine/resources_product/`，两组数据保持可区分。

### 标准与论文

- **ISO 6** 给四款黑白片定 log 曝光轴的锚点；**ISO 6846** 是纬度显示判断相纸影调范围的依据。
- **Kodak Cineon** 对数编码（685 / 95 / 300 codes per decade、负片 gamma 0.6）是 DI 路径。
- **Hanatos 2025** 的光谱上采样用于构建 RGB→光谱表；CIE 1931 观察者、CAT02 色适应与 Mallett
  基来自公开的色度学数据。

### 参考过的邻近项目

实现内核之前读过——没有拷贝代码——[darktable](https://github.com/darktable-org/darktable) 的
spektrafilm 移植、[vkdt](https://github.com/hanatos/vkdt) 的 `filmsim` 与
[Ansel](https://ansel.photos) 的 crystal grain。有两个相机的矩阵沿用了
[RawSpeed](https://github.com/darktable-org/rawspeed) `cameras.xml` 里的数据。

### 随包软件

| 组件 | 许可 |
| --- | --- |
| Tauri 2、React 19、Radix UI、zustand、d3-zoom、i18next、Vite | MIT / Apache-2.0；d3 为 ISC |
| LibRaw 0.22.3，附本仓库跟踪的 ARW 6 overlay | LGPL-2.1（LGPL-2.1 / CDDL-1.0 中选前者） |
| Vulkan-Headers 1.4.363.0、volk 1.4.350 | Apache-2.0 / MIT；MIT |
| libheif 1.23.7、libde265 1.1.3 | LGPL-3.0 |
| OpenEXR 3.5.5、Imath 3.2.3 | BSD-3-Clause |
| LittleCMS 2.20 | MIT |
| Lensfun 镜头标定 XML 数据库（原生 C++20 直接解析，不再链接外部 Lensfun / GLib 运行库） | CC BY-SA 3.0 |
| ONNX Runtime 1.24.4 / DirectML 1.15.4（内置 CPU 提供程序；默认精简 Windows 安装包按需通过 L1 模型包下发 DirectML 运行库） | MIT / Microsoft DirectML 再分发条款 |
| 按需签名 L1 模型包：ISNet FP16（主体分割）、Big-LaMa FP16（快速消除）、Smart Object Removal（SD 1.5 Inpaint Q8 + Vulkan 推理器） | Apache-2.0 / 对应上游模型与推理器许可（设置内按需安装） |
| stb_image、stb_image_write、stb_truetype | public domain 或 MIT |
| Patrick Hand、马善政毛笔体、Liberation Sans、DejaVu Sans Mono | SIL OFL 1.1；SIL OFL 1.1；SIL OFL 1.1；Bitstream Vera |
| Node.js 24.23.0（内置 agent 运行时）、WebView2 loader | MIT；Microsoft WebView2 条款 |

`license/` 里是 GPL 全文、profile 与 LUT 的 CC BY-SA 全文，以及随 Windows 安装包审计分发的
运行时通知包。随宿主附带的编解码与镜头校正组件——libheif、libde265、OpenEXR、
Imath、Little CMS、zlib-ng，以及原生 C++20 移植的 Lensfun 算法与 XML 标定库——许可原文逐字放在
[license/third-party/](license/third-party/README.txt)，并随安装包的 `host/licenses/` 一起分发。那个包早于当前的 npm 与 Cargo 锁文件，只能算快照，不能代表当前版本；
把随包通知补齐到当前依赖，记录在 [license/](license/) 里，README 不替它下结论。

## 许可

代码是 **GPL-3.0-or-later**——见 [license/LICENSE](license/LICENSE)。胶片与相纸 profile、
放相 LUT 及其衍生数据是 **CC BY-SA 4.0**——见 [license/SPEKTRAFILM_LICENSE.txt](license/SPEKTRAFILM_LICENSE.txt)。
柯达、Portra、Ektar、Tri-X、富士、依尔福、Polaroid、Instax 是各自所有者的商标；这里的名字
只说明某份 profile 是按哪份公开数据建的，不代表任何背书。

## 反馈

缺陷与需求请[提交 Issue](../../issues)。反馈成像问题时，请附上软件版本、显卡、输入格式、片种和
关键参数，方便复现同一帧。

## 交流

微信扫码加入摄影交流群「独爱小清新」。

<p align="center">
  <img src="screenshots/wechat-group-qr.jpg" width="240" alt="独爱小清新 微信群二维码">
</p>
