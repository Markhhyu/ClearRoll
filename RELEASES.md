# Windows releases

Markhhyu maintains the stable Windows line in this repository. Stable tags use
`v<major>.<minor>.<patch>`. The earliest tags (`v1.3.4-beta.3-win.1` and
`-win.2`) remain available in the release history. Small changes can land on
`main` between releases.

## Publish a stable installer

没有维护者明确要求，不要发布。不要跑下面的 `gh release create`，也不要手动触发
`publish_windows`。合入 `main` 不是发布。

版本号是 SemVer `X.Y.Z`：只修问题加补丁号，有新功能加次版本号，大改加主版本号。
一次改齐这些文件，数字必须相同：`desktop/package.json`、`desktop/package-lock.json`
顶部的两处 version、`desktop/src-tauri/tauri.conf.json`、Tauri `Cargo.toml` 与
`Cargo.lock` 里 `clearroll` 的 version，以及 `CITATION.cff`。

1. Update the app version in `desktop/package.json`, both root version entries in
   `desktop/package-lock.json`, `desktop/src-tauri/tauri.conf.json`, the app
   entries in the Tauri `Cargo.toml` and `Cargo.lock`, and `CITATION.cff`. Add a
   History entry with `### 中文` followed by `### English`. Start each language
   with a short summary. Group changes under `#### New features`, `#### Improvements`,
   `#### Bug fixes` and `#### Other changes`, omitting empty groups. Within each
   group indent each level-five feature heading with one `&emsp;` after the marker,
   as in `##### &emsp;Photo selection and editing`.
   Combine related work and link every relevant PR at the end of each item.
   Match the order and PR links across languages. For large releases, include
   a [PR index](docs/releases/4.0.0.md). Start any internal notes after the English
   section with a separate level-three heading. See the [bilingual example](docs/RELEASE-RUNBOOK.md).
2. Run the desktop and engine checks on the release commit on `main`, including the
   reference comparisons for changes to film simulation. The Windows package
   job in [desktop.yml](.github/workflows/desktop.yml) builds the installer,
   verifies its checksum, installs it silently and starts the installed host.
   To package a staged host locally, run `npm ci` and `npm run package:windows`
   in `desktop/`. See the [installer guide](desktop/docs/WINDOWS-INSTALLER.md).
3. Push the stable version tag on the verified commit to run packaging. Download the `clearroll-windows-x64` Actions artifact from that commit, or
   use the verified files in `desktop/release/windows/`. Publish the installer
   and its matching checksum together. The installer is named
   `ClearRoll-<version>-x64-setup.exe`; releases up to v2.3.0 shipped as
   `SpektraLab-Windows-Markhhyu-<version>-x64-setup.exe`.
4. From the repository root in Bash, set `version` to the app version and
   `dist` to the directory containing the verified files. With a clean checkout
   of the tested commit, verify the checksum and publish the bilingual notes:

   ```bash
   version=$(node -p "require('./desktop/package.json').version")
   dist=desktop/release/windows
   name="ClearRoll-${version}-x64-setup.exe"
   (cd "$dist" && sha256sum --check "$name.sha256") || exit 1
   notes=$(mktemp)
   python scripts/release_notes.py "$version" > "$notes" || exit 1
   gh release create "v$version" --verify-tag --draft --target "$(git rev-parse HEAD)" \
       --title "ClearRoll $version" --notes-file "$notes" \
       "$dist/$name" "$dist/$name.sha256"
   ```

The tag stays `vX.Y.Z`. The GitHub title is `ClearRoll X.Y.Z`, as on v3.0.0,
not `vX.Y.Z`. On the maintainer's PC, `python` on `PATH` is the WindowsApps
stub; use `py -3 scripts/release_notes.py` there.

For releases with an approved optional model pack, attach its ZIP and
matching SHA-256 file to the same draft. In 4.0.0 this is
`ClearRoll-model-birefnet-lite-fp16-1.0.1-win-x64.zip`. Check the
[runbook](docs/RELEASE-RUNBOOK.md) and [signed index](packs/index.json).
Inspect the draft immediately with `gh release view "v$version" --json tagName,name,isDraft,isPrerelease,url,body,assets`.
Verify every digest, both languages and all PR links. Once the assets are complete,
run `gh release edit "v$version" --draft=false --latest` and repeat the checks.

The current desktop identifier is `app.clearroll.desktop`. Back up the library
and sidecars before migrating an older SpektraLab installation.

The v1.9.5 release also keeps the earlier `SpektraLab_1.9.5_x64-setup.exe`
link. Both installer names on that release contain the same bytes.

## The other path is a prerelease, and only when asked

`.github/workflows/desktop.yml` job `release-windows` (Publish the Windows
pre-release) does not run on a push or a pull request. It runs only when all
of these are true: `workflow_dispatch`, `github.ref` is
`refs/heads/main`, the input `publish_windows` is true, and every
needed job succeeded (`engine-linux`, `engine-windows-cross`,
`engine-windows-msvc`, `desktop-checks`, `desktop-windows-msvc`,
`package-linux`, `package-windows`).

`.github/scripts/windows-release.mjs` rejects a plain `X.Y.Z`. The version
must match `X.Y.Z-alpha.N`, `X.Y.Z-beta.N` or `X.Y.Z-rc.N`. The tag is
`clearroll-windows-v` plus that version, not `vX.Y.Z`. The release is
created as a draft prerelease and then published with `--prerelease` and
`--latest=false`. Notes come from `desktop/docs/releases/<channel>.md`
(for `1.3.4-beta.3`, `desktop/docs/releases/beta.3.md`), not from
`scripts/release_notes.py`. This path does not publish a stable release.

## History

### v4.1.0 — 整组选片和连续试片 / Group review and film comparisons

### 中文

ClearRoll 4.1.0 支持从一组照片里选出定调片，固定参考图，再逐张检查剩下的照片。选片时可以看清焦点，试片时可以在同一位置对比两套胶片效果。保存、粘贴和导出也增加了检查，减少换片后写错照片的风险。

#### 新增功能

##### &emsp;选片和审片

- 在图库多选照片后，单张打标只影响当前照片。定调片和只读参考图可以分别固定。同步前可预览曲线和 HSL 的差异，并单独查看被筛选隐藏的目标。 ([#408](https://github.com/Markhhyu/ClearRoll/pull/408), [#419](https://github.com/Markhhyu/ClearRoll/pull/419))
- 在胶片条上标记「已审」，用「下一张待审」跳到组内还没看过的照片。筛选隐藏的待审照片单独计数。结束定调后进度清空，星级和编辑记录保持不变。 ([#427](https://github.com/Markhhyu/ClearRoll/pull/427))
- 在图库单图、对比和多图筛选中，点击眼睛或发丝就能查看该处的原始尺寸细节。再次点击局部或选择「适合窗口」即可返回。 ([#420](https://github.com/Markhhyu/ClearRoll/pull/420))

##### &emsp;胶片试片

- 普通单张负片可以连续试胶片、相纸和印放曝光。固定 A，带着 B 的选择切换页面。一次采用整套组合，也能一步撤销。 ([#415](https://github.com/Markhhyu/ClearRoll/pull/415))
- 在试片台点击 A 或 B 画面中的一个细节，两边会按各自的设置显示同一位置的原始尺寸画面，方便比较颗粒和纹理。 ([#424](https://github.com/Markhhyu/ClearRoll/pull/424))

#### 体验优化

##### &emsp;图库布局

- 图库的左右侧栏可以单独收起并记住布局。网格重排时尽量让正在看的照片留在视野内，编辑页的侧栏布局独立保存。 ([#365](https://github.com/Markhhyu/ClearRoll/pull/365))

##### &emsp;打样和导出

- 打样和导出前逐张检查处理版本。遇到 PV2 不兼容的 Cineon、数字中间片或半格拼接，其他兼容照片仍可继续。被拦下的照片可以单独刷新设置，确认后重新导出。 ([#414](https://github.com/Markhhyu/ClearRoll/pull/414))

#### 问题修复

##### &emsp;编辑和保存

- 换片或继续手动调整后，迟到的自动配光结果不会再覆盖当前编辑。 ([#405](https://github.com/Markhhyu/ClearRoll/pull/405))
- 同一张照片被其他编辑更新后，过期的保存请求不会再覆盖新记录。半格照片保存时也会检查对应的编辑记录。 ([#411](https://github.com/Markhhyu/ClearRoll/pull/411))
- 粘贴和同步设置时保留未选图层、其他版本和快照。修复部分照片保存并重开后，因日期后背没有匹配画幅而跳过粘贴的问题。 ([#417](https://github.com/Markhhyu/ClearRoll/pull/417), [#428](https://github.com/Markhhyu/ClearRoll/pull/428))

##### &emsp;RAW 和输出

- 快速换片或退出原始尺寸查看时，取消请求现在能传到相应的 RAW 打开、重新解码或缩略图任务。 ([#429](https://github.com/Markhhyu/ClearRoll/pull/429))
- 手动指定的机身或镜头没有匹配项时，保留输入并提示校正不可用。照片可以重新打开，也不会继续套用上次的校正。 ([#430](https://github.com/Markhhyu/ClearRoll/pull/430))
- 修复筛选后「导出当前照片」可能写出另一张照片的问题。定调组或筛选范围发生变化时，旧的批量选择不会直接用于导出。 ([#422](https://github.com/Markhhyu/ClearRoll/pull/422))

##### &emsp;CLI 和 MCP

- MCP 保存前会复核同一次会话中已比较的照片。双图比较统一尺寸，并返回候选图和基准图。写入回执区分已保存、未写入和结果未知，便于判断是否需要复核。 ([#434](https://github.com/Markhhyu/ClearRoll/pull/434))

##### &emsp;模型下载

- 打开可用模型列表或安装模型时，如果目录或签名服务短时返回 503，应用会自动重试，最多两次。出错时可分辨是目录、签名还是模型文件下载失败。 ([#437](https://github.com/Markhhyu/ClearRoll/pull/437))

#### 其他变更

##### &emsp;验证和原型

- 补充试片、同步目标、字段保护和竞争保存的回归用例，改进小窗口布局和相机预览测试的稳定性。 ([#409](https://github.com/Markhhyu/ClearRoll/pull/409), [#423](https://github.com/Markhhyu/ClearRoll/pull/423))
- 补充导出队列与当前设置的差异检查，以及逐张判断批量同步能否撤销的内部逻辑。桌面端尚未提供批量撤销入口。 ([#410](https://github.com/Markhhyu/ClearRoll/pull/410), [#412](https://github.com/Markhhyu/ClearRoll/pull/412))
- 文档中加入两套可离线体验的人像工作区原型，用于比较单图和固定参考图布局。正式界面保持不变。 ([#413](https://github.com/Markhhyu/ClearRoll/pull/413))

##### &emsp;文档和社区

- 更新摄影工作流规划和贡献指南，明确实拍样本选择、写入安全和整组照片的 MCP 验收方法。 ([#431](https://github.com/Markhhyu/ClearRoll/pull/431), [#435](https://github.com/Markhhyu/ClearRoll/pull/435))
- 更新中英文 README 中的微信群二维码和有效期。 ([#377](https://github.com/Markhhyu/ClearRoll/pull/377))

##### &emsp;版本和发布

- 同步 4.1.0 的应用版本、安装包版本和发布说明。 ([#439](https://github.com/Markhhyu/ClearRoll/pull/439))

### English

ClearRoll 4.1.0 lets you pick a key image for a set, pin a reference and work through the remaining photos. Check focus in the library and compare two film looks at the same spot at 100%. New checks help keep saves, pasted settings and exports tied to the intended photo.

#### New features

##### &emsp;Photo selection and review

- When several photos are selected, a single-photo flag applies only to the current image. Pin a key image and a read-only reference independently. Preview curves and HSL differences before syncing, with filtered-out targets listed separately. ([#408](https://github.com/Markhhyu/ClearRoll/pull/408), [#419](https://github.com/Markhhyu/ClearRoll/pull/419))
- Mark photos as reviewed on the filmstrip and use the next-unreviewed action to move through the group. Hidden pending photos have a separate count. Ending the session clears review progress and leaves ratings and edits intact. ([#427](https://github.com/Markhhyu/ClearRoll/pull/427))
- Click an eye or a strand of hair to inspect it at 100% in single-photo, comparison and survey views. Click the detail again or choose Fit to return. ([#420](https://github.com/Markhhyu/ClearRoll/pull/420))

##### &emsp;Film comparisons

- For a single negative, keep A fixed and carry B across film, paper and print exposure choices. Apply the combination in one step and undo it in one step. ([#415](https://github.com/Markhhyu/ClearRoll/pull/415))
- Click a detail in either A or B to see the same area rendered at 100% with each set of settings. Compare grain and texture side by side. ([#424](https://github.com/Markhhyu/ClearRoll/pull/424))

#### Improvements

##### &emsp;Library layout

- Collapse either library sidebar independently. The library remembers its layout separately from the editor and keeps the current photo in view where possible as the grid reflows. ([#365](https://github.com/Markhhyu/ClearRoll/pull/365))

##### &emsp;Proofing and export

- Proofing and export check the process version for each photo. If PV2 is incompatible with Cineon, a digital intermediate or a half-frame composite, compatible photos can still proceed. Refresh the blocked photo’s settings and confirm them before exporting it separately. ([#414](https://github.com/Markhhyu/ClearRoll/pull/414))

#### Bug fixes

##### &emsp;Editing and saving

- Late auto-balancing results no longer overwrite edits after you switch photos or make further adjustments. ([#405](https://github.com/Markhhyu/ClearRoll/pull/405))
- Stale saves can no longer overwrite newer edits to the same photo. Half-frame saves also check that they still belong to the intended edit. ([#411](https://github.com/Markhhyu/ClearRoll/pull/411))
- Paste and sync preserve unselected layers, other versions and snapshots. Reopening a saved photo with no matching date-back format no longer causes settings to be skipped on paste. ([#417](https://github.com/Markhhyu/ClearRoll/pull/417), [#428](https://github.com/Markhhyu/ClearRoll/pull/428))

##### &emsp;RAW and output

- When you switch photos quickly or leave the 100% view, cancellation now reaches the matching RAW open, re-decode or thumbnail task. ([#429](https://github.com/Markhhyu/ClearRoll/pull/429))
- If a manually entered camera or lens has no match, ClearRoll keeps your entry and reports that correction is unavailable. The photo reopens without reusing the previous correction. ([#430](https://github.com/Markhhyu/ClearRoll/pull/430))
- Export Current Photo now writes the photo you are viewing even after filtering. Changing the group or filter prevents an outdated batch selection from being used for export. ([#422](https://github.com/Markhhyu/ClearRoll/pull/422))

##### &emsp;CLI and MCP

- MCP rechecks photos compared in the same session before saving. Comparisons use matching dimensions and return both candidate and baseline images. Write receipts distinguish saved, not written and unknown outcomes. ([#434](https://github.com/Markhhyu/ClearRoll/pull/434))

##### &emsp;Model downloads

- When listing or installing models, ClearRoll retries up to twice if the catalog or signature request returns HTTP 503. Errors identify whether the catalog, signature or model file failed. ([#437](https://github.com/Markhhyu/ClearRoll/pull/437))

#### Other changes

##### &emsp;Testing and prototypes

- Added regression cases for film comparisons, sync targets, field preservation and competing saves. Stabilized small-window layout and camera preview tests. ([#409](https://github.com/Markhhyu/ClearRoll/pull/409), [#423](https://github.com/Markhhyu/ClearRoll/pull/423))
- Added internal checks for differences between queued and current export settings and for whether a sync could be undone per photo. Batch undo is not yet available in the desktop interface. ([#410](https://github.com/Markhhyu/ClearRoll/pull/410), [#412](https://github.com/Markhhyu/ClearRoll/pull/412))
- The documentation includes two offline portrait workspace prototypes for comparing single-image and pinned-reference layouts. The shipping interface is unchanged. ([#413](https://github.com/Markhhyu/ClearRoll/pull/413))

##### &emsp;Documentation and community

- Updated the photography roadmap and contributor guidance on camera selection, safe writes and MCP testing across a set of photos. ([#431](https://github.com/Markhhyu/ClearRoll/pull/431), [#435](https://github.com/Markhhyu/ClearRoll/pull/435))
- Updated the WeChat group QR code and expiry date in both READMEs. ([#377](https://github.com/Markhhyu/ClearRoll/pull/377))

##### &emsp;Release

- Synchronized the app version, installer version and release notes for 4.1.0. ([#439](https://github.com/Markhhyu/ClearRoll/pull/439))

### v4.0.2 — 图库与 RAW 浏览 / Library and RAW browsing

### 中文

ClearRoll 4.0.2 将样片从“所有照片”中分开。修图后返回图库时，可以从刚才的位置继续选片。快速切换 RAW 时，画布和选中的照片保持一致。

#### 体验优化

##### &emsp;图库与选片

- 从编辑页返回图库时，保留刚编辑的照片和网格滚动位置。 ([#313](https://github.com/Markhhyu/ClearRoll/pull/313))
- 连续浏览 RAW 时，程序会取消过时的处理请求，复用已读取的数据，并按当前视野读取原尺寸细节。 ([#328](https://github.com/Markhhyu/ClearRoll/pull/328), [#331](https://github.com/Markhhyu/ClearRoll/pull/331))

#### 问题修复

##### &emsp;样片与照片管理

- 样片不再出现在“所有照片”、普通文件夹和图库搜索结果中。从文件添加样片时，图库停留在原来的位置。移出样片库后，照片会回到“所有照片”，原文件和已有的拍摄素材分配不变。 ([#344](https://github.com/Markhhyu/ClearRoll/pull/344))

##### &emsp;画布与窗口

- 修复快速前后换片时，较早的预览或 1:1 细节可能覆盖当前照片的问题。 ([#328](https://github.com/Markhhyu/ClearRoll/pull/328), [#331](https://github.com/Markhhyu/ClearRoll/pull/331))
- 修复 Windows 上每次重新启动后窗口可用高度可能减少一行菜单高度的问题。 ([#332](https://github.com/Markhhyu/ClearRoll/pull/332))

#### 其他变更

##### &emsp;构建与维护

- 更新桌面端及 Tauri 依赖，统一使用 Node.js 26 运行持续集成，将最低 Rust 版本调整为 1.94。 ([#318](https://github.com/Markhhyu/ClearRoll/pull/318), [#327](https://github.com/Markhhyu/ClearRoll/pull/327), [#330](https://github.com/Markhhyu/ClearRoll/pull/330))
- 调整双语发布说明的分类和标题缩进，方便按功能查找变更。 ([#311](https://github.com/Markhhyu/ClearRoll/pull/311), [#312](https://github.com/Markhhyu/ClearRoll/pull/312))
- 更新开发协作指南，说明分支交付、合并后清理以及如何用 Orca 启动和恢复任务。 ([5d35a80](https://github.com/Markhhyu/ClearRoll/commit/5d35a801e86e279c2f185371f2fd177f8ea03ba5), [4b2249a](https://github.com/Markhhyu/ClearRoll/commit/4b2249a2256fc0403bd70c2ff2ece9b14a25acae), [dad5c80](https://github.com/Markhhyu/ClearRoll/commit/dad5c80edd358158ee534f68c749c5bae633515b), [58669c9](https://github.com/Markhhyu/ClearRoll/commit/58669c9537dcfe1a0959b0d37455d24cb7ad20c5), [c0f2c1d](https://github.com/Markhhyu/ClearRoll/commit/c0f2c1daf0f460d81049c4f5f837df0f1930f94a))
- 同步 4.0.2 的应用版本、安装包版本和发布说明。 ([#347](https://github.com/Markhhyu/ClearRoll/pull/347))

### English

ClearRoll 4.0.2 keeps references separate from All Photographs. Return to your spot in the library after editing and keep the canvas on the selected RAW photo when switching quickly.

#### Improvements

##### &emsp;Library and selection

- Returning from the editor restores the photo you just edited and your scroll position in the grid. ([#313](https://github.com/Markhhyu/ClearRoll/pull/313))
- When browsing RAW files in succession, ClearRoll cancels outdated requests, reuses data it has already read and loads full-resolution detail for the visible area. ([#328](https://github.com/Markhhyu/ClearRoll/pull/328), [#331](https://github.com/Markhhyu/ClearRoll/pull/331))

#### Bug fixes

##### &emsp;References and photo management

- References no longer appear in All Photographs, ordinary folders or library search results. Adding reference files keeps your place in the library. Removing a reference returns it to All Photographs and preserves the original file and existing shot assignments. ([#344](https://github.com/Markhhyu/ClearRoll/pull/344))

##### &emsp;Canvas and window

- Fixed older previews or 1:1 detail views replacing the selected photo when moving quickly back and forth. ([#328](https://github.com/Markhhyu/ClearRoll/pull/328), [#331](https://github.com/Markhhyu/ClearRoll/pull/331))
- Fixed a Windows issue that could shrink the usable window height by one menu row on each restart. ([#332](https://github.com/Markhhyu/ClearRoll/pull/332))

#### Other changes

##### &emsp;Build and maintenance

- Updated desktop and Tauri dependencies, standardized CI on Node.js 26 and raised the minimum Rust version to 1.94. ([#318](https://github.com/Markhhyu/ClearRoll/pull/318), [#327](https://github.com/Markhhyu/ClearRoll/pull/327), [#330](https://github.com/Markhhyu/ClearRoll/pull/330))
- Grouped bilingual release notes by feature and indented headings to make changes easier to find. ([#311](https://github.com/Markhhyu/ClearRoll/pull/311), [#312](https://github.com/Markhhyu/ClearRoll/pull/312))
- Updated contributor instructions for branch delivery, cleanup after merging, and starting or resuming work with Orca. ([5d35a80](https://github.com/Markhhyu/ClearRoll/commit/5d35a801e86e279c2f185371f2fd177f8ea03ba5), [4b2249a](https://github.com/Markhhyu/ClearRoll/commit/4b2249a2256fc0403bd70c2ff2ece9b14a25acae), [dad5c80](https://github.com/Markhhyu/ClearRoll/commit/dad5c80edd358158ee534f68c749c5bae633515b), [58669c9](https://github.com/Markhhyu/ClearRoll/commit/58669c9537dcfe1a0959b0d37455d24cb7ad20c5), [c0f2c1d](https://github.com/Markhhyu/ClearRoll/commit/c0f2c1daf0f460d81049c4f5f837df0f1930f94a))
- Synchronized the app version, installer version and release notes for 4.0.2. ([#347](https://github.com/Markhhyu/ClearRoll/pull/347))

### v4.0.1 — 从选片到发布 / From selection to sharing

### 中文

ClearRoll 4.0.1 新增创作项目、发布草稿和人像配光。图库支持用 Ctrl + 滚轮缩放缩略图，横图和竖图都能看全构图。

#### 新增功能

##### &emsp;选片和修图

- 新增 Agent 选片功能。授权后，Agent 可在当前图库中对相似照片分组、提出选片建议。确认后可批量设置旗标和星级，也能撤销。 ([#309](https://github.com/Markhhyu/ClearRoll/pull/309))
- 新增样片管理，可按标签或项目查找参考图，让 Agent 参照样片调色并预览效果。 ([#309](https://github.com/Markhhyu/ClearRoll/pull/309))
- 新增人像配光，支持手动定位人脸或自动检测。批量处理时可逐张对比补光前后的效果，只应用到选中的照片。 ([#309](https://github.com/Markhhyu/ClearRoll/pull/309), [#310](https://github.com/Markhhyu/ClearRoll/pull/310))

##### &emsp;整理和发布作品

- 新增「创作项目」，把拍摄计划、原片、调色版本和导出成片关联起来。拍摄计划支持用 Markdown 导入和导出。 ([#305](https://github.com/Markhhyu/ClearRoll/pull/305), [#309](https://github.com/Markhhyu/ClearRoll/pull/309))
- 新增「发布草稿」，支持为小红书、抖音、微信公众号、Instagram 和知乎分别排图、选封面、写文案，并提供话题和配乐建议。草稿保存在本机，不会自动发布。 ([#306](https://github.com/Markhhyu/ClearRoll/pull/306))
- 新增成片发布记录，可按平台查看哪些照片已发布、哪些还没发。Agent 也能通过 CLI 和 MCP 管理项目、准备草稿和记录发布状态。 ([#307](https://github.com/Markhhyu/ClearRoll/pull/307))

#### 体验优化

##### &emsp;图库缩放

- 图库支持按住 **Ctrl** 滚动鼠标滚轮调整缩略图大小。缩放时选中的照片保持可见，重新打开后沿用上次的缩略图大小。 ([#308](https://github.com/Markhhyu/ClearRoll/pull/308))

##### &emsp;人像配光

- 人脸检测模型可按需下载。在「设置 → 内容包 → 查看可用内容包」安装 **YuNet + MediaPipe Face Landmarker**（约 4 MB）后，即可离线使用「自动找脸配光」。手动配光无需下载。 ([#310](https://github.com/Markhhyu/ClearRoll/pull/310))

#### 问题修复

##### &emsp;图库缩略图

- 修复图库缩略图裁掉画面边缘的问题，横图和竖图均按原片比例完整显示。 ([#308](https://github.com/Markhhyu/ClearRoll/pull/308))

##### &emsp;发布草稿

- 修复 Windows 上发布草稿中的成片预览可能显示为空白的问题。 ([#306](https://github.com/Markhhyu/ClearRoll/pull/306))

#### 其他变更

##### &emsp;文档与社区

- 精简中英文首页，加入 Kodak Vision3 50D 的两种冲印效果示例，更新微信群二维码并添加抖音码。移除 4.0.0 发布说明中重复的语言导航。 ([#301](https://github.com/Markhhyu/ClearRoll/pull/301), [#302](https://github.com/Markhhyu/ClearRoll/pull/302), [#303](https://github.com/Markhhyu/ClearRoll/pull/303))
- 更新协作手册，明确多会话并行开发、分支清理、测试和集中打包规则。 ([#304](https://github.com/Markhhyu/ClearRoll/pull/304))

### English

ClearRoll 4.0.1 adds creative projects, post drafts and portrait lighting. Library thumbnails now show the full frame in both orientations. Hold Ctrl and scroll to resize them.

#### New features

##### &emsp;Photo selection and editing

- Give an Agent access to the open library to group similar shots and suggest picks. Review the suggestions, apply flags and ratings in bulk, or undo the last change. ([#309](https://github.com/Markhhyu/ClearRoll/pull/309))
- Organize reference photos by tag or project. Ask an Agent to match a reference and preview the grade. ([#309](https://github.com/Markhhyu/ClearRoll/pull/309))
- Position portrait lighting manually or detect a face automatically. Compare before and after previews for each photo in a batch and apply lighting only to selected shots. ([#309](https://github.com/Markhhyu/ClearRoll/pull/309), [#310](https://github.com/Markhhyu/ClearRoll/pull/310))

##### &emsp;Organizing and sharing photos

- Link a shoot plan, originals, grades and finished exports in a creative project. Import and export plans as Markdown. ([#305](https://github.com/Markhhyu/ClearRoll/pull/305), [#309](https://github.com/Markhhyu/ClearRoll/pull/309))
- Prepare separate drafts for Xiaohongshu, Douyin, WeChat Official Accounts, Instagram and Zhihu. Arrange photos, choose covers, write captions and get topic and music suggestions. Drafts stay local until you post them yourself. ([#306](https://github.com/Markhhyu/ClearRoll/pull/306))
- Track which exports you’ve published on each platform and which are still waiting. Agents can also manage projects, prepare drafts and record publication status through the CLI and MCP. ([#307](https://github.com/Markhhyu/ClearRoll/pull/307))

#### Improvements

##### &emsp;Library zoom

- Hold **Ctrl** and scroll to resize library thumbnails. The selected photo stays in view as you zoom. ClearRoll remembers the thumbnail size the next time you open the library. ([#308](https://github.com/Markhhyu/ClearRoll/pull/308))

##### &emsp;Portrait lighting

- Download face detection models on demand. In Settings → Content Packs, check for available packs and install **YuNet + MediaPipe Face Landmarker** (about 4 MB) for offline automatic portrait lighting. Manual lighting needs no download. ([#310](https://github.com/Markhhyu/ClearRoll/pull/310))

#### Bug fixes

##### &emsp;Library thumbnails

- Fixed library thumbnails cropping the edges of photos. Landscape and portrait shots now fit the frame at their original aspect ratio. ([#308](https://github.com/Markhhyu/ClearRoll/pull/308))

##### &emsp;Post drafts

- Fixed an issue on Windows where previews of exported photos could appear blank in post drafts. ([#306](https://github.com/Markhhyu/ClearRoll/pull/306))

#### Other changes

##### &emsp;Documentation and community

- Simplified both READMEs, added two Kodak Vision3 50D print examples, refreshed the WeChat group QR code and added a Douyin code. Removed duplicate language links from the 4.0.0 release notes. ([#301](https://github.com/Markhhyu/ClearRoll/pull/301), [#302](https://github.com/Markhhyu/ClearRoll/pull/302), [#303](https://github.com/Markhhyu/ClearRoll/pull/303))
- Updated the contributor guide to cover parallel work, branch cleanup, testing and when to build installers. ([#304](https://github.com/Markhhyu/ClearRoll/pull/304))

### v4.0.0 — 主体蒙版、线性冲印与批量导出 / Subject masks, linear printing and batch export

### 中文

ClearRoll 4.0 让你在同一张原片上试用不同的胶片和相纸，再挑出喜欢的版本批量导出。这次还改进了主体分割和智能消除，减少了返回图库和导出时的重复等待。升级后，之前修好的照片继续沿用原来的成像方式。

#### 新增功能

##### &emsp;图库选片与版本管理

- 选片时可以放大看细节，也可以固定一张参考图，逐张比较同一组照片的构图、表情和清晰度。 ([#148](https://github.com/Markhhyu/ClearRoll/pull/148), [#149](https://github.com/Markhhyu/ClearRoll/pull/149))
- 图库可以按文件夹逐层浏览，还能按镜头、ISO 和用过的胶片筛选照片。 ([#147](https://github.com/Markhhyu/ClearRoll/pull/147), [#150](https://github.com/Markhhyu/ClearRoll/pull/150), [#151](https://github.com/Markhhyu/ClearRoll/pull/151))
- 同一张原片可以试几种修法，不用复制文件。用「虚拟副本」分别调整，满意时存成快照，以后随时可以恢复。 ([#142](https://github.com/Markhhyu/ClearRoll/pull/142), [#143](https://github.com/Markhhyu/ClearRoll/pull/143))
- 可以手动导入和导出 XMP 文件，在图库与其他软件之间交换照片的元数据。 ([#152](https://github.com/Markhhyu/ClearRoll/pull/152))

##### &emsp;胶片、相纸与冲印

- 选好胶片后，可以保持其他设置不变，只换相纸看效果。拿不准曝光时，用试曝光条并排比较同一区域的明暗。 ([#140](https://github.com/Markhhyu/ClearRoll/pull/140), [#141](https://github.com/Markhhyu/ClearRoll/pull/141))
- 可以按照片选择成像版本，旧照片继续沿用原来的效果。复制编辑或换用命令行处理时，成像版本会跟着配方一起保存。 ([#100](https://github.com/Markhhyu/ClearRoll/pull/100), [#111](https://github.com/Markhhyu/ClearRoll/pull/111), [#118](https://github.com/Markhhyu/ClearRoll/pull/118), [#119](https://github.com/Markhhyu/ClearRoll/pull/119), [#129](https://github.com/Markhhyu/ClearRoll/pull/129))
- 新的线性冲印流程保留更多调色前的亮暗信息。预览和全尺寸输出使用同一份冲印结果，减少两者之间的差异。 ([#114](https://github.com/Markhhyu/ClearRoll/pull/114), [#115](https://github.com/Markhhyu/ClearRoll/pull/115), [#116](https://github.com/Markhhyu/ClearRoll/pull/116), [#117](https://github.com/Markhhyu/ClearRoll/pull/117))
- 拍立得边框等样式可以按照片保存，切换照片后再回来，仍能看到当时选好的样式。 ([#139](https://github.com/Markhhyu/ClearRoll/pull/139))

##### &emsp;相机校正与调色

- 可用相机配置校正不同光线下的颜色，读取 DNG 内嵌配置，也能手动选择镜头来校正暗角等问题。 ([#255](https://github.com/Markhhyu/ClearRoll/pull/255), [#256](https://github.com/Markhhyu/ClearRoll/pull/256), [#257](https://github.com/Markhhyu/ClearRoll/pull/257), [#260](https://github.com/Markhhyu/ClearRoll/pull/260))
- 在第二版成像流程中，可以用四区曲线调整明暗，单独调整八组颜色，给阴影、中间调和高光分别上色，也可以用吸管取中性灰来校正白平衡。 ([#189](https://github.com/Markhhyu/ClearRoll/pull/189), [#196](https://github.com/Markhhyu/ClearRoll/pull/196), [#197](https://github.com/Markhhyu/ClearRoll/pull/197), [#203](https://github.com/Markhhyu/ClearRoll/pull/203))
- 可以在调色面板选择三维 LUT，给照片套用一组颜色映射。软件会记住具体版本，预览、软打样和导出都使用同一份。 ([#207](https://github.com/Markhhyu/ClearRoll/pull/207), [#208](https://github.com/Markhhyu/ClearRoll/pull/208), [#209](https://github.com/Markhhyu/ClearRoll/pull/209), [#210](https://github.com/Markhhyu/ClearRoll/pull/210))

##### &emsp;蒙版与局部修图

- 新增 BiRefNet Lite，帮助把人物或物体从背景中分离出来。打开「设置 → 内容包 → 查看可用内容包」即可安装推荐模型。它和 ISNet 可以同时保留，启用一个会自动停用另一个。 ([#91](https://github.com/Markhhyu/ClearRoll/pull/91), [#97](https://github.com/Markhhyu/ClearRoll/pull/97), [#300](https://github.com/Markhhyu/ClearRoll/pull/300))
- 可以按亮度或颜色选中画面的一部分，再配合渐变或画笔限定范围。按 O 查看蒙版覆盖区域，方便检查有没有漏选。 ([#144](https://github.com/Markhhyu/ClearRoll/pull/144), [#146](https://github.com/Markhhyu/ClearRoll/pull/146), [#156](https://github.com/Markhhyu/ClearRoll/pull/156), [#165](https://github.com/Markhhyu/ClearRoll/pull/165))
- 可以单独为每层蒙版改名或暂时隐藏。除了调整局部清晰度，还能模拟暗房加光和减淡，只压暗或提亮选中的区域。 ([#157](https://github.com/Markhhyu/ClearRoll/pull/157), [#171](https://github.com/Markhhyu/ClearRoll/pull/171), [#254](https://github.com/Markhhyu/ClearRoll/pull/254))
- 去掉小污点时，可以自己指定从哪里取样。仿制画笔直接复制纹理，修复画笔会把边缘与周围画面融合。 ([#204](https://github.com/Markhhyu/ClearRoll/pull/204), [#205](https://github.com/Markhhyu/ClearRoll/pull/205))

##### &emsp;看图与导出

- 通过编辑区右键菜单更快找到常用操作。查看照片时可压暗周围界面，并打开警示检查高光和阴影是否丢失细节。 ([#136](https://github.com/Markhhyu/ClearRoll/pull/136), [#138](https://github.com/Markhhyu/ClearRoll/pull/138))
- 导出时新增 16 位 PNG、WebP、AVIF、JPEG XL 和线性 OpenEXR。需要继续精修时，可以用 16 位 PNG 保留更多色阶。 ([#134](https://github.com/Markhhyu/ClearRoll/pull/134), [#192](https://github.com/Markhhyu/ClearRoll/pull/192), [#193](https://github.com/Markhhyu/ClearRoll/pull/193), [#194](https://github.com/Markhhyu/ClearRoll/pull/194), [#195](https://github.com/Markhhyu/ClearRoll/pull/195))

##### &emsp;自动更新

- Windows 版启动时会检查正式版更新，可在「设置 → 常规」关闭。点击「立即下载」后可以继续修图，校验通过后再由你决定是否安装。 ([#292](https://github.com/Markhhyu/ClearRoll/pull/292), [#293](https://github.com/Markhhyu/ClearRoll/pull/293))

##### &emsp;命令行与 Agent

- 软件随附原生命令行和 MCP 服务。第三方工具可以直接读取照片信息和已有编辑设置，不需要先打开编辑窗口。 ([#126](https://github.com/Markhhyu/ClearRoll/pull/126), [#158](https://github.com/Markhhyu/ClearRoll/pull/158), [#159](https://github.com/Markhhyu/ClearRoll/pull/159), [#160](https://github.com/Markhhyu/ClearRoll/pull/160), [#168](https://github.com/Markhhyu/ClearRoll/pull/168))
- 自动化工具可以列出本机已启用的胶片和相纸。修改其他参数时，照片原来选定的内容包版本会保留。 ([#154](https://github.com/Markhhyu/ClearRoll/pull/154), [#155](https://github.com/Markhhyu/ClearRoll/pull/155), [#271](https://github.com/Markhhyu/ClearRoll/pull/271))
- 通过命令行可以生成 JPEG 预览、分析画面亮度和颜色，也能比较两份配方的效果，无需覆盖原照片。 ([#161](https://github.com/Markhhyu/ClearRoll/pull/161), [#162](https://github.com/Markhhyu/ClearRoll/pull/162), [#163](https://github.com/Markhhyu/ClearRoll/pull/163))
- 可以用脚本完成从显影、保存编辑到导出的操作，也能将编辑恢复到初始状态。 ([#164](https://github.com/Markhhyu/ClearRoll/pull/164), [#166](https://github.com/Markhhyu/ClearRoll/pull/166), [#167](https://github.com/Markhhyu/ClearRoll/pull/167))
- 自动化工具可以修改八色混色器、参数曲线和组合蒙版，参数范围和蒙版层数与桌面端一致。 ([#246](https://github.com/Markhhyu/ClearRoll/pull/246), [#262](https://github.com/Markhhyu/ClearRoll/pull/262), [#263](https://github.com/Markhhyu/ClearRoll/pull/263), [#275](https://github.com/Markhhyu/ClearRoll/pull/275))
- 使用命令行或 MCP 批量处理照片时，预览与导出会带上桌面端保存的 LUT、局部调整和修复画笔效果。 ([#250](https://github.com/Markhhyu/ClearRoll/pull/250), [#261](https://github.com/Markhhyu/ClearRoll/pull/261), [#269](https://github.com/Markhhyu/ClearRoll/pull/269), [#270](https://github.com/Markhhyu/ClearRoll/pull/270))

#### 体验优化

##### &emsp;图库与编辑界面

- 返回图库时，已有的缩略图可以直接使用，只准备缺失或失效的部分，减少反复等待。 ([#153](https://github.com/Markhhyu/ClearRoll/pull/153), [#286](https://github.com/Markhhyu/ClearRoll/pull/286))
- RGB 直方图固定在参数面板上方，能看出哪个颜色通道过亮或过暗。开启「独显」后，只展开正在调整的面板。 ([#92](https://github.com/Markhhyu/ClearRoll/pull/92), [#98](https://github.com/Markhhyu/ClearRoll/pull/98), [#105](https://github.com/Markhhyu/ClearRoll/pull/105), [#137](https://github.com/Markhhyu/ClearRoll/pull/137))
- 统一按钮、选中状态和键盘焦点的配色。编辑页保留当前照片信息和打开错误，不再重复显示胶片条总张数。 ([#178](https://github.com/Markhhyu/ClearRoll/pull/178), [#180](https://github.com/Markhhyu/ClearRoll/pull/180), [#183](https://github.com/Markhhyu/ClearRoll/pull/183), [#288](https://github.com/Markhhyu/ClearRoll/pull/288))

##### &emsp;主体蒙版与智能消除

- 拍合影或远景时，主体蒙版能更好地保留多人和较小的人物。用画笔修边或涂抹消除区域时，笔迹也更跟手。 ([#86](https://github.com/Markhhyu/ClearRoll/pull/86), [#87](https://github.com/Markhhyu/ClearRoll/pull/87), [#89](https://github.com/Markhhyu/ClearRoll/pull/89), [#94](https://github.com/Markhhyu/ClearRoll/pull/94))
- 在编辑时已经算好的全尺寸消除结果，第一次导出就能直接复用。原片、解码设置、模型或笔画有变化，或者缓存已清理时，才需要重新计算。 ([#296](https://github.com/Markhhyu/ClearRoll/pull/296), [#299](https://github.com/Markhhyu/ClearRoll/pull/299))
- 降低了 Windows 上大面积智能消除首次计算超时的概率，也改善了连续处理时从第二张开始明显变慢的问题。 ([#176](https://github.com/Markhhyu/ClearRoll/pull/176), [#297](https://github.com/Markhhyu/ClearRoll/pull/297), [#298](https://github.com/Markhhyu/ClearRoll/pull/298))

##### &emsp;RAW 画质与 HDR 预览

- 使用第二版成像流程处理常见的 Bayer RAW 照片时，改善了过亮区域的细节恢复，减少暗部彩色噪点和高反差边缘的紫边。 ([#198](https://github.com/Markhhyu/ClearRoll/pull/198), [#199](https://github.com/Markhhyu/ClearRoll/pull/199), [#200](https://github.com/Markhhyu/ClearRoll/pull/200), [#201](https://github.com/Markhhyu/ClearRoll/pull/201), [#202](https://github.com/Markhhyu/ClearRoll/pull/202))
- 使用支持 HDR 的 Windows 屏幕时，可以在预览菜单打开 HDR 高光预览，查看亮部峰值。如果没有生效，菜单会说明原因。 ([#244](https://github.com/Markhhyu/ClearRoll/pull/244), [#247](https://github.com/Markhhyu/ClearRoll/pull/247), [#252](https://github.com/Markhhyu/ClearRoll/pull/252), [#266](https://github.com/Markhhyu/ClearRoll/pull/266))

##### &emsp;缩放与渲染速度

- 拖动调色滑块时，软件会利用显卡预览刚才的修改，减少重复传输整张照片的开销。 ([#101](https://github.com/Markhhyu/ClearRoll/pull/101), [#120](https://github.com/Markhhyu/ClearRoll/pull/120), [#121](https://github.com/Markhhyu/ClearRoll/pull/121), [#122](https://github.com/Markhhyu/ClearRoll/pull/122))
- 放大平移时复用已经算好的画面。缩小照片时改进细节采样，减少细密纹理上的锯齿。 ([#124](https://github.com/Markhhyu/ClearRoll/pull/124), [#125](https://github.com/Markhhyu/ClearRoll/pull/125), [#190](https://github.com/Markhhyu/ClearRoll/pull/190), [#191](https://github.com/Markhhyu/ClearRoll/pull/191))
- 支持 Vulkan 1.2 的显卡可以使用新的加速路径。旧显卡仍可使用 Vulkan 1.0，空闲或退出时会保存下次渲染可复用的准备结果。 ([#104](https://github.com/Markhhyu/ClearRoll/pull/104), [#108](https://github.com/Markhhyu/ClearRoll/pull/108))

##### &emsp;日志与隐私

- 排查问题时可以从应用日志看到渲染进程的报错。导出诊断包时会更完整地隐藏个人文件路径，包括带空格的目录名。 ([#85](https://github.com/Markhhyu/ClearRoll/pull/85), [#93](https://github.com/Markhhyu/ClearRoll/pull/93), [#283](https://github.com/Markhhyu/ClearRoll/pull/283))

#### 问题修复

##### &emsp;图库与批量编辑

- 修复放大预览的关闭按钮被顶部导航栏挡住，无法用鼠标返回图库的问题。 ([#284](https://github.com/Markhhyu/ClearRoll/pull/284))
- 修复批量粘贴时切图可能改错照片的问题。同步编辑时，也会保留局部蒙版、混色器和调色查找表（LUT）的设置。 ([#234](https://github.com/Markhhyu/ClearRoll/pull/234), [#235](https://github.com/Markhhyu/ClearRoll/pull/235), [#238](https://github.com/Markhhyu/ClearRoll/pull/238))
- 修复编辑当前照片时改写其他虚拟副本或快照的问题。下一张照片打不开时，当前照片和编辑记录会保留。 ([#237](https://github.com/Markhhyu/ClearRoll/pull/237), [#242](https://github.com/Markhhyu/ClearRoll/pull/242))

##### &emsp;胶片风格与调色

- 修复从精选风格切回正片或负片后，仍带着上一种风格色调的问题。套用或离开精选风格时，会重置胶片、冲印、扫描和全局调色，包括手动调整。裁剪、蒙版、消除和 RAW 解码设置保留，普通胶片之间切换不受影响。 ([#294](https://github.com/Markhhyu/ClearRoll/pull/294))
- 试胶片时会保留照片上已有的消除效果。导出和软打样前会检查能否按照片保存的成像版本处理。 ([#106](https://github.com/Markhhyu/ClearRoll/pull/106), [#131](https://github.com/Markhhyu/ClearRoll/pull/131), [#243](https://github.com/Markhhyu/ClearRoll/pull/243))
- 修复跨成像版本套用预设时误改 LUT 的问题。选择中性相机配置时，也不会再意外改变 RAW 的颜色。 ([#241](https://github.com/Markhhyu/ClearRoll/pull/241), [#291](https://github.com/Markhhyu/ClearRoll/pull/291))

##### &emsp;画幅、裁剪与画布

- 修复输入自定义画幅尺寸时光标提前跳出的问题，并校正片边和日期背印的位置。 ([#95](https://github.com/Markhhyu/ClearRoll/pull/95), [#248](https://github.com/Markhhyu/ClearRoll/pull/248))
- 显卡绘图中断后可以恢复画布。调整裁剪或快速拖动滑块时，减少辅助线与画面更新不同步的问题。 ([#96](https://github.com/Markhhyu/ClearRoll/pull/96), [#102](https://github.com/Markhhyu/ClearRoll/pull/102), [#276](https://github.com/Markhhyu/ClearRoll/pull/276))

##### &emsp;显示器色彩与软打样

- 修复窗口移到另一台显示器后仍使用旧屏幕色彩配置的问题。导出时切换 sRGB 和 Display P3，软打样也会跟着更新。 ([#123](https://github.com/Markhhyu/ClearRoll/pull/123), [#232](https://github.com/Markhhyu/ClearRoll/pull/232), [#240](https://github.com/Markhhyu/ClearRoll/pull/240), [#290](https://github.com/Markhhyu/ClearRoll/pull/290))
- 修复屏幕实际按 sRGB 显示却标成 P3、HDR 未生效却显示已开启，以及普通白色被误报为高光裁切的问题。重启后会保留关闭 HDR 的选择。 ([#222](https://github.com/Markhhyu/ClearRoll/pull/222), [#227](https://github.com/Markhhyu/ClearRoll/pull/227), [#236](https://github.com/Markhhyu/ClearRoll/pull/236), [#249](https://github.com/Markhhyu/ClearRoll/pull/249), [#259](https://github.com/Markhhyu/ClearRoll/pull/259))

##### &emsp;批量导出与配方

- 修复批量导出时同时显示「已处理 0 张」和「完成 100%」的问题。现在可以分别看到已经导出了几张，以及当前这张处理到了哪一步。 ([#295](https://github.com/Markhhyu/ClearRoll/pull/295))
- 修复每次导出都多出一份重复配方的问题，并加快重新打开带有蒙版和消除记录的照片。 ([#285](https://github.com/Markhhyu/ClearRoll/pull/285))
- 修复切换 8 位和 16 位输出时可能混用颜色转换数据的问题。中途停止大图渲染后，再次处理时会从正确的位置开始。 ([#279](https://github.com/Markhhyu/ClearRoll/pull/279), [#282](https://github.com/Markhhyu/ClearRoll/pull/282))

##### &emsp;智能消除、缓存与内容包

- 智能消除超时后会停止对应的后台进程，避免它继续占用电脑资源。 ([#90](https://github.com/Markhhyu/ClearRoll/pull/90))
- 旧版升级后也会执行预览缓存容量限制，修复部分旧缓存一直占用磁盘空间的问题。 ([#273](https://github.com/Markhhyu/ClearRoll/pull/273), [#278](https://github.com/Markhhyu/ClearRoll/pull/278))
- 内容包校验、安装和登记分开处理。遇到不符合要求的矩阵或预览图时，错误提示能正确显示尺寸。 ([#128](https://github.com/Markhhyu/ClearRoll/pull/128), [#281](https://github.com/Markhhyu/ClearRoll/pull/281))

#### 其他变更

##### &emsp;平台支持与内置资源

- 集中管理胶片名称、封面、内置翻译和运行库许可，减少不同界面或安装包之间的差异。 ([#169](https://github.com/Markhhyu/ClearRoll/pull/169), [#170](https://github.com/Markhhyu/ClearRoll/pull/170), [#174](https://github.com/Markhhyu/ClearRoll/pull/174))
- 移除旧版 macOS 应用、Metal 渲染后端和旧 Qt 编辑器。当前桌面版继续使用 Vulkan 处理照片。 ([#172](https://github.com/Markhhyu/ClearRoll/pull/172), [#173](https://github.com/Markhhyu/ClearRoll/pull/173), [#289](https://github.com/Markhhyu/ClearRoll/pull/289))
- Linux 原生渲染进程现在可以载入 ONNX 模型运行环境，在本机执行支持的 AI 任务。 ([#135](https://github.com/Markhhyu/ClearRoll/pull/135))

##### &emsp;文档、自动化与打包

- 更新中英文使用说明、开发计划和快捷键文档，校对撤销历史中的操作名称和自动化接口版本。 ([#99](https://github.com/Markhhyu/ClearRoll/pull/99), [#103](https://github.com/Markhhyu/ClearRoll/pull/103), [#110](https://github.com/Markhhyu/ClearRoll/pull/110))
- 在对比两份 RAW 处理结果后恢复先前的解码设置，预览失败时清理临时图片。Linux 打包检查也会对比自动化工具生成的配方和画面。 ([#272](https://github.com/Markhhyu/ClearRoll/pull/272), [#274](https://github.com/Markhhyu/ClearRoll/pull/274), [#280](https://github.com/Markhhyu/ClearRoll/pull/280))
- 增加代码质量检查，改进重启恢复、并发导出和大批量缩略图的自动化测试，测试结束后清理临时文件。 ([#88](https://github.com/Markhhyu/ClearRoll/pull/88), [#145](https://github.com/Markhhyu/ClearRoll/pull/145), [#179](https://github.com/Markhhyu/ClearRoll/pull/179), [#206](https://github.com/Markhhyu/ClearRoll/pull/206), [#277](https://github.com/Markhhyu/ClearRoll/pull/277))
- 日常提交和合并只运行检查。需要集中测试时，可以手动选择平台生成安装包，正式版本按标签构建。 ([#287](https://github.com/Markhhyu/ClearRoll/pull/287))

##### &emsp;编辑与渲染代码维护

- 分开记录 RAW 解码、预览等环节的耗时，方便判断打开照片慢在哪一步，并统一各端使用的调节参数定义。 ([#107](https://github.com/Markhhyu/ClearRoll/pull/107), [#112](https://github.com/Markhhyu/ClearRoll/pull/112))
- 将照片编辑、半画幅拼接、渲染通信和编辑记录保存拆开维护，让每项操作都可以单独测试。 ([#127](https://github.com/Markhhyu/ClearRoll/pull/127), [#130](https://github.com/Markhhyu/ClearRoll/pull/130), [#132](https://github.com/Markhhyu/ClearRoll/pull/132), [#181](https://github.com/Markhhyu/ClearRoll/pull/181), [#185](https://github.com/Markhhyu/ClearRoll/pull/185))
- 将打开原片、处理蒙版和消除、导出照片的代码按操作分开，方便单独排查某一步失败的原因。 ([#182](https://github.com/Markhhyu/ClearRoll/pull/182), [#184](https://github.com/Markhhyu/ClearRoll/pull/184), [#186](https://github.com/Markhhyu/ClearRoll/pull/186), [#187](https://github.com/Markhhyu/ClearRoll/pull/187))
- 开发调试时可自动找到本机编译的 Windows 渲染程序，修改着色器后可直接查看效果，无需每次重启。 ([#133](https://github.com/Markhhyu/ClearRoll/pull/133), [#177](https://github.com/Markhhyu/ClearRoll/pull/177))

##### &emsp;画质与多屏验证

- 增加对照测试，检查网页预览和不同版本的 Vulkan 渲染程序应用相同调色参数时，画面是否一致。 ([#109](https://github.com/Markhhyu/ClearRoll/pull/109), [#113](https://github.com/Markhhyu/ClearRoll/pull/113), [#175](https://github.com/Markhhyu/ClearRoll/pull/175))
- Windows 多屏测试会检查窗口移到另一块屏幕后再移回来，画面是否正确刷新，以及软打样和导出的 TIFF 是否保持一致。 ([#212](https://github.com/Markhhyu/ClearRoll/pull/212), [#245](https://github.com/Markhhyu/ClearRoll/pull/245))
- 在 Linux 的两种桌面显示环境中，用相同色块对照画布颜色，检查广色域不可用时能否正确切回 sRGB。 ([#216](https://github.com/Markhhyu/ClearRoll/pull/216), [#258](https://github.com/Markhhyu/ClearRoll/pull/258))

##### &emsp;实验研究 · Ultra HDR

4.0 已支持 HDR 高光预览。以下 Ultra HDR 文件导出和负片反转仍处于实验阶段。

- 研究 Ultra HDR 照片中用于恢复高光的额外亮度信息。比较不同分辨率下的文件大小和高光损失，并检查普通屏幕显示的效果。 ([#211](https://github.com/Markhhyu/ClearRoll/pull/211), [#215](https://github.com/Markhhyu/ClearRoll/pull/215), [#224](https://github.com/Markhhyu/ClearRoll/pull/224))
- 检查 HDR 照片在裁剪、旋转、缩小或局部提亮后，高光是否仍与画面中的物体对齐。 ([#218](https://github.com/Markhhyu/ClearRoll/pull/218), [#221](https://github.com/Markhhyu/ClearRoll/pull/221))
- 对照不同压缩质量，排查 HDR 高光边缘过亮的原因，并修复亮度数据超出范围后重试无效的问题。 ([#225](https://github.com/Markhhyu/ClearRoll/pull/225), [#228](https://github.com/Markhhyu/ClearRoll/pull/228), [#231](https://github.com/Markhhyu/ClearRoll/pull/231))
- 在 Windows HDR 测试窗口测量亮部信号，检查照片里超过普通白色亮度的细节，以及红、绿、蓝三个通道能否分别还原。 ([#233](https://github.com/Markhhyu/ClearRoll/pull/233), [#239](https://github.com/Markhhyu/ClearRoll/pull/239), [#268](https://github.com/Markhhyu/ClearRoll/pull/268))

##### &emsp;实验研究 · 负片翻拍与反转

- 研究翻拍负片时，不同曝光和位深会怎样影响反转后的颜色，用色卡分别测量灰阶与肤色的偏差。 ([#213](https://github.com/Markhhyu/ClearRoll/pull/213), [#214](https://github.com/Markhhyu/ClearRoll/pull/214), [#220](https://github.com/Markhhyu/ClearRoll/pull/220))
- 对照遮光拍摄和均匀照明的参考图，检查底噪、四角亮度不均或取样位置偏移对翻拍负片的影响。 ([#217](https://github.com/Markhhyu/ClearRoll/pull/217), [#219](https://github.com/Markhhyu/ClearRoll/pull/219), [#223](https://github.com/Markhhyu/ClearRoll/pull/223), [#226](https://github.com/Markhhyu/ClearRoll/pull/226), [#229](https://github.com/Markhhyu/ClearRoll/pull/229))
- 比较背光的亮度和光谱、片边取样位置及相机不同感光点的读数，分析同一张负片为什么可能得到不同颜色。 ([#230](https://github.com/Markhhyu/ClearRoll/pull/230), [#253](https://github.com/Markhhyu/ClearRoll/pull/253), [#264](https://github.com/Markhhyu/ClearRoll/pull/264), [#267](https://github.com/Markhhyu/ClearRoll/pull/267))
- 负片扫描实验会读取图像内嵌的色彩配置，修正把线性或 HDR 扫描文件当普通 PNG 处理导致的颜色偏差。 ([#251](https://github.com/Markhhyu/ClearRoll/pull/251), [#265](https://github.com/Markhhyu/ClearRoll/pull/265))

[查看完整变更记录与对应的 PR](https://github.com/Markhhyu/ClearRoll/blob/v4.0.0/docs/releases/4.0.0.md)

### English

With ClearRoll 4.0 you can try different films and papers on one original, then export your favourite versions together. Subject masks and object removal have improved, and returning to the library or exporting a batch takes less repeated work. Existing edits keep their original processing version.

#### New features

##### &emsp;Photo selection and versions

- Zoom in to check fine detail or pin a reference photo while comparing framing, expressions and sharpness across a series. ([#148](https://github.com/Markhhyu/ClearRoll/pull/148), [#149](https://github.com/Markhhyu/ClearRoll/pull/149))
- Browse nested folders and filter the library by lens, ISO or the film stock applied to a photo. ([#147](https://github.com/Markhhyu/ClearRoll/pull/147), [#150](https://github.com/Markhhyu/ClearRoll/pull/150), [#151](https://github.com/Markhhyu/ClearRoll/pull/151))
- Try several edits without copying the original file. Use virtual copies to work on each version independently and save a snapshot to return to later. ([#142](https://github.com/Markhhyu/ClearRoll/pull/142), [#143](https://github.com/Markhhyu/ClearRoll/pull/143))
- Import and export XMP files to exchange photo metadata with other applications. ([#152](https://github.com/Markhhyu/ClearRoll/pull/152))

##### &emsp;Film, paper and printing

- Keep your film and settings fixed while comparing papers. Use an exposure test strip to compare brightness in the same part of the photo. ([#140](https://github.com/Markhhyu/ClearRoll/pull/140), [#141](https://github.com/Markhhyu/ClearRoll/pull/141))
- Choose how each photo is processed while keeping the original look of older edits. The processing version travels with the recipe when you copy edits or use the CLI. ([#100](https://github.com/Markhhyu/ClearRoll/pull/100), [#111](https://github.com/Markhhyu/ClearRoll/pull/111), [#118](https://github.com/Markhhyu/ClearRoll/pull/118), [#119](https://github.com/Markhhyu/ClearRoll/pull/119), [#129](https://github.com/Markhhyu/ClearRoll/pull/129))
- The new linear print workflow retains more tonal information for grading and uses the same print for previews and full-size output. ([#114](https://github.com/Markhhyu/ClearRoll/pull/114), [#115](https://github.com/Markhhyu/ClearRoll/pull/115), [#116](https://github.com/Markhhyu/ClearRoll/pull/116), [#117](https://github.com/Markhhyu/ClearRoll/pull/117))
- Save instant print styling per photo so the same choices are there when you return. ([#139](https://github.com/Markhhyu/ClearRoll/pull/139))

##### &emsp;Camera corrections and grading

- Use camera profiles calibrated for different lighting, read profiles embedded in DNG files and choose a lens manually for corrections such as vignetting. ([#255](https://github.com/Markhhyu/ClearRoll/pull/255), [#256](https://github.com/Markhhyu/ClearRoll/pull/256), [#257](https://github.com/Markhhyu/ClearRoll/pull/257), [#260](https://github.com/Markhhyu/ClearRoll/pull/260))
- Shape contrast with a four-zone curve, adjust eight colour ranges independently, tint shadows, midtones and highlights separately, or sample a neutral grey to set white balance. ([#189](https://github.com/Markhhyu/ClearRoll/pull/189), [#196](https://github.com/Markhhyu/ClearRoll/pull/196), [#197](https://github.com/Markhhyu/ClearRoll/pull/197), [#203](https://github.com/Markhhyu/ClearRoll/pull/203))
- Choose a 3D lookup table (LUT) to transform colours. ClearRoll remembers its exact version and uses it for preview, soft proofing and export. ([#207](https://github.com/Markhhyu/ClearRoll/pull/207), [#208](https://github.com/Markhhyu/ClearRoll/pull/208), [#209](https://github.com/Markhhyu/ClearRoll/pull/209), [#210](https://github.com/Markhhyu/ClearRoll/pull/210))

##### &emsp;Masks and retouching

- Separate people or objects from the background with BiRefNet Lite. Install the recommended BiRefNet Lite model from Settings → Packs → Check signed repository. You can keep ISNet installed. Enabling either model turns the other one off. ([#91](https://github.com/Markhhyu/ClearRoll/pull/91), [#97](https://github.com/Markhhyu/ClearRoll/pull/97), [#300](https://github.com/Markhhyu/ClearRoll/pull/300))
- Select part of a photo by brightness or colour, then narrow the selection with a gradient or brush. Press O to check the mask for missed areas. ([#144](https://github.com/Markhhyu/ClearRoll/pull/144), [#146](https://github.com/Markhhyu/ClearRoll/pull/146), [#156](https://github.com/Markhhyu/ClearRoll/pull/156), [#165](https://github.com/Markhhyu/ClearRoll/pull/165))
- Rename or temporarily hide individual masks. Adjust clarity locally or use darkroom-style burning and dodging to darken or lighten selected areas. ([#157](https://github.com/Markhhyu/ClearRoll/pull/157), [#171](https://github.com/Markhhyu/ClearRoll/pull/171), [#254](https://github.com/Markhhyu/ClearRoll/pull/254))
- Choose a source area when removing small distractions. Clone copies the texture directly, while Heal blends the repair into its surroundings. ([#204](https://github.com/Markhhyu/ClearRoll/pull/204), [#205](https://github.com/Markhhyu/ClearRoll/pull/205))

##### &emsp;Viewing and export

- Find common actions in the revised context menus. Dim the workspace and turn on clipping warnings to spot lost detail in highlights and shadows. ([#136](https://github.com/Markhhyu/ClearRoll/pull/136), [#138](https://github.com/Markhhyu/ClearRoll/pull/138))
- Export to 16-bit PNG, WebP, AVIF, JPEG XL or linear OpenEXR. Choose 16-bit PNG to retain more tonal detail for further editing. ([#134](https://github.com/Markhhyu/ClearRoll/pull/134), [#192](https://github.com/Markhhyu/ClearRoll/pull/192), [#193](https://github.com/Markhhyu/ClearRoll/pull/193), [#194](https://github.com/Markhhyu/ClearRoll/pull/194), [#195](https://github.com/Markhhyu/ClearRoll/pull/195))

##### &emsp;App updates

- Windows checks for new releases at launch. Turn this off in Settings → General. Choose Download now and keep editing, then decide whether to install after verification. ([#292](https://github.com/Markhhyu/ClearRoll/pull/292), [#293](https://github.com/Markhhyu/ClearRoll/pull/293))

##### &emsp;CLI and Agent tools

- The bundled CLI and MCP server let other tools read photo information and existing edits without opening the editor. ([#126](https://github.com/Markhhyu/ClearRoll/pull/126), [#158](https://github.com/Markhhyu/ClearRoll/pull/158), [#159](https://github.com/Markhhyu/ClearRoll/pull/159), [#160](https://github.com/Markhhyu/ClearRoll/pull/160), [#168](https://github.com/Markhhyu/ClearRoll/pull/168))
- Automation can list active films and papers. Changing unrelated settings leaves each photo’s pack versions intact. ([#154](https://github.com/Markhhyu/ClearRoll/pull/154), [#155](https://github.com/Markhhyu/ClearRoll/pull/155), [#271](https://github.com/Markhhyu/ClearRoll/pull/271))
- Generate JPEG previews, analyze pixels and compare two recipes from the command line without overwriting the original. ([#161](https://github.com/Markhhyu/ClearRoll/pull/161), [#162](https://github.com/Markhhyu/ClearRoll/pull/162), [#163](https://github.com/Markhhyu/ClearRoll/pull/163))
- Automate development, saving edits and exporting files, or reset edits to their initial state. ([#164](https://github.com/Markhhyu/ClearRoll/pull/164), [#166](https://github.com/Markhhyu/ClearRoll/pull/166), [#167](https://github.com/Markhhyu/ClearRoll/pull/167))
- Adjust the eight-band mixer, curves and composite masks through automation with the same ranges and layer limits as the desktop app. ([#246](https://github.com/Markhhyu/ClearRoll/pull/246), [#262](https://github.com/Markhhyu/ClearRoll/pull/262), [#263](https://github.com/Markhhyu/ClearRoll/pull/263), [#275](https://github.com/Markhhyu/ClearRoll/pull/275))
- When processing photos through the CLI or MCP, previews and exports include LUTs, local adjustments and retouch strokes saved in the desktop app. ([#250](https://github.com/Markhhyu/ClearRoll/pull/250), [#261](https://github.com/Markhhyu/ClearRoll/pull/261), [#269](https://github.com/Markhhyu/ClearRoll/pull/269), [#270](https://github.com/Markhhyu/ClearRoll/pull/270))

#### Improvements

##### &emsp;Library and editing controls

- Returning to the library reuses valid thumbnails and prepares only the ones that are missing or out of date. ([#153](https://github.com/Markhhyu/ClearRoll/pull/153), [#286](https://github.com/Markhhyu/ClearRoll/pull/286))
- The RGB histogram stays above the controls and shows which colour channels are clipping. In Solo Mode, only the panel you are adjusting stays open. ([#92](https://github.com/Markhhyu/ClearRoll/pull/92), [#98](https://github.com/Markhhyu/ClearRoll/pull/98), [#105](https://github.com/Markhhyu/ClearRoll/pull/105), [#137](https://github.com/Markhhyu/ClearRoll/pull/137))
- See consistent button, selection and keyboard focus colours. The editor keeps photo information and opening errors visible without repeating the filmstrip total. ([#178](https://github.com/Markhhyu/ClearRoll/pull/178), [#180](https://github.com/Markhhyu/ClearRoll/pull/180), [#183](https://github.com/Markhhyu/ClearRoll/pull/183), [#288](https://github.com/Markhhyu/ClearRoll/pull/288))

##### &emsp;Subject masks and object removal

- Subject masks keep more people in group shots and pick up smaller subjects in the distance. Mask and removal brushes follow the pointer more closely. ([#86](https://github.com/Markhhyu/ClearRoll/pull/86), [#87](https://github.com/Markhhyu/ClearRoll/pull/87), [#89](https://github.com/Markhhyu/ClearRoll/pull/89), [#94](https://github.com/Markhhyu/ClearRoll/pull/94))
- Reuse completed full-resolution removal results on the first export. ClearRoll recalculates when the source, decoding settings, model or strokes change, or when the cache is unavailable. ([#296](https://github.com/Markhhyu/ClearRoll/pull/296), [#299](https://github.com/Markhhyu/ClearRoll/pull/299))
- Large smart removals on Windows are less likely to time out on the first photo or slow down on the second and subsequent photos. ([#176](https://github.com/Markhhyu/ClearRoll/pull/176), [#297](https://github.com/Markhhyu/ClearRoll/pull/297), [#298](https://github.com/Markhhyu/ClearRoll/pull/298))

##### &emsp;RAW image quality and HDR previews

- Recover more highlight detail and reduce coloured noise and purple fringing in high-contrast areas when using the new processing workflow for Bayer RAW photos. ([#198](https://github.com/Markhhyu/ClearRoll/pull/198), [#199](https://github.com/Markhhyu/ClearRoll/pull/199), [#200](https://github.com/Markhhyu/ClearRoll/pull/200), [#201](https://github.com/Markhhyu/ClearRoll/pull/201), [#202](https://github.com/Markhhyu/ClearRoll/pull/202))
- On supported Windows displays, enable HDR highlight preview in the preview menu and check peak brightness. If HDR is inactive, the menu explains why. ([#244](https://github.com/Markhhyu/ClearRoll/pull/244), [#247](https://github.com/Markhhyu/ClearRoll/pull/247), [#252](https://github.com/Markhhyu/ClearRoll/pull/252), [#266](https://github.com/Markhhyu/ClearRoll/pull/266))

##### &emsp;Zoom and rendering performance

- See adjustments on the GPU while dragging sliders, with fewer copies of the full image between the editor and renderer. ([#101](https://github.com/Markhhyu/ClearRoll/pull/101), [#120](https://github.com/Markhhyu/ClearRoll/pull/120), [#121](https://github.com/Markhhyu/ClearRoll/pull/121), [#122](https://github.com/Markhhyu/ClearRoll/pull/122))
- Reuse rendered images while zooming and panning. Better downsampling reduces jagged edges in fine textures when zoomed out. ([#124](https://github.com/Markhhyu/ClearRoll/pull/124), [#125](https://github.com/Markhhyu/ClearRoll/pull/125), [#190](https://github.com/Markhhyu/ClearRoll/pull/190), [#191](https://github.com/Markhhyu/ClearRoll/pull/191))
- Use Vulkan 1.2 acceleration on supported GPUs while keeping Vulkan 1.0 available. The renderer saves prepared pipelines between sessions. ([#104](https://github.com/Markhhyu/ClearRoll/pull/104), [#108](https://github.com/Markhhyu/ClearRoll/pull/108))

##### &emsp;Diagnostics and privacy

- Find renderer errors in the application log. Diagnostic bundles now redact personal file paths more reliably, including folder names with spaces. ([#85](https://github.com/Markhhyu/ClearRoll/pull/85), [#93](https://github.com/Markhhyu/ClearRoll/pull/93), [#283](https://github.com/Markhhyu/ClearRoll/pull/283))

#### Bug fixes

##### &emsp;Library and batch editing

- Fixed the navigation bar covering the close button in Loupe, so you can return to the library with the mouse. ([#284](https://github.com/Markhhyu/ClearRoll/pull/284))
- Fixed batch paste targeting the wrong photo if you switched images. Syncing edits now retains local masks, colour mixer settings and lookup tables (LUTs). ([#234](https://github.com/Markhhyu/ClearRoll/pull/234), [#235](https://github.com/Markhhyu/ClearRoll/pull/235), [#238](https://github.com/Markhhyu/ClearRoll/pull/238))
- Fixed edits overwriting other virtual copies or snapshots. If the next photo fails to open, the current photo and edits stay in place. ([#237](https://github.com/Markhhyu/ClearRoll/pull/237), [#242](https://github.com/Markhhyu/ClearRoll/pull/242))

##### &emsp;Film styles and grading

- Fixed colour changes that lingered after leaving a curated look. Applying or leaving one resets film, printing, scanning and global colour adjustments, including manual edits. Crop, masks, retouching and RAW decoding are preserved. Switching between regular films is unchanged. ([#294](https://github.com/Markhhyu/ClearRoll/pull/294))
- Keep existing removals visible during film trials. Check support for the saved processing version before proofing or exporting. ([#106](https://github.com/Markhhyu/ClearRoll/pull/106), [#131](https://github.com/Markhhyu/ClearRoll/pull/131), [#243](https://github.com/Markhhyu/ClearRoll/pull/243))
- Applying a preset from another processing version no longer changes the LUT unexpectedly. A neutral camera profile leaves RAW colours intact. ([#241](https://github.com/Markhhyu/ClearRoll/pull/241), [#291](https://github.com/Markhhyu/ClearRoll/pull/291))

##### &emsp;Framing, cropping and canvas

- Keep the custom format field focused until you finish typing and correct the masks for film borders and date imprints. ([#95](https://github.com/Markhhyu/ClearRoll/pull/95), [#248](https://github.com/Markhhyu/ClearRoll/pull/248))
- Restore the canvas after graphics interruptions and keep crop guides aligned with the current frame during rapid edits. ([#96](https://github.com/Markhhyu/ClearRoll/pull/96), [#102](https://github.com/Markhhyu/ClearRoll/pull/102), [#276](https://github.com/Markhhyu/ClearRoll/pull/276))

##### &emsp;Display color and soft proofing

- Fixed the app keeping the previous monitor’s colour profile after moving a window. Export soft proofing also refreshes when switching between sRGB and Display P3. ([#123](https://github.com/Markhhyu/ClearRoll/pull/123), [#232](https://github.com/Markhhyu/ClearRoll/pull/232), [#240](https://github.com/Markhhyu/ClearRoll/pull/240), [#290](https://github.com/Markhhyu/ClearRoll/pull/290))
- Correct misleading P3 and HDR status when the canvas falls back to a narrower range. Reference white no longer triggers false clipping warnings, and the SDR preference survives restarts. ([#222](https://github.com/Markhhyu/ClearRoll/pull/222), [#227](https://github.com/Markhhyu/ClearRoll/pull/227), [#236](https://github.com/Markhhyu/ClearRoll/pull/236), [#249](https://github.com/Markhhyu/ClearRoll/pull/249), [#259](https://github.com/Markhhyu/ClearRoll/pull/259))

##### &emsp;Batch export and recipes

- Fixed batch exports showing zero photos processed and 100% complete at the same time. The display now separates completed files from progress on the current photo. ([#295](https://github.com/Markhhyu/ClearRoll/pull/295))
- Fixed duplicate recipes appearing after each export and sped up reopening photos with masks and retouching. ([#285](https://github.com/Markhhyu/ClearRoll/pull/285))
- Keep colour conversion data separate for 8-bit and 16-bit output and restore the correct row position after interrupting a large render. ([#279](https://github.com/Markhhyu/ClearRoll/pull/279), [#282](https://github.com/Markhhyu/ClearRoll/pull/282))

##### &emsp;Object removal, cache and content packs

- A timed-out smart removal now stops its background process so it can release system resources. ([#90](https://github.com/Markhhyu/ClearRoll/pull/90))
- Apply preview cache limits after an upgrade and reclaim space that older entries could occupy indefinitely. ([#273](https://github.com/Markhhyu/ClearRoll/pull/273), [#278](https://github.com/Markhhyu/ClearRoll/pull/278))
- Separate pack checking, installation and registration. Invalid matrices and preview images now show readable dimensions in errors. ([#128](https://github.com/Markhhyu/ClearRoll/pull/128), [#281](https://github.com/Markhhyu/ClearRoll/pull/281))

#### Other changes

##### &emsp;Platform support and bundled resources

- Keep film names, covers, translations and runtime licenses in shared locations so screens and packages stay consistent. ([#169](https://github.com/Markhhyu/ClearRoll/pull/169), [#170](https://github.com/Markhhyu/ClearRoll/pull/170), [#174](https://github.com/Markhhyu/ClearRoll/pull/174))
- Retire the old macOS application, Metal renderer and Qt editor. The current desktop app continues to process photos with Vulkan. ([#172](https://github.com/Markhhyu/ClearRoll/pull/172), [#173](https://github.com/Markhhyu/ClearRoll/pull/173), [#289](https://github.com/Markhhyu/ClearRoll/pull/289))
- The Linux renderer can load ONNX Runtime to run supported AI tasks locally. ([#135](https://github.com/Markhhyu/ClearRoll/pull/135))

##### &emsp;Documentation, automation and packaging

- Update bilingual guides, plans and shortcut references, and align undo history labels and automation protocol versions. ([#99](https://github.com/Markhhyu/ClearRoll/pull/99), [#103](https://github.com/Markhhyu/ClearRoll/pull/103), [#110](https://github.com/Markhhyu/ClearRoll/pull/110))
- Restore decoding settings after RAW comparisons and clean temporary images after preview failures. Linux packaging now checks recipes and pixels produced by automation. ([#272](https://github.com/Markhhyu/ClearRoll/pull/272), [#274](https://github.com/Markhhyu/ClearRoll/pull/274), [#280](https://github.com/Markhhyu/ClearRoll/pull/280))
- Add quality checks and improve tests for restart recovery, concurrent exports and large thumbnail batches. Clean up temporary files after testing. ([#88](https://github.com/Markhhyu/ClearRoll/pull/88), [#145](https://github.com/Markhhyu/ClearRoll/pull/145), [#179](https://github.com/Markhhyu/ClearRoll/pull/179), [#206](https://github.com/Markhhyu/ClearRoll/pull/206), [#277](https://github.com/Markhhyu/ClearRoll/pull/277))
- Routine commits and merges run checks only. Maintainers can build selected test installers on demand and package releases by version tag. ([#287](https://github.com/Markhhyu/ClearRoll/pull/287))

##### &emsp;Editor and rendering maintenance

- Measure RAW decoding and preview stages separately to identify slow parts of opening a photo. Share adjustment definitions across clients. ([#107](https://github.com/Markhhyu/ClearRoll/pull/107), [#112](https://github.com/Markhhyu/ClearRoll/pull/112))
- Separate photo editing, half-frame composition, rendering communication and saving edits so each operation can be tested independently. ([#127](https://github.com/Markhhyu/ClearRoll/pull/127), [#130](https://github.com/Markhhyu/ClearRoll/pull/130), [#132](https://github.com/Markhhyu/ClearRoll/pull/132), [#181](https://github.com/Markhhyu/ClearRoll/pull/181), [#185](https://github.com/Markhhyu/ClearRoll/pull/185))
- Separate opening and decoding photos, processing masks and removals, and exporting files so a failed operation can be investigated on its own. ([#182](https://github.com/Markhhyu/ClearRoll/pull/182), [#184](https://github.com/Markhhyu/ClearRoll/pull/184), [#186](https://github.com/Markhhyu/ClearRoll/pull/186), [#187](https://github.com/Markhhyu/ClearRoll/pull/187))
- Debug builds can locate a local Windows renderer and reload shader changes without restarting the app. ([#133](https://github.com/Markhhyu/ClearRoll/pull/133), [#177](https://github.com/Markhhyu/ClearRoll/pull/177))

##### &emsp;Image quality and multi-display tests

- Compare the web preview with multiple Vulkan versions to check whether the same grading controls produce matching results. ([#109](https://github.com/Markhhyu/ClearRoll/pull/109), [#113](https://github.com/Markhhyu/ClearRoll/pull/113), [#175](https://github.com/Markhhyu/ClearRoll/pull/175))
- Windows tests move a window between displays and back, checking redraws, proofs and exported TIFF files. ([#212](https://github.com/Markhhyu/ClearRoll/pull/212), [#245](https://github.com/Markhhyu/ClearRoll/pull/245))
- Compare canvas colours against the same swatches on X11 and Wayland and check the fallback to sRGB. ([#216](https://github.com/Markhhyu/ClearRoll/pull/216), [#258](https://github.com/Markhhyu/ClearRoll/pull/258))

##### &emsp;Research · Ultra HDR

HDR highlight preview is available in 4.0. Ultra HDR export and negative conversion remain experimental.

- Study the extra brightness information in Ultra HDR photos. Compare file size, highlight loss and standard display appearance at different resolutions. ([#211](https://github.com/Markhhyu/ClearRoll/pull/211), [#215](https://github.com/Markhhyu/ClearRoll/pull/215), [#224](https://github.com/Markhhyu/ClearRoll/pull/224))
- Check whether highlights still align with objects after cropping, rotating, resizing or locally brightening an HDR photo. ([#218](https://github.com/Markhhyu/ClearRoll/pull/218), [#221](https://github.com/Markhhyu/ClearRoll/pull/221))
- Compare compression settings to locate overly bright HDR edges and fix retries when gain values reach their limit. ([#225](https://github.com/Markhhyu/ClearRoll/pull/225), [#228](https://github.com/Markhhyu/ClearRoll/pull/228), [#231](https://github.com/Markhhyu/ClearRoll/pull/231))
- Measure highlights above standard white in Windows HDR test windows and check reconstruction of the red, green and blue channels separately. ([#233](https://github.com/Markhhyu/ClearRoll/pull/233), [#239](https://github.com/Markhhyu/ClearRoll/pull/239), [#268](https://github.com/Markhhyu/ClearRoll/pull/268))

##### &emsp;Research · Negative capture and inversion

- Use colour charts to measure how exposure and bit depth affect grayscale and skin tones when converting photographed negatives. ([#213](https://github.com/Markhhyu/ClearRoll/pull/213), [#214](https://github.com/Markhhyu/ClearRoll/pull/214), [#220](https://github.com/Markhhyu/ClearRoll/pull/220))
- Use dark and evenly lit reference frames to measure noise, uneven corners and sampling errors in negative captures. ([#217](https://github.com/Markhhyu/ClearRoll/pull/217), [#219](https://github.com/Markhhyu/ClearRoll/pull/219), [#223](https://github.com/Markhhyu/ClearRoll/pull/223), [#226](https://github.com/Markhhyu/ClearRoll/pull/226), [#229](https://github.com/Markhhyu/ClearRoll/pull/229))
- Compare backlight intensity and spectrum, border sampling and sensor readings to study why the same negative can yield different colours. ([#230](https://github.com/Markhhyu/ClearRoll/pull/230), [#253](https://github.com/Markhhyu/ClearRoll/pull/253), [#264](https://github.com/Markhhyu/ClearRoll/pull/264), [#267](https://github.com/Markhhyu/ClearRoll/pull/267))
- Read embedded colour profiles during scan tests and correct errors caused by interpreting linear or HDR scans as standard PNG images. ([#251](https://github.com/Markhhyu/ClearRoll/pull/251), [#265](https://github.com/Markhhyu/ClearRoll/pull/265))

[Full change history and pull requests](https://github.com/Markhhyu/ClearRoll/blob/v4.0.0/docs/releases/4.0.0.md)

### v3.5.0 — 大图库流畅度升级、老显卡防 TDR 重置、渲染容错与多项工作流修复 / Large-library performance, Windows GPU TDR protection, host reliability & workflow fixes

### 中文

- **图库启动分页加载、记忆上次分组与长胶卷条虚拟化**：图库现默认打开上次使用的分组（而非一次性载入全部照片），并在启动时分页加载缩略图、按需解码；底部胶片条改为窗口化渲染，大目录与长胶卷浏览、切换明显更流畅 ([#74](https://github.com/Markhhyu/ClearRoll/pull/74), [#80](https://github.com/Markhhyu/ClearRoll/pull/80), [#82](https://github.com/Markhhyu/ClearRoll/pull/82), [#83](https://github.com/Markhhyu/ClearRoll/pull/83))
- **画布拖拽与启动响应优化**：将高倍放大平移时的多帧重绘合并为每帧一次渲染，并仅在启用调试桥时按需加载测试脚本，减少画布缩放拖拽卡顿并加快应用启动 ([#79](https://github.com/Markhhyu/ClearRoll/pull/79), [#81](https://github.com/Markhhyu/ClearRoll/pull/81))
- **老显卡与低显存 GPU 稳定性提升（防 Windows TDR 超时重置）**：渲染管线现按实际显卡提交耗时自适应切分每次 GPU 提交批次，避免低显存或入门显卡在全尺寸显影时触发 Windows 显示驱动超时并导致设备丢失 ([#84](https://github.com/Markhhyu/ClearRoll/pull/84))
- **渲染宿主容错与 DIR 偶合器安全范围联动**：超时请求现会主动取消后台残留任务，启动时校验宿主协议版本避免错配；胶片参数接口同步上报 DIR 偶合器单调上限以防越界失真 ([#76](https://github.com/Markhhyu/ClearRoll/pull/76), [#77](https://github.com/Markhhyu/ClearRoll/pull/77), [#78](https://github.com/Markhhyu/ClearRoll/pull/78))
- **批量导出、图库同步、软打样与裁剪多项工作流修复**：修复图库批量同步覆盖单张独立编辑、并发导出未加载已启用 AI 模型、软打样超色域统计未包含全尺寸局部调整、旋转照片裁剪方向显示错误，以及批量导出重名覆盖冲突与未落盘编辑丢失的问题 ([#70](https://github.com/Markhhyu/ClearRoll/pull/70), [#71](https://github.com/Markhhyu/ClearRoll/pull/71), [#72](https://github.com/Markhhyu/ClearRoll/pull/72))
- **源文件变更自动刷新缓存与发布验证加固**：当磁盘上的原图被外部修改时自动失效旧预览与消除修补缓存，确保画面始终与源文件一致；同时补齐主干一致性检查与安装包验证流程 ([#73](https://github.com/Markhhyu/ClearRoll/pull/73), [#75](https://github.com/Markhhyu/ClearRoll/pull/75))

### English

- **Faster large-library browsing, remembered group, and windowed filmstrip**: Library now reopens in your last selected group instead of loading All Photographs at once, pages startup catalog loading with on-demand thumbnails, and virtualizes the filmstrip so long rolls stay responsive ([#74](https://github.com/Markhhyu/ClearRoll/pull/74), [#80](https://github.com/Markhhyu/ClearRoll/pull/80), [#82](https://github.com/Markhhyu/ClearRoll/pull/82), [#83](https://github.com/Markhhyu/ClearRoll/pull/83))
- **Smoother canvas panning and faster startup**: Coalesces rapid pan updates into a single canvas render per frame and loads the automation test bridge lazily only when enabled ([#79](https://github.com/Markhhyu/ClearRoll/pull/79), [#81](https://github.com/Markhhyu/ClearRoll/pull/81))
- **Improved GPU stability on older and low-VRAM Windows cards**: Adaptively sizes Vulkan GPU submissions to stay inside the Windows TDR timeout window, preventing driver resets and device-lost errors during full-resolution renders on slower GPUs ([#84](https://github.com/Markhhyu/ClearRoll/pull/84))
- **Hardened render-host coordination and DIR coupler ceiling reporting**: Cancels in-flight host requests when the caller times out, rejects incompatible host protocols on startup, and reports the valid monotonic DIR coupler scale directly from the film model ([#76](https://github.com/Markhhyu/ClearRoll/pull/76), [#77](https://github.com/Markhhyu/ClearRoll/pull/77), [#78](https://github.com/Markhhyu/ClearRoll/pull/78))
- **Workflow fixes for library sync, batch export, soft-proofing, and crop**: Preserves per-photo edits during library develop sync, configures active AI models across batch export workers, computes soft-proof clipping after full-size local adjustments, displays rotated output orientation in crop controls, prevents batch filename collisions, and safeguards pending unsaved edits ([#70](https://github.com/Markhhyu/ClearRoll/pull/70), [#71](https://github.com/Markhhyu/ClearRoll/pull/71), [#72](https://github.com/Markhhyu/ClearRoll/pull/72))
- **Automatic cache refresh on source file changes and release gate hardening**: Tracks source file revisions so cached previews and retouch patches invalidate automatically whenever an image changes on disk, and strengthens main-branch parity and package verification gates ([#73](https://github.com/Markhhyu/ClearRoll/pull/73), [#75](https://github.com/Markhhyu/ClearRoll/pull/75))

### v3.4.3 — 固定比例裁剪、径向蒙版旋转、消除模式标识优化与缩放/修图性能提升 / Fixed-ratio crop, radial mask rotation, retouch mode clarity & zoom/retouch performance

### 中文

- **裁剪默认固定比例并在画布工具栏提供快捷切换**：裁剪现默认锁定为原始比例并移除易导致画面变形的自由裁切选项；画布底部裁剪工具栏新增比例选择器（原始比例、1:1、3:2、4:3、16:9、5:4、7:5）与「竖向」切换，旧版已裁剪记录在拖拽时也会保持原有比例 ([#69](https://github.com/Markhhyu/ClearRoll/pull/69))
- **径向蒙版支持旋转**：画布上的径向蒙版新增顶部旋转手柄并支持外环拖拽旋转，按住 `Shift` 可按 15° 吸附并实时显示角度，右侧蒙版面板同步提供「旋转」滑块 ([#67](https://github.com/Markhhyu/ClearRoll/pull/67))
- **涂抹消除模式状态清晰可见**：修复「快速消除」与「智能消除」切换状态不明显的问题，应用按钮直接标明当前消除模式，画布浮标与涂抹笔触颜色也会区分两种模式 ([#67](https://github.com/Markhhyu/ClearRoll/pull/67))
- **放大修图与切换照片性能优化**：优化高倍放大时的预览传输与滚轮缩放防抖，按需刷新原图并复用消除缓存，显著减轻放大修图、切换照片及二次微调时的卡顿 ([#68](https://github.com/Markhhyu/ClearRoll/pull/68))

### English

- **Fixed-ratio cropping with canvas toolbar controls**: Cropping now defaults to the photo's original aspect ratio and removes unconstrained free-form cropping; the floating canvas crop toolbar adds an aspect ratio picker (Original, 1:1, 3:2, 4:3, 16:9, 5:4, 7:5) and a Portrait toggle, while legacy free-cropped sidecars preserve their existing ratio when resized ([#69](https://github.com/Markhhyu/ClearRoll/pull/69))
- **Rotatable radial masks**: Radial masks now support rotation directly on the canvas via a top rotate handle or outer-ring drag (with `Shift` 15° snapping and a live angle readout), paired with a Rotation slider in the right panel ([#67](https://github.com/Markhhyu/ClearRoll/pull/67))
- **Clear Fast vs. Smart retouch mode indicators**: The Fast/Smart mode toggle now shows an unmistakable active state, the Apply button names the active mode, and the canvas badge and brush stroke colors distinguish Fast Removal from Smart Removal ([#67](https://github.com/Markhhyu/ClearRoll/pull/67))
- **Smoother zooming, retouching, and photo switching**: Improved high-zoom preview transport, added scroll-wheel zoom debouncing, gated original-image refreshes to when visible, and stabilized retouch cache reuse across parameter edits and photo switches ([#68](https://github.com/Markhhyu/ClearRoll/pull/68))

### v3.4.2 — 修复「智能移除」工作进程打包遗漏及涂抹消除期间自动关闭胶片效果 / Fix Smart Removal worker packaging & automatic film bypass while retouching

### 中文

- **修复已安装「智能移除」模型包后仍提示工作进程未安装/未配置的问题**：Windows 安装包现已正确随附智能移除工作进程并在启动及内容包热更新后自动解析其路径，无需重新下载已安装的 `Smart Object Removal (SD 1.5 Inpaint Q8)` 模型包即可直接使用
- **涂抹消除期间自动暂时关闭胶片模拟**：点击「开始涂抹」进入消除模式后，画布会自动暂时跳过胶片色彩、颗粒、光晕与片边/拍立得边框效果，呈现干净的线性去胶片底图方便精准涂抹与判断修补效果，并在右栏显示提示；点击「退出涂抹」或切换其他工具后自动恢复胶片模拟，且不改动照片的胶片设置或撤销历史

### English

- **Fixed Smart Removal failing after installing the model pack**: The Windows installer now bundles the isolated smart inpaint worker executable and resolves its path reliably on launch and after pack installation, so existing installed **Smart Object Removal (SD 1.5 Inpaint Q8)** packs work out of the box
- **Automatic film bypass while retouching**: Entering **Paint to remove** now temporarily bypasses film color, grain, halation, film borders, and instant cards so strokes and removal previews are judged cleanly against the pre-film image (with a notice shown in the Retouch panel), and restores film rendering immediately when exiting brush or switching tools without mutating saved film settings or undo history

### v3.4.1 — 在线一键安装「智能移除」大模型包与流式 2 GiB 模型包安装器 / One-click online Smart Object Removal model pack & streaming 2 GiB installer

### 中文

- **在线一键安装「智能移除」大模型包**：正式上线 **Smart Object Removal (SD 1.5 Inpaint Q8)** 可选 AI 模型包，内置 Vulkan 硬件加速推理与修补权重；在「设置 → 内容包」点击一键下载并通过 Ed25519 数字签名与 SHA-256 校验后，即可直接在「涂抹消除 → 智能移除」中使用
- **流式大体积内容包引擎**：内容包下载与解压校验全面升级为磁盘流式处理，支持最高 2 GiB 级别大模型包零内存膨胀安装，并在网络/读取过程支持随时取消与自动清理临时文件
- **稳定性优化**：延长复杂生成修补调用的超时余量，适配首次运行 Vulkan 着色器编译场景 ([#66](https://github.com/Markhhyu/ClearRoll/pull/66))

### English

- **One-click online Smart Object Removal model pack**: Published the signed **Smart Object Removal (SD 1.5 Inpaint Q8)** optional model pack (bundled with Vulkan GPU inference runner and quantized SD 1.5 inpainting weights) for direct one-click installation from Settings → Content packs
- **Streaming 2 GiB pack downloader & installer**: Upgraded both repository downloads and local archive installation to stream chunks and SHA-256 verification directly to staging on disk with minimal memory footprint and clean cancellation cleanup
- **Generation headroom**: Extended retouch RPC timeout budget so first-time Vulkan shader compilation completes reliably without spurious timeouts

### v3.4.0 — Phase 2 复杂场景智能移除与本地 AI 多后端 / Phase 2 complex-scene smart removal & multi-backend local AI runtime

### 中文

- **复杂场景「智能移除」与隔离推理引擎**：正式启用涂抹消除「智能移除」档位，通过独立隔离的工作进程完成复杂场景（如人群、大面积杂物与阴影）的非破坏性胶片前修补；支持实时进度条展示、随时取消任务，并对已生成的记录一键「换一个结果（↻）」重新生成 ([#66](https://github.com/Markhhyu/ClearRoll/pull/66))
- **本地模型与 CLI 灵活接入**：支持在「内容包」安装 GGUF/safetensors 智能消除模型包，也可在「设置 → 渲染」中直接指定本机 `sd-cli` 可执行文件与 `.gguf`/`.safetensors` 权重路径即插即用 ([#66](https://github.com/Markhhyu/ClearRoll/pull/66))
- **AiRuntime 多加速后端与显存掌控**：支持在「设置 → 渲染」动态选择推理加速后端（自动、DirectML、CUDA、TensorRT、OpenVINO 或 CPU）与空闲显存自动释放时间；在「设置 → 内存」新增 AI 模型与工作进程实时显存账本，支持一键「立即释放 AI 显存」而不打断胶片渲染缓存 ([#66](https://github.com/Markhhyu/ClearRoll/pull/66))

### English

- **Complex-scene Smart Removal in an isolated worker**: Enabled the **Smart erase** retouch tier running out-of-process for challenging removals (crowds, large clutter, cast shadows) prior to film emulation, complete with live progress feedback, cancellation, and one-click `↻` seed regeneration on committed edits ([#66](https://github.com/Markhhyu/ClearRoll/pull/66))
- **Flexible local weight & CLI configuration**: Accepts both installed `inpaint-smart` model packs and optional user-supplied `sd-cli` / `.gguf` / `.safetensors` paths configured directly in Settings → Rendering ([#66](https://github.com/Markhhyu/ClearRoll/pull/66))
- **Multi-backend AI runtime & VRAM controls**: Added live execution-backend selection (Auto, DirectML, CUDA, TensorRT, OpenVINO, CPU) and idle VRAM auto-unload timeouts in Settings → Rendering, alongside a live AI runtime ledger and one-click **Release AI VRAM** control in Settings → Memory ([#66](https://github.com/Markhhyu/ClearRoll/pull/66))

### v3.3.0 — 非破坏性涂抹消除、在线签名模型包仓库与统一本地 AI 运行时 / Non-destructive object removal, signed online model packs & unified local AI runtime

### 中文

- **涂抹消除（非破坏性胶片前修补）**：右栏新增「涂抹消除 · 物体移除」工具，支持在单张照片上多笔涂抹、橡皮擦微调、撤销单笔并点击「应用消除」，在胶片模拟之前完成物体移除并自动融入胶片色彩与颗粒；涂抹范围之外 100% 保留原始像素，所有消除记录均可随时开关、重排、撤销并在导出时保持一致 ([#65](https://github.com/Markhhyu/ClearRoll/pull/65))
- **在线一键安装模型包**：打通已签名在线模型包仓库，支持在「设置 → 内容包」中自动检测并一键下载安装 **ISNet 主体分割（FP16）** 与 **Big-LaMa 快速物体消除（FP16）** 两个可选 AI 模型包，校验 Ed25519 数字签名与 SHA-256 完整性后即装即用 ([#63](https://github.com/Markhhyu/ClearRoll/pull/63))
- **本地 AI 运行时与扩展预留**：重构多任务本地 AI 推理运行时并在消除面板中预留「智能移除」复杂场景接口，同时支持在边缘羽化过程中可选开启「保护主体」避免误伤人物/前景轮廓 ([#64](https://github.com/Markhhyu/ClearRoll/pull/64), [#65](https://github.com/Markhhyu/ClearRoll/pull/65))

### English

- **Non-destructive pre-film object removal**: Added an Object Removal brush section for single photographs supporting multi-stroke painting, eraser subtraction, stroke undo, and explicit Apply before film emulation so healed regions pick up authentic film color and grain while unmasked pixels stay bit-identical and every edit remains toggleable, undoable, and export-consistent ([#65](https://github.com/Markhhyu/ClearRoll/pull/65))
- **Signed one-click online model packs**: Enabled the pinned signed model pack repository so both optional **ISNet Subject Segmentation (FP16)** and **Big-LaMa Fast Object Removal (FP16)** packs can be discovered and installed in one click from Settings → Content packs with Ed25519 signature and SHA-256 verification ([#63](https://github.com/Markhhyu/ClearRoll/pull/63))
- **Unified AI runtime foundation**: Unified local multi-task model orchestration with optional foreground subject protection during feather blending and a reserved Smart erase mode slot for future complex-scene removal packs ([#64](https://github.com/Markhhyu/ClearRoll/pull/64), [#65](https://github.com/Markhhyu/ClearRoll/pull/65))

### v3.2.1 — GPU 输出色彩转换、扫描仪强度滑块、11 组 Float16 Minilab LUT 与安装包瘦身 / GPU output color transform, scanner intensity slider, 11-pair Float16 Minilab LUTs & slimmer installer

### 中文

**新特性**
- **scanner**：新增彩扩扫描仪模拟强度滑块（`scanner_amount`，`0%–100%`），贯穿 C++ 引擎、Vulkan/Metal 着色器与桌面端参数栏，强度归零时完整跳过扫描仪着色通道 ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))
- **minilab**：65³ Minilab 查表目录由 8 组扩充至 **11 组**，新增 `Fujifilm Pro 400H × Crystal Archive Type II`、`Kodak Vision3 250D × 2383` 与 `Kodak Vision3 50D × 2383`，全部通过色相误差与中性灰精度验收 ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))

**性能优化**
- **engine**：新增 `spk::view::transform_rgba16` 将宿主 `package_pixels` 输出色彩转换迁移至 GPU，3300 万像素（`7028×4688`）稳态转换提速 **6.7 倍**（`841.3 ms → 126.3 ms`），8-bit 像素最大偏差 `≤ 1` 码并保留 `SPEKTRAFILM_CPU_OUTPUT_TRANSFORM=1` 回退开关 ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))
- **minilab**：支持向后兼容的 IEEE-754 Float16 `.lut3d` 格式并将 10 张查表转为半精度（保留 2 张上游基准表为 Float32），在扩充至 11 组配对的同时总资源体积由 **29.66 MB** 降至 **23.07 MB** ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))
- **build**：Windows 安装包默认按需跳过可选的 `onnxruntime.dll` / `DirectML.dll` 打包（未压缩减少 **31.67 MB**，安装包由 83.6 MB 瘦身至约 63 MB；需内嵌时可通过 `CLEARROLL_BUNDLE_ONNXRUNTIME=1` 开启） ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))
- **vulkan**：将富士 Frontier SP-3000 宽半径模糊升级为可分离高斯金字塔，显著降低高分辨率帧的扫描仪着色耗时 ([#61](https://github.com/Markhhyu/ClearRoll/pull/61)) ([`a682a7d`](https://github.com/Markhhyu/ClearRoll/commit/a682a7d))
- **host**：将交互式 `probe` 与缩略图请求并行调度至 `g_cpu_pool`，避免图库探测阻塞实时预览渲染 ([#61](https://github.com/Markhhyu/ClearRoll/pull/61)) ([`a682a7d`](https://github.com/Markhhyu/ClearRoll/commit/a682a7d))

**问题修复与工程清理**
- **host**：修复导出图像编码参数 `deflate` 校验逻辑缺陷 ([#61](https://github.com/Markhhyu/ClearRoll/pull/61)) ([`a682a7d`](https://github.com/Markhhyu/ClearRoll/commit/a682a7d))
- **build,frontend**：新增打包前 Vulkan `.spv` 完整性与新鲜度校验（`vulkan-shaders.mjs`）、修复 `gestures.spec.ts` 拖拽排序时序抖动、引入 `libraryActions.ts` 消除 Vite 动态导入告警并修复 React `act(...)` 测试警告，同时清理 12 份已弃用的 GLib/PCRE2/libffi 第三方许可文件 ([#61](https://github.com/Markhhyu/ClearRoll/pull/61), [#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`a682a7d`](https://github.com/Markhhyu/ClearRoll/commit/a682a7d), [`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f), [`f3252a5`](https://github.com/Markhhyu/ClearRoll/commit/f3252a5))
- **docs**：全面刷新中英文 README 最新版软件截图与说明，并更新 `DIFFERENCES.md` ([`14b7f07`](https://github.com/Markhhyu/ClearRoll/commit/14b7f07), [#61](https://github.com/Markhhyu/ClearRoll/pull/61), [#62](https://github.com/Markhhyu/ClearRoll/pull/62))

### English

**Feature**
- **scanner**: Add a lab scanner intensity slider (`scanner_amount`, `0%–100%`) across the C++ engine, Vulkan/Metal shaders, and desktop right rail, bypassing scanner passes completely at `0%` ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))
- **minilab**: Expand the 65³ Minilab LUT catalog from 8 to **11 pairs**, adding `Fujifilm Pro 400H × Crystal Archive Type II`, `Kodak Vision3 250D × 2383`, and `Kodak Vision3 50D × 2383`, all verified against hue-accuracy and neutral-balance gates ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))

**Perf**
- **engine**: GPU-accelerate host `package_pixels` output color transforms via `spk::view::transform_rgba16`, delivering a **6.7x** steady-state speedup on 33 MP (`7028×4688`) frames (`841.3 ms → 126.3 ms`) with `max_abs_diff <= 1` 8-bit code and `SPEKTRAFILM_CPU_OUTPUT_TRANSFORM=1` fallback ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))
- **minilab**: Add backward-compatible IEEE-754 float16 `.lut3d` support and convert 10 tables while preserving the 2 upstream reference tables in float32, reducing total Minilab payload from **29.66 MB** (9 files) to **23.07 MB** (12 files) even with 3 new pairs ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))
- **build**: Slim default Windows packaging by omitting optional `onnxruntime.dll` / `DirectML.dll` unless `CLEARROLL_BUNDLE_ONNXRUNTIME=1` is set (`-31.67 MB` uncompressed; installer shrinks from 83.6 MB to ~63 MB) ([#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f))
- **vulkan**: Accelerate Fujifilm Frontier SP-3000 wide-radius blur on high-resolution frames using a separable Gaussian pyramid ([#61](https://github.com/Markhhyu/ClearRoll/pull/61)) ([`a682a7d`](https://github.com/Markhhyu/ClearRoll/commit/a682a7d))
- **host**: Parallelize interactive `probe` and thumbnail requests onto `g_cpu_pool` so library scans no longer block live preview renders ([#61](https://github.com/Markhhyu/ClearRoll/pull/61)) ([`a682a7d`](https://github.com/Markhhyu/ClearRoll/commit/a682a7d))

**Fix & Housekeeping**
- **host**: Fix PNG/TIFF `deflate` compression parameter validation bug during export ([#61](https://github.com/Markhhyu/ClearRoll/pull/61)) ([`a682a7d`](https://github.com/Markhhyu/ClearRoll/commit/a682a7d))
- **build,frontend**: Guard Windows packaging against missing or stale Vulkan `.spv` shaders (`vulkan-shaders.mjs`), stabilize Playwright `gestures.spec.ts` drag-reorder timing, decouple `state/library.ts` via `libraryActions.ts` to eliminate Vite dynamic-import warnings, fix the React `act(...)` test warning, and remove 12 orphaned GLib/PCRE2/libffi license notices ([#61](https://github.com/Markhhyu/ClearRoll/pull/61), [#62](https://github.com/Markhhyu/ClearRoll/pull/62)) ([`a682a7d`](https://github.com/Markhhyu/ClearRoll/commit/a682a7d), [`1cbbc5f`](https://github.com/Markhhyu/ClearRoll/commit/1cbbc5f), [`f3252a5`](https://github.com/Markhhyu/ClearRoll/commit/f3252a5))
- **docs**: Refresh bilingual README screenshots and copy for ClearRoll 3.2.x and update `DIFFERENCES.md` ([`14b7f07`](https://github.com/Markhhyu/ClearRoll/commit/14b7f07), [#61](https://github.com/Markhhyu/ClearRoll/pull/61), [#62](https://github.com/Markhhyu/ClearRoll/pull/62))

### v3.2.0 — 电影/彩扩级胶片物理建模、诺日士/富士扫描仪后端与全链路交互提速 / Industry-ceiling film physics, modeled Noritsu/Frontier scanner backends & interaction speedups

### 中文

**新特性**
- **scanner**：新增彩扩扫描仪第一阶段物理建模后端，支持诺日士 HS-1800（窄带 LED 分色与通透暗部）与富士 Frontier SP-3000（Hyper-Tone 局部宽容度映射与颗粒抑噪 Hyper-Sharpness），保持黑白中性、工作空间一致与分带零误差 ([#60](https://github.com/Markhhyu/ClearRoll/pull/60)) ([`80e736a`](https://github.com/Markhhyu/ClearRoll/commit/80e736a))
- **phase3**：上线双半径 DIR 抑制拆分与 2 步不动点迭代、黑白 Callier Q 因子（聚光↔漫射放大机质感）与冷/暖/硒调银盐光谱、8 组主流负片×相纸 65³ Minilab 查表、AMPAS 相机 SSF 光谱前端校准、富士第四青色感色层及布尔随机圆盘颗粒引擎 ([#59](https://github.com/Markhhyu/ClearRoll/pull/59)) ([`c4cf8e9`](https://github.com/Markhhyu/ClearRoll/commit/c4cf8e9))
- **phase2**：新增双尺度团簇 NPS 与相纸颗粒、Saunderson 相纸表面光学（光面/钡地/微粒/哑光）、基于场景亮度的 Veiling Glare 杂散光 PSF、CTA/PET 片基物理防光晕、官方 MTF 曲线与逐像素互易律失效 ([#58](https://github.com/Markhhyu/ClearRoll/pull/58)) ([`2223841`](https://github.com/Markhhyu/ClearRoll/commit/2223841))
- **phase1**：完成第一阶段胶片真实感升级、品牌重命名为 ClearRoll 与全链路 Agent 自验体系 ([#57](https://github.com/Markhhyu/ClearRoll/pull/57)) ([`7a91351`](https://github.com/Markhhyu/ClearRoll/commit/7a91351))
- **film**：升级胶片颗粒微结构，新照片默认切换至 Portra Endura 彩扩相纸并内置精选胶片预设 ([#55](https://github.com/Markhhyu/ClearRoll/pull/55)) ([`bbb774f`](https://github.com/Markhhyu/ClearRoll/commit/bbb774f))
- **ui**：新增清爽浅色与暖纸主题、快捷主题切换与悬停 HelpTip 界面减负 ([#54](https://github.com/Markhhyu/ClearRoll/pull/54)) ([`5cd3dd7`](https://github.com/Markhhyu/ClearRoll/commit/5cd3dd7))
- **test**：新增可选 `CLEARROLL_TEST_BRIDGE=1` 隔离测试数据目录与实时 CDP 端到端验证脚本 ([#52](https://github.com/Markhhyu/ClearRoll/pull/52)) ([`047a2c3`](https://github.com/Markhhyu/ClearRoll/commit/047a2c3))

**性能优化**
- **desktop,engine**：显示缓存改为零回传引用写入并消除主线程长任务卡顿，优化 RAW 半分辨率至全分辨率单次解码升级，并校准布尔圆盘颗粒 RMS 强度 ([#60](https://github.com/Markhhyu/ClearRoll/pull/60)) ([`85a42a5`](https://github.com/Markhhyu/ClearRoll/commit/85a42a5))
- **engine**：新增 GPU 高斯金字塔柔光镜、后台 RAW 预解码与宿主状态缓存 ([#56](https://github.com/Markhhyu/ClearRoll/pull/56)) ([`1f7099c`](https://github.com/Markhhyu/ClearRoll/commit/1f7099c))
- **ipc**：实现 Vulkan 至共享内存零拷贝回读、Rust `ShmLease`、热路径 crate `opt-level=3` 与 ORT 张量复用 ([#51](https://github.com/Markhhyu/ClearRoll/pull/51)) ([`94c2139`](https://github.com/Markhhyu/ClearRoll/commit/94c2139))
- **build**：精简 Windows 安装包体积并启用 Release LTO 与 SIMD 编译优化 ([#50](https://github.com/Markhhyu/ClearRoll/pull/50)) ([`9ba07de`](https://github.com/Markhhyu/ClearRoll/commit/9ba07de))
- **frontend**：GPU 计算直方图、8-bit 实时预览链路与 React 组件拆分减重 ([#49](https://github.com/Markhhyu/ClearRoll/pull/49)) ([`e51a68f`](https://github.com/Markhhyu/ClearRoll/commit/e51a68f))
- **vulkan**：共享内存分块 FIR 模糊与合并访存水平 IIR 加速 ([#48](https://github.com/Markhhyu/ClearRoll/pull/48)) ([`b30ca4c`](https://github.com/Markhhyu/ClearRoll/commit/b30ca4c))
- **vulkan**：新增常驻映射内联常量池与批内 Vulkan 命令提交 ([#47](https://github.com/Markhhyu/ClearRoll/pull/47)) ([`88ece4d`](https://github.com/Markhhyu/ClearRoll/commit/88ece4d))
- **raw**：将 GPU Bayer 去马赛克直接串联至 GPU 光学镜头校正 ([#46](https://github.com/Markhhyu/ClearRoll/pull/46)) ([`5338afc`](https://github.com/Markhhyu/ClearRoll/commit/5338afc))

**问题修复**
- **desktop**：切换胶片或加载旧 Sidecar 时自动门控未标定胶片/相纸组合的 EDR 开关（无损保留用户偏好），彻底避免引擎 EDR 校准报错 ([#60](https://github.com/Markhhyu/ClearRoll/pull/60)) ([`80e736a`](https://github.com/Markhhyu/ClearRoll/commit/80e736a))
- **desktop**：修复 Windows WebView2 CDP 接管并在返回图库时保留当前编辑会话 ([#53](https://github.com/Markhhyu/ClearRoll/pull/53)) ([`a073a0b`](https://github.com/Markhhyu/ClearRoll/commit/a073a0b))

### English

**Feature**
- **scanner**: Add Phase 1 modeled lab scanner backend supporting Noritsu HS-1800 (narrowband LED separation & open shadows) and Fujifilm Frontier SP-3000 (Hyper-Tone local dynamic range compression & grain-cored Hyper-Sharpness), preserving B&W neutrality, working-space invariance, and strip parity ([#60](https://github.com/Markhhyu/ClearRoll/pull/60)) ([`80e736a`](https://github.com/Markhhyu/ClearRoll/commit/80e736a))
- **phase3**: Add dual-radius DIR coupler split with 2-step fixed-point iteration, B&W Callier Q-factor & warm/cool/selenium silver spectra, 8-pair 65³ Minilab LUT catalog, AMPAS Camera SSF spectral calibration, Fujifilm 4th cyan layer, and Boolean random-disc grain engine ([#59](https://github.com/Markhhyu/ClearRoll/pull/59)) ([`c4cf8e9`](https://github.com/Markhhyu/ClearRoll/commit/c4cf8e9))
- **phase2**: Add dual-scale NPS grain clumps & print grain, Saunderson paper surface optics, scene-luminance Veiling Glare PSF, CTA/PET physical halation, published MTF curves, and per-pixel reciprocity failure ([#58](https://github.com/Markhhyu/ClearRoll/pull/58)) ([`2223841`](https://github.com/Markhhyu/ClearRoll/commit/2223841))
- **phase1**: Complete Phase 1 film realism upgrades, ClearRoll product rename, and Agent self-verification harness ([#57](https://github.com/Markhhyu/ClearRoll/pull/57)) ([`7a91351`](https://github.com/Markhhyu/ClearRoll/commit/7a91351))
- **film**: Upgrade film grain structure, default new photos to Portra Endura minilab print, and ship curated built-in presets ([#55](https://github.com/Markhhyu/ClearRoll/pull/55)) ([`bbb774f`](https://github.com/Markhhyu/ClearRoll/commit/bbb774f))
- **ui**: Add clean light & warm paper themes, theme switcher, and hover HelpTip declutter ([#54](https://github.com/Markhhyu/ClearRoll/pull/54)) ([`5cd3dd7`](https://github.com/Markhhyu/ClearRoll/commit/5cd3dd7))
- **test**: Add opt-in `CLEARROLL_TEST_BRIDGE=1`, isolated test data directories, and live CDP verification script ([#52](https://github.com/Markhhyu/ClearRoll/pull/52)) ([`047a2c3`](https://github.com/Markhhyu/ClearRoll/commit/047a2c3))

**Perf**
- **desktop,engine**: Introduce zero-bounce display cache eliminating WebView2 main-thread stalls, single-pass staged RAW redecode, and calibrated `boolean_disc` grain RMS ([#60](https://github.com/Markhhyu/ClearRoll/pull/60)) ([`85a42a5`](https://github.com/Markhhyu/ClearRoll/commit/85a42a5))
- **engine**: Add GPU Gaussian-pyramid diffusion filter, background RAW pre-decode, and cached host state ([#56](https://github.com/Markhhyu/ClearRoll/pull/56)) ([`1f7099c`](https://github.com/Markhhyu/ClearRoll/commit/1f7099c))
- **ipc**: Direct Vulkan-to-SHM zero-copy readback, Rust `ShmLease`, hot-crate `opt-level=3`, and ORT tensor reuse ([#51](https://github.com/Markhhyu/ClearRoll/pull/51)) ([`94c2139`](https://github.com/Markhhyu/ClearRoll/commit/94c2139))
- **build**: Slim Windows installer and enable Release LTO + SIMD flags ([#50](https://github.com/Markhhyu/ClearRoll/pull/50)) ([`9ba07de`](https://github.com/Markhhyu/ClearRoll/commit/9ba07de))
- **frontend**: GPU compute histogram, 8-bit live preview path, and React rendering split ([#49](https://github.com/Markhhyu/ClearRoll/pull/49)) ([`e51a68f`](https://github.com/Markhhyu/ClearRoll/commit/e51a68f))
- **vulkan**: Shared-memory tiled FIR blur and coalesced horizontal IIR pass ([#48](https://github.com/Markhhyu/ClearRoll/pull/48)) ([`b30ca4c`](https://github.com/Markhhyu/ClearRoll/commit/b30ca4c))
- **vulkan**: Add mapped inline constant arena and intra-batch Vulkan command submission ([#47](https://github.com/Markhhyu/ClearRoll/pull/47)) ([`88ece4d`](https://github.com/Markhhyu/ClearRoll/commit/88ece4d))
- **raw**: Chain GPU Bayer demosaic directly with GPU optical lens correction ([#46](https://github.com/Markhhyu/ClearRoll/pull/46)) ([`5338afc`](https://github.com/Markhhyu/ClearRoll/commit/5338afc))

**Fix**
- **desktop**: Non-destructively gate uncalibrated EDR film/paper pairs on film switching and sidecar load to prevent engine validation errors ([#60](https://github.com/Markhhyu/ClearRoll/pull/60)) ([`80e736a`](https://github.com/Markhhyu/ClearRoll/commit/80e736a))
- **desktop**: Fix Windows WebView2 CDP takeover and preserve active session on Library return ([#53](https://github.com/Markhhyu/ClearRoll/pull/53)) ([`a073a0b`](https://github.com/Markhhyu/ClearRoll/commit/a073a0b))

### v3.1.0 — 全链路 GPU 加速、WebGPU 高精度画布与性能全面升级 / End-to-end GPU acceleration, WebGPU HDR canvas, and major performance upgrades

### 中文
- **全链路渲染与编辑提速**：引入显存分配与管线缓存、逐像素计算融合，并将局部调整移至 GPU 执行，拖动滑块、缩放预览与切换照片更跟手。
- **RAW 解码与镜头校正 GPU 加速**：支持的 Bayer RAW 直接在 GPU 完成去马赛克与实时白平衡，光学镜头畸变、暗角与色差校正也迁移至 GPU 并移除外部镜头库依赖。
- **WebGPU HDR / 10-bit 画布与共享内存传输**：中央画布优先采用 WebGPU 高精度浮点渲染（不支持时自动回退 WebGL2），预览帧改为共享内存流式传输，大幅降低大图延迟。
- **更流畅的图库与批量导出**：图库升级为关系型索引、增量持久化与虚拟化网格；批量导出采用单进程三阶段流水线，显著降低内存占用并加快出图速度。
- **更轻量的安装包与按需 AI 蒙版**：主体分割模型改为按需下载的 FP16 内容包以大幅缩减初始安装包体积，并在 Windows 上通过 GPU 加速主体蒙版推理。

### English
- **Faster rendering and local editing**: Added GPU memory/pipeline caching, fused pointwise compute passes, and GPU-accelerated local adjustments for snappier slider feedback and photo switching.
- **GPU-accelerated RAW demosaic and optical lens correction**: Supported Bayer RAW files now demosaic and adjust white balance directly on the GPU; lens distortion, vignetting, and chromatic aberration correction also run on the GPU with no external lens library dependencies.
- **WebGPU HDR / 10-bit canvas and shared-memory streaming**: The editor canvas now prefers WebGPU floating-point rendering (with automatic WebGL2 fallback) and streams frames over shared memory for lower large-image latency.
- **Smoother Library and faster batch export**: The Library now uses indexed SQLite queries, incremental persistence, and a virtualized grid; batch export runs on a single-host three-stage pipeline with lower memory use and higher throughput.
- **Smaller installer and GPU-accelerated AI masks**: The subject segmentation model is now an on-demand FP16 content pack to reduce installer size, with GPU-accelerated inference on Windows.

### v3.0.1 — Windows 宿主不再依赖 MinGW 运行库 / The Windows host no longer needs the MinGW runtime

<h4 id="cn-3.0.1">这个版本只修安装包</h4>

- **v3.0.0 的 `spektralab-host.exe` 在干净的 Windows 上启动即退出。** 它用 WinLibs GCC 16.2.0（ucrt-posix-seh r3）动态链接了 `libgcc_s_seh-1.dll`、`libstdc++-6.dll`、`libwinpthread-1.dll` 和 `libgomp-1.dll`，而这份 `libgomp` 还导入 `libdl.dll`。安装包只带了 onnxruntime 的 MSVC 运行库（`msvcp140.dll`、`msvcp140_1.dll`、`vcruntime140.dll`、`vcruntime140_1.dll`）。进程在进入 CRT 之前以 `0xC0000135`（`STATUS_DLL_NOT_FOUND`）结束，界面只显示引擎启动失败。
- **原因：** 交叉构建 `engine/build-windows-cross.sh` 传了 `-DSPEKTRALAB_STATIC_RUNTIME=ON`，静态链接 libstdc++、libgcc、winpthread，并用 `libgomp.a`（再挂上 MinGW 的 `libdl.a`）。本机的 `engine/build-windows.ps1` 没有这个开关，也没有导入检查。它只把 MinGW DLL 复制到 `build/windows/engine/` 给测试用，`stage-host.sh` 不会把它们打进安装包。`package.mjs` 按固定名单复制 DLL，不读宿主的导入表。v2.3.0 的宿主（WinLibs GCC 15.2.0）是静态链接的，所以没有这个问题。
- **修复：** 本机构建同样打开静态运行库，OpenMP 使用 `libgomp.a`。编译器没有静态 `libgomp.a` 时改为关闭 OpenMP（串行 RAW 解码），而不是导入 `libgomp-1.dll`，与交叉构建一致。链接之后用 `objdump -p` 核对宿主，导入超出系统允许列表即失败。打包时解析每个已暂存的 exe 和 dll 的导入表：既不是 Windows 系统 DLL、载荷里也没有的导入会让构建失败。onnxruntime 1.20.1 导入的四个 VC++ 运行库，在 Windows 上若宿主目录里没有，会从 Visual Studio 的 x64 CRT 目录补进安装包。
- **这里能做的验证：** `node --test desktop/scripts/windows-imports.test.mjs` 覆盖导入表解析、v3.0.0 那种缺 DLL 的载荷，以及允许列表与两条构建脚本一致。这个环境不能跑 Windows 链接器。
- **维护者在 Windows 上确认：** 跑 `engine/build-windows.ps1 -HostBuild`，然后 `objdump -p build\windows\engine\host\spektralab-host.exe`，`DLL Name` 只应有系统 DLL。再跑 `node desktop/scripts/package.mjs win`，打包脚本在出包前做同样的检查。

<h4 id="en-3.0.1">This release only fixes the installer</h4>

- **v3.0.0's `spektralab-host.exe` exits as it starts on a clean Windows machine.** Built with WinLibs GCC 16.2.0 (ucrt-posix-seh r3), it dynamically imports `libgcc_s_seh-1.dll`, `libstdc++-6.dll`, `libwinpthread-1.dll` and `libgomp-1.dll`, and that `libgomp` also imports `libdl.dll`. The installer shipped only the MSVC runtime onnxruntime needs (`msvcp140.dll`, `msvcp140_1.dll`, `vcruntime140.dll`, `vcruntime140_1.dll`). The process ends with `0xC0000135` (`STATUS_DLL_NOT_FOUND`) before the CRT can print anything, and the window only reports that the engine failed to start.
- **Cause:** the cross build `engine/build-windows-cross.sh` passes `-DSPEKTRALAB_STATIC_RUNTIME=ON`, which links libstdc++, libgcc and winpthread statically and uses `libgomp.a` (plus MinGW's `libdl.a` where the static archive needs it). The native `engine/build-windows.ps1` did not pass the flag and did not check imports. It copied the MinGW DLLs into `build/windows/engine/` for the tests; `stage-host.sh` does not put that directory in the installer. `package.mjs` copied a fixed DLL list and never read the host's import table. v2.3.0's host (WinLibs GCC 15.2.0) was linked statically, so it did not have this failure.
- **Fix:** the native build passes the same static-runtime flag, and OpenMP uses `libgomp.a`. A compiler with no static `libgomp.a` builds LibRaw without OpenMP (serial RAW decode) instead of importing `libgomp-1.dll`, matching the cross build. After the link, `objdump -p` fails the build if the host imports anything outside the system allow-list. Packaging parses the import table of every staged exe and dll and fails when an import is neither a Windows system DLL nor a file in the payload. On Windows, if the host directory does not already contain the four VC++ runtime DLLs that onnxruntime 1.20.1 imports, they are copied from Visual Studio's x64 CRT redist.
- **What was checked here:** `node --test desktop/scripts/windows-imports.test.mjs` covers PE import parsing, a payload shaped like v3.0.0, and the allow-list staying identical in both build scripts. This environment cannot run the Windows linker.
- **What to confirm on Windows:** run `engine/build-windows.ps1 -HostBuild`, then `objdump -p build\windows\engine\host\spektralab-host.exe`. `DLL Name` should list only system DLLs. Then run `node desktop/scripts/package.mjs win`; the packager repeats the check before it builds the installer.

### v3.0.0 — 放大预览、内容包、导出预设与图库 / Zoomed editing, content packs, export presets and the Library

### 中文
- 编辑时放大预览保留细节，缩略图进度只在图库显示。
- 内容包支持版本管理、更新和回滚，安装时检查文件、兼容性和依赖。缺少照片引用的包时会提示，可重新链接。
- 新增导出预设和水印模板，支持保存与管理自己的编辑预设。拼接导出保留每张照片的独立边框。
- 改进图库按文件夹、星级和集合浏览的体验。

### English
- Zoomed editing retains fine detail, and thumbnail progress appears only in the Library.
- Manage, update, and roll back content packs. Installation checks files, compatibility, and dependencies; missing packs are reported and can be relinked.
- Use export presets and watermark templates, save and manage your own edit presets, and keep per-photo borders in collage exports.
- Improved Library browsing by folder, rating, and collection.

### v2.3.0 — 局部笔刷、拍立得相纸与长曝 / Brush masks, instant paper and long exposures

<h4 id="cn-2.3.0">新增</h4>

- **局部笔刷蒙版**：在局部调整里可以直接在照片上涂改，支持擦除、笔刷大小和柔度；局部调整的反馈改为画布实时的预览层。
- **导出水印**：导出配方可设置文字、位置、透明度和字号，水印写进文件，不进入胶片或相纸模型。
- **打印 LUT 交付**：导出 `.cube` 时同时生成身份清单和 OCIO NamedTransform，记录相纸、尺寸与 profile 哈希。
- **长曝光互易律**：相机面板新增快门时间；Pro 400H 与 Superia X-Tra 400 按厂商表自动补偿。
- **高光重建**：RAW 高光裁切时按邻域比值恢复单通道，减少高光偏色。
- **颗粒与 ISO 数据**：50D 使用测得的团簇结构，消费级彩色采用 Gold 400 / Fuji 400 的类锚点，29 款片种补上 ISO。
- **色彩纬度提示**：局部调整面板标出约 4.2–4.4 档的彩色可用范围，和更宽的影调范围区分。
- **拍立得工作台**：胶片与拍立得分成独立标签页；拍立得包含 31 款相纸边框，可按经典、彩色、图案、金属筛选。
- **可自定义底边**：日期、胶片、快门、光圈、ISO 可单独开关，支持日期样式、自定义模板与中文手写字体。
- **真实画幅与相纸质感**：按 600/SX-70/i-Type、Spectra、Instax mini/SQUARE/WIDE 的真实像区比例裁切；纸面加入低频纹理与边角衰减，画布和软打样显示圆角。
- **圆角导出与分辨率限制**：PNG 写入透明圆角切口，JPEG/TIFF 保持直角不再出现白角；拍立得按 7–10 lp/mm 的公开分辨率带加入轻 MTF 限制。

<h4 id="en-2.3.0">New</h4>

- **Local brush masks**: paint directly on the photo in Local Adjustments, with erase, size and softness; local feedback now uses a live canvas preview.
- **Export watermark**: recipe text, position, opacity and size are written into the exported file, outside the film and paper model.
- **Print LUT delivery**: exporting a `.cube` also writes an identity manifest and an OCIO NamedTransform with the paper, size and profile hashes.
- **Long-exposure reciprocity**: the camera panel gains a shutter time; Pro 400H and Superia X-Tra 400 apply the manufacturer's correction.
- **Highlight reconstruction**: clipped RAW channels are recovered from neighbouring ratios to reduce coloured highlight fringes.
- **Grain and ISO data**: 50D uses its measured clump structure, consumer colour stocks take the Gold 400 / Fuji 400 class anchor, and 29 films declare an ISO.
- **Colour-latitude note**: Local Adjustments shows the roughly 4.2–4.4 stop colour window separately from the wider tonal range.
- **Instant workbench**: film and instant stocks now live in separate tabs; instant film includes 31 paper borders, filterable as classic, colour, pattern and metallic.
- **Custom foot**: date, film, shutter, aperture and ISO each toggle independently, with date styles, a custom template and a Chinese handwritten face.
- **Real frame and paper**: crop to the real 600/SX-70/i-Type, Spectra and Instax mini/SQUARE/WIDE image window; the paper gains low-frequency texture and corner falloff, with rounded corners in the canvas and proof.
- **Rounded export and resolution**: PNG writes a transparent rounded cut-out while JPEG/TIFF stay square instead of showing white corners; instant prints take a light 7–10 lp/mm MTF limit.


### v2.2.1 — 颗粒重标定：HP5 Plus 与 VISION3 / Grain recalibration for HP5 Plus and the VISION3 stocks

<h4 id="cn-2.2.1">画质</h4>

- **HP5 Plus 颗粒**：按公开扫描数据重标定团簇与幅度，暗部和高光的颗粒不再是同一种。
- **VISION3 250D / 200T / 500T**：三款电影负片各自按厂商 MTF 曲线设定细节扩散，不再共用 50D 的一套参数。

<h4 id="en-2.2.1">Image quality</h4>

- **HP5 Plus grain**: clumping and amplitude recalibrated from public scan statistics, so shadows and highlights no longer share one grain.
- **VISION3 250D / 200T / 500T**: each cinema negative takes its own detail spread from the published MTF curves instead of 50D's.

### v2.2.0 — 显影与光泽、拼贴导出 / Instant development, gloss and a collage of the prints

<h4 id="cn-2.2.0">新增</h4>

- **即时成像显影**：卡片多了一个「显影」滑块，可以从空白相纸一直调到成片，右侧还有「重新显影」。
- **表面光泽**：卡片表面多了一层可调的光泽，默认 35%，预览和导出跟随。
- **拼贴导出**：把选中的即时成像照片排成一张海报——网格、条带、手账三种版式，每张可以拖动、缩放、旋转，最后存成 JPEG。

<h4 id="en-2.2.0">New</h4>

- **Instant development**: cards gain a Development slider from blank paper to the finished print, plus Develop again.
- **Surface gloss**: a soft, adjustable sheen on the card face, 35% by default, carried through preview and export.
- **Collage export**: arrange picked instant prints into one poster — grid, strip or scrapbook — drag, scale and rotate each print, then save a JPEG.

### v2.1.1 — 安装包补回主体蒙版所需的运行库与模型 / The subject-mask runtime and model are back in the installer

<h4 id="cn-2.1.1">这个版本只修安装包</h4>

- **v2.1.0 的安装包缺少两样运行时文件**：ISNet 主体分割模型 `isnet-general-use.onnx`（170.4 MB）与 `onnxruntime.dll`（11.0 MB）。缺了它们，宿主的主体/背景蒙版会静默退回颜色蒙版——应用能装、能开图，只是 AI 蒙版不工作。安装包因此从 2.0.0 的 210.9 MB 掉到 44.7 MB，而当时所有 CI 作业都是绿的。
- **原因**：模型由 Git LFS 管理，`actions/checkout` 没有 `lfs: true`，CI 检出的是 134 字节指针；`onnxruntime.dll` 不在版本库里，仓库中也没有任何步骤负责获取它，`package.mjs` 只在"宿主目录里恰好有"时才复制。
- **修复**：`engine-windows-cross` 作业改为 `lfs: true`；新增 `engine/setup-onnxruntime.{sh,ps1}`，从 NuGet 固定 1.20.1（对应头文件 `ORT_API_VERSION 20`）并校验 SHA-256；`stage-host.sh` 在没有该 DLL 时拒绝生成 Windows 宿主；`package.mjs` 在出包前拒绝缺失、截断或仍是 LFS 指针的模型，并打印实际体积。
- **验证**：三种残缺形态（模型缺失 / 模型是指针 / 有模型无 DLL）都被打包脚本拦下并给出修复命令；本地 MinGW GCC 16.2 构建后 `ctest` 46/46；前端 `npm run check` 595 通过 / 2 跳过。安装包回到约 210 MB。

<h4 id="en-2.1.1">This release only fixes the installer</h4>

- **v2.1.0 shipped without two runtime files**: the ISNet subject model `isnet-general-use.onnx` (170.4 MB) and `onnxruntime.dll` (11.0 MB). Without them the host's subject/background mask silently falls back to the colour matte: the app installs and opens frames, the AI mask simply never runs. The installer fell from 2.0.0's 210.9 MB to 44.7 MB while every CI job stayed green.
- **Cause**: the model is tracked through Git LFS and `actions/checkout` had no `lfs: true`, so CI checked out the 134-byte pointer; `onnxruntime.dll` is untracked and no step in this repository fetched it — `package.mjs` copied it only if the host directory happened to contain it.
- **Fix**: `engine-windows-cross` now checks out with `lfs: true`; the new `engine/setup-onnxruntime.{sh,ps1}` fetch 1.20.1 from NuGet (matching `ORT_API_VERSION 20`) and verify its SHA-256; `stage-host.sh` refuses to stage a Windows host without that DLL; `package.mjs` refuses to package a missing, truncated or still-pointer model, and prints the sizes it saw.
- **Verification**: all three incomplete shapes (model absent, model is a pointer, model without the DLL) are rejected with the command that fixes them; the engine builds under MinGW GCC 16.2 and `ctest` passes 46/46; `npm run check` passes 595 tests with 2 skipped. The installer is back to about 210 MB.

### v2.1.0 — 拍立得全系、相纸相框与底边手写 / The full instant family, print cards and handwritten feet

<h4 id="cn-2.1.0">即时成像</h4>

- **全系拍立得/Instax**：在 600、SX-70、Instax mini 三个估算 profile 之外，新增 i-Type、Spectra、Instax SQUARE、Instax WIDE 四个同乳液格式别名（`derived_from`，数据读基片），目录 40 → 44 个 stock。它们仍是按公开层结构、ISO、Dmax/Dmin 与染料峰位构造的估算，不是厂商 sensitometry。
- **相纸相框**：画布、导出成片与导出软打样用同一套真实卡片比例（600 4.5/4.5/23.5 mm，Spectra 5/14.5/14.5，Instax mini 12/4/4，SQUARE 12/5/5，WIDE 4.5/12/12，按画面短边缩放）。画布 fit 时按卡片居中，缩放/平移跟随画面；导出页与右栏各有开关（默认开），胶片旁路、前后对比、半格拼接、片边模式不画。
- **底边手写**：可自动写 EXIF 日期 + 胶片 + 快门/光圈/ISO 两行，也可自定义一行 ASCII。画布用 Patrick Hand（SIL OFL 1.1），宿主用同一 TTF 经 `stb_truetype` 写进导出与 proof；批量导出在捕获时冻结文字。
- **目录生成**：`gen-catalog.py` 解析别名时现在同时搜索 `resources/` 与 `resources_product/`，产品 profile 作为别名基片不会再 `FileNotFoundError`。

**验证**：前端 `tsc`（node/web/agent）、ESLint、Vitest **595 passed / 2 skipped**；C++ `main.cpp` 在 MinGW GCC 16.2 下 `-fsyntax-only -Wall -Wextra` 零输出；新增 `spk_host_instant_frame` 与 `spk_host_instant_caption` 两个独立编译运行的测试（卡片几何、8/16 位写入、纸脚范围、空文字/缺字体）。安装包由 `Desktop (Linux, Windows)` 工作流在本提交上构建并验证。已知限制：即时成像参数为估算；单程透射近似反射；颗粒未按 ISO 标定；手写仅 ASCII；Qt 原生前端未接卡片。

<h4 id="en-2.1.0">Instant film</h4>

- **The full Polaroid / Instax family**: alongside the estimated 600, SX-70 and Instax mini profiles, i-Type, Spectra, Instax SQUARE and Instax WIDE are added as same-emulsion format aliases (`derived_from`; the data comes from the base stock). The catalogue grows from 40 to 44 stocks. They remain estimates built from public layer order, ISO, Dmax/Dmin and dye peaks, not manufacturer sensitometry.
- **Print cards**: the canvas, the exported file and the export proof share one set of physical card proportions (600 4.5/4.5/23.5 mm, Spectra 5/14.5/14.5, Instax mini 12/4/4, SQUARE 12/5/5, WIDE 4.5/12/12, scaled by the image's short side). Fit centres the card; zoom and pan follow the picture. The export page and the right rail each have a switch (on by default); film bypass, before/after, half-frame pairs and Film Edge do not draw it.
- **Handwritten foot**: the card can print the EXIF date plus film and shutter/aperture/ISO on two lines, or one custom ASCII line. The canvas uses Patrick Hand (SIL OFL 1.1); the host writes the same TTF into the export and proof through `stb_truetype`. A batch freezes the text when the frames are captured.
- **Catalogue**: `gen-catalog.py` now resolves alias bases in both `resources/` and `resources_product/`, so a product profile can be an alias base without `FileNotFoundError`.

**Validation**: frontend `tsc` (node/web/agent), ESLint and Vitest **595 passed / 2 skipped**; `main.cpp` passes `-fsyntax-only -Wall -Wextra` under MinGW GCC 16.2 with no output; new `spk_host_instant_frame` and `spk_host_instant_caption` tests compile and run (card geometry, 8/16-bit writes, foot bounds, empty text/missing font). The installer is built and verified by the `Desktop (Linux, Windows)` workflow on this commit. Known limits: the instant parameters are estimates; single-pass transmission approximates reflection; grain is not ISO-calibrated; handwriting is ASCII-only; the Qt native frontend does not draw the card yet.

### v2.0.0 — 大版本：AI 蒙版、可完成的裁剪、富士负片与即时成像 / AI masks, finishable crop, Fujifilm negatives and instant film

<h4 id="cn-2.0.0">大版本内容</h4>

- **主体/背景蒙版重做**：宿主通过 ONNX Runtime 运行 ISNet 语义分割，在裁切/旋转后的显示编码源图上推理；树干、岩石、天空不再被颜色蒙版误当主体。主体/背景可分别调曝光、对比度、高光、阴影、饱和度、色温和色调；滑块复用缓存，预览/软打样/导出共用同一份蒙版。模型缺失时回退旧颜色蒙版。
- **裁剪可完成**：画布底部提供“完成裁剪 / 取消 / 复原为原图”，`Enter` 完成、`Esc` 取消；完成或取消后回到正常编辑，不再一直停在裁剪框。原生菜单的裁剪子菜单改为“画幅”，不再和左侧裁剪面板形成两个同名入口。三分线加亮到 1.25 px / 60%，自动水平继续保留。
- **新增富士负片**：Fujifilm Pro 160S、Pro 800Z、Reala Ace（135/120）。基于富士公开数据表，经公共 agx-emulsion/spektrafilm creator 重建，并按本应用 raw-midgrey 约定校正；3 款片 × 8 种打印纸的中性包全部求解。
- **新增即时成像（估算）**：Polaroid 600、Polaroid SX-70、Fujifilm Instax mini。它们是按公开层结构、ISO、Dmax/Dmin 和染料峰位构造的**估算** profile，不是厂商 sensitometry；用于在现有正片路径中预览即时成像风格。
- **Sony RAW 加速**：兼容 16 位路径直接在 LibRaw 解码平面做 fused float RGB 装箱，跳过 dcraw_mem_image 全幅拷贝；真实 RAW 与旧路径逐像素一致，解码/转换明显更快。

**验证**：前端 typecheck/lint 通过，Vitest 580 passed / 2 skipped；宿主三款富士负片在 DSC06767.tif 与 IMG_0450.cr3 上完成 open/preview/export；`catalog_profile_checks.py` 通过。即时成像为估算，不能宣称实测复刻。

<h4 id="en-2.0.0">Major release</h4>

- **Subject/background masks rebuilt**: the host runs ISNet through ONNX Runtime on a display-encoded source view in the finished crop/rotation. Tree trunks, rocks and sky are no longer selected as the subject by colour. Subject and background keep independent exposure, contrast, highlights, shadows, saturation, temperature and tint; slider moves reuse the cached matte, and preview, proof and export share it. A missing model falls back to the old colour matte.
- **Crop can be finished**: the canvas now has Done / Cancel / Restore original; Enter commits and Esc cancels. Leaving crop returns to the normal editor instead of keeping the crop frame. The native Crop submenu is now Frame geometry, so it no longer duplicates the left Crop panel. The thirds grid is brighter (1.25 px, 60%); auto level remains.
- **Fujifilm negatives**: Pro 160S, Pro 800Z and Reala Ace (135/120), built from Fujifilm publications with the public agx-emulsion/spektrafilm creator and renormalised to this app's raw-midgrey convention; all three films × eight print stocks have solved neutral packs.
- **Instant film (estimated)**: Polaroid 600, Polaroid SX-70 and Fujifilm Instax mini, constructed from published layer order, ISO, Dmax/Dmin and dye peaks. These are **estimates**, not manufacturer sensitometry, and are offered through the existing positive-stock path.
- **Sony RAW acceleration**: the compatible 16-bit path packs fused float RGB directly from LibRaw's plane, skipping the full dcraw_mem_image copy; real RAW output is pixel-identical to the legacy path and decode/convert are faster.

**Verification**: typecheck/lint pass; 580 frontend tests pass (2 skipped); the host opens, previews and exports all three Fujifilm negatives from DSC06767.tif and IMG_0450.cr3; `catalog_profile_checks.py` passes. Instant film is explicitly estimated, not a measured reproduction.

[Full changelog](https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.13.3...v2.0.0)

### v1.13.3 — 富士 Pro 160S / Pro 800Z / Reala Ace / Three Fujifilm colour negatives

<h4 id="cn-1.13.3">新增胶片</h4>

- 新增 **Fujifilm Pro 160S**、**Fujifilm Pro 800Z**、**Fujifilm Reala Ace** 三款 135/120 彩色负片。三款都使用富士公开数据表中的光谱感光度、特性曲线和 Dmin/Dmid，经公共 agx-emulsion/spektrafilm 方法生成 SpektraLab profile，并按本应用的 raw-midgrey 约定逐通道归一化。
- 三款片 × 8 种打印纸的中性滤色包全部写入数据库；18% 灰在 Crystal Archive II 上的 C*ab 为 0.16–0.41，Pro 400H 参考为 0.05–0.09。
- 颗粒按富士数据表 diffuse RMS 校准：Pro 160S=3、Pro 800Z=5、Reala Ace=4（相对 5.63 锚点）；不再回落到 50D 的颗粒。
- 固定支持 135 与 120；没有 220。

**数据与限制**：曲线由 Negs 从 Fujifilm Professional Film Data Guide AF3-207U (2005) 和 Reala Ace 013Ai158A (1996) 的 PDF 矢量路径抽取；PFDG 原件未取得，商业分发前需自行复核许可。片边文字没有实物证据，本版不添加猜测的 EDGE_WORDS，界面使用显示名。2383/2393 电影打印纸有滤色包但没有真实图视觉验收；主要用途仍是 Crystal Archive II / Portra Endura。

<h4 id="en-1.13.3">New films</h4>

- Added **Fujifilm Pro 160S**, **Fujifilm Pro 800Z** and **Fujifilm Reala Ace** as 135/120 colour negatives. Spectral sensitivity, characteristic curves and Dmin/Dmid come from Fujifilm publications; profiles were built with the public agx-emulsion/spektrafilm method and renormalised per channel to this app's raw-midgrey convention.
- Neutral print packs now exist for all three films on all eight print stocks. At 18% grey on Crystal Archive II the measured C*ab is 0.16–0.41 (Pro 400H reference 0.05–0.09).
- Grain follows the Fujifilm diffuse RMS figures: Pro 160S 3, Pro 800Z 5, Reala Ace 4, against the 5.63 anchor; no 50D fallback.
- Fixed 135 and 120 support; no 220.

**Data and limits**: curves were extracted by Negs from the vector paths of Fujifilm Professional Film Data Guide AF3-207U (2005) and Reala Ace 013Ai158A (1996). The PFDG original was not obtained; re-check the licence before commercial distribution. No physical edge-print evidence was available, so this release deliberately adds no guessed EDGE_WORDS and falls back to the display name. The 2383/2393 cinema papers have solved neutral packs but no real-image visual sign-off; the primary papers are Crystal Archive II and Portra Endura.

[Full changelog](https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.13.2...v1.13.3)

### v1.13.2 — 裁剪的完成、取消与复原 / A clear way out of Crop

<h4 id="cn-1.13.2">裁剪</h4>

- 裁剪模式现在有明确的浮动操作栏：**完成裁剪**、**取消**、**复原为原图**。完成保留当前裁剪并回到正常画布；取消恢复进入裁剪前的画幅；复原为原图重置裁剪、拉直、旋转和翻转。
- `Enter` 完成裁剪，`Esc` 取消裁剪（无改动时直接退出）。
- 原生菜单的裁剪子菜单改名为**画幅**，并加入完成/取消/复原，不再和左侧「裁剪」面板形成两个同名入口。
- 工具栏裁剪按钮或 `C` 键仍然进入裁剪；退出后画布恢复为裁切后的普通编辑状态，不再一直显示裁剪框。

<h4 id="en-1.13.2">Crop</h4>

- Crop mode now has an explicit floating action bar: **Done cropping**, **Cancel**, and **Restore original**. Done keeps the current crop and returns to the normal canvas; Cancel restores the geometry from before Crop was entered; Restore original resets crop, straighten, rotation and flips.
- `Enter` commits the crop and `Esc` cancels it (or simply leaves when nothing changed).
- The native Crop submenu is now **Frame geometry**, with Done/Cancel/Restore items, so it no longer duplicates the left rail's Crop panel as a second same-named entry point.
- The toolbar crop button and `C` still enter Crop; leaving restores the normal, cropped editing view instead of keeping the crop frame on screen.

### v1.13.1 — 可用的主体蒙版 / Usable subject masks

<h4 id="cn-1.13.1">蒙版</h4>

- 主体/背景蒙版改用 ISNet 语义分割模型（经 ONNX Runtime 在宿主内运行），不再靠背景与主体的颜色差异。人像场景里树干、岩石、天空等背景不会再被当成主体，主体与背景可分别调整曝光、对比度、高光、阴影、饱和度、色温和色调。
- 模型在成片的裁切/旋转坐标系上，对一张小的显示编码源图推理；预览、软打样和导出共用同一份蒙版。滑块拖动会复用缓存，不会每帧重跑模型。
- 模型或 `onnxruntime.dll` 缺失时自动回退到旧的颜色蒙版；任何失败都会继续显示画面，不会让编辑不可用。

<h4 id="cn-1.13.1-grid">裁切</h4>

- 裁切三分线改为更亮的白色线（1.25 px，60% 不透明度），裁剪框边框也略微加粗。

<h4 id="en-1.13.1">Masks</h4>

- Subject and background masks now use an ISNet semantic model (run in the host through ONNX Runtime) instead of colour separation. On portraits, tree trunks, rocks and sky are no longer treated as foreground; subject and background keep independent exposure, contrast, highlights, shadows, saturation, temperature and tint.
- The model runs on a small display-encoded source view in the same crop and rotation as the finished frame. Preview, soft proof and export share one matted result, and slider moves reuse the cached matte instead of running the model again.
- If the model or `onnxruntime.dll` is missing, the host falls back to the old colour matte; a failed mask never blocks the editor.

<h4 id="en-1.13.1-grid">Crop</h4>

- The crop thirds grid is now a brighter 1.25 px white line at 60% opacity, and the crop border is slightly heavier.

[Full changelog](https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.13.0...v1.13.1)

### v1.13.0 — 自动水平、主体/背景蒙版与 Sony RAW 加速 / Auto level, subject masks and faster Sony RAW

<h4 id="cn-1.13.0">裁切与蒙版</h4>

- 裁剪工具新增「自动水平」：从画面自动寻找地平线或垂直线并求平，显示角度与置信度；没有可信线条时明确提示，不会胡乱旋转；裁切框外区域压暗，裁切状态下双击画面可退出。
- 「局部调整 · 蒙版」新增「＋主体蒙版」和「＋背景蒙版」：宿主从成片自动分离主体，主体与背景可以分别调整曝光、对比度、高光、阴影、饱和度、色温和色调；羽化按画面短边计算，预览与导出使用同一份蒙版。
- 蒙版仍以成片坐标定位（裁剪、旋转之后），16 层上限和既有线性/径向蒙版行为不变。

<h4 id="cn-1.13.0-raw">Sony RAW</h4>

- Sony ARW 的 compatible16 解码新增融合装箱路径：跳过 `dcraw_make_mem_image` 的全幅 16 位中间拷贝，直接从 LibRaw 图像按方向生成 float RGB；同一样本逐像素与旧路径一致。
- A7 IV 7028×4688 ARW 实测：convert 135.0 → 75.1 ms（−44%），整段 decode 645.1 → 609.0 ms（−5.6%）；产品级峰值内存不增加。half_size、非恒等输出曲线、Foveon/浮点 RAW 等自动回退旧路径。

<h4 id="en-1.13.0">Crop and masks</h4>

- The Crop tool gains **Auto level**: it finds the frame's horizon or a strong vertical, applies the straighten angle and reports its confidence; a frame without a trustworthy line is refused rather than rotated. The area outside the crop is dimmed, and a double-click leaves the crop tool.
- Local Adjustments · Masks gains **+ Subject mask** and **+ Background mask**. The host separates the subject from the finished frame, so subject and background can be graded independently for exposure, contrast, highlights, shadows, saturation, temperature and tint. Feather is measured on the frame's short edge, and preview and export share the same matte.
- Masks keep the finished-frame coordinate convention (after crop and rotation); the 16-layer limit and the existing linear/radial masks are unchanged.

<h4 id="en-1.13.0-raw">Sony RAW</h4>

- The compatible16 Sony ARW decode gains a fused packing path: it skips `dcraw_make_mem_image`'s full 16-bit intermediate and writes float RGB straight from LibRaw's image with the output orientation. Pixels match the old path on the same sample.
- Measured on an A7 IV 7028×4688 ARW: convert 135.0 → 75.1 ms (−44%) and whole decode 645.1 → 609.0 ms (−5.6%), with no increase in product peak memory. half_size, a non-identity output curve, Foveon and floating-point RAW keep the old path.

[Full changelog](https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.12.1...v1.13.0)

### v1.12.1 — 显影前与显影后调整 / Pre- and post-development controls

<h4 id="cn-1.12.1">编辑面板</h4>

- 参数面板按「显影前」和「显影后」分为两页，每页都说明了调整作用的位置。缩窄侧栏或放大界面时，两个页签都能完整显示。
- 成片曝光、白平衡和局部蒙版位于「显影后」页顶部，成片暗角也移入该页。升级前停在「常用调整」的用户会直接进入「显影后」。

<h4 id="en-1.12.1">Editing panel</h4>

- The Parameters panel has two tabs, Pre-Dev and Post-Dev, each with a short explanation of what it adjusts. Both labels fit in the narrowest sidebar at all supported interface scales.
- Output exposure, white balance and local masks appear at the top of Post-Dev. The output vignette control also moves to Post-Dev. Users who last selected Basic will open directly on Post-Dev after upgrading.

[Full changelog](https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.12.0...v1.12.1)

### v1.12.0 — 径向蒙版与照片工作流 / Radial masks and photo workflow

<h4 id="cn-1.12.0">选片、试片与局部曝光</h4>

- 在「编辑 → 常用调整 → 局部调整 · 蒙版」选择「＋径向蒙版」，从脸部中心向外拖出椭圆即可调整局部曝光。中心点可移动蒙版，两个边缘手柄可分别调整宽和高。羽化控制亮度过渡。旧照片保留原有径向蒙版的效果。
- 导入文件夹或单张照片时可选择全部、仅 RAW 或仅 JPEG。修复 JPG 缩略图显示「无预览」的问题，重新打开图库会自动补齐缺失预览。缩略图上可直接评分，旗标和色标收进文件名旁的菜单。
- 在胶片试片台上用当前照片比较 A、B 两款胶片，再应用选中的效果。图库、编辑与导出共用顶部导航。

<h4 id="en-1.12.0">Photo selection, film comparisons and local exposure</h4>

- In Edit → Basic → Local Adjustments · Masks, choose + Radial mask and drag outwards from the centre of a face to place an ellipse. Move the centre dot or resize each axis with the edge handles. Adjust Exposure and Feather to blend the change. Existing radial masks retain their original falloff.
- Import folders or individual files with an All, RAW or JPEG filter. JPEG thumbnails now render in the library, and missing previews are rebuilt when the catalog reopens. Rate directly on the thumbnail and set flags or colour labels in the filename menu.
- Compare two film stocks on the current photograph in the film contact sheet before applying a look. The top navigation connects Library, Edit and Export.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.11.0...v1.12.0

### v1.11.0 — Tri-X 400 的 D-76 显影时间 / D-76 development times for Tri-X 400

<h4 id="cn-1.11.0">胶片显影</h4>

- 选择 Kodak Tri-X 400 和 135 画幅，在「显影」面板即可选用 6、8、10 或 12 分钟的 D-76 曲线。曲线取自柯达 F-4017 的 35 mm 数据，条件为大罐、20 °C、每分钟搅动。切回「原片种曲线」即可恢复原设置，旧照片默认沿用原显影效果。
- 原厂数据描述曝光与底片密度的关系。颗粒仍沿用片种模型。
- 修正了 50D 显影与颗粒的验证：测试开启显影、固定颗粒种子，并在相同成片亮度下比较不同片种的颗粒强度。

<h4 id="en-1.11.0">Film development</h4>

- Select Kodak Tri-X 400 in 135 format and open Development to choose a 6, 8, 10 or 12 minute D-76 curve. The curves follow Kodak's 35 mm data for a large tank at 20 °C with agitation every minute. Select Stock profile to restore the previous rendering. Existing edits retain their original development by default.
- The measured curves describe negative density as a function of exposure. Grain continues to use the stock model.
- The 50D development checks now enable development and hold the grain seed fixed. Cross-stock grain checks match the rendered print level before comparing grain strength.

[Kodak F-4017, p. 8](https://kodakprofessional.com/sites/default/files/wysiwyg/pro/resources/f4017_TriX.pdf#page=8)

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.10.0...v1.11.0

### v1.10.0 — macOS 2.x 成像移植与胶片真实感校准 / macOS 2.x imaging port and film realism calibration

<h4 id="cn-1.10.0">胶片模拟</h4>

- 移植 macOS 2.x 的成像链路：负片色相、minilab 印放查表（Portra 400 → Portra Endura 的 r=1 校准）、柔光镜 PSF、镜头性格（色差、纵向色差、场曲）、解码曲线与片边失光。
- 颗粒改为以微米锚定，并逐通道补偿 48 µm 孔径内的方差；新增 `grain_seed`（一次渲染一个可复现的实现）、按公开 T1/T3/T2 片种颗粒比值的逐片种标定，以及逐片种光晕形状。
- VISION3 50D 按柯达 TI-2657 公开数据验证：10/20/30/40 周期/毫米的 MTF 与数据表最大偏差 0.040；48 µm 颗粒度按数据表口径的参考实现标定；20 °C 推冲半档与 23 °C 不推冲的等价性固化为门禁。
- 两个此前隐藏的打印侧行为改为显式可控：扫描锐化上 wire、产品默认关闭（M-3）；CineStill 光晕默认不再压暗自身高光（H-2）。引擎默认仍与参考一致，因此参考对比保持不变。

以上数值来自模拟测试图与原厂资料的对照，本版尚无同场景实拍胶片对照。

<h4 id="en-1.10.0">Film simulation</h4>

- Ported the macOS 2.x imaging chain: negative hue, the qualified minilab print transforms (Portra 400 → Portra Endura, r=1 calibration), the diffusion-filter PSF, lens character (TCA, LoCA, field curvature), the decode curve and film-edge falloff.
- Grain is now anchored in micrometres and its 48 µm-aperture variance is restored per channel. Added `grain_seed` (one reproducible realisation per render), per-stock calibration from the published T1/T3/T2 grain ratios, and per-stock halation shape.
- VISION3 50D is validated against the public Kodak TI-2657 data: MTF at 10/20/30/40 cycles/mm within 0.040 of the sheet, 48 µm granularity calibrated to the sheet-calibrated reference, and the 20 °C half-push / 23 °C no-push equivalence pinned as a gate.
- Two print-side behaviours that were hidden are now explicit: scan sharpening is on the wire and off in the product (M-3), and CineStill's halation no longer dims its own highlights by default (H-2). The engine defaults still match the reference, so the reference comparisons are unchanged.

These measurements compare synthetic targets with published film data. A matched-scene comparison with physical film is still pending.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.9.5...v1.10.0

### v1.9.5 — 胶片曝光、高光与细节校准 / Film exposure, highlights and detail

<h4 id="cn-1.9.5">胶片模拟</h4>

- 50D 和 E100 的自动曝光保护按各自胶片曲线计算。校准 E100 色层曝光后，在未参与拟合的日光灰阶上，蓝通道 Status A 密度均方根误差从 0.170 D 降至 0.041 D。
- CineStill 800T 根据白平衡前的 Bayer RAW 饱和信息判断哪些灯芯需要补偿，减少对仍保留细节的明亮光源的误判。
- VISION3 50D 按柯达公布的分通道调制传递函数（MTF）校准乳剂散射。红通道在 20 周期/毫米的对比度传递从约 58% 提高到 86%，蓝通道在 40 周期/毫米从约 62% 调整到 47%。

以上数值来自模拟测试图与原厂资料的对照，本版尚无同场景实拍胶片对照。

<h4 id="en-1.9.5">Film simulation</h4>

- The 50D and E100 auto-exposure guards now follow each stock's characteristic curve. After adjusting E100 layer exposure, blue-channel Status A density RMS error on held-out daylight wedge samples fell from 0.170 D to 0.041 D.
- CineStill 800T uses pre-white-balance Bayer RAW saturation to identify clipped light cores, reducing false positives on bright sources that still retain detail.
- VISION3 50D emulsion scatter now follows Kodak's per-channel modulation transfer curves. Red contrast transfer at 20 cycles/mm rose from about 58% to 86%, and blue at 40 cycles/mm moved from about 62% to 47%.

These measurements compare synthetic targets with published film data. A matched-scene comparison with physical film is still pending.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.9.4...v1.9.5

### v1.9.4 — 界面重做、缩略图快十倍 / Interface rebuilt, thumbnails ten times faster

<h4 id="cn-1.9.4">新增功能</h4>

- 重做图库与标记：星级、旗标、颜色标签换成真正的控件，卡片上悬停即可标记，多选时显示混合态；工具栏、侧栏、网格、元数据面板与空状态统一到新的深色主题。
- 胶片条优先复用导入时缓存的 JPEG，同一张照片不再为缩略图重复解码。

#### 性能

- 缩略图不再解码相机里那张全尺寸预览，改为挑最小够用的一张：A7M4 上 320 px 缩略图 220 ms → 18 ms，2048 px 预览 300 ms → 36 ms，相邻 10 张 2.5 s → 0.19 s。
- 从图库进入修改不再清空胶片条，同一批照片重进时保留已解码的缩略图。（画布首帧仍要真解码 RAW，约 0.5 s，这部分是解码本身的成本。）

#### 问题修复

- 多选时旗标、颜色标签、星级不再把"无"当成选中值，混合态显示为未选中。
- 嵌入预览小于目标尺寸时不再强行上采样后重算。

<h4 id="en-1.9.4">New Features</h4>

- Rebuilt the library and its marking: star ratings, flags and colour labels are real controls that can be set from the card on hover, and multi-select shows the mixed state; the toolbar, sidebar, grid, metadata panel and empty state now share the new dark theme.
- The filmstrip reuses the JPEG the library cached at import, so a photo is no longer decoded twice for its thumbnail.

#### Performance

- Thumbnails no longer decode the camera's full-resolution preview: the host picks the smallest embedded preview that still covers the request, so a 320 px thumbnail drops from 220 ms to 18 ms, a 2048 px preview from 300 ms to 36 ms, and ten neighbours from 2.5 s to 0.19 s.
- Opening a photo from the library no longer resets the strip, so a second visit keeps the thumbnails already decoded. (The canvas frame still needs a real RAW decode, about 0.5 s, which is the decode itself.)

#### Bug Fixes

- Multi-select no longer shows "none" as the selected flag, colour label or rating; the mixed state renders as unselected.
- An embedded preview smaller than the request is no longer upscaled and re-decoded.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.9.3...v1.9.4

### v1.9.3 — 颗粒按各自片种重新标定 / Grain calibrated per stock

<h4 id="cn-1.9.3">新增功能</h4>

- 四个 VISION3 电影负片（50D、250D、200T、500T）的颗粒按各自 datasheet 的 diffuse rms 颗粒度分别标定；此前所有片种共用一组全局参数。

#### 问题修复

- 修正红色颗粒锚点被读在颗粒曲线末端的问题。按资料自身的读数规则（密度 1.0 → 特性曲线 → 颗粒曲线）重读后，蓝色颗粒最粗、红色最细，与实际彩色负片一致。

<h4 id="en-1.9.3">New Features</h4>

- Calibrate the grain of the four VISION3 stocks (50D, 250D, 200T, 500T) to each film's published diffuse-rms granularity; every stock previously shared one global setting.

#### Bug Fixes

- Fix the red grain anchor being taken at the far end of the granularity curve. Read by the sheet's own rule (density 1.0, then the characteristic curve, then the granularity curve), blue grain is the coarsest and red the finest, as on a real colour negative.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.9.2...v1.9.3

### v1.9.2 — 颗粒按真实胶片标定、显影进入颗粒密度轴 / Grain calibrated to real film, development folded into the grain axis

<h4 id="cn-1.9.2">新增功能</h4>

- 颗粒模型以 VISION3 50D 的 diffuse rms 颗粒度曲线为锚重新标定（48 µm 孔径、ECN-2、Status M、净密度 1.0），红/绿/蓝逐通道解到 2.6 / 5.3 / 10.2（datasheet 2.6 / 5.3 / 10.5）。
- 显影推拉现在同时作用在颗粒的密度轴与层密度表上：同一密度下 2 档 push 约 +34–43%，1 档 +16–21%，1 档 pull −5…−17%。

#### 问题修复

- 修正颗粒通道强度全局共用一组 `particle_scale` 的问题——旧模型里红比蓝还粗 2.3 倍，现在红最细、蓝最粗，与彩色负片一致；锚点、方法与偏离理由写在源码注释里。
- 复核"显影 morph 与颗粒幅度重复计数"的疑虑：把幅度乘子归零后实测 morph 表对同密度 σD 的影响 <±5%，push→颗粒的响应仍全部来自幅度项，故系数保留原值。

#### 体验优化

- 新增可复现的真实感度量工具链：datasheet 数字化、参考实现的真实密度取样、逐通道标定、push sweep 同密度比较、分辨率与预览一致性检查。

#### 构建与验证

- 安装包 37.60 MiB，sha256 `4b9551b72fae1c7007cc80b36725c8c486e2af0da4ff08d3ea5c6c5231c5c0be`。
- `ctest` 56/56，上游 parity 22/22，前端 541 通过 / 2 跳过；打包宿主实测红/绿粒度比 0.795。

<h4 id="en-1.9.2">New Features</h4>

- Grain is recalibrated against the VISION3 50D diffuse-rms granularity curves (48 µm aperture, ECN-2, Status M, net density 1.0), solving red/green/blue to 2.6 / 5.3 / 10.2 against the sheet's 2.6 / 5.3 / 10.5.
- Development push/pull now also moves the grain density axis and the layer density tables: at matched density two stops of push is about +34–43%, one stop +16–21%, and one stop of pull −5…−17%.

#### Bug Fixes

- Fix the grain channel strengths sharing one global `particle_scale` — the old model made red 2.3x coarser than blue; red is now the finest and blue the coarsest, as on a real colour negative, with the anchor, method and divergence recorded in the source.
- Audit the suspected double counting between the development morph and the grain amplitude: with the multiplier zeroed the morph tables move sigma-D by under ±5% at matched density, so the coefficient is unchanged and the whole push → grain response still comes from the amplitude term.

#### Improvements

- Add reproducible realism tooling: datasheet digitisation, real-density sampling from the reference implementation, per-channel calibration, push sweeps compared at matched density, and resolution/preview consistency checks.

#### Build and verification

- Installer 37.60 MiB, sha256 `4b9551b72fae1c7007cc80b36725c8c486e2af0da4ff08d3ea5c6c5231c5c0be`.
- `ctest` 56/56, upstream parity 22/22, 541 frontend tests passed / 2 skipped; the packaged host reports a red/green granularity ratio of 0.795.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.9.1...v1.9.2

### v1.9.1 — 局部调整接线修复、影调蒙版重标定、成像链面板 / Local-adjustment wiring, tone-mask recalibration and the imaging-path panel

<h4 id="cn-1.9.1">新增功能</h4>

- 新增「成像链细节」面板，把引擎早已支持、界面却没有入口的 7 个观感参数接出来：相机滤镜 W8–W58、镜头模糊（µm）、密度曲线 gamma、扫描黑白点校正、扫描镜头模糊、片夹（none/black/open）。
- 场景置位在回拉越过中灰时给出"再拉会把整幅画面压平"的提示，滑块停在仍可用的最后一档。

#### 问题修复

- 修复 v1.8.0 的局部调整层在界面上完全无效的问题（界面写 `adjustments.local`，宿主只读 `adjustments.localAdjustments`）：预览、缩略图、导出与试印现在共用同一映射，实测预览改变 69%、导出改变 96% 像素，旧键仍与"无图层"逐字节相同。
- 影调蒙版高光侧按本帧实测可达范围重标定，`highlights=1` 从肉眼不可见变为可见（640 px 高光带均值 3.3 → 555.9 码值，最大 36 → 4675），且 1 → 2 → 3 单调。
- 场景置位的 `minimum_pull_back` 改为报告真正可用的值（0.9922 → 1.0182），按旧值拖动会被 `room_below_minimum` 拒绝。
- 修复全量静态构建失败：静态 OpenMP 的 `libgomp.a` 通过 MinGW 的 `dl` shim 解析 dlopen/dlerror，该 shim 现已挂到 LibRaw 的链接接口上。
- 修正 `host_proof.py` 对 TIFF 编码列表的精确断言（v1.9.0 加入 Deflate 后必红），改为子集判断。

#### 构建与验证

- 安装包 37.63 MiB，sha256 `0725d1a231c2eb3d493adbed52f0def6aff8b9b8e5563417ef22c29c56c5259a`。
- `ctest` 56/56，上游 parity 22/22，前端 541 通过 / 2 跳过；包内宿主无 `unsupported_features`、`params_schema` 105 字段、打开 4688×7028 RAW 并渲染通过。
- 带局部图层的 Cineon DI 导出现在会明确报错，而不是悄悄丢掉图层；`enlarger.illuminant` 仍不暴露（中性滤色片数据只有 TH-KG3）。

<h4 id="en-1.9.1">New Features</h4>

- New "Imaging path" panel exposes seven look parameters the engine already supported but no panel reached: camera filters W8–W58, lens blur in µm, density-curve gamma, scanner white/black point correction, scanner lens blur, and the carrier (none/black/open).
- Scene Placement now warns that pulling further would flatten the whole frame once the knee crosses mid-grey, and the slider stops at the last usable step.

#### Bug Fixes

- Fix the local-adjustment layers added in v1.8.0 having no effect: the UI wrote `adjustments.local` while the host reads only `adjustments.localAdjustments`, and unknown keys are ignored silently. Preview, thumbnails, exports and proofs now share one mapping — the same two layers change 69% of preview and 96% of export pixels, while the old key stays byte-identical to "no layers".
- Recalibrate the Tone Mask highlight side against the reach measured in the frame: `highlights=1` goes from invisible to visible (top 2% band mean 3.3 → 555.9 code values, max 36 → 4675) and 1 → 2 → 3 is monotonic.
- Scene Placement's `minimum_pull_back` now reports the value that actually works (0.9922 → 1.0182); the old value is refused with `room_below_minimum`.
- Fix the full static build: the static `libgomp.a` resolves dlopen/dlerror through the MinGW `dl` shim, which is now attached to LibRaw's link interface.
- Fix `host_proof.py` asserting an exact TIFF codec list (it could not pass once v1.9.0 added Deflate); it now checks for a subset.

#### Build and verification

- Installer 37.63 MiB, sha256 `0725d1a231c2eb3d493adbed52f0def6aff8b9b8e5563417ef22c29c56c5259a`.
- `ctest` 56/56, upstream parity 22/22, 541 frontend tests passed / 2 skipped; the packaged host reports no `unsupported_features`, a 105-field `params_schema`, and opens the 4688×7028 RAW and renders a frame.
- A Cineon DI export carrying local layers now fails loudly instead of dropping them; `enlarger.illuminant` stays hidden because the neutral-filter data has only a TH-KG3 illuminant.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.9.0...v1.9.1

### v1.9.0 — 两段解码、渲染池与图库升级 / Two-stage decode, render pool and Library upgrades

<h4 id="cn-1.9.0">新增功能</h4>

- RAW 打开改为两段解码：先半分辨率出首帧（32.95 MP 参考图约 0.45 s，原约 1.12 s），首帧上屏后自动补齐全分辨率。
- 批量导出可用后台渲染池（最多 4 个宿主）：3 张 32.95 MP TIFF 实测顺序 18.1 s → 并发 5.8 s（3.1×），额外宿主仅在导出期间存在。
- 图库导入 8 张以上时通过渲染池读相机预览，可取消、带失败列表与重试。
- 图库新增拍摄时间排序、缩略图尺寸滑杆与就地重命名；胶片条可批量评级/旗标/颜色（键盘 0-5 / P / X / U）。

#### 体验优化

- TIFF Deflate 导出改为并行压缩（约 2.9 s → 0.96 s，像素与无压缩一致）。
- 图库/修改/导出统一模块栏与术语，窄窗口侧栏收窄，画布加载骨架，直方图可折叠，保存状态圆点，Camera 区补配光说明。

#### 构建与验证

- 安装包 37.60 MiB，sha256 `2d0f1144bd525bf4c748dcc1611880e75b00aa3e1487025406dc436d4b8144ba`。
- `ctest` 43/43，前端 531 通过 / 2 跳过；host 探针覆盖两段解码（2344×3514 → 4688×7028）、渲染池 3.1×、池化导入与集合/标记。

<h4 id="en-1.9.0">New Features</h4>

- RAW opens are two-stage: a half-resolution first look (~0.45 s instead of ~1.12 s for the 32.95 MP reference) followed by an automatic full-resolution re-decode.
- Batch export can use the background render pool (up to four hosts): three 32.95 MP TIFF exports went from 18.1 s sequential to 5.8 s (3.1×), and the extra hosts exist only during the run.
- Library imports of 8+ files read camera previews through the pool, cancellable and with a failure list plus retry.
- The Library gains capture-time sorting, a thumbnail-size slider and in-place rename; the filmstrip can rate, flag and label picked frames (0-5 / P / X / U).

#### Improvements

- Deflate TIFF export compresses strips in parallel (~2.9 s → 0.96 s, pixels identical to uncompressed).
- One module bar for Library/Develop/Export with unified terminology, narrower rails on small windows, a canvas loading skeleton, a foldable histogram, the save-state dot, and a note that Solve only suggests an exposure.

#### Build and verification

- Installer 37.60 MiB, sha256 `2d0f1144bd525bf4c748dcc1611880e75b00aa3e1487025406dc436d4b8144ba`.
- `ctest` 43/43, 531 frontend tests passed / 2 skipped; host probes cover the two-stage decode (2344×3514 → 4688×7028), the 3.1× pool, pooled imports and the Library marks.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.8.0...v1.9.0

### v1.8.0 — 局部调整 / Local adjustments

<h4 id="cn-1.8.0">新增功能</h4>

- 参数右栏新增「局部调整」：线性渐变与径向蒙版，每层可调曝光、对比度、高光、阴影、饱和度、色温、色调、羽化与反转，每张照片最多 16 层。
- 蒙版定位在成片画面（裁剪与旋转之后），由宿主在印片渲染完成后于线性光下施加、叠加在 Layer 2 上，空蒙版为精确旁路。

#### 体验优化

- 蒙版设置写入照片 sidecar，属于可撤销编辑。

#### 构建与验证

- 安装包 37.55 MiB，sha256 `328a03868d57bcbe1a7c457d8561d7da40227377e522c49874b6a3453c6234f3`。
- `ctest` 43/43，前端 511 通过 / 2 跳过；host 探针覆盖蒙版、旁路与非法层拒绝。

<h4 id="en-1.8.0">New Features</h4>

- New Local Adjustments section: linear gradients and radial masks with exposure, contrast, highlights, shadows, saturation, temperature, tint, feather and invert, up to 16 layers per photo.
- Masks are evaluated in the finished frame and applied by the native host in linear light after the print is rendered, on top of Layer 2; the negative and paper curve are untouched and an empty mask list is an exact bypass.

#### Improvements

- Settings are stored in the sidecar as undoable edits.

#### Build and verification

- Installer 37.55 MiB, sha256 `328a03868d57bcbe1a7c457d8561d7da40227377e522c49874b6a3453c6234f3`.
- `ctest` 43/43, 511 frontend tests (2 skipped); a host probe covers masks, bypass and malformed-layer rejection.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.7.0...v1.8.0

### v1.7.0 — 历史与预设 / History and presets

<h4 id="cn-1.7.0">新增功能</h4>

- 历史面板：`Ctrl+H` 按步骤列出每次撤销（最新在上）并自动生成说明，点击任意一行可跳回该快照，之后仍可用重做向前重放。
- 预设：修改右栏新增「预设」区，把当前胶片参数与色彩调整保存为预设（存于应用数据），可在其他照片上一键应用。

#### 体验优化

- 应用预设是一次可撤销编辑，预设支持重命名与删除。

#### 构建与验证

- 安装包 `SpektraLab_1.7.0_x64-setup.exe`，39,363,927 B，sha256 `e8f7004710b7bbfd5da414bb4aaa0ccaca2bca4d739633d210ad6cecfdcb5266`；需 Vulkan 1.1+ 与 WebView2。
- 前端 506 通过 / 2 跳过（77 个测试文件）。

<h4 id="en-1.7.0">New Features</h4>

- History panel: `Ctrl+H` lists every undo step (newest first) with a generated label (film/paper change, development, tone mask, exposure, adjustments, crop, white balance, …); clicking a row jumps the open frame back to that snapshot while Redo still replays forward.
- Presets: the parameters rail saves the current film parameters and adjustment layers as a preset in app data and applies it to other photographs.

#### Improvements

- Applying a preset is a normal undoable edit, and presets can be renamed and deleted.

#### Build and verification

- Installer `SpektraLab_1.7.0_x64-setup.exe`, 39,363,927 B, sha256 `e8f7004710b7bbfd5da414bb4aaa0ccaca2bca4d739633d210ad6cecfdcb5266`; needs Vulkan 1.1+ and WebView2.
- 506 frontend tests passed / 2 skipped (77 files).

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.6.0...v1.7.0

### v1.6.0 — 工作流打磨 / Workflow polish

<h4 id="cn-1.6.0">新增功能</h4>

- 影调蒙版面板：引擎已支持的 Tone Mask（高光/阴影/核心/半径，Gaussian 方案）可从修改右栏直接调整，导出与 sidecar 保存都已接通。
- 快捷键速查：按 `?` 或 Ctrl+/ 打开，也可从 帮助 → 键盘快捷键 打开，Esc 关闭。
- 导出完成后的对话框新增「回到图库」，可直接接着挑下一张。
- 胶片/相纸列表新增搜索框与最近使用（本次会话内），34 个 stock 不再靠滚动查找。

#### 问题修复

- 修正 Windows 上的 macOS 快捷键文案（⌘ → Ctrl、⇧⌘ → Ctrl+Shift）。

#### 体验优化

- 顶栏分组加了分隔线与帮助按钮，界面层级更清晰。

#### 构建与验证

- 前端 494 通过 / 2 跳过（74 个测试文件）。

<h4 id="en-1.6.0">New Features</h4>

- Tone Mask panel: the engine-side Tone Mask (highlights/shadows/core/radius, Gaussian scheme) is editable in the Develop rail, with export and sidecar persistence wired through.
- Keyboard shortcut sheet: press `?` or Ctrl+/, or Help → Keyboard Shortcuts; Esc closes it.
- The finished-export dialog can hand straight back to the Library.
- Film and paper lists gained a search box plus recent picks (session memory), so 34 stocks no longer require scrolling.

#### Bug Fixes

- Replace macOS ⌘ wording with Windows Ctrl chords.

#### Improvements

- The top bar groups are visually separated and end with a help button.

#### Build and verification

- 494 frontend tests passed / 2 skipped (74 files).

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.5.0...v1.6.0

### v1.5.0 — 影调工具视觉优化 / Readable tone tools

<h4 id="cn-1.5.0">新增功能</h4>

- 宽容度曲线重做为 260×96 直方图式图表：平滑面积 + 渐变填充，可印放中等曝光带着色并标注阴影/高光 EV，坐标轴带 EV 刻度与边界标签。
- 宽容度下方新增芯片行，保留档数与低于/范围内/高于百分比一眼可读。
- 新增「应用建议置位」按钮，把测得的阴影/高光回拉量一键应用到场景置位。

#### 体验优化

- 画布右上角照片直方图升级为 176×58 平滑 RGB + 亮度叠加，带网格、坐标轴、亮度均值与两端裁剪标记。

#### 构建与验证

- 安装包 `SpektraLab_1.5.0_x64-setup.exe`（NSIS，37.53 MiB），sha256 `76eb6b0d79135fc279dc82ac165707f4c8b63863d8fd1e2a5c9d18359e2af246`。
- 桌面端 491 项测试通过（2 项跳过），typecheck / lint 通过。

<h4 id="en-1.5.0">New Features</h4>

- The latitude plot is now a 260×96 histogram-style chart: a smoothed, gradient-filled scene distribution with the printable medium band shaded and shadow/highlight EV labels.
- A stat row below the plot reports the held stops and the below / within / above shares at a glance.
- A suggested-placement button applies the measured highlight/shadow pull-back with one click.

#### Improvements

- The on-canvas histogram is now a 176×58 smoothed RGB + luma overlay with a grid, axis, mean level and clipping markers.

#### Build and verification

- Installer `SpektraLab_1.5.0_x64-setup.exe` (NSIS, 37.53 MiB), sha256 `76eb6b0d79135fc279dc82ac165707f4c8b63863d8fd1e2a5c9d18359e2af246`.
- 491 desktop tests passed (2 skipped); typecheck / lint clean.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.4.0...v1.5.0

### v1.4.0 — 图库快捷入口与胶片条筛选 / Library shortcut and filmstrip filters

<h4 id="cn-1.4.0">新增功能</h4>

- 编辑器右侧参数栏顶部新增「图库 / 修改」模块切换，点「图库」直接进入图库，图库页顶部可切回修改。
- 修改模式的胶片条新增筛选：按最低星级、旗标（保留/废弃/无）、颜色标签筛选；缩略图角上显示星级、旗标与颜色点。

#### 体验优化

- 筛选只影响显示，不改变工作台顺序。

#### 构建与验证

- 安装包 `SpektraLab_1.4.0_x64-setup.exe`（NSIS，37.55 MiB），sha256 `fd9889cde62e7d4dfe81b171ea2c845d2dae4fca361f0ca30cb648cfb82fd3d6`。
- 桌面端 487 项测试通过（2 项跳过），typecheck / lint 通过。

<h4 id="en-1.4.0">New Features</h4>

- The editor's right rail now has a Library / Develop module switch; clicking Library opens the grid, and the library page switches back to Develop.
- The Develop filmstrip can be filtered by minimum star rating, flag (pick / reject / unflagged) and colour label; each cell shows its stars, flag and colour dot.

#### Improvements

- Filtering only changes what is drawn, never the roll order.

#### Build and verification

- Installer `SpektraLab_1.4.0_x64-setup.exe` (NSIS, 37.55 MiB), sha256 `fd9889cde62e7d4dfe81b171ea2c845d2dae4fca361f0ca30cb648cfb82fd3d6`.
- 487 desktop tests passed (2 skipped); typecheck / lint clean.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.3.0...v1.4.0

### v1.3.0 — 完整图库 / Full library

<h4 id="cn-1.3.0">新增功能</h4>

- 图库升级为完整图库：新增「图库 / 修改」双模块工作区，以及带引用说明与进度显示的导入对话框。
- 新增集合（手动分组，可把所选加入/移出）与智能集合（把当前筛选保存为预设），并支持颜色标签筛选。
- 新增元数据面板：编辑标题、说明、关键字，批量设置星级/旗标/颜色标签，「同步修改设置」把锚点照片的修改复制到所有所选照片。
- 打开照片自动登记进图库，缺失缩略图在后台补齐；从图库打开的整页进入编辑器胶片条。

#### 体验优化

- 集合重命名改为应用内内联输入，不再依赖系统弹窗。

#### 构建与验证

- 安装包 `SpektraLab_1.3.0_x64-setup.exe`（NSIS，37.65 MiB），sha256 `c8598b787697f7e139077cddb72e91cf2e77c02eecca6e012780b4945b435801`。
- 桌面端 483 项测试通过（2 项跳过），typecheck / lint 通过；引擎 CTest 43/43。

<h4 id="en-1.3.0">New Features</h4>

- The library becomes a full library: a Library / Develop two-module workspace plus an import dialog with an explicit references-only note and progress.
- Collections (manual groups; add/remove the current selection) and Smart Collections (saved filter presets), with colour-label filtering.
- Metadata panel: edit title/caption/keywords, apply rating/flag/label in bulk, and Sync Settings copies the anchor photo's develop sidecar to every selected photo.
- Photos opened normally are registered automatically and missing thumbnails are filled in the background; opening from the library loads the visible page into the editor filmstrip.

#### Improvements

- Collection renaming is now an inline in-app input instead of a system prompt.

#### Build and verification

- Installer `SpektraLab_1.3.0_x64-setup.exe` (NSIS, 37.65 MiB), sha256 `c8598b787697f7e139077cddb72e91cf2e77c02eecca6e012780b4945b435801`.
- 483 desktop tests passed (2 skipped), typecheck / lint clean, 43/43 engine CTest.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.2.1...v1.3.0

### v1.2.1 — 稳定性与文档同步 / Stability, compatibility checks and docs

<h4 id="cn-1.2.1">问题修复</h4>

- 关闭窗口时先向渲染宿主发送 shutdown 请求并等待其自行退出（最多 700 ms），不再直接强杀；正常关闭降为 INFO，异常退出仍按预算自动重启并上报。

#### 体验优化

- 新增强制 Dekker split CTest（`spk_math_fallback`）与 Windows CI 编译门（MSYS2 MinGW，无 GPU 仅编译）。
- 兼容矩阵、能力与移植文档同步到实现：51 个 Vulkan kernel、43 个 CTest；scene latitude、overscan/片边、date back、Cineon DI 均已支持并测试。
- 复核帧缓存 LRU：默认 16 GiB，按 mtime 清理，设置页可调。

#### 构建与验证

- 安装包 `SpektraLab_1.2.1_x64-setup.exe`（NSIS，37.55 MiB），sha256 `2268737ed3f8d24b2cd25fe42555135bb3f1b43b5a02c7d7c8add215bd28caca`。
- 引擎 43/43 CTest，`cargo check` 通过，桌面 474 项通过。

<h4 id="en-1.2.1">Bug Fixes</h4>

- Closing the window now sends `shutdown` to the render host and waits up to 700 ms for it to exit instead of killing it; clean closes log at INFO, and unexpected exits still restart within budget.

#### Improvements

- New forced-Dekker CTest and a Windows CI compile gate (MSYS2 MinGW, compile-only on a GPU-less runner).
- Compatibility matrix and port docs now match the implementation: 51 Vulkan kernels, 43 CTests; scene latitude, overscan/film edge, date back and Cineon DI are supported and tested.
- Frame cache LRU reviewed: 16 GiB default cap, mtime trim, adjustable in Settings.

#### Build and verification

- Installer `SpektraLab_1.2.1_x64-setup.exe` (NSIS, 37.55 MiB), sha256 `2268737ed3f8d24b2cd25fe42555135bb3f1b43b5a02c7d7c8add215bd28caca`.
- Engine 43/43 CTests, `cargo check` clean, 474 desktop tests passing.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.2.0...v1.2.1

### v1.2.0 — 图库到修改的胶片条连续浏览 / Library-to-filmstrip browsing

<h4 id="cn-1.2.0">新增功能</h4>

- 从图库双击（或 Enter）打开照片时，编辑器底部胶片条会装入当前筛选/排序后的整页照片，可直接点缩略图或用方向键切换。
- 编辑器工具栏的「图库」按钮会把当前正在修改的照片带回图库并选中。

#### 体验优化

- 从图库进入修改、编辑、返回图库、再换下一张，形成连续的浏览-编辑循环。

#### 构建与验证

- 安装包 `SpektraLab_1.2.0_x64-setup.exe`（NSIS，37.55 MiB），sha256 `efe0f571d14f1cd3195a2eb8d7027493e217961de30490f55d18fb2558226e9c`。
- 474 项桌面测试通过（新增 2 项"图库开片时胶片条装入整页"用例），typecheck / lint 干净；引擎未改动。

<h4 id="en-1.2.0">New Features</h4>

- Double-clicking (or Enter) a photo in the library loads the whole filtered/sorted page into the editor's filmstrip; switch frames by clicking a thumbnail or with the arrow keys.
- The editor's Library button reopens the grid with the photo being edited selected.

#### Improvements

- Editing becomes a continuous browse-edit loop: grid → editor → grid → next.

#### Build and verification

- Installer `SpektraLab_1.2.0_x64-setup.exe` (NSIS, 37.55 MiB), sha256 `efe0f571d14f1cd3195a2eb8d7027493e217961de30490f55d18fb2558226e9c`.
- 474 desktop tests pass (including 2 new filmstrip-collection cases); typecheck / lint clean; the engine is unchanged.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.1.1...v1.2.0

### v1.1.1 — 图库入口与自动登记 / Library entry and auto-registration

<h4 id="cn-1.1.1">新增功能</h4>

- 工具栏新增带文字的「图库」按钮，文件菜单新增「图库…」（`Ctrl+Shift+L`）。
- 通过「打开文件夹 / 打开照片 / 拖放 / 启动参数」打开的照片会自动登记进图库（只记录引用，原文件不动）。

#### 体验优化

- 图库缺缩略图的条目会在打开图库时后台补齐，不阻塞浏览。
- 内部说明与发布文档统一使用中性名称「图库 / 持久图库」。

#### 构建与验证

- 安装包 `SpektraLab_1.1.1_x64-setup.exe`（NSIS，37.54 MiB），sha256 `5a848d2331f28c3728b47887909560a81ce628441bd94046fe298f5e6c5b7e7a`。
- 472 项桌面测试通过，typecheck / lint 干净；引擎未改动。

<h4 id="en-1.1.1">New Features</h4>

- A labelled Library button in the toolbar and File → Library… (`Ctrl+Shift+L`).
- Photos opened through Open Folder / Open Photographs / drag-and-drop / launch arguments are registered in the catalog automatically (references only; originals untouched).

#### Improvements

- Entries without previews get their thumbnails filled in the background when the library opens; browsing is never blocked.
- Docs use the neutral name "library / catalog" and no longer reference other software by name.

#### Build and verification

- Installer `SpektraLab_1.1.1_x64-setup.exe` (NSIS, 37.54 MiB), sha256 `5a848d2331f28c3728b47887909560a81ce628441bd94046fe298f5e6c5b7e7a`.
- 472 desktop tests pass, typecheck / lint clean; the engine is unchanged.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.1.0...v1.1.1

### v1.1.0 — 图库 / Library

<h4 id="cn-1.1.0">新增功能</h4>

- 新增持久图库：导入文件夹或单张照片（只登记引用，不复制、不改原图），带缩略图、0–5 星评分、Pick/Reject 旗标、关键字和"已编辑"标记。
- 图库视图支持搜索，按文件夹/关键字/评分/旗标/仅已编辑筛选，按导入时间/名称/文件夹/评分/日期排序，支持范围与多选，双击或 Enter 进入修改。

#### 体验优化

- 目录持久化在 `%AppData%\\app.spektralab.desktop\\Catalog\\catalog.json`，缩略图在同目录 `thumbs/`，关闭再打开会自动回到图库。
- 快捷键：方向键浏览、Enter 打开、0–5 评分、P/X/U 旗标、Delete 移出图库（原图不动）、Ctrl/Cmd+A 全选、Esc 返回修改。
- 所有调整仍写在每图 sidecar 中，原图永不改写。

#### 构建与验证

- 安装包 `SpektraLab_1.1.0_x64-setup.exe`（NSIS，37.54 MiB），sha256 `eec29bb665ef9cf60ec0d74d34d1c33ccc4f3b0ace4d25a5e019d30009fe33c8`。
- 472 项桌面测试通过，typecheck / lint 干净；引擎未改动。

<h4 id="en-1.1.0">New Features</h4>

- New persistent library: import folders or single photos by reference (originals are never copied or modified), with thumbnails, 0–5 star ratings, pick/reject flags, keywords and an edited marker.
- Library view: search; filter by folder/keyword/rating/flag/edited-only; sort by import time/name/folder/rating/date; range and multi-select; double-click or Enter opens the frame.

#### Improvements

- The catalog persists at `%AppData%\\app.spektralab.desktop\\Catalog\\catalog.json` with thumbnails under `thumbs/`; reopening the app returns to the library.
- Shortcuts: arrows to browse, Enter to open, 0–5 to rate, P/X/U to flag, Delete to remove from the catalog (originals untouched), Ctrl/Cmd+A to select all, Esc to return.
- Edits remain non-destructive per-image sidecars; originals are never rewritten.

#### Build and verification

- Installer `SpektraLab_1.1.0_x64-setup.exe` (NSIS, 37.54 MiB), sha256 `eec29bb665ef9cf60ec0d74d34d1c33ccc4f3b0ace4d25a5e019d30009fe33c8`.
- 472 desktop tests pass, typecheck / lint clean; the engine is unchanged.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.0.0...v1.1.0

### v1.0.0 — 独立版本线与命名统一 / Independent version line

<h4 id="cn-1.0.0">新增功能</h4>

- Windows 版改用独立语义化版本号，首个版本为 1.0.0，不再沿用上游 `1.3.4-beta.3`，避免与 macOS 版本混淆。
- 应用内「检查更新」改为读取本仓库 Releases，按 `v<主>.<次>.<修订>` 与 `SpektraLab_<version>_x64-setup.exe` 匹配。

#### 体验优化

- 安装包文件名、NSIS 安装器属性、应用可执行文件的 `FileVersion`/`ProductVersion` 全部统一为 1.0.0。

#### 构建与验证

- 安装包 `SpektraLab_1.0.0_x64-setup.exe`（NSIS，37.54 MiB），sha256 `ac0dd67502be75e537d8624235bef68f73a5745b9d67bbd0bd2e46c4c638aa41`。
- 功能与 win.2 相同：Tone Mask、整图 parity、会话驻留、首帧预热、测光回归修复、TIFF Deflate、显影与光源面板。

<h4 id="en-1.0.0">New Features</h4>

- The Windows edition now uses its own semantic version line (starting at 1.0.0) rather than the upstream `1.3.4-beta.3` number, so it cannot be confused with the macOS release.
- The in-app release check reads this repository's Releases and matches `v<major>.<minor>.<patch>` and `SpektraLab_<version>_x64-setup.exe`.

#### Improvements

- Installer filename, NSIS installer properties and the executable's `FileVersion`/`ProductVersion` all report 1.0.0.

#### Build and verification

- Installer `SpektraLab_1.0.0_x64-setup.exe` (NSIS, 37.54 MiB), sha256 `ac0dd67502be75e537d8624235bef68f73a5745b9d67bbd0bd2e46c4c638aa41`.
- The feature set is unchanged from win.2: Tone Mask, whole-image parity, editor residency, warm first frame, metering regression fix, TIFF Deflate, development and lighting panels.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.3.4-beta.3-win.2...v1.0.0

### v1.3.4-beta.3-win.2 — 测光回归修复 / Metering regression fix

<h4 id="cn-1.3.4-beta.3-win.2">问题修复</h4>

- 修复 win.1 引入的自动测光回归：`center_weighted`、`average`、`median` 三种测光方法在测光器并行化后恒返回 0 EV，选择它们时自动曝光不施加增益、配光读数显示 0.000。

#### 构建与验证

- 安装包 `SpektraLab_1.3.4-beta.3_x64-setup.exe`（NSIS，37.5 MiB），sha256 `f47a48f419766bde3cdeaf61d0534c542cae553cd3ea50318b644eecfb0c38c1`。
- 引擎 42/42 CTest（新增 `spk_exposure_metering`），上游 parity 22/22；其余功能与 win.1 相同。

<h4 id="en-1.3.4-beta.3-win.2">Bug Fixes</h4>

- Fix an auto-exposure regression introduced in win.1: after the meter was parallelised, `center_weighted`, `average` and `median` always returned 0 EV, so choosing one applied no exposure gain and the Process reading showed 0.000.

#### Build and verification

- Installer `SpektraLab_1.3.4-beta.3_x64-setup.exe` (NSIS, 37.5 MiB), sha256 `f47a48f419766bde3cdeaf61d0534c542cae553cd3ea50318b644eecfb0c38c1`.
- Engine 42/42 CTest (new `spk_exposure_metering`), upstream parity 22/22; everything else is unchanged from win.1.

Full Changelog: https://github.com/Markhhyu/SpektraLab-Windows/compare/v1.3.4-beta.3-win.1...v1.3.4-beta.3-win.2

### v1.3.4-beta.3-win.1 — Windows 移植、P0/P1 优化、显影与光源 / Windows port, P0/P1 optimisations, development and lighting

<h4 id="cn-1.3.4-beta.3-win.1">新增功能</h4>

- Windows/Vulkan 后端的 Tone Mask（对比度蒙版）修复，前端 Tone Mask 面板随之可用。
- 新增显影面板：推拉 −3…+3 档、显影温度 18–24 °C，由实测 Portra 800 push1/push2 标定的近似模型，关闭时为精确旁路。
- 新增光源面板：扫描光源与观看光源可选（D50/D55/D65/D75/A/TH-KG3 及自定义色温黑体），观看光源为 CAT02 软打样并接管 glare 染色，保持默认时输出与旧版逐字节一致。
- 建立整图 parity 基线：对公开上游 Python 参考包 22 个 case 在默认路径全部通过（3e-5 容差）。

#### 体验优化

- 编辑会话显存预算：最多 2 个会话常驻，其余挂起到磁盘，多图打开不再线性吃满显存。
- 首帧体验：打开 RAW 时先显示相机内嵌预览，解码期间预热引擎，测光不再排序 170 万个数，冷启动实时首帧约 260 → 180 ms。
- 导出新增 TIFF Deflate（含 predictor，16-bit 约小 11%，无损）；`export_image` 统一到 GPU 导出路径，32.95 MP 下 TIFF16 2079 → 217 ms、JPEG 1849 → 243 ms。

#### 构建与验证

- 安装包 `SpektraLab_1.3.4-beta.3_x64-setup.exe`（NSIS，37.5 MiB），基于上游 v1.3.4-beta.3（tag `9ceca33`）快照。
- 引擎 41/41 CTest，上游 parity 22/22，桌面 464 项测试通过。

<h4 id="en-1.3.4-beta.3-win.1">New Features</h4>

- Tone Mask now works on the Windows/Vulkan backend (platform-neutral macOS node plus two new compute kernels), so the frontend's Tone Mask panel is enabled.
- New Development panel: push/pull −3…+3 stops and developer temperature 18–24 °C, a fitted approximation of the measured Portra 800 push1/push2 profiles; off is a byte-exact bypass.
- New Lighting panel: scan and viewing lights are selectable (D50/D55/D65/D75/A/TH-KG3 and arbitrary black-body temperature). A different viewing light is a CAT02 soft proof and takes over the glare tint; the default output stays byte-identical to the previous build.
- Whole-image parity baseline against the public upstream Python package: 22 cases, all within the 3e-5 bar on the default path.

#### Improvements

- Editor residency budget: at most two editor caches stay resident, older ones suspend to disk; opening many images no longer grows GPU usage linearly.
- First-view experience: the embedded camera preview paints before the engine open, the engine warms up while the RAW decodes, and the meter no longer sorts 1.7 M doubles — cold live first frame ~260 → 180 ms.
- Export: TIFF Deflate with predictor (16-bit ~11% smaller, lossless); `export_image` now reuses the GPU export path — 32.95 MP `tiff16` 2079 → 217 ms, `jpeg` 1849 → 243 ms.

#### Build and verification

- Installer `SpektraLab_1.3.4-beta.3_x64-setup.exe` (NSIS, 37.5 MiB), built from the upstream v1.3.4-beta.3 snapshot (tag `9ceca33`).
- Engine 41/41 CTest, upstream parity 22/22, 464 desktop tests passing.
