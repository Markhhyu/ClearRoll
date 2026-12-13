# ClearRoll 发布与安装包操作手册（Release Runbook）

> **硬红线：维护者没有明确说「发布」，就不要发布。** 不要跑 `gh release create`，也不要在 GitHub 上手动触发 `publish_windows`。修一个 bug、合一个 PR，都不是发布。

---

## 一、版本号规则与同步清单

版本号采用 SemVer `X.Y.Z`：
- **只修问题**：加补丁号（`Z`）
- **有用户可见的新功能**：加次版本号（`Y`），补丁号归零
- **大改、旧用户需要重新学习**：加主版本号（`X`）

发版改版本号时，**以下 6 处必须一次改齐、完全一致**（日常非发版修复不要动它们）。可直接用脚本一键同步并校验：
```powershell
node scripts/bump-version.mjs <X.Y.Z> --dry-run   # 预演
node scripts/bump-version.mjs <X.Y.Z>             # 同步更新 6 处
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
  - 必须包含 `### 中文` 与 `### English` 双语分节，使用标准多行 Markdown 列表，写用户能看懂的变化（每边 3–6 条短句）。
  - **中英文每一条说明末尾都必须关联对应 PR 链接**，统一格式为 `([#N](https://github.com/Markhhyu/ClearRoll/pull/N))`（多 PR 用英文逗号分隔）；发版前核对上一版本提交到 `HEAD` 的记录确认所有合入 PR 均已关联，严禁发布未关联 PR 的发版说明。
  - **不要写**编译器、DLL 或冗长提交哈希；技术细节写在 `RELEASES.md` 的 History 里这两节之后，或留在 PR 描述里。

标准示例（带 PR 关联）：
```markdown
### 中文

- **裁剪默认固定比例并在画布工具栏提供快捷切换**：裁剪现默认锁定为原始比例并移除易导致画面变形的自由裁切选项 ([#69](https://github.com/Markhhyu/ClearRoll/pull/69))
- **径向蒙版支持旋转**：画布上的径向蒙版新增顶部旋转手柄并支持外环拖拽旋转，右侧蒙版面板同步提供「旋转」滑块 ([#67](https://github.com/Markhhyu/ClearRoll/pull/67))

### English

- **Fixed-ratio cropping with canvas toolbar controls**: Cropping now defaults to the photo's original aspect ratio and removes unconstrained free-form cropping ([#69](https://github.com/Markhhyu/ClearRoll/pull/69))
- **Rotatable radial masks**: Radial masks now support rotation directly on the canvas via a top rotate handle or outer-ring drag, paired with a Rotation slider in the right panel ([#67](https://github.com/Markhhyu/ClearRoll/pull/67))
```

提取发布页正文（Windows 上用已安装的 Python，不要用 `PATH` 上的 WindowsApps 占位 `python`）：
- **严禁**在 PowerShell 中用 `Out-File -NoNewline` 或 `$()` 捕获输出，否则会丢失换行符导致 Release 正文挤成一段。
- 必须直接用 Python 写出原始 UTF-8 字节文件，并在上传前读取核对换行、标题与 PR 链接：
```powershell
python3.12 -c "import subprocess, sys; from pathlib import Path; Path('notes.md').write_bytes(subprocess.check_output([sys.executable, 'scripts/release_notes.py', '<version>']))"
```
脚本从 `RELEASES.md` 的 History 抽取该版本条目：若包含 `### 中文` 与 `### English` 则仅输出这两节；更早版本无此标题时保留原全文。
发布完成后，必须立即执行 `gh release view v<version> --json tagName,name,isDraft,isPrerelease,url,body,assets`，核对标题、标签、两个附件、`body` 多行排版及全部 PR 链接完整无误后才算完成。

---

## 集中打测试包

普通 PR 和分支推送按改动范围跑检查，不生成安装包。一批修复合并后，经维护者同意再打测试包。

1. 打开 [Actions → Desktop (Linux, Windows)](https://github.com/Markhhyu/ClearRoll/actions/workflows/desktop.yml)，点击 **Run workflow**，选 `main`。
2. 在 `package_target` 中选择平台。默认 `none` 只做检查，`windows` 生成 Windows x64 安装包及 SHA-256，`linux` 生成 .deb 和 AppImage，`both` 同时生成两端安装包。
3. 保持 `publish_windows` **未勾选**，点击 **Run workflow**。核对运行记录中的提交号，在 **Artifacts** 下载 `clearroll-windows-x64` 或 `clearroll-linux-x64`。安装包产物保留 14 天。

Windows 打包作业包含静默安装验收。Linux 打包作业用发布模式程序跑 CLI/MCP 对照。推送 `v*` 标签仍构建两端安装包，不自动发布。

## 三、稳定版发布 vs 预发布通道

### 1. 稳定版（正式发布）
按 `RELEASES.md` 中的完整步骤执行 `gh release create`：
- `--title "ClearRoll $version"`，标签 `v$version`
- 上传 `ClearRoll-<version>-x64-setup.exe` 与同名 `.sha256` 校验文件。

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

打包前确保宿主目录齐备：`clearroll-host.exe`、`engine\`、`onnxruntime.dll`、`DirectML.dll`（详见 `desktop/docs/WINDOWS-INSTALLER.md`）。本机若使用 GNU Rust 工具链，先设置 `$env:CLEARROLL_WIN_TOOLCHAIN = 'gnu'`（兼容 `SPEKTRALAB_WIN_TOOLCHAIN`）。

```powershell
# 1. 构建安装包 -> desktop/release/windows/ClearRoll-<version>-x64-setup.exe + .sha256
cd desktop
npm run package:windows

# 2. 静默安装（与 CI 一致，$p.ExitCode 须为 0）
$setup = Get-Item .\desktop\release\windows\ClearRoll-<version>-x64-setup.exe
$p = Start-Process $setup.FullName -ArgumentList '/S' -Wait -PassThru
$p.ExitCode
```

安装目录位于 `%LOCALAPPDATA%\ClearRoll` 或 `%ProgramFiles%\ClearRoll`（由 `tauri.conf.json` 的 `productName` 与 `installMode: "both"` 决定），须包含：
- `clearroll.exe`、`clearroll-host.exe`
- `engine\`（含 `vulkan\` 子目录）
- `onnxruntime.dll` 与 `DirectML.dll`（与宿主同目录）

### 关键交付门禁（必跑）
```powershell
# 3. 检查宿主 DLL 导入表（严防 v3.0.0 缺少 MinGW 运行库启动闪退）
objdump -p <安装目录>\clearroll-host.exe
```
- **通过标准**：`DLL Name` 只允许出现 Windows 系统 DLL，**绝对不能出现** `libgcc_s_seh-1.dll`、`libstdc++-6.dll`、`libwinpthread-1.dll`、`libgomp-1.dll`、`libdl.dll`。

```powershell
# 4. 用 CI 同一条探针验证已安装宿主
py -3 .github/scripts/host_hello.py `
  --host <安装目录>\clearroll-host.exe `
  --resources <安装目录>\engine
```
- **通过标准**：退出码 `0` 且正常返回 `hello`。

在有 Vulkan 的 Windows 测试机上，从仓库根目录运行应用级验收。传入已安装的候选版本和一张有正常曝光余量的 Bayer RAW。套件会复制样张并使用隔离的应用数据与 WebView2 目录。

```powershell
node desktop/scripts/live-verify.mjs --suite installed `
  --exe "<安装目录>\clearroll.exe" --photo "<测试样张>.DNG" --out "<验收输出目录>"
```

核对 `report.json` 中三项均通过：打包 WebView 用 Vulkan 打开 RAW，曝光改变实际预览像素并导出 TIFF，应用正常退出和重启后从磁盘恢复曝光。普通 CI 的安装和 `hello` 检查仍可在没有 Vulkan 的环境运行。

5. **实机启停与卸载**：从开始菜单或双击打开 ClearRoll，窗口正常显示；运行 `<安装目录>\uninstall.exe /S`，确认安装目录与开始菜单快捷方式均已彻底移除。
