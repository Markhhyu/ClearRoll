# ClearRoll 发布与安装包操作手册（Release Runbook）

> **硬红线：维护者没有明确说「发布」，就不要发布。** 不要跑 `gh release create`，也不要在 GitHub 上手动触发 `publish_windows`。修一个 bug、合一个 PR，都不是发布。

---

## 一、版本号规则与同步清单

版本号采用 SemVer `X.Y.Z`：
- **只修问题**：加补丁号（`Z`）
- **有用户可见的新功能**：加次版本号（`Y`），补丁号归零
- **大改、旧用户需要重新学习**：加主版本号（`X`）

发版改版本号时，**以下 6 个文件中的 7 处版本值必须同时更新并保持一致**（日常非发版修复不要动它们）。可直接用脚本一键同步并校验：
```powershell
node scripts/bump-version.mjs <X.Y.Z> --dry-run   # 预演
node scripts/bump-version.mjs <X.Y.Z>             # 同步 6 个文件中的 7 处版本值
node scripts/check-versions.mjs                   # 校验一致性（CI 也会自动跑）
```
1. `desktop/src-tauri/tauri.conf.json` 的 `version`
2. `desktop/package.json` 的 `version`
3. `desktop/package-lock.json` 顶部的 `version` 及 `packages[""].version`
4. `desktop/src-tauri/Cargo.toml` 中 `name = "clearroll"` 下的 `version`
5. `desktop/src-tauri/Cargo.lock` 中同名包的 `version`
6. `CITATION.cff` 的 `version`

---

## 二、GitHub Release 文案与 `release_notes.py`

- **Git 标签**：`vX.Y.Z`
- **GitHub 发布页标题**：`ClearRoll X.Y.Z`（**不是** `vX.Y.Z`）
- **发布页正文要求**：
  - 以 [4.0.1](../RELEASES.md) 为例。先中文后英文，每种语言的三级标题下先写一小段摘要，直接说明本版最重要的变化。省略重复的语言导航。
  - 四级标题依次用「新增功能 / New features」「体验优化 / Improvements」「问题修复 / Bug fixes」「其他变更 / Other changes」。没有对应内容的分类可以跳过。四级标题顶格。每类下再用五级标题标明功能大类，例如「选片和修图」「整理和发布作品」「文档与社区」。实验和测量归到其他变更，并明确实验状态。
  - GitHub 默认将不同级别的标题左对齐。中英文五级标题都在 `##### ` 后加一个 `&emsp;`，让标题右移一个字宽。预览时核对变更类型、功能大类和列表正文逐级缩进。
  - 按用户能理解的操作、入口或效果写条目。相似改动合并，每条末尾关联全部相关 PR。没有 PR 的直推改动用短 SHA 链接到 GitHub 提交页，多个链接用英文逗号分隔。每种语言独立覆盖上版以来的所有合入 PR 和直推改动，逐项核对顺序和链接。大版本可另附[按功能分类的索引](releases/4.0.0.md)。
  - 编译器、DLL 和完整提交哈希等技术细节可写在英文正文后独立的 `### 技术说明` 中，或写入 PR 描述。

以下节选演示同一种变更下的两个功能大类。

```markdown
### 中文

本版新增创作项目和图库选片建议。

#### 新增功能

##### &emsp;选片和修图

- 授权后，Agent 可以将相似照片分组，供你比较和挑选。 ([#309](https://github.com/Markhhyu/ClearRoll/pull/309))

##### &emsp;整理和发布作品

- 创作项目可以关联拍摄计划、原片和成片，拍摄计划支持导入和导出 Markdown。 ([#305](https://github.com/Markhhyu/ClearRoll/pull/305), [#309](https://github.com/Markhhyu/ClearRoll/pull/309))

### English

This release adds creative projects and selection suggestions in the library.

#### New features

##### &emsp;Photo selection and editing

- Once authorized, an Agent can group similar photos for you to compare and select. ([#309](https://github.com/Markhhyu/ClearRoll/pull/309))

##### &emsp;Organizing and sharing photos

- Link shoot plans, originals and exports in a project. Import and export plans as Markdown. ([#305](https://github.com/Markhhyu/ClearRoll/pull/305), [#309](https://github.com/Markhhyu/ClearRoll/pull/309))
```

提取发布页正文（Windows 上用已安装的 Python，不要用 `PATH` 上的 WindowsApps 占位 `python`）：
- **严禁**在 PowerShell 中用 `Out-File -NoNewline` 或 `$()` 捕获输出，否则会丢失换行符导致 Release 正文挤成一段。
- 必须直接用 Python 写出原始 UTF-8 字节文件，并在上传前读取核对换行、标题与 PR 链接：
```powershell
python3.12 -c "import subprocess, sys; from pathlib import Path; Path('notes.md').write_bytes(subprocess.check_output([sys.executable, 'scripts/release_notes.py', '<version>']))"
```
脚本从 `RELEASES.md` 的 History 抽取该版本条目：若包含 `### 中文` 与 `### English` 则仅输出这两节；更早版本无此标题时保留原全文。
发布完成后，必须立即执行 `gh release view v<version> --json tagName,name,isDraft,isPrerelease,url,body,assets`，核对标题、标签、安装包及其校验文件、当次获准发布的其他附件、`body` 多行排版及全部 PR 和直推提交链接完整无误后才算完成。

---

## 集中打测试包

普通 PR 和分支推送按改动范围跑检查，不生成安装包。一批修复进入主线后，经维护者同意再打测试包。优先复用同一提交已验证的产物。

1. 打开 [Actions → Desktop (Linux, Windows)](https://github.com/Markhhyu/ClearRoll/actions/workflows/desktop.yml)，点击 **Run workflow**，选 `main`。
2. 在 `package_target` 中选择平台。默认 `none` 只做检查，`windows` 生成 Windows x64 安装包及 SHA-256，`linux` 生成 .deb 和 AppImage，`both` 同时生成两端安装包。
3. 保持 `publish_windows` **未勾选**，点击 **Run workflow**。核对运行记录中的提交号，在 **Artifacts** 下载 `clearroll-windows-x64` 或 `clearroll-linux-x64`。安装包产物保留 14 天。

Windows 打包作业包含静默安装验收。Linux 打包作业用发布模式程序跑 CLI/MCP 对照。推送 `v*` 标签仍构建两端安装包，不自动发布。

## 三、稳定版发布 vs 预发布通道

### 1. 稳定版（正式发布）
先按第一节同步版本，执行版本、卫生、桌面和 Rust 检查。引擎变更须重编宿主及着色器并跑 CTest。

按 `RELEASES.md` 中的完整步骤执行 `gh release create`：
- `--title "ClearRoll $version"`，标签 `v$version`
- 上传 `ClearRoll-<version>-x64-setup.exe` 与同名 `.sha256` 校验文件。
- 在合入并核对主线提交后推送对应的版本标签。等待同一提交的 Desktop 标签构建通过，下载 `clearroll-windows-x64`，核对文件哈希。只需要测试包时使用上面的手动流程。
- 批准同时发布模型时，另附模型 ZIP 与同名 `.sha256`。逐项核对模型来源、授权、运行库、文件清单及签名索引里的 URL、大小、SHA-256。保留旧版条目。模型不需要放进安装程序。4.0.0 同步发布 `ClearRoll-model-birefnet-lite-fp16-1.0.1-win-x64.zip`。
- 先建草稿核对附件、SHA-256、宿主、智能消除工作进程与正文。转正式版后再次读取线上记录，用干净的应用数据目录检查版本更新、内容包列表及实际下载。

### 2. Windows 预发布（非稳定版）
`.github/workflows/desktop.yml` 中的 `release-windows`（界面名 *Publish the Windows pre-release*）**仅当以下全部满足时运行**：
- 手动 `workflow_dispatch`
- 分支为 `main`（`refs/heads/main`）
- 输入 `publish_windows = true`，此时强制构建两个平台的安装包
- 全部上游作业成功：`engine-linux`、`engine-windows-cross`、`engine-windows-msvc`、`desktop-checks`、`desktop-windows-msvc`、`package-linux`、`package-windows`

额外约束（`.github/scripts/windows-release.mjs`）：
- 版本号必须匹配 `X.Y.Z-alpha.N`、`X.Y.Z-beta.N` 或 `X.Y.Z-rc.N`（纯 `X.Y.Z` 会被拒绝）；
- 标签为 `clearroll-windows-v<version>`，带 `--prerelease --latest=false`；
- 发布说明取自 `desktop/docs/releases/<通道>.md`（如 `beta.3.md`），不走 `release_notes.py`。PR 与推送到 `main` 不会触发此作业。

---

## 四、Windows 安装包本地打包与验收步骤

从仓库根目录操作。宿主目录应包含 `clearroll-host.exe`、`clearroll-inpaint-worker.exe`、`engine\` 和 `licenses\`，参见[打包指南](../desktop/docs/WINDOWS-INSTALLER.md)。默认通过按需内容包提供模型和推理运行库。仅在显式设置 `CLEARROLL_BUNDLE_ONNXRUNTIME=1` 时准备随包的 ONNX Runtime、DirectML 及许可。使用 GNU Rust 工具链时先设置 `$env:CLEARROLL_WIN_TOOLCHAIN = 'gnu'`。

```powershell
# 已有同一提交的 CI 安装包时，直接在隔离测试机上验证该文件
npm --prefix desktop run package:windows
if ($LASTEXITCODE) { throw '打包失败' }
$version = (Get-Content -Raw desktop/package.json | ConvertFrom-Json).version
$setup = Get-Item -LiteralPath "desktop/release/windows/ClearRoll-$version-x64-setup.exe"
$hash = (Get-FileHash -LiteralPath $setup.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
if ((Get-Content -LiteralPath ($setup.FullName + '.sha256') -Raw).TrimEnd() -cne "$hash  $($setup.Name)") { throw '安装包校验失败' }
$p = Start-Process -FilePath $setup.FullName -ArgumentList '/S' -WindowStyle Hidden -Wait -PassThru
if ($p.ExitCode) { throw '安装失败' }
```

在 `%LOCALAPPDATA%\ClearRoll` 或 `%ProgramFiles%\ClearRoll` 核对 `clearroll.exe`、`clearroll-host.exe`、`clearroll-cli.exe`、`clearroll-cli.cmd`、`host\clearroll-inpaint-worker.exe` 和 `host\engine\vulkan\`。

### 关键交付门禁（必跑）
```powershell
# 3. 检查宿主 DLL 导入表（严防 v3.0.0 缺少 MinGW 运行库启动闪退）
objdump -p "<安装目录>\clearroll-host.exe"
```
- **通过标准**：`DLL Name` 只允许出现 Windows 系统 DLL，**绝对不能出现** `libgcc_s_seh-1.dll`、`libstdc++-6.dll`、`libwinpthread-1.dll`、`libgomp-1.dll`、`libdl.dll`。

```powershell
# 4. 用 CI 同一条探针验证已安装宿主
py -3 .github/scripts/host_hello.py `
  --host "<安装目录>\clearroll-host.exe" `
  --resources "<安装目录>\host\engine"
```
- **通过标准**：退出码 `0` 且正常返回 `hello`。

在有 Vulkan 的 Windows 测试机上，从仓库根目录运行应用级验收。传入已安装的候选版本和一张有正常曝光余量的 Bayer RAW。套件会复制样张并使用隔离的应用数据与 WebView2 目录。

```powershell
node desktop/scripts/live-verify.mjs --suite installed `
  --exe "<安装目录>\clearroll.exe" --photo "<测试样张>.DNG" --out "<验收输出目录>"
```

核对 `report.json` 中三项均通过：打包 WebView 用 Vulkan 打开 RAW，曝光改变实际预览像素并导出 TIFF，应用正常退出和重启后从磁盘恢复曝光。普通 CI 的安装和 `hello` 检查仍可在没有 Vulkan 的环境运行。

5. **隔离测试机上的实机启停与卸载**：从开始菜单或双击打开 ClearRoll，窗口正常显示；运行 `<安装目录>\uninstall.exe /S`，确认安装目录与开始菜单快捷方式均已彻底移除。
