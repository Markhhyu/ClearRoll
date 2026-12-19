# CR-65F-DML-80D7 · ISNet DirectML 独立预登记与验收判据

- **任务编号**：`CR-65F-DML-80D7`
- **研究基线**：`9d6ba8c437b615e9f1e30c77d38b7aedbe2ae4c9`（目标研究分支 `research/imaging-next`）
- **角色与阶段**：独立验收者（Oracle）实现前预登记，独立写入 `scripts/inference-study/isnet/dml/oracle/`
- **适用边界**：本文档在实现代码落地与任何硬件实测前冻结所有判据、容差、统计口径、失败条件与隐私反例；后续适配具体采集产物时，仅允许新增只读字段映射适配器，**禁止**放宽或回改本文冻结的任一阈值与硬失败条件。
- **不依赖未定接口**：所有规则定义在验收侧自有的规范记录语义（Canonical Record Contract）上，由 [verifier.mjs](verifier.mjs) 与 [oracle.test.mjs](oracle.test.mjs) 在零编译、零 GPU、零模型加载条件下验证正反例分辨能力。

---

## 1. 研究对象与生产路径锁定

本轮面向 ClearRoll 产品原生主体分割（ISNet）在 Windows x64 上使用生产锁定运行库执行 DirectML 与 CPU 对照的完整验收，参考基线源码 [ort_session.cpp](../../../../../engine/host/ai/ort_session.cpp)、[segmentation_model.cpp](../../../../../engine/host/segmentation_model.cpp)、[subject_mask.cpp](../../../../../engine/host/subject_mask.cpp)、[setup-onnxruntime.ps1](../../../../../engine/setup-onnxruntime.ps1)，以及研究前序 [#325](../../../../../docs/imaging-next/TOOLCHAIN.md)、[#354](../../../../../docs/imaging-next/BOARD.md)、[#355](../../../../../docs/imaging-next/ISNET-CPU.md)、[#356](../../../../../docs/imaging-next/ISNET-DECAY.md)、[#357](../../../../../docs/imaging-next/CPU-STATE.md) 与 [工程 Traps](../../../../../docs/ENGINEERING-TRAPS.md)（重点：Trap 15、16、17、18、19、24、26、36）。

### 1.1 运行库与模型身份（硬门槛）

| 锁定项 | 冻结要求 |
| --- | --- |
| `onnxruntime.dll` 版本与 API | 版本 `1.24.4`，C API 版本 `24`（`ORT_API_VERSION == 24`） |
| `onnxruntime.dll` SHA-256 | `e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40` |
| `DirectML.dll` 版本与 SHA-256 | 版本 `1.15.4`，SHA-256 `9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1` |
| DLL 同目录与模块核验 | 两份 DLL 必须位于同一显式目录，严禁落入系统路径；每个受测进程须核验实际加载模块路径与 SHA-256 |
| ISNet 权重 | 仅使用仓库基线 `9d6ba8c4` 锁定的离线模型（默认 `isnet-general-use.onnx`，178,648,008 字节，实测文件 SHA-256 须与基线 LFS OID 逐字一致）；严禁联网下载 |
| 产品会话默认项 | `CLEARROLL_ORT_OPT_LEVEL` 未设置（解析为 `ORT_ENABLE_BASIC`），`inter_op = 1`；DirectML 强制 `DisableMemPattern` + `ORT_SEQUENTIAL` |

### 1.2 三条执行路径与两种驻留语义（禁止混淆）

1. **`auto`（产品默认）**：`ep_request = "auto"`，`allow_fallback = true`，默认 `device_id = 0`（须经适配器 LUID 核验与预期独显一致）。
2. **`dml`（严格 DirectML）**：`ep_request = "dml"`，`allow_fallback = false`（真实性、节点放置与无静默回退核验）；另设独立 `allow_fallback = true` 回退专项，不混入性能计时。
3. **`cpu`（产品 CPU 默认）**：`ep_request = "cpu"`，`allow_fallback = false`，保留产品默认线程解析（未设置 `CLEARROLL_ORT_THREADS`/`SPEKTRALAB_ORT_THREADS` 时取 `hardware_concurrency()`）。若另做 `#355` 固定 12 线程对照，必须单列为诊断臂，**禁止**以非默认 CPU 线程冒充产品默认。
4. **驻留模式显式区分**：
   - **产品单次卸载模式（`single-shot-unload`）**：对应 `segmentation_model.cpp` 默认行为（`CLEARROLL_AI_KEEP_SEGMENTER` 未设为 `1`），每次 DirectML 推理结束后立即 `unload_task` 释放显存给 Vulkan。
   - **持久会话热连续模式（`persistent-session`）**：单进程内保持会话不卸载，测量冷建 + 首张 + 第 `2..N` 次热连续调用成本。
   - 任何报告若混用两种驻留模式的数据，整批判为无效。

---

## 2. 适配器身份、节点放置与回退判据

### 2.1 适配器与防错卡（Anti-Wrong-Adapter）

每次 DirectML 会话必须回读实际 DXGI 适配器信息（`adapter_luid`、`vendor_id`、`device_id`、`adapter_name`、`adapter_class`、`dedicated_vram_mib`、`is_software`、`requested_device_id`）：

- **硬拒绝 1（软件光栅/WARP）**：`is_software === true`、或 `vendor_id === 0x1414 && device_id === 0x008c`、或名称匹配 `Microsoft Basic Render Driver` / `WARP` → 立即拒绝（`SOFTWARE_WARP_ADAPTER`）。
- **硬拒绝 2（错卡 / 核显冒充独显）**：`actual_adapter_luid !== expected_adapter_luid`（或预期为 `discrete` 而实际为 `integrated`）→ 立即拒绝（`WRONG_ADAPTER_LUID`）。
- **硬拒绝 3（与 Vulkan 跨卡）**：在 Vulkan 串行竞争测试中，DirectML 的 `adapter_luid` 必须与 Vulkan 物理设备 `vk_device_luid` 完全一致，否则拒绝（`VULKAN_DML_LUID_MISMATCH`）。

### 2.2 节点放置与 GPU 真实执行（防“会话名义 DirectML、算子落 CPU”）

会话级 `provider === "DirectML"` 仅为必要条件，**不足以证明算子在 GPU 执行**。每个 DML 臂必须提供 ORT 节点放置摘要（来自会话图分区或 ORT profiling 节点统计）：

- `total_nodes > 0`、`dml_nodes > 0`。
- **全图 DML 放置率**：`dml_nodes / total_nodes >= 0.80`（低于 80% 视为异常分区/部分静默卸载，`LOW_DML_NODE_PLACEMENT`）。
- **核心算子（Conv/MatMul/Gemm）DML 放置率**：`dml_compute_nodes / total_compute_nodes >= 0.90`（否则 `LOW_DML_CONV_PLACEMENT`）。
- **GPU 执行实证**：`gpu_exec_ms > 0` 且 GPU 执行引擎活跃/显存提交非零（否则 `ZERO_GPU_EXECUTION`）。

### 2.3 静默回退拦截与显式回退专项

- **防静默回退（所有宣称 DML 成功的臂与运行）**：
  - `initial_provider === "DirectML"`，且**逐次**调用记录均满足 `final_provider === "DirectML"` 与 `fallback_occurred === false`。
  - 会话状态字符串不得包含 `"retrying on CPU"`、`"fallback"` 或降级至 `"CPU"` 的痕迹。
  - 特别拦截**中途回退**（例如第 1 次失败触发 `OrtSessionWrapper::run_single_float` 自动 `rebuild_cpu`，第 `2..N` 次悄悄跑在 CPU 上）。
- **显式回退专项（独立于性能统计）**：
  1. 非法设备号（如 `device_id = 65535`）：`allow_fallback = false` 时必须返回错误且不得创建 CPU 会话；`allow_fallback = true` 时必须回退至 `CPU`、`fallback_occurred = true` 且输出与 CPU 参考一致。
  2. 已打开 DML 会话注入错误输入（如 2 通道张量，`allow_fallback = true`）：错误输入在重试后**仍须返回失败**（禁止吞错假通过），随后恢复合法 3 通道输入须在重建的 CPU 会话上成功并与 CPU 参考一致。

---

## 3. 去缓存真实 Run 与异步同步判据

### 3.1 去缓存真实 Run（防命中缓存或复用陈旧输出）

必须同时屏蔽或清空 ClearRoll 的两层预测/蒙版缓存，并核对真实 `OrtApi::Run` 调用计数：

- `CLEARROLL_RETOUCH_CACHE_DIR` 必须未设置或指向禁用状态；每进程 `prediction_cache_hits === 0` 且 `mask_cache_hits === 0`。
- `subject_mask.cpp` 内存蒙版缓存须旁路（空 `cache_key` 或逐次清空）。
- **真实 Run 计数**：单进程执行 `K` 次推理时，实测 `ort_run_call_delta === K`（逐次严格 `+1`）。
- **跨输入输出区分度**：交替输入两幅及以上不同前景分布的合成图（`input_id` 不同）时，对应概率图 SHA-256 必须互不相同（相同则判定陈旧缓冲/缓存命中，`STALE_OUTPUT_ACROSS_DISTINCT_INPUTS`）；同一确定性合成图在同后端重复执行时，输出哈希须符合同后端确定性检查（DML 跨次如有非零抖动须单独记录并满足质量容差）。
- 注意区分合法的 `OrtSessionWrapper::persistent_output_` 缓冲复用（仍触发真实 `OrtApi::Run` 并写入新数据）与非法的预测/蒙版缓存命中。

### 3.2 分段计时与异步同步（防异步漏计）

DirectML 命令提交异步执行。所有计时必须在**宿主机 CPU 完成完整读回与有限值校验之后**才可停止，且必须按阶段拆分记录：

| 阶段字段 | 定义边界 |
| --- | --- |
| `cold_session_create_ms` | 进程内首次 `CreateSession` 含 DML EP 初始化与图准备 |
| `preprocess_ms` | `to_square_input`（双线性缩放、线性→sRGB（若线性输入）、`(c-mean)*inv_std` NCHW 打包） |
| `ort_run_sync_ms` | 完整 `OrtApi::Run`（含 H2D 上传、DML 执行、D3D12 Fence 同步、D2H 读回到宿主 float 缓冲与有限值检查） |
| `gpu_exec_ms` | GPU 侧 DML/D3D12 实际内核执行时长（诊断与同步下界校验） |
| `normalize_ms` | `normalize_probability`（ISNet minmax 归一化） |
| `mask_sdf_ms` | `mask_from_probability`（重采样至 `<=384`、3×3 平滑、0.5 阈值、形态学、连通域、填洞、3-4 Chamfer SDF） |
| `release_unload_ms` | `unload_task` / 会话销毁与显存释放耗时 |
| `e2e_call_ms` | 单次完整调用墙钟（预处理起点至宿主可读 SDF 完成，单次卸载模式另含 `release_unload_ms`） |
| `process_outer_ms` | 外层进程墙钟（启动、输入准备、全链路执行、哈希校验、退出） |

**异步漏计硬失败条件**：

1. **宿主耗时短于 GPU 执行**：`ort_run_sync_ms < gpu_exec_ms - 0.5`（ms）→ 直接判异步漏计（`ASYNC_UNDERCOUNT_GPU_GT_HOST`）。
2. **分段之和超过端到端墙钟**：`preprocess_ms + ort_run_sync_ms + normalize_ms + mask_sdf_ms > e2e_call_ms + 1.0`（ms）→ 计时重叠或未等待同步（`STAGE_SUM_EXCEEDS_E2E`）。
3. **缺少宿主读回同步证明**：`host_readback_verified !== true` 或缺少在停表前基于宿主内存计算的 `prob_sha256` / `sdf_sha256` → 拒绝（`MISSING_HOST_READBACK_SYNC`）。
4. **非法零值/负值**：任意必需阶段耗时 `< 0`，或 `ort_run_sync_ms <= 0`、`e2e_call_ms <= 0` → 拒绝（`NON_POSITIVE_TIMING`）。

---

## 4. 冷建、首张、热连续全成本、正反配对长尾与 `#357` 状态约束

### 4.1 统计量与分位数口径

- **逐进程分开报告**：
  - `cold_session_create_ms`（冷建会话）
  - `first_call_e2e_ms`（首张调用）与 `cold_plus_first_ms = cold_session_create_ms + first_call_e2e_ms`（冷启首张全成本）
  - `warm_p50_ms`、`warm_p95_ms`（持久会话第 `2..N` 次热连续调用）
  - `all_calls_p50_ms`、`all_calls_p95_ms`（全部 `1..N` 次调用）
  - `total_active_ms = cold_session_create_ms + sum(e2e_call_ms[1..N])`（单次卸载模式加每次卸载耗时）及 `process_outer_ms`
- **分位数定义**：P50 采用标准顺序统计量中位数（偶数取中间两项均值），**P95 严格采用最近秩（nearest-rank）** `index = ceil(0.95 * N)`（1-based，与 `#355/#356/#357` 保持一致；例如 `N=12` 时 P95 为第 12 名即最大值）。
- **长停顿（长尾）定义**：不删除任何异常点。对每进程热参考窗口（默认第 2、3 次，或预登记热参照）取中位数 `ref_med`，满足 `run_ms >= max(2.0 * ref_med, min_stall_ms)` 即记为长停顿：
  - CPU 臂沿用 `#355/#357`：`min_stall_ms = 1500 ms`。
  - DML 臂：`min_stall_ms = 250 ms`（避免 1500 ms 的 CPU 下限掩盖 DML 百毫秒级驱动卡顿）。

### 4.2 正反配对与分层重采样（Trap 17 & `VALIDATION.md`）

- 同一独占窗口内交错运行配对进程，每臂独立新进程、固定臂间静置；`AB`（CPU→DML）与 `BA`（DML→CPU）对数严格配平（各占 50%），且交替起始合成图（图 0 / 图 1）。
- 确认性性能结论最低配对规模：至少 **8 对**（4 `AB` + 4 `BA`，推荐 12 对即 6 `AB` + 6 `BA`）；少于 8 对仅作探索诊断。
- 每对计算绝对差 `diff_i = B_i - A_i`（ms）与相对基线百分比 `rel_pct_i = 100 * (B_i - A_i) / A_i`（`A` 为基线臂，`B` 为候选臂；例如 `A = CPU`, `B = DML`）。
- 对各对 `rel_pct_i` 取等权中位数，按 `AB` / `BA` 两层**分层重采样完整配对** `10,000` 次（固定种子 `65087`，线性插值 2.5% / 97.5% 分位得 95% 区间）。
- **主收益门槛（默认 `δ = 5%`）**：
  - 相对变化 95% 区间上界严格 `< -5.0%`；
  - `AB` 层中位数与 `BA` 层中位数均须 `< 0`（方向一致，禁止单层驱动）；
  - 保护项 `all_calls_p95_ms` 相对变化的 95% 区间上界 `<= 0%`（无长尾恶化）。

### 4.3 `#357` 整机 CPU 性能状态门控（防止跨档位伪收益）

`#357` 已证明本机可在无代码改动下随整机热/功耗状态在“快档（约 8 s / 12 次）”与“慢档（约 70 s / 12 次）”间切换。若 CPU 臂落入慢档而 DML 落入快档，相对加速比会被严重夸大。因此冻结以下门控：

1. **状态采集必选**：每对必须附带 `#357` 状态摘要：`regime`（`fast` | `slow` | `mixed` | `unknown`）、外部非本进程 CPU 占比增量（`external_cpu_busy_delta_pct`，10 个约 0.5 s 采样滑窗均值）及 `ac_power` 供电状态。
2. **外部干扰与断电作废**：`external_cpu_busy_delta_pct >= 40` 或 `ac_power === false` → 整批降级为 `invalidated_interference`，不得计入确认结论。
3. **跨档位混杂拦截**：同对内 A/B 处于不同 `#357` 档位（`regime === "mixed"`）→ 标记 `REGIME_357_MIXED_PAIR`，保留于诊断表但不进入确认性加速判定。
4. **分档汇报与快档门槛**：确认性相对加速结论必须基于**同属 `fast` 档的配平配对**成立（证明 DML 相对未降频 CPU 仍有真实收益）；`slow` 档配对单独汇报；若 `regime === "unknown"`，结论上限只能为 `inconclusive_missing_state_357`。

---

## 5. 峰值内存、复用与 Vulkan 串行竞争及错误/取消判据

### 5.1 内存峰值与复用（防泄漏与显存不释放）

| 指标 | 冻结上限 / 判据 | 失败码 |
| --- | --- | --- |
| 宿主峰值工作集 `peak_working_set_mib` | `<= 6144 MiB`（6 GiB，沿用 `#355`） | `HOST_WS_BUDGET_EXCEEDED` |
| 独立显存峰值 `peak_dedicated_vram_mib` | `<= 4096 MiB`（4 GiB，为 8 GiB GPU 上的 Vulkan 全幅渲染预留余量） | `VRAM_BUDGET_EXCEEDED` |
| 持久会话热态工作集漂移（第 3 次至第 `N` 次） | `<= +64 MiB` | `WARM_WS_LEAK` |
| 持久会话热态显存漂移（第 3 次至第 `N` 次） | `<= +64 MiB` | `WARM_VRAM_LEAK` |
| 单次卸载后残余显存（相对建会话前基线） | `<= +128 MiB`（D3D12 运行库基线余量） | `UNLOAD_VRAM_NOT_RECLAIMED` |

### 5.2 Vulkan 串行竞争（Trap 18、19、36）

在同一块物理 GPU（`dml_adapter_luid === vulkan_device_luid`）上执行串行交替压力：`Vulkan 渲染(前) → ISNet DML 推理（含默认卸载或显式驻留对照组）→ Vulkan 渲染(后)` 至少 3 轮：

- **零设备丢失**：`vk_device_lost === false`、`dml_device_removed === false`、`vk_oom === false`。
- **渲染确定性**：同输入同参数的 Vulkan 前后渲染结果必须**逐位一致**（`vk_post_sha256 === vk_pre_sha256`，最大像素差为 0）。
- **Vulkan 时延非劣保护**：DML 介入后的 Vulkan 渲染中位耗时相对干净基线的增量必须满足 `<= +15%` **或**绝对增量 `<= +50 ms`（同时不得超出 `+25%` 绝对硬线）；若同时超过 `+15%` 且超过 `+50 ms`，判为竞争退化（`VULKAN_LATENCY_REGRESSION`）。

### 5.3 错误与取消（`AGENTS.md` §5 子进程回收要求）

- **错误注入矩阵**：缺失/损坏模型、2 通道错误张量、含 NaN/Inf 的异常输入/输出、非法 `device_id=65535`（严格与回退）、缺失 `DirectML.dll`。均须返回显式错误、进程退出码清晰、无崩溃/卡死，且后续合法会话可恢复并产出与参考一致的输出。
- **取消与超时回收**：取消/超时请求须在 `<= 5000 ms` 内完成终止并回收全部子进程（`orphan_processes === 0`），不得产生半成品/损坏缓存文件（`corrupt_cache_files === 0`），且取消后下一次干净 DML 调用必须成功并通过哈希核验。

---

## 6. 质量等价性判据（合成图 + 主控独占离线实拍全链，无真值无盲验）

本轮**无人工标注真值，无人类盲评**。质量验收严格验证 **DML 相对同模型、同预处理、同后处理的 CPU 参考路径的数值与结构等价性**。主控独占离线实拍全链，仅向验收侧提供脱敏数值汇总；验收侧在获得设备后另用独立自造合成图（覆盖常规几何、小主体 `1–2%`、多主体、低反差逆光与高频发丝/细丝边缘）独立实跑复验。

> 以下阈值均针对仓库锁定 **FP32 `isnet-general-use.onnx`**。若未来另测 FP16 权重，须另行预登记，禁止套用或混入本表。

### 6.1 分阶段冻结容差表

令工作蒙版网格短边为 $S = \min(m_w, m_h)$（ClearRoll 产品固定长边 $\le 384$，正方形输入下 $S = 384$，$1/S \approx 0.002604$）。

| 阶段 / 区域 | 指标 | 合成标准几何 | 复杂边缘 / 发丝 / 离线实拍全链 | 硬失败条件（直接否决） |
| --- | --- | ---: | ---: | --- |
| **1. 概率图**（`1024²`, `[0,1]`） | `prob_max_abs_diff` | `<= 5.0e-4` | `<= 2.0e-3` | 任意 NaN/Inf 或越出 `[0, 1]` |
| | `prob_p99_abs_diff` | `<= 5.0e-5` | `<= 2.0e-4` | — |
| | `prob_mean_abs_diff` | `<= 1.0e-5` | `<= 5.0e-5` | — |
| **2. 阈值翻转**（`0.5`） | `prob_flip_rate`（`1024²`） | `<= 1.0e-5` | `<= 5.0e-4` | 任意**高置信区翻转**（`\|prob_cpu - 0.5\| > 0.05` 且跨过 `0.5`） |
| | `pre_morph_flip_rate`（`<=384` 平滑后、形态学前） | `<= 1.0e-4` | `<= 1.0e-3` | — |
| **3. 最终二值蒙版**（形态学+连通域+填洞后） | `mask_iou`（常规主体面积 `>= 2%`） | `>= 0.998` | `>= 0.995` | **椭圆回退分歧**：`fallback_ellipse_dml !== fallback_ellipse_cpu` |
| | `mask_iou`（小主体 `0.1% <= 面积 < 2%`） | `>= 0.990` | `>= 0.985` | **多主体组件丢失**：主组件外面积 `>= 20%` 的保留次主体数量不一致 |
| | `area_rel_diff`（常规 / 小主体） | `<= 0.002` / `<= 0.010` | `<= 0.005` / `<= 0.015` | — |
| **4. 有符号距离场 SDF**（`1/S` 归一化） | `sdf_max_abs_diff` | `<= 1.5 / S` | `<= 2.5 / S` | 任意 NaN/Inf |
| | `sdf_p99_abs_diff` | `<= 0.5 / S` | `<= 1.0 / S` | — |
| | `sdf_mean_abs_diff` | `<= 0.05 / S` | `<= 0.15 / S` | — |
| | `sdf_sign_flip_rate` | `<= 5.0e-4` | `<= 2.0e-3` | — |
| **5. 发丝 / 复杂边缘带**（见 6.2 定义） | `band_prob_max_abs_diff` | `<= 1.0e-3` | `<= 5.0e-3` | **远场硬失败**：在 `\|sdf_cpu\| > 6/S` 远场出现任意 1 像素蒙版翻转，或在置信区（`prob_cpu <= 0.02` 或 `>= 0.98`）出现 `\|Δprob\| > 0.02` |
| | `band_prob_p95_abs_diff` | `<= 2.0e-4` | `<= 1.0e-3` | — |
| | `band_prob_mean_abs_diff` | `<= 5.0e-5` | `<= 3.0e-4` | — |
| | `band_flip_rate`（不确定带内） | `<= 0.005` | `<= 0.015` | — |
| | `boundary_iou`（`\|sdf_cpu\| <= 4/S` 轮廓带内） | `>= 0.980` | `>= 0.960` | — |
| | `boundary_sdf_p95_abs_diff` | `<= 1.0 / S` | `<= 1.5 / S` | — |

### 6.2 发丝 / 复杂边缘带的确定性定义（无真值依赖）

为避免依赖人工标注且确保主控与验收侧计算一致，所有带域完全由 **CPU 参考输出** 确定性定义：

1. **概率不确定 / 发丝纹理带（`1024²` 网格）**：满足 `0.05 < prob_cpu[i] < 0.95` **或** 4 邻域中心梯度幅值 `max(|∂x prob_cpu|, |∂y prob_cpu|) >= 0.10` 的像素集合。
2. **蒙版边界带（`<=384` 工作网格）**：满足 `|sdf_cpu[i]| <= 4.0 / S` 的像素集合（主边界内外各 4 个工作网格像素）。
3. **远场安全区（`<=384` 工作网格）**：满足 `|sdf_cpu[i]| > 6.0 / S` 的像素集合；参考 `#354` 的远场失配教训，该区域不允许任何蒙版翻转。

### 6.3 离线实拍全链的脱敏验收规则

- 主控独占运行离线实拍全链（涵括真实高像素 RAW、单人、多人、小主体、逆光与复杂发丝/边缘场景），样本仅以匿名编号（如 `anon_real_01`）与场景类别标签（如 `small_subject` / `multi_person` / `backlit_hair` / `complex_bg`）出现。
- 实拍全链单张必须逐张满足 6.1 表全部“复杂边缘 / 发丝 / 离线实拍全链”容差且零硬失败；**不允许以多张平均值掩盖单张硬失败**。
- 任何实拍样本若未提供完整 5 阶段指标（缺概率、缺翻转、缺蒙版、缺 SDF 或缺发丝带），该项记为**缺口/未验证**，不得记为通过。

---

## 7. 隐私与脱敏反例门控

任何传入验收侧的汇总 JSON、表格或报告在参与统计前必须先通过 [verifier.mjs](verifier.mjs) 的 `scanPrivacyLeaks()` 扫描。命中以下任一类别即整体拒收并触发失败：

1. **本机绝对路径与共享路径**：Windows 盘符路径（`C:\Users\<user>\...`、`D:\<dir>\...`）、UNC 路径（`\\<host>\<share>`）、POSIX 用户目录（`/Users/<user>`、`/home/<user>`）、`file://` URI（`PRIVACY_LOCAL_PATH`）。
2. **机器与代理指纹**：`DESKTOP-<id>` / `LAPTOP-<id>` / `WIN-<id>` 主机名、MAC 地址、本机回环代理端口（`localhost` / `127.0.0.1` 配合 `7890` / `17890` / `10809`）、`AGENTS.local.md` 引用（`PRIVACY_HOSTNAME`、`PRIVACY_PROXY_OR_LOCAL_CONFIG`）。
3. **实拍原片文件名与相机元数据**：原始照片文件名或扩展名（`.ARW`、`.CR2`、`.CR3`、`.NEF`、`.RAF`、`.DNG`、`.ORF`、`.RW2`、`DSC0xxxx`、`IMG_xxxx`）、EXIF/GPS 坐标字段（`gps_lat`/`gps_lon`/`camera_serial`/`lens_serial`/`exif_raw`）、人名/主体真实身份字段（`PRIVACY_RAW_FILENAME`、`PRIVACY_EXIF_OR_GPS`）。
4. **原始图像数据、凭据与指针字段**：`data:image/` 或超长 Base64 像素块、Token/私钥/邮箱、未脱敏路径字段（`raw_path`、`photo_path`、`source_path`、`file_path` 中出现路径分隔符或真实文件名而非 `anon_*` / `synth_*` 匿名 ID）（`PRIVACY_IMAGE_BLOB`、`PRIVACY_SECRET_OR_EMAIL`、`PRIVACY_FORBIDDEN_POINTER_FIELD`）。

---

## 8. 轻量可执行自测与后续阶段计划

- **本轮预登记交付**：
  - [PREREGISTRATION.md](PREREGISTRATION.md)（本文档）
  - [verifier.mjs](verifier.mjs)：独立实现全部判据、参考后处理（`normalize_probability` / `mask_from_probability` / Chamfer SDF / 复杂边缘带指标）、最近秩分位数与分层配对自举、隐私扫描器
  - [oracle.test.mjs](oracle.test.mjs)：基于 `node --test` 的轻量可执行正反例自测，证实对**错卡、节点放置不足、静默回退、异步漏计、缓存污染/陈旧输出、运行库漂移、`#357` 状态混杂/干扰、显存泄漏/未释放、Vulkan 竞争失配、取消漏回收、画质（概率/翻转/蒙版/SDF/发丝带/远场/多主体/椭圆回退）与隐私泄露**全部能明确分辨正例通过、反例拦截。
- **后续获设备后的独立执行范围（本轮不执行）**：
  - 独立合成输入（常规、小主体、多主体、发丝细丝）实跑验证；
  - 审查实现代码与隔离产物；
  - 独立复算正反配对统计、长尾、`#357` 分档及主控离线实拍脱敏汇总。
