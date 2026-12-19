# CR-65F-DML-AB-80D7 · 同版生产宿主 ISNet DirectML 驻留生命周期 A/B 独立预登记与验收判据

- **任务编号**：`CR-65F-DML-AB-80D7`
- **研究基线**：`d109058bbf72c97c4bca133df71a0d79977114a3`（[#359](https://github.com/Markhhyu/ClearRoll/pull/359) 合入点，目标研究分支 `research/imaging-next`）
- **角色与阶段**：独立验收者（Oracle）实现前预登记，独写 `scripts/inference-study/isnet/lifecycle/oracle/`
- **适用边界**：
  - 本轮**只判断是否值得进入下一步研究 C**，**严禁启动 C 或 7A**，不改产品代码、默认值、系统环境或执行策略。
  - 本文在任何实现落地与硬件采集之前冻结全部判据、容差、统计口径、停批线、开销门槛与 Go/No-Go 决策规则；后续适配具体采集产物仅允许新增只读字段映射适配器，**禁止**回改或放宽本文任一阈值与硬失败条件。
  - 所有判据在 [verifier.mjs](verifier.mjs) 上以纯 Node.js 标准库实现，并由 [oracle.test.mjs](oracle.test.mjs) 在零编译、零 GPU、零模型加载条件下用可执行合成正反例证明判别力。

---

## 1. 单变量 A/B 契约、生产宿主锁定与真实 Idle 保护

本轮研究对象为**同一份未修改的生产宿主二进制（`clearroll-host.exe`）**执行 ISNet FP32 主体分割（DirectML）的会话生命周期对照，参考基线源码 [segmentation_model.cpp](../../../../../engine/host/segmentation_model.cpp)、[ai_runtime.cpp](../../../../../engine/host/ai/ai_runtime.cpp)、[ort_session.cpp](../../../../../engine/host/ai/ort_session.cpp)、[mask_handlers.cpp](../../../../../engine/host/mask_handlers.cpp)、[subject_mask.cpp](../../../../../engine/host/subject_mask.cpp)、[main.cpp](../../../../../engine/host/main.cpp)、[rpc_router.cpp](../../../../../engine/host/rpc_router.cpp) 及前序 [#357](../../../../../docs/imaging-next/CPU-STATE.md)、[#359](../../../../../docs/imaging-next/ISNET-DML.md)、[6.5B RAW-REOPEN](../../../../../docs/imaging-next/RAW-REOPEN.md)。

### 1.1 唯一主要变量（A vs B）

| 维度 | Arm A（生产默认释放） | Arm B（仅子进程驻留） | 违规拒绝码 |
| --- | --- | --- | --- |
| 宿主与资源二进制 | 同版 `clearroll-host.exe`、同资源摘要、同模型与 DLL | 与 A **逐字节完全一致** | `HOST_BINARY_OR_RESOURCE_MISMATCH` |
| `CLEARROLL_AI_KEEP_SEGMENTER` | **未设置**（或明确不等于 `"1"`）；每次 DML 推理后在 `segmentation_model.cpp` 立即调用 `unload_task("subject-segmentation")` | **仅子进程环境变量**精确设为 `"1"`（`std::strcmp(env, "1") == 0`）；严禁写入父进程或系统环境 | `KEEP_SEGMENTER_LEAKED_TO_A` / `KEEP_SEGMENTER_MISSING_IN_B` / `KEEP_SEGMENTER_GLOBAL_ENV_POLLUTION` |
| 真实 Idle 策略（`保留真实idle`） | 保持真实 `AiRuntime::unload_idle()` 与有限正值 `idle_timeout_secs > 0`（默认 `90 s`） | 保持与 A 相同的真实 `unload_idle()` 与有限正值 `idle_timeout_secs > 0`；**严禁**将主 A/B 性能臂设为 `0`（永不驱逐）或绕过 `trim_if_idle()` | `IDLE_EVICTION_DISABLED` |
| 其余环境变量与 ORT 选项 | `CLEARROLL_ORT_OPT_LEVEL` 未设（`ORT_ENABLE_BASIC`），`inter_op = 1`，`DisableMemPattern` + `ORT_SEQUENTIAL`，`OMP_NUM_THREADS = 4`，`CLEARROLL_RETOUCH_CACHE_DIR` 未设 | 与 A **完全一致**，禁止任何额外环境变量漂移 | `ENV_DRIFT_BETWEEN_A_AND_B` |
| 下一步边界 | `launch_c === false`、`launch_7a === false` | 同左 | `UNAUTHORIZED_STEP_LAUNCH` |

### 1.2 锁定运行库、模型与同设备归属（`同设备归属`）

沿用 `#359` 硬件/依赖锁定要求并补齐同进程宿主校验：

1. **运行库锁定**：`onnxruntime.dll` 1.24.4（`ORT_API_VERSION === 24`，SHA-256 `e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40`）与 `DirectML.dll` 1.15.4（SHA-256 `9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1`），同目录、非系统路径、模块表实查（`module_table_verified === true`）。
2. **模型锁定**：仅使用本机基线锁定离线 FP32 `isnet-general-use.onnx`（`178,648,008` 字节，实测 SHA-256 匹配基线 LFS OID），离线禁网（`network_fetch_blocked === true`）。
3. **同设备归属**：
   - 宿主 `hello` 必须确认 `backend.api === "vulkan"`、`render_core === "native-vulkan"`、`available === true`。
   - DirectML DXGI 适配器必须非软件/非 WARP（拒绝 `is_software === true`、`0x1414:0x008c`、`Microsoft Basic Render Driver`/`WARP`），满足预期独显类型。
   - **三方 LUID 全等**：`dml_adapter_luid === vulkan_device_luid === expected_adapter_luid`，且同对中 Arm A 与 Arm B 的 `dml_adapter_luid` 必须完全一致（`ARM_AB_LUID_MISMATCH` / `VULKAN_DML_LUID_MISMATCH` / `WRONG_ADAPTER_LUID` / `SOFTWARE_WARP_ADAPTER`）。
   - **零静默回退**：所有性能臂逐次调用必须为 `provider === "DirectML"`、`fallback_occurred === false`，stderr 不得出现 `"retrying on CPU"` / `"falling back"`。
   - **同进程计数口径诚实声明**：同宿主内 OS 进程级 GPU 引擎与专用显存计数同时包含 Vulkan 与 DirectML，不得将整进程 GPU 计数直接等同于纯 DML 内核计时（须结合 §7 分阶段基准 `S1` 隔离，若误宣称进程计数等同纯 DML 计时则拒收 `CONFLATED_HOST_GPU_COUNTER`）。

---

## 2. 6.5B RAW 停批保护与同宿主多匿名输入真实 Run

### 2.1 每进程最多一 RAW（6.5B 硬红线）

遵守 [RAW-REOPEN.md](../../../../../docs/imaging-next/RAW-REOPEN.md)（同宿主二次打开 RAW 曾复现 `0xC0000374` 堆损坏）：

- **任意宿主进程中 `raw_open_count <= 1`**。一旦观测到 `raw_open_count > 1`，无论是否崩溃，**立即硬失败并停批**（`RAW_REOPEN_VIOLATION_65B`）。
- 单 RAW 进程仅负责单幅实拍首张/同图工作流与离线质量/单次宿主对照，不得在同一宿主中二次打开 RAW。

### 2.2 同宿主连续多匿名输入真实 Run 与分层核对（`分别核对会话与缓存`）

多张连续生命周期（`N ∈ {2, 4, 8}`）必须在**同一宿主进程（同 `host_pid`、`host_restart_count === 0`）**上使用**多个不同匿名非 RAW 输入**（`raw_open_count <= 1`，`distinct_input_count >= 2`）执行真实推理，并将以下四层机制**分开核对、禁止混淆**：

| 核对层 | Arm A（默认释放）冻结预期 | Arm B（`CLEARROLL_AI_KEEP_SEGMENTER=1`）冻结预期 | 违规码 |
| --- | --- | --- | --- |
| **1. ORT 会话驻留（`AiRuntime`）** | `session_create_count === N`；每次调用后 `session_unloaded_after_call === true`、`ai_status_loaded_after_call === false`、`release_ms > 0` | 活跃期内 `session_create_count === 1`、`session_reuse_count === N - 1`；第 `1..N` 次后 `session_unloaded_after_call === false`、`ai_status_loaded_after_call === true`；第 `2..N` 次 `prepare_ms` 须明显低于第 1 次冷建（`warm_prepare_ms <= max(50 ms, 0.10 * cold_prepare_ms)`） | `A_DEFAULT_RELEASE_NOT_OBSERVED` / `B_RESIDENT_SESSION_NOT_REUSED` / `B_WARM_PREPARE_NOT_REDUCED` |
| **2. 磁盘预测缓存（`subjects-v1`）** | `retouch_cache_dir_set === false`、`prediction_cache_hits === 0`、无 `"subject prediction cache hit"` 日志 | 同左 | `UNISOLATED_CACHE_ENV` / `PREDICTION_CACHE_HIT` |
| **3. 宿主内存蒙版缓存（`g_mask_cache`）** | `mask_cache_hits === 0`；逐次调用均须产生真实 `OrtApi::Run`（`ort_run_delta === 1`，总计 `N`）与对应 `subject provider=DirectML` 日志（`provider_log_count === N`） | 同左；严禁以 `g_mask_cache` 命中冒充常驻会话加速 | `MASK_CACHE_HIT` / `ORT_RUN_COUNT_MISMATCH` / `HOST_MASK_CACHE_HIT_DETECTED` |
| **4. 宿主底图/Vulkan 缓存与输出缓冲复用** | 每次不同输入对应不同输出哈希；Vulkan 渲染计时项须确认 `print_cached === false` | 允许 `persistent_output_` 复用，但必须伴随 `ort_run_delta === 1` 且不同输入产生互异输出哈希 | `STALE_OUTPUT_ACROSS_DISTINCT_INPUTS` / `VULKAN_CACHE_CONFOUND` |

---

## 3. 画质等价与防陈旧判据（`概率/翻转/mask/SDF/边缘/陈旧`）

### 3.1 五阶段相对 CPU 参考等价性（沿用 `#359` 冻结容差）

令工作蒙版短边 $S = \min(m_w, m_h)$（ClearRoll 固定长边 $\le 384$）。Arm A 与 Arm B 在合成层（`standard_synthetic`）与复杂边缘/发丝/离线匿名实拍全链（`complex_or_real`）上，均须逐张通过全部 5 阶段容差且零硬失败（不以多张均值掩盖单张失败）：

| 阶段 | 指标 | 合成标准几何 | 复杂边缘 / 发丝 / 离线实拍全链 | 硬失败 |
| --- | --- | ---: | ---: | --- |
| 1. 概率图（`1024²`） | `prob_max` / `p99` / `mean` | `5e-4` / `5e-5` / `1e-5` | `2e-3` / `2e-4` / `5e-5` | 非有限或越界 `[0, 1]` |
| 2. 阈值翻转（`0.5`） | `prob_flip_rate` / `pre_morph_flip_rate` | `1e-5` / `1e-4` | `5e-4` / `1e-3` | 任意高置信翻转（`\|prob_ref - 0.5\| > 0.05`） |
| 3. 二值蒙版 | `mask_iou`（常规 `>=2%` / 小主体 `<2%`） | `>=0.998` / `>=0.990` | `>=0.995` / `>=0.985` | 椭圆回退分歧、主外次主体（`>=20%`）数量分歧 |
| | `area_rel_diff`（常规 / 小主体） | `<=0.002` / `<=0.010` | `<=0.005` / `<=0.015` | — |
| 4. 归一化 SDF（`1/S`） | `sdf_max` / `p99` / `mean`（工作像素） | `1.5` / `0.5` / `0.05` | `2.5` / `1.0` / `0.15` | 非有限值 |
| | `sdf_sign_flip_rate` | `<=5e-4` | `<=2e-3` | — |
| 5. 边缘与发丝带 | `band_prob_max` / `p95` / `mean` | `1e-3` / `2e-4` / `5e-5` | `5e-3` / `1e-3` / `3e-4` | 远场 `\|sdf_ref\| > 6/S` 任意 1 像素蒙版翻转，或置信区（`<=0.02` / `>=0.98`）`\|Δprob\| > 0.02` |
| | `band_flip_rate` / `boundary_iou` / `boundary_sdf_p95` | `<=0.005` / `>=0.980` / `<=1.0/S` | `<=0.015` / `>=0.960` / `<=1.5/S` | — |

### 3.2 同后端 B 对 A 驻留漂移与跨输入防陈旧（`陈旧`）

在同 GPU、同 DirectML 后端上，Arm B 复用驻留会话与 `persistent_output_` 的输出对比 Arm A 每次冷建释放的输出，须额外通过更严的**同后端驻留一致性**与**跨输入防串味**检查：

1. **同后端 B vs A 容差**：`prob_max_abs_diff <= 1.0e-4`、`prob_mean_abs_diff <= 1.0e-5`、`prob_flip_rate <= 1.0e-5`、`confident_pixel_flips === 0`、`mask_iou >= 0.999`、`sdf_max_abs_diff <= 0.5 / S`、`far_field_mask_flips === 0`、`fallback_ellipse` 与次主体数一致（超限拒收 `RESIDENT_VS_RELEASE_DRIFT`）。
2. **跨输入顺序无关与零残留（`Y -> X` vs 冷启 `X`）**：
   - 不同输入 `X != Y` 必须产出互异的 `prob_sha256`、`mask_sha256` 与 `sdf_sha256`（`STALE_OUTPUT_ACROSS_DISTINCT_INPUTS`）。
   - 在 Arm B 连续执行 `Y -> X` 时，针对 `X` 的输出与 Arm A 独立冷启 `X` 相比必须满足同后端 B vs A 容差；同时核查 `Y` 前景与 `X` 远场背景交集内的残留翻转与概率串味（`|prob_B(X) - prob_A(X)| > 1.0e-3` 或任意蒙版翻转 → 拒收 `CROSS_INPUT_STATE_BLEED`）。

---

## 4. `#359` 配对分层、开销不拖时、`#357` 未知分列、短臂外采、长尾与含等待总账

### 4.1 配对抽样、分层与双周期自举（`按#359冻结配对抽样分层`）

- **配对顺序**：`AB`（A→B）与 `BA`（B→A）严格配平（沿用 `#359` 的 `ABBABAAB` 块结构；确认性合成层至少 **8 对**即 4 `AB` + 4 `BA`，探索/实拍单幅层至少 4 对即 2 `AB` + 2 `BA`）。每对内两臂使用完全相同的输入序列，奇数对正序、偶数对反序。
- **统计单元**：以完整配对为唯一独立单元，严禁把进程内单帧或重复调用并作独立样本，严禁相加分位数，严禁剔除慢态或看结果加批。
- **分位数与重采样**：P50 为标准中位数；P95 严格采用最近秩 `index = ceil(0.95 * N)`（1-based）；按 `AB` / `BA` 两层对完整配对有放回重抽 **10,000 次**，同时复算主种子 **`650807`** 与验收独立种子 **`65087`** 的线性插值 `[2.5%, 97.5%]` 95% 区间。

### 4.2 `#357` 未知分列与短臂单独外采（`#357未知分列，短臂单独外采`）

1. **严格复用 `#357` 冻结三分分类器**（`normal` / `abnormal` / `uncertain`；精确有理数 `3/4` 有效占比与 `1/5` 离群上限、至少 5 点与 2000 ms 跨度、3 点中值去尖峰）。
2. **`unknown` / `uncertain` 严禁混入 `normal`**：配对必须按 `(A_in_load_state, B_in_load_state)` 分层报告，分为：
   - `in_load_normal`（两臂负载内均为 `normal`）
   - `in_load_abnormal`（两臂负载内均为 `abnormal`，单列不得冒充正常档）
   - `mixed`（两臂处于不同有效档位如 `normal/abnormal`，拦截混杂 `REGIME_357_MIXED_PAIR`）
   - `bracketed_short_arm`（至少一臂因窗口 `< 2000 ms` 或 `< 5` 点导致负载内为 `uncertain`，且由**非重叠外部前后括号采样** `external_bracket_state_357` 双向证实 `normal`、零外部干扰且括号间隔 `<= 5000 ms`）
   - `unknown`（负载内 `uncertain` 且缺少有效外部括号确认，**强制单列**，禁止并入 `normal` 或作为确认性提速依据）。
3. **短臂外采边界**：外部状态采样必须与受测臂完全**零时间重叠**（`external_sampling_overlap_ms === 0`），且不得覆写负载内 `in_load_state_357` 字段（覆写或重叠均拒绝：`SHORT_ARM_EXTERNAL_OVERLAP` / `STATE_357_UNKNOWN_COERCED`）。若前/后外部括号状态不一致（如前 `normal` 后 `abnormal`），该对降级为 `mixed_external_bracket`，不进入 `bracketed_short_arm`。

### 4.3 测开销不拖时（`测开销不拖时`）

未插桩 A/B 计时臂必须通过独立的**观测开销对照**（同工作负载对比“干净无观测”与“带遥测观测”，至少 4 对或配平 AB/BA）：

| 检查项 | 冻结上限 | 失败码 |
| --- | --- | --- |
| 计时路径内禁重型插桩 | `ort_profiling_enabled === false`、`sync_subprocess_in_rpc === false`、`disk_dump_in_rpc === false` | `HEAVY_INSTRUMENTATION_IN_TIMED_PATH` |
| 遥测采样间隔与 CPU 占比 | `telemetry_poll_interval_ms >= 100`；遥测 CPU 占整机 `<= 2.0%` 且占受测臂 CPU `<= 5.0%` | `TELEMETRY_POLLING_TOO_AGGRESSIVE` |
| 中位观测开销（Observed vs Clean） | 相对增量 `<= +3.0%` **或** 绝对增量 `<= +15.0 ms`；基线 `>= 500 ms` 时相对硬顶 `<= +5.0%` | `MEASUREMENT_OVERHEAD_EXCEEDED` |
| P95 观测开销 | 相对增量 `<= +5.0%` **或** 绝对增量 `<= +30.0 ms` | `MEASUREMENT_OVERHEAD_P95_EXCEEDED` |
| A/B 差异化开销对称性 | `\|overhead_B_pct - overhead_A_pct\| <= 2.0%` **或** `\|overhead_B_ms - overhead_A_ms\| <= 10.0 ms` | `ASYMMETRIC_MEASUREMENT_OVERHEAD` |
| 诊断臂隔离 | 节点 profiling、故障注入、内存压力扫描必须标 `diagnostic_only === true` 且禁止混入主计时 | `DIAGNOSTIC_MIXED_INTO_TIMING` |

### 4.4 首张 / 2 / 4 / 8 水平、盈亏平衡、绝对长尾与含等待总账

1. **含等待总账（`含等待总账`）**：每臂必须同时交付活跃 RPC 耗时与完整对账单 `total_ledger`：
   - 组成项：`host_startup_and_open_ms`、`subject_source_prep_ms`、`cold_session_create_ms`、`active_inference_sum_ms`、`immediate_release_sum_ms`、`vulkan_interleaved_ms`、`deferred_idle_or_teardown_wait_ms`、`post_exit_reclaim_wait_ms`，以及进程间固定 `inter_arm_cooldown_wait_ms` 与批级 `external_bracket_sampling_ms`。
   - 对账不变式：
     - `inner_component_sum_ms <= process_outer_ms + 1.0`（否则 `LEDGER_COMPONENTS_EXCEED_OUTER`）；
     - `unaccounted_overhead_ms = process_outer_ms - inner_component_sum_ms >= -1.0` 且 `<= max(500 ms, 0.15 * process_outer_ms)`（否则 `LEDGER_UNACCOUNTED_WAIT_EXCESSIVE`）；
     - `total_with_waits_ms = process_outer_ms + post_exit_reclaim_wait_ms`。
   - **防隐藏等待反转**：若活跃 RPC 看似显著加速而 `total_with_waits_ms` 未改善或恶化（例如释放延迟全部转嫁至退出/回收等待），判定 `INNER_GAIN_MASKED_BY_TOTAL_WAIT`。
2. **独立对 AB/BA 绝对长尾（`绝对长尾`）**：
   - 对每个水平 `k ∈ {1, 2, 4, 8}` 分别按 `AB` 与 `BA` 分层报告：中位差（ms / %）、双周期 95% 区间、**P95 绝对差（ms）与相对差（%）**、**Max 绝对差（ms）**、以及 DML 长停顿计数（沿用 `#359`：`run_ms >= max(2.0 * ref_warm_med, 250 ms)`）。
   - 长尾保护线：
     - 首张 `k = 1`：B 对 A 绝对 P95 增量 `<= +50.0 ms`，且 `AB` / `BA` 两层均不得突破 `+50.0 ms`；
     - 多张 `k ∈ {2, 4, 8}` 宣称收益时：P95 相对变化 95% 区间上界 `<= 0%`、绝对 P95 差 `<= 0 ms`、`AB` 与 `BA` 两层 P95 绝对差均 `<= 0 ms`，且 B 的热调用绝对最大值不得超过 A 的热调用中位数（`ABS_TAIL_SPIKE_IN_B` / `ORDER_STRATUM_ABS_TAIL_REGRESSION`）。
3. **首张 / 2 / 4 / 8 与盈亏平衡（`首张/2/4/8与盈亏`）**：
   - **实证离散盈亏点 `k_break_even_empirical`**：集合 `{1, 2, 4, 8}` 中最小满足“配对中位 `diff_ms < 0`、`AB` 与 `BA` 层中位均 `< 0`、双周期 95% 区间上界 `< 0`”的 `k`（若均不满足则为 `null`）；同时分别对活跃 RPC 与 `total_with_waits_ms` 报告。
   - **解析盈亏模型 `k_break_even_model`**（仅作一致性复核，不替代实测）：记 A 单张边际总成本为 $m_A$、B 一次冷建与延迟回收净固定成本为 $F_B$、B 热调用边际成本为 $w_B$；仅当 $m_A > w_B$ 时 $k^* = F_B / (m_A - w_B)$，否则 $k^* = \infty$。
   - **TTL 适用前提**：盈亏仅在连续分割间隔小于真实 `idle_timeout_secs`（默认 90 s）时成立；间隔超过 `idle_timeout_secs` 后会话被真实 idle 回收，退回 `k = 1` 冷建成本，不得把连续突发收益外推至长间隔零星编辑。

---

## 5. 生命周期状态机矩阵（`冷热回收重建切换取消失败`）

以下 6 项必须全部独立实测并逐项通过，缺项记为未验证且阻止进入下一步 C：

| 项 | 场景与宿主真实机制 | 必须满足的通过条件 | 失败码 |
| --- | --- | --- | --- |
| **1. 冷/热** | Arm B 同宿主连续调用 `1..N` | 第 1 次冷建（`session_create_count: 0→1`），第 `2..N` 次命中常驻会话（`session_create_count` 不增、`ort_run_delta === 1`、`warm_prepare_ms` 显著下降）；Arm A 每次重建 | `LIFECYCLE_COLD_WARM_FAILED` |
| **2. 真实 Idle 回收与显式卸载** | Arm B 在有限正值 `idle_timeout_secs > 0` 下静置 `T_idle + grace`（`grace <= 5 s`）；注意 [rpc_router.cpp](../../../../../engine/host/rpc_router.cpp) 中 `ai_runtime_status` 走交互队列，**静置期间严禁高频（`< 1 s`）轮询 RPC** 以免阻止 `worker()` 的 1 s 空闲唤醒 `unload_idle()`；另测显式 `ai_unload` | 静置超期后自动触发 `unload_idle()`，日志含 `"idle AI unload"`，`loaded === false`，专用显存相对 `S1` 残余 `<= +128 MiB`；超时前未发生无压力过早驱逐；显式 `ai_unload` 返回 `unloaded === 1` 且显存回落 `<= +128 MiB` | `IDLE_EVICTION_FAILED` / `IDLE_VRAM_NOT_RECLAIMED` / `PREMATURE_IDLE_EVICTION` / `IDLE_POLLING_SUPPRESSED_EVICTION` / `EXPLICIT_UNLOAD_FAILED` |
| **3. 回收后重建** | 紧接真实 idle 驱逐或显式 `ai_unload` 后再次调用分割 | 透明重建 DirectML 会话（`provider === "DirectML"`、无静默 CPU 回退、`ort_run_delta === 1`），在 Arm B 中重新驻留（`loaded === true`），输出通过画质与防陈旧检查 | `POST_IDLE_REBUILD_FAILED` / `POST_IDLE_REBUILD_SILENT_CPU_FALLBACK` |
| **4. 模型/EP 切换** | 通过 `configure_ai_runtime`（`dml → cpu → dml`）或 `set_segmentation_model`/`configure_ai_models` 切换与还原 | 切换时立即释放旧会话、清空 `g_mask_cache`、显存回落 `<= +128 MiB`、严禁返回切换前陈旧蒙版；切回 DML 后输出与参考一致 | `SWITCH_SESSION_NOT_RESET` / `SWITCH_STALE_MASK_SERVED` / `SWITCH_VRAM_LEAK` / `SWITCH_ROUNDTRIP_FAILED` |
| **5. 取消（RPC 与进程）** | 宿主 `cancel` RPC（带 `progress_id`）及进程超时/终止取消 | 终止/响应 `<= 5000 ms`、`orphan_processes === 0`、`corrupt_cache_files === 0`、无死锁或会话投毒；同宿主（RPC 取消）及新宿主（进程取消）后续合法请求均成功并通过哈希校验 | `CANCEL_TIMEOUT` / `ORPHAN_PROCESS_LEAK` / `CORRUPT_CACHE_ON_CANCEL` / `POST_CANCEL_SESSION_POISONED` |
| **6. 失败与恢复** | 缺/损模型、非法 `device_id=65535`（严格拒绝与允许回退）、异常输入、缺失 `DirectML.dll` | 显式返回错误（严禁吞错假通过）、无崩溃/堆损坏、无半开会话与显存泄漏；恢复合法配置与输入后 DML/参考会话恢复正常输出 | `ERROR_SWALLOWED_AS_SUCCESS` / `FAILURE_PROCESS_CRASH` / `FAILURE_LEFT_POISONED_SESSION` |

---

## 6. 多轮显存分阶段峰值、漂移与预算（`多轮显存分阶段峰值漂移预算`）

为彻底消除 `#359` 中“打开后至蒙版 RPC 后区间混入 Vulkan 主体底图显存”的归因混杂，所有显存测量必须对齐至以下 7 个分阶段测点：

- **`S0_post_open`**：宿主打开图像后、主体底图与 AI 会话前；
- **`S1_post_source_pre_session`**（**必选基准点**）：Vulkan 生成 1024 sRGB 主体底图并执行 `trim_idle_memory` 之后、创建 ONNX/DirectML 会话之前；缺少 `S1` 直接拒收（`MISSING_POST_SOURCE_VRAM_BASELINE`）；
- **`S2_post_first_infer`**：第 1 次分割完成（B 处于常驻态）；
- **`S3_per_call_k`（`k = 2..N`）**：对齐逐次 Run 边界的专用显存与宿主工作集序列（补齐 `#359` 缺口）；
- **`S4_vulkan_full_and_export`**：同进程 Vulkan 全分辨率预览与全分辨率导出期间的峰值专用显存、共享 GPU 内存与宿主工作集；
- **`S5_post_unload_or_idle`**：卸载/真实 idle 驱逐后显存，**严格相对 `S1` 计算残余**；
- **`S6_multi_round`（至少 `R >= 3` 轮 `建会话→推理→idle/卸载` 循环）**：逐轮记录 `S2` 驻留峰与 `S5` 回收后残余，检验是否棘轮爬升。

| 内存与显存预算项 | 冻结上限 | 失败码 |
| --- | --- | --- |
| 宿主峰值工作集 `peak_working_set_mib` | `<= 6144 MiB`（6 GiB） | `HOST_WS_BUDGET_EXCEEDED` |
| 同进程合计专用显存峰值 `peak_dedicated_vram_mib` | `<= 6144 MiB` 且 `<= 85% × adapter_dedicated_vram_mib` 且最低空闲显存 `>= 1024 MiB` | `COMBINED_VRAM_HARD_BUDGET_EXCEEDED` / `VRAM_HEADROOM_EXCEEDED` |
| ISNet FP32 常驻显存增量（`S2 - S1`） | `<= 2048 MiB`（单独报告实测值） | `DML_RESIDENT_FOOTPRINT_EXCESSIVE` |
| 共享 GPU 内存溢出压力（B 相对 A） | 峰值 `<= 2048 MiB`；若 `shared_delta_b_minus_a_mib > 512 MiB` 且伴随 Vulkan 时延退化则判压迫溢出 | `SHARED_GPU_SPILL_PRESSURE` |
| 连续热调用漂移（`S3[N] - S3[3]`，`N >= 4`） | 专用显存 `<= +64 MiB`，工作集 `<= +64 MiB` | `WARM_VRAM_LEAK` / `WARM_WS_LEAK` |
| 卸载 / Idle 回收残余（`S5 - S1`） | `<= +128 MiB` | `UNLOAD_VRAM_NOT_RECLAIMED` |
| 多轮循环棘轮漂移（`R >= 3`，第 `R` 轮减第 1 轮） | 回收残余漂移 `<= +64 MiB`、驻留峰漂移 `<= +64 MiB`、工作集漂移 `<= +64 MiB` | `MULTI_ROUND_VRAM_RATCHET_LEAK` / `MULTI_ROUND_PEAK_DRIFT` / `MULTI_ROUND_WS_RATCHET_LEAK` |

---

## 7. 同进程 Vulkan 全分辨率预览与导出干扰（`同进程Vulkan全分辨率预览导出干扰/重叠或串行和尾延迟`）

1. **执行形态显式区分（严禁冒充重叠）**：
   - `execution_mode === "overlap"`：必须以 `#359` 分段线性最小交集算法计算 `overlap_floor_ms` 并证明 **`overlap_floor_ms > 0`**（否则拒收 `CLAIMED_OVERLAP_ZERO_FLOOR`）；同时说明是否跨进程或宿主独立导出管线实现。
   - `execution_mode === "serial_interleaved"`：同宿主 `g.gpu_mutex` 串行交替（如 DML 驻留 → 全分辨率 `render_view`（`print_cached === false`）→ 全分辨率 `export_frame`/`export_image` → DML 推理，循环 `>= 3` 轮），必须确认 Vulkan 执行期间 Arm B 仍保持 `ai_loaded_during_vulkan === true`（Arm A 为 `false`），且不得宣称内核级并发重叠。
2. **双工作负载必测**：必须分别测得并报告**全分辨率预览（`full_preview`）**与**全分辨率导出（`full_export`）**（均须确认 `full_resolution === true`、预览 `print_cached === false`）。
3. **确定性与零丢失**：`vk_device_lost === false`、`dml_device_removed === false`、`vk_oom === false`；同配方下 Arm B 与 Arm A 的预览及导出像素必须**逐位一致**（`max_pixel_diff === 0`、SHA-256 与 ICC 一致，`VULKAN_PIXEL_DIVERGENCE`）。
4. **中位与尾延迟保护线（B 相对 A，预览与导出各自独立校验）**：
   - **中位耗时**：相对增量 `<= +10.0%` **或** 绝对增量 `<= +30.0 ms`，且硬顶 `<= +15.0%`（否则 `VULKAN_SAME_PROC_MEDIAN_REGRESSION`）。
   - **P95 尾延迟**：相对增量 `<= +15.0%` **或** 绝对增量 `<= +50.0 ms`，且硬顶 `<= +25.0%`（否则 `VULKAN_SAME_PROC_P95_REGRESSION`）。
   - **Max 最坏尖峰**：相对增量 `<= +30.0%` **或** 绝对增量 `<= +150.0 ms`，且硬顶 `<= +50.0%`（否则 `VULKAN_SAME_PROC_TAIL_SPIKE`）。
   - **内存压力意外驱逐**：若 Arm B 驻留导致宿主在全分辨率预览/导出中触发 `memory_pressure()` 意外强制驱逐（`unexpected_pressure_eviction === true`），标记 `MEMORY_PRESSURE_EVICTION_DURING_VULKAN` 并直接不通过安全门。

---

## 8. `#359` 停批规则与隐私脱敏门控

### 8.1 停批硬线（`停批`）

- 进程超时 `> 240 s`、宿主工作集 `> 6144 MiB`、单层总墙钟 `> 3600 s`、`STOP` 文件触发、市电断开（`ac_power === false`）、外部 10 点约 0.5 s 滑窗非本进程 CPU 忙碌均值 `>= 40` 个百分点 → 立即停批（`STOP_BATCH_*`）。
- 仅外部干扰允许整层重开**最多 1 次**（`restart_count <= 1`），且必须完整保留原停批记录（`aborted_batch_retained === true`）；禁止凑数重试。
- 异常退出（含 `0xC0000374`）、设备丢失/OOM、`RAW_REOPEN_VIOLATION_65B`、隐私泄露、身份或摘要校验失败 → **立即硬停**，严禁以幸存样本报收益（`SURVIVOR_BIAS_REPORTING_FORBIDDEN`）。

### 8.2 隐私与脱敏门控

任何输入验收侧的 JSON 汇总须先通过 `scanPrivacyLeaks()`，拦截本机绝对/UNC/用户路径、主机名/MAC/代理端口、`AGENTS.local.md`、原始照片文件名/RAW 扩展名、EXIF/GPS/序列号/人名键、Base64/原始图像块、令牌/私钥/邮箱、未匿名指针字段以及原始像素/日志数组转储。

---

## 9. 是否值得进入下一步 C 的决策判据（`只判断是否值得下一步，不启动C或7A`）

主裁判函数 `evaluateWorthStepC(bundle)` 强制输出 `launch_c: false, launch_7a: false`，并按以下互斥分级作出确定性裁决：

1. **`worth_step_c_research`**（值得在研究线立项设计下一步 C，仍**不**自动启动 C 或 7A，须由维护者/主控另行授权）：
   同时满足全部 6 道硬门：
   - **G1 身份/隔离/开销/停批**：§1、§2.1、§4.3、§8 零失败；
   - **G2 会话/缓存真实性**：§2.2 零失败（A 真实卸载、B 真实复用、零缓存命中、逐次 `ort_run_delta === 1`）；
   - **G3 画质与防陈旧**：§3 全部合成与脱敏实拍零失败；
   - **G4 生命周期 6 项全过**：§5 冷/热、真实 idle 回收、回收后重建、模型/EP 切换、取消、失败恢复全部通过；
   - **G5 显存预算与同进程 Vulkan 安全**：§6 与 §7 零失败（含 `S1` 基准、85%/1 GiB 余量、零泄漏、预览与导出中位与尾延迟全部守线）；
   - **G6 多张净收益与长尾守护**：
     - 首张 `k = 1` 不回退（活跃 RPC 与 `total_with_waits_ms` 双种子 95% 区间上界 `<= +5.0%` 或 `<= +50 ms`，绝对 P95 差 `<= +50 ms`）；
     - **实证盈亏点 `k_break_even_empirical <= 2`**（至迟第 2 张起 B 在活跃 RPC 稳定胜出）；
     - 在 `k = 4` 与 `k = 8` 上，活跃 RPC **与** `total_with_waits_ms` 同时满足：双种子 95% 区间上界 `< -5.0%`、`AB` 与 `BA` 两层中位均 `< 0`、`k = 4` 绝对净节省 `>= 500 ms`、且绝对长尾（P95 / Max）无恶化；
     - `#357` 状态满足确认级：`k = 4`/`k = 8` 具备配平 `>= 8` 对 `in_load_normal`。
2. **`worth_step_c_conditional_short_arm`**（条件性支持评估 C，显式标注 `#357` 短臂外采限定）：
   - 上述 G1–G5 及 G6 全部性能/盈亏/长尾/总账门槛均通过，但**仅因** B 臂短于 2000 ms 导致 `in_load_state_357 === "uncertain"`，且已由零重叠外部前后括号采样证实 `bracketed_short_arm` 全程 `normal` 且零干扰。严禁将其表述为完整负载内 `#357` 确认。
3. **`not_worth_step_c`**（停止于此，保留生产默认释放 Arm A，不立项 C）：
   - 出现任一确凿否决条件：画质或防陈旧失败、生命周期 6 项任一失败、显存预算/余量越线或泄漏、同进程 Vulkan 预览/导出像素分歧或中位/尾延迟退化、首张明显回退、盈亏点未能落在 `k <= 4`、或 `k = 4`/`k = 8` 含等待总账未能跨过 `-5.0%` 与 `>= 500 ms` 收益线、或 AB/BA 方向冲突/长尾恶化。
4. **`inconclusive_or_invalid_batch`**（批次无效或证据不足，禁止输出任何 `worth_step_c_*`）：
   - 无确凿产品安全/收益否决前提下，存在停批干扰、隐私/身份/6.5B 违规、测开销超线、缺 `S1` 基准、配对不足或失衡、对账单不平、或 `#357` 处于未加外采括号的 `unknown` / `mixed` 状态。

---

## 10. 本阶段交付与离线自测

本阶段无设备令牌，仅在 `scripts/inference-study/isnet/lifecycle/oracle/` 冻结：
- [PREREGISTRATION.md](PREREGISTRATION.md)（本文档）
- [verifier.mjs](verifier.mjs)（全部判据、参考后处理、`#357` 精确三分分类器、`#359` 分段线性重叠下界与双周期分层自举、隐私扫描与是否值得 C 主裁判）
- [oracle.test.mjs](oracle.test.mjs)（`node --test` 可执行合成正反例套组，逐项证明正例放行、全部反例稳定拦截）。
