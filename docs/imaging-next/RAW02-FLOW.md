# RAW-02 · 桌面工作流与保存冲突证据

[第三版](REVISION-3.md) · [RAW 验收](RAW-QUALITY-V3.md) · [RAW-01 路径诊断](RAW01.md) · [逐项签收](WORK.md) · [合成流程工具与探针](../../engine/tests/imaging_next/raw02_flow/DESIGN.md)

**仅研究，`product_eligible: false`。** 只用合成占位图和自建临时副本；未访问实拍、私人信息、主控私有目录或日志。当前证据基于 `research/imaging-next` `ef9a98e`，对照 `main` `824f5f5`；优先评估 PV2 当下全面替代，PV1 只作必要基线反例，不考虑历史矩阵或双轨。未改默认、未删除 PV1、未迁移旧作，未推送、未创建 PR、未发布。

## 范围与基线

- `desktop/src-tauri/src/workspace.rs` 在 `ef9a98e` 与 `824f5f5` 相同；本次生产改动仅取 `#374` `00bbdf0` 中该文件的差异，另加一条重开回归测试。`desktop/src/state/presets.ts`、`desktop/src/export/exporter.ts`、`desktop/src/shared/sidecar.ts`、`desktop/src/shared/clipboard.ts`、`desktop/src/shared/librarySync.ts` 两端相同；`session.ts`、`displayRecipe.ts`、`host/client.ts` 与 `engine/host/main.cpp`、`engine/src/pipeline/engine.cpp` 两端有差异，本记录的桌面动态结果只来自 `ef9a98e`，不推断 `main` 动态行为。
- 工作流证据分为纯内存声明模型、桌面模块 Vitest（全部 mock 宿主/平台）和真 Tauri IPC 探针。所有动态批次经 `experiment_gate.py` 统一入口同步执行，锁内按批排队、隔离数据与输出、退出即释放，回执保留在 `<TEMP>/cr-raw02-d` 独占目录。
- 不使用真实素材；探针只写合成 1×1 PNG 占位图、隔离侧车库和隔离 WebView2 配置，不打开照片、不启动 `clearroll-host`。探针要求输出目录为 `<TEMP>/cr-raw02-d` 下尚不存在的全新目录，拒绝复用已有目录；WebView2 CDP 只绑定回环地址并限制页面离线网络；子进程标准输出/错误写入本次目录 `logs/`；操作与整批均有超时；启动建连失败、异常、重开与退出路径都会回收进程树。已做负对照：复用已有输出目录直接拒绝且原回执不变、无残留进程；以无 WebView2 的占位程序触发建连失败时写出失败回执、退出 1 且无残留进程。

## 保存冲突最小修复与回归

`workspace.rs` 引入按路径记录的写入者、`issued` 读取序号与 `reader` 令牌；`portrait_swap` 的撤销校验改为按路径记录。未整合 `#374` 中缩略图、桌面诊断或其他文件。

| 验证 | 实际结果 |
| --- | --- |
| Rust `workspace::tests`（含新增重开回归） | 7 通过，0 失败 |
| Rust 全库测试（`--locked --lib --release --target x86_64-pc-windows-gnu`） | 173 通过，0 失败，3 既有忽略（子进程夹具、肖像 ZIP、公开安装器下载检查） |
| Rust Clippy（`--locked --all-targets --release`，`-D correctness -D suspicious -D perf`） | 退出 0；保留既有普通警告，无指定类别错误 |
| 桌面模块相关既有测试（10 文件） | 226 通过 |
| 桌面完整 Vitest | 181 文件通过、1 文件跳过（`realhost`）；1383 通过、2 跳过 |
| 真 Tauri IPC 保存流探针 | 33/33 检查通过（含 1 项同写者旧内容限制记录，不代表数据安全通过），回执 `<TEMP>/cr-raw02-d/ipc-final/receipt.json` |

真 IPC 在隔离配置下直接调用 `sidecar_load`、`sidecar_save`、`sidecar_path`、`portrait_swap`，实际通过项：

- 首次保存 `{edit:1, processVersion:1}`；读取返回 `{key, base, reader}`；A→B（PV2）→A（PV1）回到相同内容后，新读取得到更高 `reader` 与相同 `base`，可保存新编辑。
- 旧快照 A 在 A-B-A 后被 `EXTERNAL_EDIT_CONFLICT` 拒绝，磁盘仍为 `edit:1`/PV1；在另一次保存前读取的竞争快照同样被拒绝且磁盘不变。
- 独立旧 B 在 A-B-A 且已有介入保存后被 `EXTERNAL_EDIT_CONFLICT` 拒绝，回读磁盘为介入保存内容；缩略图式后台读取取得更高 `reader` 但不打断当前写者，当前写者随后保存成功。
- 真实外部改写侧车文件后，旧快照被拒绝，调用方未保存草稿仍保留，磁盘保持外部内容；重新读取后可保存新内容。
- 缺 `reader` 的旧格式令牌被 `Invalid sidecar revision` 拒绝且不覆盖；关闭并重开桌面后读到最近保存，旧进程快照不能覆盖，重开后新快照可保存。
- `portrait_swap` 新建肖像填充、撤销删除、再次应用均通过；真实外改后撤销返回 `EXTERNAL_EDIT_CONFLICT` 且不删除外部文件。
- 桌面侧车编解码保留 `_spkRevision.reader`；`EXTERNAL_EDIT_CONFLICT` 时 UI 保留未保存编辑、停止自动保存、阻止导航，显式确认后才重载磁盘内容。

**同一写者限制（不扩展协议）。** 最后一个成功写入者作为当前自动保存链可继续保存；后续重读不撤销该写入者。探针与纯内存声明测试均保留独立合成反例：同一当前写者令牌携带其旧内容时仍可提交并覆盖 A-B-A 后的内容。该项数据安全未覆盖，不能据此声称所有旧快照都受保护；本修复不扩展协议处理该情况。

## 工作流验证

| 项目 | 状态 | 实际结果与证据 |
| --- | --- | --- |
| PV2 新图 | 通过 | `newPhotoSidecar` 默认仍无 `processVersion`（有效 PV1，未改默认）；新图显式 `setProcessVersion(2)` 保存 `processVersion:2`，预览请求带 `process_version:2`，撤销/重做恢复，重开以 `process_version:2` 打开且撤销栈为空。见 `desktop_flow.test.ts`。 |
| 切版中性吸管请求版本与迟到响应 | **缺口** | `host/client.ts` 的 `pick_neutral` 与 `render_source` 请求均不带 `process_version`；`session.ts` 的 `pickNeutralAt` 迟到保护不比较处理版本。复现：PV1 发起吸管，等待中切到 PV2，迟到的 PV1 结果仍把 PV2 侧车写成 `Custom 7000/10`。`it.fails` 期望切版后忽略迟到响应，另有 `reproduces` 用例记录当前行为。宿主 `m_pick_neutral` 也未调用 `ensure_bayer_process_version`（静态核对）。 |
| 原图缓存 | **缺口** | `refreshOriginal` 的键与 `current()` 不含处理版本，`cachedDisplayDescriptor('original')` 的缓存描述也不含 `processVersion`，`renderSource` 请求不带 `process_version`。复现：PV1 刷新原图一次后切到 PV2 再刷新，`renderSource` 仍只调用一次，沿用旧原图；PV1/PV2 的 `original` 描述完全相同。见 `desktop_flow.test.ts` 的 `it.fails` 与 `reproduces` 用例。 |
| 预设同步与 LUT 支持边界 | 部分通过，**DI/半格有缺口** | 通过：PV1 预设不写 LUT，PV2 预设保留；PV2 半格仅 `film` 层接受 LUT，`print` 层保留现有 LUT；PV1 目标不接收 LUT；图库同步仅源/目标均 PV2 时同步 LUT；DI 与半格配方下 `canChooseProcessVersion` 为假且 `setProcessVersion(2)` 被忽略；蒙版 DI 在宿主/文件工作前被拒绝。缺口：图库同步从 PV1 DI 锚点写到 PV2 目标得到 `processVersion:2` 且 `digitalIntermediate:true`；把 PV1 DI 预设应用到 PV2 照片保留 PV2 并打开 DI；从半格来源粘贴 `framing` 或应用半格预设到 PV2 单图保留 PV2 与 `filmEdge.pair`。见 `preset_flow.test.ts`。 |
| 预览导出 | 请求层通过，**PV2 DI/半格未提前拒绝** | PV2 软打样与导出均发送 `process_version:2`、相同冻结参数/解码/调整与 `look_lut`；仅 PV1 宿主在宿主或文件工作前拒绝 PV2；PV1 DI 与 PV1 半格正路径保留，蒙版 DI 提前拒绝。缺口：PV2 DI 仍派发 `export_cineon`、PV2 半格仍派发 `export_frame`，由引擎以“encoded Digital Intermediate or half-frame compositing”拒绝，桌面未在派发前拦截。见 `export_flow.test.ts`。单图重开时 `readFrameDraft` 会清除 `filmEdge.pair`，但应用/粘贴后的即时渲染与导出仍可能先收到无效组合。 |

合成流程 Vitest 合计 3 文件、29 项：21 通过、8 项 `it.fails` 预期失败（上表 8 个缺口），无意外失败；另有 10 项纯内存声明测试通过（含独立旧 B 拒绝、缩略图读取不打断写者与同写者旧内容限制）。

## 未验证与未运行

- 原生引擎/宿主 GPU 像素级 PV2 预览与导出对照、半幅/全幅解码路径、真实设备显存与温度准入：本角色未构建或运行宿主/GPU 批，未访问实拍或 RAW 副本；现有 RAW-01B/C/D 实拍结论未在本批复跑，不能把桌面请求层证据当作像素或真机验收。
- 真实桌面 GUI 端到端点击、显示合成、软打样画面与导出文件读回：仅做了隔离桌面 IPC 与模块级验证，未做真实 UI 操作或截图。
- `main` `824f5f5` 桌面的动态行为、跨设备、性能与统计区间：未运行；基线差异只做了源码对照与 `workspace.rs` 相同性核对。
- 完整 `npm --prefix desktop run check`：本机复制依赖缺少 `typescript-native`，未运行 typecheck/lint/arch/deadcode；已运行完整 Vitest、定向相关测试与 Rust 测试/Clippy。`realhost` 两项按原配置跳过。

## 快速复核

1. 在隔离测试锁内运行 `python -B engine/tests/imaging_next/raw02_flow/test_flow_contract.py -v`，预期 10 项通过。
2. 在 `desktop` 目录运行 `node node_modules/vitest/vitest.mjs run --config ../engine/tests/imaging_next/raw02_flow/vitest.config.mjs`，预期 21 通过、8 预期失败（名称见 `DESIGN.md`），无其他失败。
3. 用启用 `tauri/custom-protocol` 的本地桌面构建运行 `ipc_save_flow.mjs --exe <构建> --out <TEMP>/cr-raw02-d/<新目录>`，预期 33 项检查全部通过并写出含 `limitations` 的 `receipt.json`；已有目录应被拒绝。
4. Rust：`cargo test --locked --lib --release --target x86_64-pc-windows-gnu workspace::tests` 与全库测试，预期 7 项与 173 项通过（3 项既有忽略）。

## 残留与交接

- 证据回执与各批日志保留在 `<TEMP>/cr-raw02-d`（含 `ipc-final/receipt.json` 与 `ipc-final/logs/`），供 C 集成复核；未提交任何实拍、私人路径或临时输出。构建缓存 `cargo-target`、失败探针目录与隔离 profile 已清理。
- 工作树内生成的 `desktop/node_modules`（自 `main` 工作树复制）、`desktop/dist`、`desktop/public` 为未跟踪构建/测试依赖，已在交付前清理，提交不包含。
- 本分支 `Markhhyu/cr-raw02-d-80d7` 仅提交 `desktop/src-tauri/src/workspace.rs`、`engine/tests/imaging_next/raw02_flow/` 与本文档，交 C 集成；未推送、未创建 PR。
