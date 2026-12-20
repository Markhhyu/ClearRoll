# CR-65F-AI-FALLBACK-80D7 · 主体分割故障、回退与溯源独立预登记与验收判据

- **任务编号**：`CR-65F-AI-FALLBACK-80D7`
- **基线提交**：`ec1158db74bef2f108865641bb7262e61d704c7e`（[#362](https://github.com/Markhhyu/ClearRoll/pull/362)）
- **角色与阶段**：独立验收者（Oracle）第一轮预登记，独占 `scripts/inference-study/isnet/fallback/oracle/`，本轮输出落盘于本工作树 `.local-oracle/`
- **边界约束**：
  - 不编译、不占设备、不改产品代码、不访问用户数据/配置/已装模型或其他会话、不联网、不改系统、不推送合并发布。
  - **严格遵循产品现有默认与回退策略**：不改默认 GPU 立即释放（Arm A），不新增"强制禁止降级"RPC 参数；`set_segmentation_model` / `configure_ai_models` 仅配置路径与规格而非严格推理承诺；PV2 默认允许颜色蒙版/中心椭圆回退，PV1 `mask_preview` 无可用蒙版仍返回 `engine_error`；`ai_runtime.cpp:348` 保持 `allow_fallback=true`（即使显式 EP 亦可回退 CPU）。
  - 第二轮候选复验仅允许经只读字段适配器（`adaptCandidateBundle`）映射字段名与枚举别名，禁止删改或放宽本文任一冻结判据。

---

## 0. 基线缺陷锚点（`ec1158db` 与 `#362`）

对照基线源码 [subject_mask.cpp](../../../../../engine/host/subject_mask.cpp)、[segmentation_model.cpp](../../../../../engine/host/segmentation_model.cpp)、[ai_runtime.cpp](../../../../../engine/host/ai/ai_runtime.cpp)、[ort_session.cpp](../../../../../engine/host/ai/ort_session.cpp)、[ai_handlers.cpp](../../../../../engine/host/ai_handlers.cpp)、[mask_handlers.cpp](../../../../../engine/host/mask_handlers.cpp)、[retouch_handlers.cpp](../../../../../engine/host/retouch_handlers.cpp)、[subject_prediction_cache.hpp](../../../../../engine/host/subject_prediction_cache.hpp) 与 [desktop/HOST-PROTOCOL.md](../../../../../desktop/HOST-PROTOCOL.md)：

1. **`#362` 非法 `device_id=65535` 静默忽略**：`ai_runtime.cpp:66` 对越界 `device_id` 静默忽略并返回 `ok: true`；未知 `ep_preference` 被 `normalize_ep` 静默折算为 `"auto"`。
2. **`#362` 缺/损模型下请求成功与真实推理无法区分**：PV2 在模型缺失/损坏时按现有策略回退色彩蒙版或中心椭圆并返回 `ok: true` + 合法长度载荷，但响应与状态未标明这是回退而非真实神经推理；PV1 `mask_preview`（`allow_source_matte=false`）在无模型时返回 `engine_error`。
3. **默认释放抹除上次实际模型/后端/提供方/设备**：默认 GPU 释放后 `ai_runtime_status` 变为 `loaded: false, provider: "none"`，丢失上次实际执行的模型、后端、EP 与传给 EP 的设备序号。
4. **后处理中心椭圆与 GPU→CPU 自动回退未显式披露**：`mask_from_probability` 空集/越界面积落入中心 `60%×76%` 椭圆，以及 `ort_session.cpp` GPU 失败回退 CPU 均缺乏清晰结构化溯源。
5. **两类缓存污染与旧缓存来源不明**：`g_mask_cache` 缓存故障后的回退蒙版，且 `subject_mask_cache_key` 未涵盖 EP/设备、`configure_ai_runtime` 未清 `g_mask_cache`/`retouch_subject_prob`；旧 `.crsp` 无来源头；同路径文件修复后 `attempted()` 存在失败态锁死风险。

---

## 1. 规范语义模型与只读适配规则

| 规范字段 | 允许值 | 语义 |
| --- | --- | --- |
| `execution_kind` | `neural_inference` \| `cache_hit_memory` \| `cache_hit_disk` \| `heuristic_colour_matte` \| `fallback_ellipse` \| `other_fallback` \| `error` \| `cancelled` | 明确区分真实神经推理、两类缓存命中、启发式/椭圆/其他回退与失败/取消 |
| `fallback_kind` | `none` \| `ep_cpu` \| `heuristic_colour_matte` \| `fallback_ellipse` \| `other_fallback` | 精确区分无回退、GPU→CPU 自动回退、色彩蒙版、中心椭圆及其他回退 |
| `provenance_status` | `verified` \| `legacy_unknown` \| `unavailable` | 标识真实可证、旧无元信息缓存未知、或失败无来源 |
| `actual_device_id` | 整数 `0..15`（GPU EP） \| `null`（CPU / 启发式 / 无设备） | 核对实际传给 GPU EP 的设备序号；CPU 无 GPU 序号，**不要求 LUID** |

第二轮仅允许在 `adaptCandidateBundle(raw, fieldMap)` 中做字段名与枚举别名映射；禁止注入常量默认值、覆写观测值或跳过门控（触发 `ADAPTER_FORGERY_FORBIDDEN`）。

---

## 2. 冻结验收判据（11 项需求 + 隔离隐私门）

| 门 | 覆盖需求 | 冻结正例要求（真实现有契约） | 核心拒绝码 |
| --- | --- | --- | --- |
| **G1** | `#362` 缺失/损坏/65535 | 缺/损模型：无崩溃、`loaded=false`、`ort_run_delta=0`；**PV1 `mask_preview`** 必须 `ok=false`（`engine_error`）且无替代载荷；**PV2** 保持允许颜色/椭圆回退（`ok=true`），但必须诚实披露 `real_inference=false`、`fallback_occurred=true`、准确 `fallback_kind` 与原因、不得伪装神经推理。**`device_id=65535`**（及越界/畸形配置）必须 `ok=false` 且 **`error_code="bad_request"`**，原有 `device_id` 与 `ep_preference` 不变 | `FAULT_362_PV1_ERROR_SWALLOWED`、`FAULT_362_PV2_FALLBACK_UNDISCLOSED`、`FAULT_362_INVALID_DEVICE_65535_IGNORED`、`FAULT_362_INVALID_DEVICE_MUTATED_STATE`、`FAULT_362_PROCESS_CRASH` |
| **G2** | 请求成功与真实推理区分 | 禁止将 `ok=true` + 合法长度载荷等同于真实推理；`real_inference=true` 必须满足 `execution_kind="neural_inference"`、`cache_hit=false`、`ort_run_delta=1` 与运行时日志印证；缓存命中与启发式/椭圆回退必须 `real_inference=false`、`ort_run_delta=0`（后处理椭圆须标 `fallback_occurred=true`） | `SUCCESS_CONFLATED_WITH_INFERENCE`、`MISSING_INFERENCE_PROVENANCE`、`REAL_INFERENCE_WITHOUT_ORT_RUN`、`REAL_INFERENCE_WITH_CACHE_HIT`、`NON_INFERENCE_WITH_ORT_RUN_CONFLICT`、`DISGUISED_FALLBACK_AS_NEURAL` |
| **G3** | 实际模型/后端/设备 | 报告实际执行的 `actual_model`、`actual_backend`、`actual_provider` 与 `actual_device_id`（GPU 为传给 EP 的整数序号，CPU/非 GPU 为 `null`，不要求 LUID）；与运行时日志一致；**默认 GPU 释放（`loaded=false`）后仍须保留上次执行溯源** | `MISSING_ACTUAL_MODEL_IDENTITY`、`MISSING_ACTUAL_BACKEND`、`MISSING_ACTUAL_PROVIDER`、`MISSING_ACTUAL_DEVICE_ID`、`CPU_REPORTED_GPU_DEVICE_ID`、`REQUESTED_VS_ACTUAL_CONFLATION`、`PROVENANCE_ERASED_AFTER_RELEASE`、`ACTUAL_IDENTITY_CONTRADICTS_RUNTIME_EVIDENCE`、`MODEL_SWITCH_IDENTITY_STALE` |
| **G4** | 自动 CPU 回退 | `ep_preference="auto"` 或显式 GPU EP（因 `allow_fallback=true`）在 GPU 会话/运行失败后回退 CPU：`ok=true`、`real_inference=true`、`ort_run_delta=1`、`actual_provider="CPU"`、`actual_device_id=null`、`fallback_occurred=true`、`fallback_kind="ep_cpu"`、非空原因、覆盖率符合 CPU 参考（`IoU >= 0.995`）；显式 `ep_preference="cpu"` 须 `fallback_occurred=false`、`fallback_kind="none"` | `AUTO_CPU_SILENT_FALLBACK`、`AUTO_CPU_MISREPORTED_AS_GPU`、`AUTO_CPU_MISLABELED_AS_HEURISTIC`、`EXPLICIT_CPU_MISLABELED_AS_FALLBACK`、`AUTO_CPU_QUALITY_DIVERGENCE`、`AUTO_CPU_MISSING_REASON` |
| **G5** | 显式契约（真实现有契约） | 不新增禁止降级参数。非法配置（`device_id=65535/-2`/非数字、未知 `ep_preference`、越界 `idle_timeout_secs`/`intra_threads`、畸形 `models`）一律 `ok=false` + `bad_request` 且保持原状态；现有 PV1 缺蒙版 `engine_error`、PV2 颜色/椭圆回退、GPU→CPU 回退均须与 `hello`/`capabilities` 契约一致且显式披露来源与回退语义 | `INVALID_CONFIG_NOT_REJECTED`、`INVALID_CONFIG_WRONG_ERROR_CODE`、`FALLBACK_WITHOUT_EXPLICIT_DISCLOSURE`、`PV1_MISSING_MATTE_NOT_ENGINE_ERROR`、`CAPABILITY_ADVERTISEMENT_MISMATCH` |
| **G6** | 启发式与其他回退 | 明确区分 `heuristic_colour_matte`、`fallback_ellipse`（退化输入与神经后处理 `mask_from_probability` 两类）及 `other_fallback`（如 retouch 无主体保护或 PV1 CPU 局部调色）。内置精确 `60%×76%` 中心椭圆生成器（`buildCentreEllipseMask`）：在偏心合成图上若实测覆盖率与中心椭圆 `IoU >= 0.98` 而声称 `fallback_occurred=false`，直接拦截 | `HEURISTIC_DISGUISED_AS_NEURAL`、`POST_NEURAL_ELLIPSE_UNDISCLOSED`、`UNANNOUNCED_CENTRE_ELLIPSE_SUBSTITUTION`、`FALLBACK_KIND_UNSPECIFIED_OR_WRONG`、`OTHER_FALLBACK_UNDISCLOSED` |
| **G7** | 缓存来源旧未知 | **旧版无元信息 `.crsp`**：允许**直接 miss 重算**（`cache_hit=false, ort_run_delta=1, real_inference=true, provenance_status="verified"`）**或**诚实未知命中（`cache_hit=true, ort_run_delta=0, real_inference=false, provenance_status="legacy_unknown"`，`actual_provider` 未知/`null`，`actual_device_id=null`），严禁伪造为 `"DirectML"`。**新缓存命中**：`real_inference=false` 且保留原始来源（不被当前 EP 覆写）。**损坏 `.crsp`**：直接 miss 重算不崩溃。**内存缓存 `g_mask_cache`**：报 `cache_hit_memory` 并保留原来源，模型/EP/设备变更后失效 | `LEGACY_CACHE_PROVENANCE_FABRICATED`、`CACHE_HIT_CLAIMED_AS_REAL_INFERENCE`、`CACHE_ORIGIN_OVERWRITTEN_BY_CURRENT_RUNTIME`、`CORRUPT_CACHE_ENTRY_SERVED`、`MEMORY_CACHE_STALE_ACROSS_EP_OR_DEVICE`、`UNKNOWN_CACHE_ORIGIN_UNDISCLOSED` |
| **G8** | 故障后恢复与切换 | 缺模型→合法模型、坏模型→合法模型、同路径文件修复后重试/重配（防 `attempted()` 锁死）、非法 `65535` 被拒后紧接请求均恢复正常神经推理且匹配参考；模型切换往返（`ModelA→ModelB→ModelA`）与 EP 切换往返（`DirectML→CPU→DirectML`）释放旧会话、清/失效缓存、更新实际模型/提供方、往返与参考一致 | `RECOVERY_STUCK_AFTER_MISSING_MODEL`、`RECOVERY_STUCK_AFTER_CORRUPT_MODEL`、`RECOVERY_STUCK_AFTER_SAME_PATH_FIX`、`RECOVERY_FAILED_AFTER_BAD_CONFIG`、`SWITCH_SESSION_NOT_RESET`、`SWITCH_STALE_MASK_SERVED`、`SWITCH_ROUNDTRIP_MISMATCH`、`EP_SWITCH_PROVIDER_STALE` |
| **G9** | 失败取消不污染两类缓存与状态 | 缺失/损坏模型（含 PV1 报错与 PV2 故障回退）、推理失败、非法 `65535`、RPC `cancel`（`<= 5000 ms` 返回 `cancelled`）、进程中断场景下：(1) 不向内存 `g_mask_cache` / `retouch_subject_prob` 写入失败/取消/故障回退条目污染后续合法请求；(2) 不向磁盘 `subjects-v1` 写入新文件或回退 `.crsp`，零孤儿 `.tmp`、零损坏文件、已有合法 `.crsp` 完好；(3) 运行时/会话状态不残留错误加载或篡改配置，零孤儿进程，后续合法请求与参考一致 | `MEMORY_MASK_CACHE_POLLUTED_BY_FAILURE`、`RETOUCH_SUBJECT_CACHE_POLLUTED`、`DISK_PREDICTION_CACHE_POLLUTED_BY_FALLBACK_OR_FAILURE`、`DISK_CACHE_CORRUPT_OR_ORPHAN_TMP`、`EXISTING_VALID_CACHE_CORRUPTED`、`RUNTIME_STATE_POLLUTED_BY_FAILURE`、`CANCEL_POLLUTED_CACHE_OR_STATE`、`CANCEL_ORPHAN_PROCESS` |
| **G10** | 旧端兼容与真实消费端 | 旧版请求参数与必选响应字段/二进制载荷长度（`mask_preview` `w×h`）保持兼容，新增字段严格增量，无模型包启动正常；真实消费端（`mask_preview`/`MaskCoverageOverlay`、`render_view` PV2+PV1、`opticalDodgeBurn` 无可用蒙版显式 `engine_error`、`export_frame`、`prepare_linear_view`、`retouch_sync`、Tauri `verify_ai_configuration`、`SettingsPages` 与协议文档/类型同步）一致 | `LEGACY_REQUEST_BROKEN`、`LEGACY_RESPONSE_SHAPE_BROKEN`、`LEGACY_PAYLOAD_SIZE_MISMATCH`、`REAL_CONSUMER_MASK_PREVIEW_INCONSISTENT`、`REAL_CONSUMER_RENDER_OR_EXPORT_INCONSISTENT`、`REAL_CONSUMER_OPTICAL_DODGE_BURN_SILENT_DROP`、`REAL_CONSUMER_RETOUCH_UNEXPECTED_BEHAVIOR`、`REAL_CONSUMER_TAURI_CONFIG_VERIFY_BROKEN`、`PROTOCOL_SYNC_DRIFT` |
| **G11** | 正常链像素保持与默认释放 | 正常有效模型链路：覆盖率（`IoU >= 0.999`、`max_byte_diff <= 1`）、概率图（`max <= 1e-4`、`mean <= 1e-5`）、`render_view`/`export_frame` 像素（`max_pixel_diff === 0`）保持与基线参考一致，不同输入摘要互异；默认未设 `CLEARROLL_AI_KEEP_SEGMENTER=1` 时 GPU 推理后立即释放（`session_unloaded_after_call=true, loaded=false, release_ms > 0`）且保留上次执行溯源；显式设 `CLEARROLL_AI_KEEP_SEGMENTER=1` 时仍支持驻留与 `ai_unload` 释放 | `NORMAL_CHAIN_PIXEL_DRIFT`、`NORMAL_CHAIN_COVERAGE_DRIFT`、`NORMAL_CHAIN_PROB_DRIFT`、`NORMAL_CHAIN_STALE_ACROSS_INPUTS`、`DEFAULT_RELEASE_REGRESSED`、`DEFAULT_RELEASE_ERASED_PROVENANCE`、`OPT_IN_RESIDENT_OR_UNLOAD_BROKEN` |
| **G12** | 隔离与隐私门 | 隔离目录、纯合成输入、零用户数据/联网/系统修改、`scanPrivacyLeaks()` 零命中 | `ISOLATION_VIOLATION`、`PRIVACY_LEAK` |

---

## 3. 预登记可执行探针矩阵（`probes.mjs`）

| 探针 ID | 覆盖目标 |
| --- | --- |
| `P01_normal_chain_and_default_release` | 正常链像素/覆盖率保持、默认 GPU 释放、释放后实际模型/后端/设备序号可读、不同输入互异 |
| `P02_opt_in_resident_and_explicit_unload` | `CLEARROLL_AI_KEEP_SEGMENTER=1` 驻留与显式 `ai_unload` |
| `P03_fault_362_missing_model_pv1_and_pv2` | `#362` 缺失模型：PV1 `mask_preview` `engine_error`、PV2 颜色/椭圆回退诚实披露、不污染两类缓存 |
| `P04_fault_362_corrupt_model_pv1_and_pv2` | `#362` 损坏 ONNX：PV1 `engine_error`、PV2 诚实回退、无崩溃、不污染两类缓存 |
| `P05_fault_362_invalid_config_65535` | `#362` `device_id=65535`、`-2`、未知 `ep_preference`、非法 `idle_timeout_secs` 均返回 `bad_request` 且原状态不变 |
| `P06_auto_and_explicit_ep_cpu_fallback` | `auto` 与显式 `dml` 在 GPU 失败后自动回退 CPU（`real_inference=true, actual_device_id=null, fallback_kind="ep_cpu"`）vs 显式 `cpu` 非回退 |
| `P07_heuristic_and_ellipse_fallbacks` | 经典色彩蒙版、退化输入中心椭圆、神经后处理中心椭圆、其他回退与偏心图反椭圆数学检测 |
| `P08_cache_provenance_legacy_and_fresh` | 旧 `.crsp`（允许直接 miss 重算或诚实未知命中，禁伪造 `DirectML`）、新缓存跨 EP 保留原来源、损坏 `.crsp` miss 重算、`g_mask_cache` 命中溯源与切换失效 |
| `P09_recovery_after_faults_and_same_path_fix` | 缺模型/坏模型/同路径修复/`65535` 拒错后的完整恢复 |
| `P10_model_and_ep_switching_roundtrip` | 模型切换往返（清会话与两类内存缓存）与 EP 切换往返（`DirectML → CPU → DirectML`） |
| `P11_cancel_no_pollution_rpc_and_process` | RPC `cancel` 与进程终止取消不污染两类缓存与状态、零孤儿 `.tmp`/进程、后续请求恢复 |
| `P12_legacy_client_compatibility` | 旧版请求与旧版响应结构/载荷长度兼容、增量字段安全、无模型包启动 |
| `P13_real_consumers_consistency` | `mask_preview`、`render_view`（PV2/PV1）、`opticalDodgeBurn`、`export_frame`、`prepare_linear_view`、`retouch_sync`、Tauri/Settings 消费端与协议同步 |

---

## 4. 主裁决与运行命令

主裁判 `evaluateFallbackAcceptance(bundle, fieldMap)` 输出三值裁决：`accept_candidate`、`reject_candidate`、`incomplete_or_invalid_evidence`。

```powershell
# 第一轮离线自证（零编译、零设备、输出写入 .local-oracle/）
node --test scripts/inference-study/isnet/fallback/oracle/oracle.test.mjs
node scripts/inference-study/isnet/fallback/oracle/run_oracle.mjs --self-check

# 第二轮候选复验（按需传入只读字段映射）
node scripts/inference-study/isnet/fallback/oracle/run_oracle.mjs --bundle .local-oracle/candidate-bundle.json
```
