# SpektraLab Windows

[English](README.md) · [下载 Windows x64 安装包](https://github.com/Markhhyu/SpektraLab-Windows/releases/latest) · [版本记录](RELEASES.md) · [实现架构](ARCHITECTURE.md)

用数码相机的 RAW 体验从胶片曝光到相纸放大的过程。你可以换卷、增感、换相纸、给主体刷蒙版，再把选好的设置用在一组照片上。

这是由 [Markhhyu](https://github.com/Markhhyu) 独立维护的 Windows 版本，起点是上游的 [SpektraLab Windows v1.3.4-beta.3](https://github.com/JamesQiu2005/SpektraLab/releases/tag/spektralab-windows-v1.3.4-beta.3)。本仓库独立发布，持续改进不同胶片的曝光响应、RAW 高光处理和 Windows 下的选片修图体验。

## 能做什么

| 环节 | 这个应用提供的 |
| --- | --- |
| **选片种** | 35 款胶片配 9 款相纸：彩色负片、彩色反转片、四款黑白片（放大到 Ilford Multigrade IV RC）、拍立得与 Instax 全系。每个 stock 都带自己的特性曲线、颗粒、光晕与片边。 |
| **放相** | 柯达、富士、依尔福相纸，配相纸曝光、配光与影调控制，并可导出成片的 3D LUT。 |
| **局部** | 由 ISNet 分割模型生成主体/背景蒙版，另有线性渐变与径向蒙版——最多 16 层，每层可调曝光、对比、高光、阴影、饱和、色温、色调、羽化与反转。 |
| **构图** | 可完成的裁剪（Enter 确认、Esc 取消）、自动水平、前后对比、半格拼接、按真实像区裁切、圆角相纸（PNG 保留透明切口；JPEG/TIFF 保持直角）并限制在 7–10 lp/mm 分辨率带的 31 款拍立得相纸卡片（底边文字可选日期 / 胶片 / 快门 / 光圈 / ISO，支持中文，也可自定义模板），以及把选中的成片拼成一张海报。 |
| **图库** | 导入、评星、标旗、色标、按拍摄时间排序、就地重命名、胶片条浏览，并通过最多 4 个渲染宿主批量导出。 |
| **导出** | 8 位 JPEG 与 PNG，8 / 16 位 TIFF（可选 deflate 压缩），Cineon 数字中间片，以及相纸的 `.cube` LUT。 |

编辑记录不写进你的 RAW 文件，而是存在应用自己的目录里、按文件路径对应，重新打开照片时会一起读回来。

## 安装并处理第一张照片

1. 打开[最新 Windows 版](https://github.com/Markhhyu/SpektraLab-Windows/releases/latest)，下载 `SpektraLab-Windows-Markhhyu-<版本号>-x64-setup.exe`。同名的 `.sha256` 文件用于校验下载内容。
2. 运行安装程序。需要 Windows 10 或 11 x64，以及支持 Vulkan 1.1 的显卡驱动。安装程序尚未签名，缺少 Microsoft Edge WebView2 时会提示或尝试联网安装。
3. 从图库打开一张 RAW，先选胶片。使用负片时，再挑相纸并调整曝光。放大到 100% 查看颗粒和明暗交界处，最后导出 JPEG 或 16 位 TIFF。[RAW 格式与相机支持情况](RAW-SUPPORT-20261029.md)

安装包里带着主体蒙版要用的 ONNX Runtime 和 ISNet 模型。两者缺失时，主体蒙版会退回颜色蒙版，其余功能不受影响。

## 胶片与相纸

**彩色负片**：柯达 Portra 160 / 400 / 800（含 push 1、push 2）、Gold 200、Ektar 100、UltraMax 400、Verita 200D 和四款 VISION3 电影负片；富士 C200、Pro 160S、Pro 400H、Pro 800Z、Reala Ace、X-TRA 400；CineStill 800T。

**彩色反转片**：Ektachrome 100、Kodachrome 64、Provia 100F、Velvia 100。

**黑白片**：Tri-X 400、T-Max 100、Neopan 100 Acros II、HP5 Plus 400，放大到 Ilford Multigrade IV RC。

**相纸**：柯达 Portra / Supra / Ultra Endura、Endura Premier、Ektacolor Edge，以及 Vision 2383 / 2393 印刷片；富士 Crystal Archive Type II。

拍立得 600、SX-70、i-Type、Spectra 与 Instax mini、SQUARE、WIDE 是按公开层结构、ISO、Dmax/Dmin 和染料峰位构造的**估算** profile，不是厂商 sensitometry。

## 这个版本改进了什么

| 修图时遇到的场景 | 本项目的处理方式 |
| --- | --- |
| 给 50D 或 E100 确定曝光 | 自动曝光保护采用各自的胶片特性曲线。E100 还用日光灰阶的分层密度检查曝光响应。 |
| 用 CineStill 800T 处理路灯或霓虹灯 | 对支持的 Bayer RAW，先检查白平衡之前哪些传感器通道已经饱和，再决定哪些灯芯需要补偿，减少对仍有细节的亮部的干预。 |
| 放大观察颗粒和细节 | 各款 VISION3 分别校准颗粒。50D 的细节扩散还参考柯达公布的红、绿、蓝三通道调制传递函数（MTF）。 |
| 把主体抠出来 | 蒙版由分割模型在裁切、旋转后的画面上推理得出，树干、岩石和天空不再被颜色判断当成主体。 |
| 处理一整组照片 | 在图库中评星、标旗，用蒙版分层调整，再批量导出。编辑记录单独保存，可以重新打开继续修改。 |

目前的校准依据是厂商资料和合成测试图。例如，在未参与 E100 拟合的日光灰阶上，蓝通道密度的均方根误差从 0.170 D 降至 0.041 D。它衡量的是这一组灰阶上的密度响应，整张照片的胶片质感仍待同场景实拍对照。[测量结果与适用条件](RELEASES.md) · [与上游的差异](DIFFERENCES.md)

## 构建与反馈

桌面界面使用 Tauri 和 React，渲染由 C++20/Vulkan 引擎完成。构建时可以依次查阅 [Windows 引擎指南](engine/WINDOWS.md)、[桌面安装包指南](desktop/docs/WINDOWS-INSTALLER.md)和[版本发布说明](RELEASES.md)。

Windows 版的问题和建议请提交到[本仓库的 Issues](https://github.com/Markhhyu/SpektraLab-Windows/issues)。反馈成像问题时，请附上软件版本、显卡、输入格式、片种和关键参数，方便复现同一帧。

## 来源与许可

- 胶片与相纸模拟桌面应用源自 [JamesQiu2005/SpektraLab](https://github.com/JamesQiu2005/SpektraLab)。项目代码使用 [GPL-3.0-or-later](license/LICENSE)。
- 摄影过程模型及胶片、相纸配置来自 Andrea Volpato 的 [spektrafilm](https://github.com/andreavolpato/spektrafilm)。其中的配置、LUT 及其直接衍生数据使用 [CC BY-SA 4.0](license/SPEKTRAFILM_LICENSE.txt)。黑白胶片配置由 Hanze Qiu 贡献。
- 主体蒙版模型为 ISNet，经 ONNX Runtime 运行；手写字体为 Patrick Hand，使用 SIL OFL 许可。
- 随安装包分发的 Windows 依赖见[第三方许可清单](license/windows-runtime-notices.json)。
