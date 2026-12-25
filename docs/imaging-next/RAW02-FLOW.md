# RAW-02 · 桌面工作流与保存冲突证据

[第三版](REVISION-3.md) · [RAW 验收](RAW-QUALITY-V3.md) · [RAW-01 路径诊断](RAW01.md) · [逐项签收](WORK.md) · [合成流程工具与探针](../../engine/tests/imaging_next/raw02_flow/DESIGN.md)

**仅研究，`product_eligible: false`。** 本文分开记录主控的真实桌面合成验证和开发者的模块回归。实拍只见[画质记录](RAW02B.md)。当前证据基于 `research/imaging-next` `ed440e4`（`#383` 合入点，含前一轮 `ef9a98e` 侧车与桌面流程证据），对照 `main` `824f5f5`；优先评估 PV2 当下全面替代，PV1 只作必要基线反例，不考虑历史矩阵或双轨。未改默认、未删除 PV1、未迁移旧作。

## RAW-02B 集成验证

- 主控在隔离 Windows 设备上使用 91512ec 重建的 Release 宿主。d14863a 仅收紧客户端缺失回显的拒绝条件并同步测试和文档。真实 Vulkan 的 process_version、source、bayer_rcd、linear_sample、pair 五个宿主 CTest 各 1/1 通过，另跑 host_pair_neutral.py，核双孔校准、暖缓存、曝光变更及错误孔位拒绝。输入均为合成数据。未把半格 PV2 拒绝算作支持。
- 真实 Tauri 调试壳、WebView2、上述宿主与 d14863a 前端，单独隔离应用数据和缓存。用应用测试桥及本地传输观察器保留真实 IPC 和像素，延后交付两次成功响应。512 × 384 合成 Bayer DNG 含可逆相机矩阵及中性块，关闭胶片。PV2 → PV1 原图不同，切回、原图可见时撤销及重做均与对应版逐字节一致。PV1 中性取样后切至 PV2 再交付，白平衡未变。PV2 Layer 2 取样后取消再交付，调整未变。最后正常完成 PV2 中性取样并核实白平衡写入。
- 早期探针等待错误的预览层级，另有合成 DNG 无可逆色彩校准，均停止并放弃整批。改按实际 live 预览检查，补合成校准后独立开新批。未观察私图或执行真实桌面大 RAW 验收。旧的侧车保存 IPC 专项与 Rust 测试本轮未重跑。
- 约两分钟复核。按[画质门禁](../../engine/tests/imaging_next/raw02/RAW02B.md)启动独立桌面与合成 DNG，用原图对照切两版并撤销重做，预期不空白、不串版。开始吸管后立即切版或退出，预期旧响应不改参数。重新点中性块应写入新值。精确乱序及失败时序见 [raw02_flow](../../engine/tests/imaging_next/raw02_flow/DESIGN.md) 用例。

下文的“未运行”只指开发者的独立分工。

## 范围与基线

- 保存链沿用 `#383`：`workspace.rs`、`lib.rs` 的 `sidecar_save` 可选 `withToken` 结果、`platform`、`sidecarPersistence`、`pairController` 及 D-F01..F04 回归均未改动。RAW02B-D 生产改动限于吸管与原图缓存：`engine/host/main.cpp` 的 `render_source`/`pick_neutral`/`sample_linear_print` 按显式 `process_version` 绑定当前解码源（Bayer 源需要时重解码）并回显有效版本；`desktop/src/host/client.ts`、`desktop/src/ports/host.ts`、`desktop/src/adapters/host/tauriHostPort.ts`、`desktop/src/shared/protocol.ts`、`desktop/mock-host/core.ts`、`desktop/src/state/displayRecipe.ts`、`desktop/src/state/session.ts` 同步显式版本请求、解码源/代次绑定、切图切版切回与工具取消、双击乱序/失败、迟到响应丢弃，以及原图请求、内存/磁盘缓存键、失效与在途按版本隔离；协议文档同步 `desktop/HOST-PROTOCOL.md` 与 `API-SPEC-callable-render-service.md`。未改引擎公共协议、未动无关模块。`session.ts`、`displayRecipe.ts`、`host/client.ts`、`engine/host/main.cpp` 与 `main` 存在差异，本记录桌面动态结果只来自 `ed440e4` 加本批改动，不推断 `main` 动态行为。
- 工作流证据分为纯内存声明模型、桌面模块 Vitest（全部 mock 宿主/平台）和真 Tauri IPC 探针。本批重跑纯内存声明模型与桌面模块 Vitest，另跑 `npm run check`（typecheck/lint/arch/deadcode/vitest）；真 Tauri IPC 保存流探针未重跑，保存链未改，沿用 `#383` 回执。所有动态批次经 `experiment_gate.py` 统一入口同步执行，锁内按批排队、隔离数据与输出、退出即释放；依赖按锁文件 `npm ci --offline` 安装，未复制旧依赖；本批日志保留在 `<TEMP>/raw02b-80d7-d`。
- 不使用真实素材；探针只写合成 1×1 PNG 占位图、隔离侧车库和隔离 WebView2 配置，不打开照片、不启动 `clearroll-host`。`#383` 探针要求输出目录为 `<TEMP>/cr-raw02-d` 下尚不存在的全新目录，拒绝复用已有目录且不清理未知旧目录；WebView2 CDP 只绑定回环地址并限制离线页面网络；子进程标准输出/错误写入本次目录 `logs/`；操作与整批均有超时；启动建连失败、异常、重开与退出路径都会回收进程树；每个预备步骤必须成功才计入后续断言；回执绑定真实 `git rev-parse HEAD` 并要求工作树干净。已做负对照：复用已有输出目录直接拒绝且原回执不变、无残留进程；以无 WebView2 的占位程序触发建连失败时写出失败回执、退出 1 且无残留进程。续作与返修已重建宿主二进制；未运行宿主/GPU 动态批或实拍。

## 保存冲突修复与回归（D-F01..F04）

- **D-F01 实例绑定**：先用真 Rust 测试在 `5c8942d` 复现两实例同 `reader=1` 时旧实例令牌覆盖新实例保存（复现日志）；修复后在 `_spkRevision` 增加 128 位不落盘 `instance` 并校验，旧实例/旧进程令牌返回 `Invalid sidecar revision`。同一实例连续自动保存、竞争快照与缩略图读取语义保持。
- **D-F02 无令牌只创建**：无令牌调用只可创建新文件，不再共享 `Some(0)` 续写权；首次创建（含跨键导入新配方）返回仅给原调用方的不落盘写者令牌，`base` 为刚写入内容的实际 64 位 revision，校验拒绝 `missing` 作为令牌 base；桌面当前保存链与配对侧车缓存按文档代次绑定后继续保存，不通过未校验重读磁盘认领令牌。新图首次保存、撤销至首次保存前、重做、保存进行中恢复的撤销帧与连续写入均保留令牌；保存进行中切图或重开不污染新对象及 pair；内部 `sidecar_save` 默认仍返回旧路径字符串，仅保存链显式请求 `{path, token}`。
- **D-F03 限制保留**：同一当前写者令牌携带旧内容仍可覆盖 A-B-A 后内容，继续以独立合成特性测试、IPC 检查与文档限制保留，不宣称所有旧快照受保护、不扩展协议。
- **D-F04 探针与测试守卫**：IPC 探针补恢复草稿经真 IPC 合并写回、回执真实 HEAD 绑定、临时目录唯一与不跟随符号链接守卫、每个预备步骤成功才计入；`workspace.rs` 测试目录改用随机唯一名与 `create_dir` 独占创建，去掉建前删除，不复用或删除未知旧目录，RAII Drop 仅清理本次自建目录；本次返修的隔离构建与合成 IPC 二进制保留在 `<TEMP>/cr-raw02-d` 供复验，不自行删除。

| 验证 | 实际结果 |
| --- | --- |
| Rust `workspace::tests`（`#383` 基线；本批未改 Rust，未重跑） | 9 通过，0 失败 |
| Rust 全库测试（`--locked --lib --release --target x86_64-pc-windows-gnu`；`#383` 基线，未重跑） | 175 通过，0 失败，3 既有忽略（子进程夹具、肖像 ZIP、公开安装器下载检查） |
| Rust Clippy（`--locked --all-targets --release`，`-D correctness -D suspicious -D perf`；`#383` 基线，未重跑） | 退出 0；无指定类别错误 |
| 桌面完整 `npm run check`（`npm ci --offline` 依赖；typecheck/lint/arch/deadcode/vitest；Stage 2 返修后重跑） | 全部通过；181 文件通过、1 跳过（`realhost`）；1387 通过、2 跳过 |
| 合成流程 Vitest（5 文件；Stage 2 返修后重跑） | 47 通过、5 项 `it.fails` 预期缺口（均为未修的 PV2 DI/半格预设与导出缺口）；吸管、Layer 2、原图缓存与 Stage 2 D-F01..F06 正反例已转为真实回归 |
| 纯内存声明模型（本批重跑） | 13 通过 |
| 真 Tauri IPC 保存流探针（`#383` 基线；本批未重跑保存链） | 78/78 检查通过（含 1 项同写者旧内容限制记录，不代表数据安全通过），回执 `<TEMP>/cr-raw02-d/ipc-rework-final-7/receipt.json` |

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
| 切版中性吸管请求版本与迟到响应 | **通过（RAW02B-D 修复）** | `pick_neutral` 与 `render_source` 请求显式带 `process_version`，宿主按版本绑定解码源并回显有效版本，桌面校验回复版本不匹配；RAW 吸管捕获帧/会话/解码源/配对/版本、单调 source epoch 与每次点击代次，切版、工具取消、切图切回、双击乱序及第二击失败均丢弃迟到响应。见 `desktop_flow.test.ts` 与 `HOST-PROTOCOL.md`。 |
| 原图缓存 | **通过（RAW02B-D 修复）** | `refreshOriginal` 键/`current()` 与 `render_source` 请求包含处理版本与代次；`cachedDisplayDescriptor('original')` 的配置包含 `processVersion`，内存/磁盘缓存键按版本隔离；切版清除旧原图、最后键与在途标记，迟到的旧版本解码源或磁盘缓存读取被丢弃。见 `desktop_flow.test.ts`、`original_cache_flow.test.ts`。 |
| 预设同步与 LUT 支持边界 | 部分通过，**DI/半格有缺口（D-F06）** | 通过：PV1 预设不写 LUT，PV2 预设保留；PV2 半格仅 `film` 层接受 LUT，`left`/`right` 单孔层保留现有 LUT（D-F07 修正合法 `PairLayer`）；PV1 目标不接收 LUT；图库同步仅源/目标均 PV2 时同步 LUT；DI 与半格配方下不可切 PV2；蒙版 DI 提前拒绝。缺口：图库同步/预设/粘贴可把 DI 或 `filmEdge.pair` 带到 PV2 目标。 |
| 预览导出 | 请求层通过，**PV2 DI/半格未提前拒绝（D-F06）** | PV2 软打样与导出均发送 `process_version:2`、相同冻结参数/解码/调整与 `look_lut`；仅 PV1 宿主在宿主或文件工作前拒绝 PV2；PV1 DI/半格正路径保留，蒙版 DI 提前拒绝。缺口：PV2 DI/半格仍派发给宿主后由引擎拒绝。 |
| Layer 2 中性吸管（D-F05） | **通过（RAW02B-D 修复）** | `sample_linear_print` 请求显式带 `process_version`，宿主按版本绑定解码源并在请求带版本时回显，桌面校验不匹配；PV2→PV1 切版自动退出 `layer2-neutral` 且切回不复活迟到样本；工具取消、切图切回、解码源变化丢弃在途样本；双击乱序、第二击拒绝或失败后首击迟到不覆盖，失败后仍可重试。见 `layer2_neutral_flow.test.ts`。 |

## RAW02B-D 吸管与原图缓存修复

- **请求与宿主绑定**：`pick_neutral`、`sample_linear_print`、`render_source` 均显式发送 `process_version`；宿主解析并校验版本（未知版本 `bad_request`、Layer 2 非 PV2 `unsupported`），按显式版本把 Bayer 解码源切换到对应版本后再取样/读源，`render_source` 与 `pick_neutral` 回显有效版本，`sample_linear_print` 在请求带版本时回显；拒绝请求不改变会话。桌面要求成功响应必有相同版本回显，缺失或不匹配一律拒绝，不设历史兼容例外。
- **桌面代次与取消**：会话订阅改用引用/原始值比较（不逐事件深序列化），跟踪帧、会话、处理版本、解码设置、配对、宿主支持版本、`redecoding` 与 `frameOpen` 代次；任何变化递增单调 source epoch 并清除最后原图键，A→B→A 不能复用旧响应。RAW 与 Layer 2 每次点击递增拾取代次并捕获 epoch/解码源/版本/配对/参数；切图、切版、切回、工具取消、解码源变化、双击乱序或后续点击失败都会丢弃迟到响应。Layer 2 的 PV2 前提失效或切版时自动退出工具；失败/拒绝后工具保持可重试且不写入猜测值。
- **原图缓存版本隔离**：`render_source` 显式带版本与 generation；`cachedDisplayDescriptor('original')` 配置加入 `processVersion`，使内存与磁盘缓存键按版本区分；切版清除 `frameImages.original`、最后键并在途代次，迟到旧版本响应、迟到磁盘缓存读取与旧版本相机占位均按 epoch/描述符戳丢弃；缓存写入只落到请求捕获的版本键。
- **反例转为真实回归**：`desktop_flow.test.ts`、`layer2_neutral_flow.test.ts` 中原 `it.fails` 与 `reproduces ...` 反例改为正反断言，并新增 `original_cache_flow.test.ts`；仍保留 5 项未修范围（预设/同步/粘贴的 PV2 DI/半格、桌面导出提前拒绝 PV2 DI/半格）为 `it.fails`，未删除保护。

## RAW02B-D Stage 2 返修（D-F01..F06）

- **D-F01 缺失回显拒绝**：`client.ts` 的 `render_source`/`pick_neutral`/`sample_linear_print` 对显式请求一律要求成功响应回显相同 `process_version`；缺失或不匹配均抛 `HostCallError(..., 'internal', ...)`，不设历史兼容例外。补 PV1/PV2 与不同宿主声明下的缺失/不匹配单测。
- **D-F02 全分辨率重解与重开代次**：`redecodeNow` 启动及完成切源时调用 `bumpSourceEpoch()`（递增 `sourceEpoch` 并重置 `neutralGen`/`originalGen`）；订阅纳入 `engineSession`、`redecoding` 与 `frameOpen` 代次，使半幅→全分辨率替换和同图重开会话丢弃旧源在途吸管/原图。
- **D-F03 失败点击夺权**：`pickNeutralAt` 与 `pickLayer2NeutralAt` 在确认工具激活后立即 `bumpNeutral()`，再做前置/坐标/半格孔边界检查；第二击越界、孔外或前置失败同样废止先前在途点击。
- **D-F04 撤销重做可见原图**：`restore()` 在版本切换且未改解码、`originalVisible` 为真时触发 `refreshOriginal()`；清空 `frameImages.original` 时递增 `imageVersion`，撤销/重做/跳转切版后可见原图自动重拉。
- **D-F05 半格拒 PV2**：宿主 `m_pick_neutral` 与 `m_render_source` 对 `pair_source` 且 `process_version != 1` 返回 `unsupported`；`host_pair.py`/`host_pair_neutral.py` 补回归（GPU 由 C 运行）。
- **D-F06 未知版本缓存描述符**：`cachedDisplayDescriptor` 顶部对不支持的 `processVersion` 安全返回 `null`，不再抛未捕获异常；补 unknown 99 正反例。

## RAW02B-D 宿主协议回归与构建（续）

- **宿主协议回归**：`host_process_version.py` 增加真实 `hello`/`capabilities` 字段与 `params_schema` 适用性断言（`process_version` 不是胶片参数、不出现在 schema、放入 `params` 被拒），并覆盖 `render_source`/`pick_neutral`/`sample_linear_print` 的非法版本拒绝与显式版本回显；`host_source.py` 增加 PNG 与可选 RAW 的 `render_source`/`pick_neutral` 显式版本绑定、切换与非法版拒绝；`host_linear_sample.py` 增加显式 PV2 取样回显、非法版本拒绝、PV1 会话显式 PV2 绑定，并登记为 CTest `spk_host_linear_sample_workflow`（GPU 资源锁）；`host_bayer_rcd.py` 增加 Bayer 源 `render_source` 显式 PV1/PV2 切换、回显、往返字节一致与非法版本不改变当前解码源；`host_pair.py`/`host_pair_neutral.py` 覆盖半格拒 PV2。`desktop/HOST-PROTOCOL.md`、`API-SPEC-callable-render-service.md` 与 `docs/VERIFY-CHECKLIST.md` 同步说明。
- **构建**：使用任务指定的只读 `deps` 依赖（`glslang-16.7.0/bin/glslang.exe`、`LibRaw-0.22.3`），Ninja + GCC 16.2.0 Release，`SPEKTRALAB_ENABLE_LTO=OFF`、`SPEKTRALAB_STATIC_RUNTIME=ON`、`SPEKTRALAB_BUILD_NATIVE_RAW=ON`、`SPEKTRALAB_BUILD_HOST=ON`、`SPEKTRALAB_LIBRAW_OPENMP=OFF`（该编译器无静态 `libgomp.a`），独立短构建目录 `<TEMP>/r02bd`。受影响目标 `clearroll-host.exe` 在宿主协议回归及 Stage 2 返修后均重建成功，导入表仅系统 DLL（静态运行时确认）；本批日志在 `<TEMP>/raw02b-80d7-d`。
- **验证**：非 GPU CTest 子集 36/36 通过（核心、RAW 纯 CPU、宿主纯 CPU 与 WP3I 数学测试，返修后重跑）；真实宿主二进制与 GPU 动态宿主协议 CTest（含新增 `spk_host_process_version_workflow`、`spk_host_source_workflow`、`spk_host_bayer_rcd_workflow`、`spk_host_linear_sample_workflow` 与 `spk_host_pair_workflow` 断言）按分工留给 C 执行。本批未运行 GPU、实拍或真实宿主协议测试；未推送。

## 未验证与未运行

- 原生引擎/宿主 GPU 像素级 PV2 预览与导出对照、半幅/全幅解码路径、真实设备显存与温度准入：本角色未运行宿主/GPU 动态批，未访问实拍或 RAW 副本；现有 RAW-01B/C/D 实拍结论未在本批复跑。
- 宿主 C++ 改动（`engine/host/main.cpp`）已在续作重建为 `clearroll-host.exe`，但本角色未运行宿主二进制的 GPU 动态验证；只做构建、非 GPU CTest、源码审阅、协议文档同步、桌面 `Host` 假传输与 `mock-host` 协议回归。真实宿主协议测试与真机对照仍按分工由 C 执行。
- 续作与 Stage 2 返修已重建 `clearroll-host.exe`（`<TEMP>/r02bd`）并跑通 36 项非 GPU CTest；真实宿主 `hello`/`params_schema`/非法版/切换/半格拒 PV2 的 GPU 动态 CTest 仍按分工留给 C 运行与回报。
- 真 Tauri IPC 保存流探针、Rust 测试与 Clippy：本批未重跑（未改 Rust/保存链），沿用 `#383` 回执；桌面 `npm run check` 与合成流程 Vitest、Python 声明模型已重跑。
- 真实桌面 GUI 端到端点击、显示合成、软打样画面与导出文件读回：仅做隔离桌面模块级与 mock 协议验证，未做真实 UI 操作或截图。
- `main` `824f5f5` 桌面的动态行为、跨设备、性能与统计区间：未运行；基线差异只做源码对照与 `workspace.rs` 相同性核对。

## 快速复核

1. 在隔离测试锁内运行 `python -B engine/tests/imaging_next/raw02_flow/test_flow_contract.py -v`，预期 13 项通过。
2. 在 `desktop` 目录（先按锁文件 `npm ci --offline`）运行 `node node_modules/vitest/vitest.mjs run --config ../engine/tests/imaging_next/raw02_flow/vitest.config.mjs`，预期 5 文件 47 通过、5 预期失败（均为未修 DI/半格预设与导出缺口，名称见 `DESIGN.md`），无其他失败。
3. 在 `desktop` 目录运行 `npm run check`，预期 typecheck/lint/arch/deadcode/vitest 全部通过（181 文件通过、1 跳过；1387 通过、2 跳过）。
4. 宿主已重建于 `<TEMP>/r02bd`；由 C 按分工运行真实宿主协议 CTest 复核 `render_source`/`pick_neutral`/`sample_linear_print` 的显式 `process_version` 绑定与回显、半格拒 PV2；D 仅跑非 GPU CTest。
5. `#383` 基线保存链：用启用 `tauri/custom-protocol` 的本地桌面构建运行 `ipc_save_flow.mjs --exe <构建> --out <TEMP>/cr-raw02-d/<新目录>`，预期 78 项检查通过并写出绑定 HEAD 与 `limitations` 的 `receipt.json`；已有目录应被拒绝。Rust 基线测试预期 9 项与 175 项通过（3 项既有忽略）。

## 残留与交接

- `#383` 返修隔离构建与合成 IPC 二进制保留在 `<TEMP>/cr-raw02-d/rework-cargo-target` 与 `<TEMP>/cr-raw02-d/ipc-rework-final-7`（含回执、`logs/` 与隔离 profile；`ipc-rework-final*` 的历次探针目录一并保留），按任务要求不自行删除；本批日志保留在 `<TEMP>/raw02b-80d7-d`，未提交任何实拍、私人路径或临时输出。
- 工作树内 `desktop/node_modules` 由 `npm ci --offline` 按锁文件生成（未跟踪），未复制旧依赖；`desktop/dist`、`desktop/public`、`desktop/src-tauri/gen` 等构建中间物不提交。
- 本分支 `Markhhyu/raw02b-d-80d7` 基于 `ed440e4`，`af05d61` 实现吸管与原图缓存，`839858e` 增量补宿主协议回归，随后 Stage 2 返修 D-F01..F06 并增量提交；未推送、未创建 PR。构建输出在 `<TEMP>/r02bd`，本批日志在 `<TEMP>/raw02b-80d7-d`。
