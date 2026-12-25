# RAW-02 · 桌面工作流与保存冲突证据

[第三版](REVISION-3.md) · [RAW 验收](RAW-QUALITY-V3.md) · [RAW-01 路径诊断](RAW01.md) · [逐项签收](WORK.md) · [合成流程工具与探针](../../engine/tests/imaging_next/raw02_flow/DESIGN.md)

**仅研究，`product_eligible: false`。** 只用合成占位图和自建临时副本；未访问实拍、私人信息、主控私有目录或日志；未启动 GPU 负载或实拍重试。当前证据基于 `research/imaging-next` `ef9a98e`，对照 `main` `824f5f5`；优先评估 PV2 当下全面替代，PV1 只作必要基线反例，不考虑历史矩阵或双轨。未改默认、未删除 PV1、未迁移旧作，未推送、未创建 PR、未发布。

## 范围与基线

- `desktop/src-tauri/src/workspace.rs` 在 `ef9a98e` 与 `824f5f5` 相同；初版生产改动仅取 `#374` `00bbdf0` 中该文件的差异。按 CR-RAW02-A 验收报告返修 D-F01..07，并落实 D-F02 验收补充：仅在 `workspace.rs` 的不落盘令牌绑定 Workspace 实例并修正无令牌创建；创建令牌的 `base` 绑定刚写入内容的实际 64 位 revision（不接受 `missing`），仅返回原调用方；`lib.rs` 的 `sidecar_save` 以可选 `withToken` 返回 `{path, token}`，默认仍返回旧路径字符串；`desktop` 当前保存链（`platform`、`sidecarPersistence`、`pairController`）按文档代次绑定返回令牌，覆盖撤销/重做、保存中撤销帧、切图/重开与 pair 隔离。未改引擎公共协议、未动无关模块。`desktop/src/state/presets.ts`、`desktop/src/export/exporter.ts`、`desktop/src/shared/sidecar.ts`、`desktop/src/shared/clipboard.ts`、`desktop/src/shared/librarySync.ts` 两端相同；`session.ts`、`displayRecipe.ts`、`host/client.ts` 与 `engine/host/main.cpp`、`engine/src/pipeline/engine.cpp` 两端有差异，本记录桌面动态结果只来自 `ef9a98e`，不推断 `main` 动态行为。
- 工作流证据分为纯内存声明模型、桌面模块 Vitest（全部 mock 宿主/平台）和真 Tauri IPC 探针。所有动态批次经 `experiment_gate.py` 统一入口同步执行，锁内按批排队、隔离数据与输出、退出即释放；依赖按锁文件 `npm ci --offline` 安装，未复制旧依赖。
- 不使用真实素材；探针只写合成 1×1 PNG 占位图、隔离侧车库和隔离 WebView2 配置，不打开照片、不启动 `clearroll-host`。探针要求输出目录为 `<TEMP>/cr-raw02-d` 下尚不存在的全新目录，拒绝复用已有目录且不清理未知旧目录；WebView2 CDP 只绑定回环地址并限制离线页面网络；子进程标准输出/错误写入本次目录 `logs/`；操作与整批均有超时；启动建连失败、异常、重开与退出路径都会回收进程树；每个预备步骤必须成功才计入后续断言；回执绑定真实 `git rev-parse HEAD` 并要求工作树干净。已做负对照：复用已有输出目录直接拒绝且原回执不变、无残留进程；以无 WebView2 的占位程序触发建连失败时写出失败回执、退出 1 且无残留进程。

## 保存冲突修复与回归（D-F01..F04）

- **D-F01 实例绑定**：先用真 Rust 测试在 `5c8942d` 复现两实例同 `reader=1` 时旧实例令牌覆盖新实例保存（复现日志）；修复后在 `_spkRevision` 增加 128 位不落盘 `instance` 并校验，旧实例/旧进程令牌返回 `Invalid sidecar revision`。同一实例连续自动保存、竞争快照与缩略图读取语义保持。
- **D-F02 无令牌只创建**：无令牌调用只可创建新文件，不再共享 `Some(0)` 续写权；首次创建（含跨键导入新配方）返回仅给原调用方的不落盘写者令牌，`base` 为刚写入内容的实际 64 位 revision，校验拒绝 `missing` 作为令牌 base；桌面当前保存链与配对侧车缓存按文档代次绑定后继续保存，不通过未校验重读磁盘认领令牌。新图首次保存、撤销至首次保存前、重做、保存进行中恢复的撤销帧与连续写入均保留令牌；保存进行中切图或重开不污染新对象及 pair；内部 `sidecar_save` 默认仍返回旧路径字符串，仅保存链显式请求 `{path, token}`。
- **D-F03 限制保留**：同一当前写者令牌携带旧内容仍可覆盖 A-B-A 后内容，继续以独立合成特性测试、IPC 检查与文档限制保留，不宣称所有旧快照受保护、不扩展协议。
- **D-F04 探针与测试守卫**：IPC 探针补恢复草稿经真 IPC 合并写回、回执真实 HEAD 绑定、临时目录唯一与不跟随符号链接守卫、每个预备步骤成功才计入；`workspace.rs` 测试目录改用随机唯一名与 `create_dir` 独占创建，去掉建前删除，不复用或删除未知旧目录，RAII Drop 仅清理本次自建目录；本次返修的隔离构建与合成 IPC 二进制保留在 `<TEMP>/cr-raw02-d` 供复验，不自行删除。

| 验证 | 实际结果 |
| --- | --- |
| Rust `workspace::tests`（含两实例同序号、无令牌创建、重开、外改、肖像撤销、RAII 目录） | 9 通过，0 失败 |
| Rust 全库测试（`--locked --lib --release --target x86_64-pc-windows-gnu`） | 175 通过，0 失败，3 既有忽略（子进程夹具、肖像 ZIP、公开安装器下载检查） |
| Rust Clippy（`--locked --all-targets --release`，`-D correctness -D suspicious -D perf`） | 退出 0；无指定类别错误 |
| 桌面完整 `npm run check`（`npm ci --offline` 依赖；typecheck/lint/arch/deadcode/vitest） | 全部通过；181 文件通过、1 跳过（`realhost`）；1383 通过、2 跳过 |
| 合成流程 Vitest（4 文件） | 31 通过、8 项 `it.fails` 预期缺口；D-F05 Layer 2 三项复现通过 |
| 纯内存声明模型 | 13 通过 |
| 真 Tauri IPC 保存流探针 | 78/78 检查通过（含 1 项同写者旧内容限制记录，不代表数据安全通过），回执 `<TEMP>/cr-raw02-d/ipc-rework-final-7/receipt.json` |

## 真 Tauri IPC 保存流探针

最终回执保留在 `<TEMP>/cr-raw02-d/ipc-rework-final-7/receipt.json`（绑定真实 HEAD，工作树干净，78/78 通过）。探针直接调用 `sidecar_load`、`sidecar_save`、`sidecar_path`、`portrait_swap`，每个预备步骤必须先通过：

- 首次保存、读取 `{key, base, reader, instance}`、A→B（PV2）→A（PV1）后新读取同 `base` 更高 `reader` 可继续保存；旧快照 A 与竞争快照返回 `EXTERNAL_EDIT_CONFLICT` 且不覆盖磁盘。
- 独立旧 B 在 A-B-A 且已有介入保存后被拒绝并回读介入内容；缩略图式后台读取取得更高 `reader` 但不打断当前写者。
- 真实外部改写侧车文件后旧快照被拒绝、草稿保留；随后把保留草稿合并到新读取令牌并成功写回磁盘（D-F04）。
- 关闭重开：两实例对同一照片首次读取均得到 `reader=1` 但 `instance` 不同；旧实例令牌在新实例保存前后都被 `Invalid sidecar revision` 拒绝，新实例令牌连续保存成功（D-F01）。
- 无令牌首次创建返回写者令牌，其 `base` 与写入内容的实际 revision 及随后 `sidecar_load` 的 `base` 一致且为 64 位十六进制；第二次独立无令牌调用被 `EXTERNAL_EDIT_CONFLICT` 拒绝；返回令牌可连续保存，后续无令牌调用仍被拒绝（D-F02）。
- 不带 `withToken` 的旧调用仍得到路径字符串并写入成功，旧调用方读取令牌后可用同一路径字符串结果继续保存；仅保存链请求的 `{path, token}` 结果绑定创建令牌。
- 桌面模块证据另覆盖：新图首次保存前撤销、重做与连续写入不因撤销帧缺 token 误拒；保存进行中恢复撤销帧仍绑定令牌；保存进行中切图/重开不覆盖新对象令牌、文档快照、几何与 pair 内容；pair 侧车与孔侧车首次保存、撤销/重做及重复写入保留各自令牌。
- 同写者令牌旧内容重交仍被接受并作为限制记录（D-F03）；`portrait_swap` 应用、撤销、再应用与真实外改后拒绝撤销通过。

## 工作流验证（D-F05..F07）

| 项目 | 状态 | 实际结果与证据 |
| --- | --- | --- |
| PV2 新图 | 通过 | `newPhotoSidecar` 默认仍无 `processVersion`（有效 PV1，未改默认）；新图显式 `setProcessVersion(2)` 保存 `processVersion:2`，预览请求带 `process_version:2`，撤销/重做恢复，重开以 `process_version:2` 打开且撤销栈为空；无令牌创建经返回令牌续链。见 `desktop_flow.test.ts`。 |
| 仅 PV1 宿主与未知版本 99 | 通过 | `process_versions:[1]` 宿主下 `canChooseProcessVersion` 为假且 `setProcessVersion(2)` 被忽略；版本 99 侧车 `hasUnsupportedProcessVersion`/`canSaveSidecar` 拒绝、`renderProcessVersion` 抛错且 `setProcessVersion(1)` 不改写。见 `desktop_flow.test.ts`（D-F07 补齐）。 |
| 切版中性吸管请求版本与迟到响应 | **缺口（D-F06）** | `host/client.ts` 的 `pick_neutral` 与 `render_source` 请求不带 `process_version`；`session.ts` 的 `pickNeutralAt` 迟到保护不比较处理版本；复现 PV1 发起吸管切 PV2 后迟到结果写入新版本。`it.fails` 与 `reproduces` 记录；未修产品功能。 |
| 原图缓存 | **缺口（D-F06）** | `refreshOriginal` 键/`current()` 与 `cachedDisplayDescriptor('original')` 不含处理版本，`renderSource` 请求不带 `process_version`；复现切 PV 后仍复用旧原图。未修产品功能。 |
| 预设同步与 LUT 支持边界 | 部分通过，**DI/半格有缺口（D-F06）** | 通过：PV1 预设不写 LUT，PV2 预设保留；PV2 半格仅 `film` 层接受 LUT，`left`/`right` 单孔层保留现有 LUT（D-F07 修正合法 `PairLayer`）；PV1 目标不接收 LUT；图库同步仅源/目标均 PV2 时同步 LUT；DI 与半格配方下不可切 PV2；蒙版 DI 提前拒绝。缺口：图库同步/预设/粘贴可把 DI 或 `filmEdge.pair` 带到 PV2 目标。 |
| 预览导出 | 请求层通过，**PV2 DI/半格未提前拒绝（D-F06）** | PV2 软打样与导出均发送 `process_version:2`、相同冻结参数/解码/调整与 `look_lut`；仅 PV1 宿主在宿主或文件工作前拒绝 PV2；PV1 DI/半格正路径保留，蒙版 DI 提前拒绝。缺口：PV2 DI/半格仍派发给宿主后由引擎拒绝。 |
| Layer 2 中性吸管（D-F05） | **缺口，仅复现记录** | `layer2_neutral_flow.test.ts` 三项复现通过：`sampleLinearPrint` 请求不带 `process_version`；PV2→PV1 切版后 `layer2-neutral` 工具未退出且迟到样本写入 PV1 调整；并发双击缺代次守卫，迟到首击覆盖拒绝后的第二击。未修产品功能。 |

## 未验证与未运行

- 原生引擎/宿主 GPU 像素级 PV2 预览与导出对照、半幅/全幅解码路径、真实设备显存与温度准入：本角色未构建或运行宿主/GPU 批，未访问实拍或 RAW 副本；现有 RAW-01B/C/D 实拍结论未在本批复跑。
- 真实桌面 GUI 端到端点击、显示合成、软打样画面与导出文件读回：仅做隔离桌面 IPC 与模块级验证，未做真实 UI 操作或截图。
- `main` `824f5f5` 桌面的动态行为、跨设备、性能与统计区间：未运行；基线差异只做源码对照与 `workspace.rs` 相同性核对。

## 快速复核

1. 在隔离测试锁内运行 `python -B engine/tests/imaging_next/raw02_flow/test_flow_contract.py -v`，预期 13 项通过。
2. 在 `desktop` 目录（先按锁文件 `npm ci --offline`）运行 `node node_modules/vitest/vitest.mjs run --config ../engine/tests/imaging_next/raw02_flow/vitest.config.mjs`，预期 31 通过、8 预期失败（名称见 `DESIGN.md`），无其他失败。
3. 用启用 `tauri/custom-protocol` 的本地桌面构建运行 `ipc_save_flow.mjs --exe <构建> --out <TEMP>/cr-raw02-d/<新目录>`，要求工作树干净、输出目录全新，预期 78 项检查全部通过并写出绑定 HEAD 与 `limitations` 的 `receipt.json`；已有目录应被拒绝。
4. Rust：`cargo test --locked --lib --release --target x86_64-pc-windows-gnu workspace::tests` 与全库测试，预期 9 项与 175 项通过（3 项既有忽略）。

## 残留与交接

- 返修隔离构建与合成 IPC 二进制保留在 `<TEMP>/cr-raw02-d/rework-cargo-target` 与 `<TEMP>/cr-raw02-d/ipc-rework-final-7`（含回执、`logs/` 与隔离 profile；`ipc-rework-final*` 的历次探针目录一并保留），按任务要求不自行删除；各批日志保留在 `<TEMP>/cr-raw02-d`，未提交任何实拍、私人路径或临时输出。
- 工作树内 `desktop/node_modules` 由 `npm ci --offline` 按锁文件生成（未跟踪），未复制旧依赖；`desktop/dist`、`desktop/public`、`desktop/src-tauri/gen` 等构建中间物不提交。
- 本分支 `Markhhyu/cr-raw02-d-80d7` 在完整保留 `5c8942d` 后提交返修，仅涉及 `desktop` 保存链与 `workspace.rs`/`lib.rs`、`engine/tests/imaging_next/raw02_flow/` 与本文档，交 C 统一交付；未推送、未创建 PR。
