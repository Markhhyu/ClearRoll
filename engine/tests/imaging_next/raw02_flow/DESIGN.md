# RAW-02-D 桌面工作流与保存冲突证据

[工作流记录](../../../../docs/imaging-next/RAW02-FLOW.md) · [RAW-01 路径诊断](../../../../docs/imaging-next/RAW01.md) · [第三版](../../../../docs/imaging-next/REVISION-3.md)

**仅研究、无 V1 资格。** 只用合成状态、合成占位图和本机自建临时副本；不读实拍、私人信息、主控私有目录或日志。当前基线 `research/imaging-next` `ef9a98e`，对照 `main` `824f5f5`；优先评估 PV2 当下全面替代，PV1 只作必要基线反例，不考虑历史矩阵或双轨，不改默认、不删 PV1、不迁移。

生产代码改动限于 `desktop/src-tauri/src/workspace.rs`（`#374` `00bbdf0` 候选、Workspace 实例绑定、创建令牌与无令牌只创建规则）、`desktop/src-tauri/src/lib.rs` 的 `sidecar_save` 可选 `withToken` 内部结果（默认仍返回路径字符串，兼容旧调用）、`desktop` 当前保存链（`platform`、`sidecarPersistence`、`pairController`）对返回令牌的最小绑定与按文档代次隔离，以及 RAW02B-D 的吸管与原图缓存修复：`engine/host/main.cpp` 的 `render_source`/`pick_neutral`/`sample_linear_print` 按显式 `process_version` 绑定当前解码源（需要时重解码 Bayer 源）并回显有效版本，`desktop/src/host/client.ts`、`ports/host.ts`、`adapters/host/tauriHostPort.ts`、`shared/protocol.ts`、`mock-host/core.ts`、`state/displayRecipe.ts`、`state/session.ts` 与对应 `desktop/HOST-PROTOCOL.md`、`API-SPEC-callable-render-service.md` 同步请求版本、解码源/代次绑定和原图缓存版本隔离。不改默认、不删 PV1、不迁移历史、不动无关模块。

## 文件与职责

| 文件 | 作用 | 是否动态/依赖 |
| --- | --- | --- |
| `flow_contract.py`、`test_flow_contract.py` | 纯内存声明模型，复述 `workspace.rs` 的实例绑定、token 校验、创建令牌与接受规则；创建令牌的 `base` 绑定已写内容身份（64 位十六进制，不接受 `missing`）；覆盖 A-B-A、竞争快照、独立旧 B 跨 A-B-A 拒绝与回读、真实外改、重开与同序号实例碰撞、无令牌只创建、返回令牌续链、缩略图读取不打断当前写者，以及同写者旧内容可提交的文档限制 | 标准库 `unittest`，无 I/O、无子进程、无时钟 |
| `desktop_flow.test.ts` | 桌面 session 层：PV2 新图默认与显式选择、撤销重开；仅 PV1 宿主与未知版本 99 拒收；DI/半格 PV2 边界；RAW 中性吸管显式 `process_version`、回复版本不匹配拒绝、切版/取消/切图切回/双击乱序与失败丢弃迟到响应；原图 `render_source` 显式版本、切版与切回在途隔离、原图显示缓存键按版本区分；`_spkRevision` 保留、外改冲突恢复；创建令牌内容身份、旧路径字符串结果兼容、首次保存前撤销/重做/连续写入、保存中撤销帧、pair 侧车与孔令牌、保存进行中切图/重开不污染新对象与 pair | Vitest，全部模块 mock；不启动宿主或 GPU |
| `preset_flow.test.ts` | 预设与图库同步：PV1/PV2 LUT 规则、半格 `film` 层与 `left`/`right` 单孔层 LUT 边界；DI/半格预设与同步缺口 | Vitest，全部模块 mock |
| `export_flow.test.ts` | 预览/导出请求：PV2 冻结配方与 `process_version`、仅 PV1 宿主拒绝、PV1 DI/半格正路径、蒙版 DI 拒绝；PV2 DI/半格派发缺口 | Vitest，全部模块 mock；不写真实文件 |
| `layer2_neutral_flow.test.ts` | Layer 2 吸管回归：`sample_linear_print` 显式 `process_version` 与回复版本校验；PV2→PV1 切版后工具退出且切回也不复活迟到样本；工具取消、切图切回、解码源变化丢弃在途样本；双击乱序/第二击拒绝或失败后首击迟到不覆盖，失败后仍可重试 | Vitest，全部模块 mock；纯 CPU |
| `original_cache_flow.test.ts` | 原图缓存回归：`original` 显示缓存描述符按 `processVersion` 生成不同键并读写各自版本条目；切版后清除旧原图与在途标记，迟到的旧版本磁盘缓存读取被丢弃 | Vitest，全部模块 mock；纯 CPU |
| `vitest.config.mjs` | 以 `desktop` 为 root、仅收集本目录 `*.test.ts` 的独立配置 | 需按锁文件离线安装的 `desktop/node_modules` |
| `ipc_save_flow.mjs` | 真 Tauri IPC 探针：在全新隔离数据目录与 WebView2 配置下调用 `sidecar_load`、`sidecar_save`、`sidecar_path`、`portrait_swap`；覆盖两实例同序号碰撞、无令牌创建与返回令牌续链（含 `base` 为已写内容身份）、旧路径字符串结果兼容、恢复草稿写回、旧/竞争快照、同写者限制，并要求每个预备步骤成功后才计入 | 需本机桌面构建与 `desktop/node_modules`；输出目录必须是 `TEMP/cr-raw02-d` 下尚不存在的子目录，回执绑定真实 HEAD 且要求工作树干净 |

## 复跑方式

所有动态步骤都经统一实验互斥入口，整批同步执行；依赖用 `npm ci --offline` 按锁文件安装，不再复制旧依赖；输出只写入自建临时目录。

```powershell
$Gate = Join-Path $HOME '.agents/skills/orca-workflow/scripts/experiment_gate.py'
# 纯内存声明模型
python -B $Gate --run RAW02-D-contract --kind test --wait 1800 -- `
  python -B engine/tests/imaging_next/raw02_flow/test_flow_contract.py -v
# 桌面模块证据（在 desktop 目录运行；依赖先 npm ci --offline）
Push-Location desktop
python -B $Gate --run RAW02-D-flow --kind test --wait 1800 -- `
  node node_modules/vitest/vitest.mjs run --config ../engine/tests/imaging_next/raw02_flow/vitest.config.mjs
Pop-Location
```

真 Tauri IPC 探针需要先用锁定工具链构建启用内嵌前端的桌面程序（`--features tauri/custom-protocol`），再用合成占位图运行；参数 `--exe` 指向自建构建，`--out` 指向 `$env:TEMP\cr-raw02-d\...` 下尚不存在的全新目录，已有目录直接拒绝且不改写。探针不打开照片、不启动 `clearroll-host`；WebView2 CDP 仅绑定回环地址并限制离线页面网络，子进程标准输出/错误写入本次输出目录的 `logs/`，操作与整批均有超时，启动建连失败、异常、重开和退出路径都会回收进程树。回执的 `commit` 取自真实 `git rev-parse HEAD`，工作树不干净时拒绝运行。

## 判定与边界

- 保存冲突：A-B-A 回到相同内容后，新读取得到更高 `reader` 与相同 `base`，可继续保存；更旧或竞争快照返回 `EXTERNAL_EDIT_CONFLICT` 且不覆盖磁盘；独立旧 B 在 A-B-A 后若已有介入保存同样被拒绝并可回读；真实外改后旧快照被拒绝、调用方草稿保留、重新读取后可合并写回；关闭重开后旧进程/旧实例令牌被 `Invalid sidecar revision` 拒绝，即使 `reader` 序号相同；同一实例连续自动保存与读取缩略图不打断当前写者仍成立。
- 创建与令牌：无令牌调用只能创建新文件，不再共享 `Some(0)` 续写权；首次创建（及跨键导入新配方）返回仅给原调用方的不落盘写者令牌，其 `base` 是刚写入内容的实际 revision（64 位十六进制），校验不再接受 `missing`；当前桌面保存链按文档代次把它绑定到侧车 raw，撤销至首次保存前、重做、保存进行中恢复的撤销帧和连续写入均保留令牌；保存进行中切图或重开不把旧令牌、文档快照、几何或 pair 写入新对象；配对侧车与孔侧车同样绑定与隔离；不通过未校验重读磁盘认领令牌。
- 内部 Tauri 结果：`sidecar_save` 默认仍返回旧路径字符串，仅保存链传 `withToken: true` 取得 `{path, token}`；平台类型保留 `string | SidecarSaveResult` 兼容旧调用与浏览器/测试桩，未改引擎公共协议。
- **已知限制（不扩展协议）**：同一当前写者令牌携带其旧内容时仍可提交并覆盖 A-B-A 后的内容（独立合成特性测试与 IPC 探针均保留记录）。本项数据安全未覆盖，不能把“旧/竞争快照拒绝”表述为所有旧内容都受保护。
- 吸管与版本绑定（已修，含 Stage 2 D-F01..F06）：`pick_neutral`、`sample_linear_print`、`render_source` 都显式携带 `process_version`，宿主按该版本绑定当前解码源并回显有效版本；桌面要求回显匹配，缺失回显拒绝（仅请求版本 1 且宿主不支持 PV2 的旧宿主豁免）。桌面以引用/原始值比较跟踪解码源（帧/会话/版本/解码/配对/`redecoding`/`frameOpen`）与单调 source epoch（不在每次无关事件深序列化），`redecodeNow` 启动与完成切源均递增代次；每次点击先递增拾取代次再校验，越界/孔外/前置失败同样废止在途点击；切图、切版、切回、工具取消、解码源变化、双击乱序或第二击失败都会丢弃迟到响应；Layer 2 在 PV2 前提失效或切版时自动退出工具。原图请求带版本与代次，`original` 显示缓存键包含 `processVersion`，未知版本描述符安全返回 `null`；切版/撤销重做切版清除旧原图并刷新可见原图，在途响应与磁盘缓存读取失效。半格宿主 `render_source`/`pick_neutral` 拒绝 PV2。
- 仍保留的缺口（以 `it.fails` 标注，另有同名 `reproduces ...` 用例记录当前行为）：预设/同步/粘贴可把 DI 或半格配方带到 PV2 目标；桌面导出不提前拒绝 PV2 DI/半格，而是派发给宿主后由引擎拒绝。共 5 项预期失败，未修产品功能。
- 未在本目录验证：原生引擎/宿主的 GPU 像素级 PV2 预览与导出对照、实拍 RAW、真实桌面 UI 端到端操作、`main` `824f5f5` 桌面的动态复跑、性能与跨设备证据。
