<h1 align="center">ClearRoll</h1>

<p align="center">
  <strong>免费开源的胶片模拟软件，支持 RAW 和 TIFF。</strong><br>
  用同一张照片试胶片、换相纸，并排比较冲印效果，再导出喜欢的那一版。
</p>

<p align="center">
  <a href="https://github.com/Markhhyu/ClearRoll/releases/latest"><strong>下载 Windows 版</strong></a> ·
  <a href="README.md">English</a> ·
  <a href="#用-50d-冲印第一张照片">快速上手</a> ·
  <a href="#交流">交流</a> ·
  <a href="docs/README.md">文档</a>
</p>

<p align="center">
  <a href="screenshots/Screenshot_ZH_HANS.webp"><img src="screenshots/Screenshot_ZH_HANS.webp" width="800" alt="ClearRoll 3.2 编辑界面，使用 Kodak Portra 400 胶片和 Portra Endura 相纸处理 RAW 照片"></a><br>
  <a href="screenshots/physically_accurate_grain.png">放大看 Portra 400 的颗粒</a> ·
  <a href="screenshots/natural_halation.webp">对比 CineStill 800T 的光晕</a>
</p>

## 安装 Windows 版

需要 **64 位 Windows 10 或 11**，显卡驱动须支持 **Vulkan 1.1**。Linux 用户可[从源码构建](engine/LINUX_WINDOWS.md)。

打开[最新版本](https://github.com/Markhhyu/ClearRoll/releases/latest)，在 **Assets** 下下载以 `x64-setup.exe` 结尾的安装包和同名 `.sha256` 文件。核对校验值后再安装。由于安装包尚未签名，Windows 可能会显示 SmartScreen 提示。

<details>
<summary>怎么核对安装包？</summary>

在下载目录打开 PowerShell，把下面的文件名换成你下载的安装包名称。

```powershell
Get-FileHash .\ClearRoll-4.0.0-x64-setup.exe -Algorithm SHA256
```

用记事本打开 `.sha256` 文件。核对完整的校验值，如果不一致，请删除安装包。

</details>

## 用 50D 冲印第一张照片

我喜欢 50D 的色彩。挑一张白天拍的人像，看看同一款电影负片换了印片，肤色和暗部会有什么变化。

1. **打开照片**。在图库导入一张 [RAW](RAW-SUPPORT-20261029.md) 或 TIFF，双击进入编辑。
2. **选胶片**。在左侧搜索 **50D**，选 **Kodak Vision3 50D**，保留默认的 **Kodak Vision 2383** 印片作为 A。
3. **对比色彩**。点「用这张照片试胶片…」→「锁胶片比相纸」，选 **Kodak Vision Premier 2393** 作为 B。喜欢 2393 就点「采用 B」，想保留 2383 就点「取消」。
4. **导出**。放大到 100% 检查颗粒。日常分享选 JPEG，后续精修选 16 位 TIFF。回到图库多选照片就能批量导出。

照片和编辑记录都保存在本机，修图不会改动原片。想保留几种不同的效果，可以创建虚拟副本，无需复制原文件。

在「图库 → 创作项目」写下拍摄计划，导入时选一条计划，已有照片也可多选关联。打开项目就能从原片查看虚拟副本、快照和导出记录，输入成片文件名还能找回原片。点击成片可在文件夹中定位。「发布草稿」可为小红书、抖音、公众号、Instagram 和知乎分别排图、起草和复制文案。草稿留在本机，发布时请在平台内核对话题、活动和音乐。

## 常见问题

<details>
<summary>有哪些胶片和相纸？</summary>

ClearRoll 根据胶片和相纸的感光特性模拟冲印。内置 35 种胶片选项（含增感版本）和 9 种相纸及印片。想试黑白可以选 Tri-X 400，喜欢彩色反转片可以试试 Velvia 100。拍立得和 Instax 使用估算模型。

[胶片与相纸清单](docs/CREDITS.md#catalog) · [数据来源](engine/resources_product/NOTICE.md)

</details>

<details>
<summary>切换胶片会保留手动调整吗？</summary>

普通胶片之间切换会保留手调。套用、更换或退出「精选胶片风格」时，胶片、冲印、扫描和全局调色会重置，裁剪、蒙版、消除和 RAW 解码设置会保留。想随时恢复当前效果，可以先保存快照。

</details>

<details>
<summary>怎么选中主体或消除杂物？</summary>

在 Windows 上打开「设置 → 内容包 → 查看可用内容包」。做主体或背景蒙版，推荐安装 **BiRefNet Lite**。同一时间只能启用一个主体分割模型。要消除杂物，可以安装「快速移除」或「智能移除」模型包。

也可以[下载 BiRefNet Lite](https://github.com/Markhhyu/ClearRoll/releases/download/v4.0.0/ClearRoll-model-birefnet-lite-fp16-1.0.1-win-x64.zip)，点「从 ZIP 安装…」，无需解压。详见[内容包指南](desktop/docs/PACKS.md)。

</details>

<details>
<summary>能离线修图吗？</summary>

可以。用到的模型提前下载好即可。Windows 版默认在启动时向 GitHub 检查更新，可在「设置 → 常规 → ClearRoll 更新」关闭。[隐私与更新说明](SECURITY.md)

</details>

## 交流

用微信扫码加入摄影交流群，或用抖音扫码关注我的作品。点击图片可查看大图。

| 微信群 · 独爱小清新 | 抖音 · 小新呀我是 |
| :---: | :---: |
| [<img src="screenshots/wechat-group-qr.png" width="240" alt="微信扫码加入独爱小清新摄影交流群">](screenshots/wechat-group-qr.png) | [<img src="screenshots/douyin-qr.jpg" width="240" alt="抖音扫码关注小新呀我是，抖音号 2122801514">](screenshots/douyin-qr.jpg) |
| 群码在 2026 年 12 月 30 日前有效 | 抖音号 `2122801514` |

如果群码已过期，请在 [Issue #2](https://github.com/Markhhyu/ClearRoll/issues/2) 留言，我会更新。

[反馈问题或提出建议](https://github.com/Markhhyu/ClearRoll/issues)。如果成像效果异常，请附上软件版本、显卡型号、照片格式、胶片和关键参数。

## 从源码构建

按 [Windows](engine/WINDOWS.md) 或 [Linux](engine/LINUX_WINDOWS.md) 指南构建引擎。装好 Rust 和 Node.js 后，在 `desktop/` 目录依次运行 `npm ci` 和 `npm run dev`。

[参与贡献](CONTRIBUTING.md) · [打包指南](desktop/docs/WINDOWS-INSTALLER.md) · [CLI 与 MCP](desktop/AGENTS-CLI.md) · [开发计划](docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md) · [版本记录](RELEASES.md)

## 来源与许可

ClearRoll 基于 Hanze Qiu 的 [SpektraLab](https://github.com/JamesQiu2005/SpektraLab) 开发。胶片与冲印的光谱模型、原始实测数据来自 Andrea Volpato 的 [spektrafilm](https://github.com/andreavolpato/spektrafilm)。

[代码 · GPL-3.0-or-later](license/LICENSE) · [胶片、相纸与冲印 LUT · CC BY-SA 4.0](license/SPEKTRAFILM_LICENSE.txt) · [完整致谢与许可](docs/CREDITS.md#来源与致谢)
