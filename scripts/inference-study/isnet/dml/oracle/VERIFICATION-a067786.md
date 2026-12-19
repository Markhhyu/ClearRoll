# CR-65F-DML-80D7 · 最终独立验收与复算报告（快照 `a067786`）

- **任务编号**：`CR-65F-DML-80D7`
- **核验快照**：`a0677864f03c5f5b7f2fcc265ab7e2f6d7f6bdb0`（快进合入于本树 `Markhhyu/dml65f-oracle-80d7`）
- **环境与隔离**：仅读授权运行库中的 `onnxruntime.dll`（1.24.4，`e7eedec6...`）与 `DirectML.dll`（1.15.4，`9c9e6d82...`）及本树 `isnet-general-use.onnx`（178,648,008 B，`60920e99...`），三项 SHA-256 与仓库 pin 逐字一致；全部构建与合成输出隔离在同级 `dml65f-oracle-80d7-out`，`USERPROFILE` 下分建 `AppData\Local\Temp` 与 `AppData\Roaming`（未展平）；零实拍接触、零联网、零系统变更、未重跑长性能批。

---

## 1. F-01–F-07 返修核验结论

| 编号 | 返修状态 | 核验依据（快照 `a067786`） |
| --- | --- | --- |
| `F-01` | **已修复并实跑通过** | `build.mjs` 补齐 6 处 `CreateSession` 观测（含 CPU 路径与 `rebuild_cpu`）；实跑 `cpu_m` 录得 `sessionCreates: 1`，`selftest.mjs` 34/34 通过 |
| `F-02` | **已修复（保留 UMA 分类限定）** | `trial.adapter()` 增加 `adapterClass == "discrete"`；`Study` 跨臂锁定 `self.device`；`singles()` 以 0.1 s 轮询 `self.device` 并校验非目标卡零活动。仍保留 `probe.cpp` `>= 512 MiB` 区分独显/核显的 UMA 限定（`F-10`） |
| `F-03` | **已修复（保留融合内部不可观测限定）** | `probe.cpp` 改用 `event_name#node_index\|op_name` 避免键碰撞并新增 `fusedCoreOpsUnobservable: true`；`trial.py` 强制 `>= 80%` / `>= 90%` 与 `dmlNodeDurMs <= sum(runSyncMs) + 0.5`。实测 ORT 将整图融合为 1 个 `DmlFusedNode`（`computeNodes == 0`，融合内部算子不可观测） |
| `F-04` | **已降级保护** | `replay.py` 增补 `coldFirst`/`active` 配对与 `limitations()`，并显式标 `diagnosticOnly = true`；但 `replay.recompute()` CLI 输出不含 `limitations`/`diagnosticOnly` 字段（需以完整 `metrics.json` 或 `oracle/recompute.mjs` 复核） |
| `F-05` | **已修复** | `replay.overlap_floor` 放宽 `0.001001 ms` 舍入容差并向内收缩；`replay.limitations()` 标记显存 `> 4096`、热工作集漂移 `> 64`、进程 GPU ticks 超 `sum(runSync)`；增补 `replay.regression()` |
| `F-06` | **已修复（运行期回退实测未并入 `metrics.json`）** | `probe.cpp:1785` 改为 `rep.provider == "DirectML"` 覆盖 `auto`、`2087` 修正 `epArg != "auto"`；新增 `faults.py` 覆盖 `#325` 严格错卡、回退与 `bad-shape` 运行期恢复（但 `metrics.json.recovery` 仅录 `preflightRejected`/`cpuFallbackIdentical`/`cancelMs`，未内嵌 `faults.py` 结果） |
| `F-07` | **已修复并通过扫描** | `probe.cpp` 收紧脱敏、`selftest.mjs` 增加含空格路径与主机名反例；新增 `privacy.mjs` 调用 `oracle/verifier.mjs`；`paired.json`、`metrics.json` 与独立实跑 5 份报告均 0 泄露 |

---

## 2. 独立构建、`selftest.mjs` 与独立合成五阶段实跑

- **独立重建**：`node scripts/inference-study/isnet/dml/native/build.mjs` 成功产出 `probe.exe`（`4,248,817 B`，`sha256=821c13b1b289e06c000d7dea777e1d2ca1518b712b073211856e6bcd5b81bb86`）。
- **原生自测**：串行运行 `native/selftest.mjs` **34/34 通过**（26 s）。
- **独立合成四场景五阶段实算**（`cpu_m`、`dml_m`、`auto_m`、`dml_prof`、`dml_strict` 全部退出码 `0`；覆盖标准几何 `26.72%`、高频径向发丝 `13.32%`、非正方形 `960×640` 双主体 `21.62%`、远景小主体 `1.51%`）：
  - `dml` 与 `auto` 相对 `cpu` 在全部 4 场景 8 组对照中：`prob_max_abs_diff = 1.73e-6–2.47e-6`，阈值翻转 `0`，`mask_iou = 1.000000`，`sdf_max_px = 0.000`，`boundary_iou = 1.00000`，`far_field_mask_flips = 0`，双主体次组件保留 `1 == 1`，全部通过 `standard_synthetic` 与 `complex_or_real` 判据。
  - 独立 JS `maskFromProbability` 与 `probe.exe` C++ SDF 在正方形 3 场景最大绝对差 `0.00e+0`（逐位一致）。
  - `dml_prof` / `dml_strict`：`totalNodes = 1`、`dmlNodes = 1`、`dmlFusedNodes = 1`、`fusedCoreOpsUnobservable = true`、`dmlNodeDurMs = 19.24 / 23.11 ms`（均低于宿主 `sum(runSyncMs) = 82.30 / 94.62 ms`）；`adapterClass = discrete`，隐私扫描 0 项。

---

## 3. `paired.json` 与 `metrics.json` 独立复算

通过 [recompute.mjs](recompute.mjs) 独立复算，全部 10 组配对指标（`synthetic`/`real` × `warm`/`coldFirst`/`active`/`tail`/`outer`）的中位数（ms 与 %）、`AB/BA` 顺序中位数、最坏值、`-5%` 下方对数、以及 `#357` 状态计数均与 `metrics.json` **完全一致（偏差 `0`）**。在该冻结数据上（8 对 / 4 对离散支持集），独立 JS（Mulberry32，种子 `65087`）算出的 95% 区间端点与公开 Python 两列（`primary` 种子 `650807` 与 `independentSeed` 种子 `65087`）逐项吻合（端点最大差 `0`；JS 未复用 Python RNG，仅对本冻结数据成立）：

| 层 / 指标 | 配对中位差（ms） | 相对变化中位 | AB / BA 顺序中位 | 95% 描述区间（种子 `65087`） | `#357` 状态 |
| --- | ---: | ---: | --- | --- | --- |
| 合成 `warm`（8 对，n=6） | `-963.40` | `-94.51%` | `-94.60% / -94.51%` | `[-95.24%, -94.34%]` | `normal/uncertain` ×8 |
| 合成 `coldFirst` | **`+227.51`** | **`+18.00%`** | `+18.00% / +20.24%` | `[+12.04%, +21.23%]` | `normal/uncertain` ×8 |
| 合成 `active` | `-4727.32` | `-72.56%` | `-72.60% / -72.56%` | `[-74.72%, -71.75%]` | `normal/uncertain` ×8 |
| 合成 `tail`（P95） | `-1091.85` | `-92.81%` | `-92.91% / -92.79%` | `[-93.29%, -92.37%]` | `normal/uncertain` ×8 |
| 实拍 `warm`（4 对，n=8） | `-929.43` | `-94.94%` | `-94.86% / -95.08%` | `[-95.09%, -94.86%]` | `normal/uncertain` ×4 |
| 实拍 `coldFirst` | **`+347.11`** | **`+30.36%`** | `+31.59% / +29.81%` | `[+28.51%, +32.88%]` | `normal/uncertain` ×4 |
| 实拍 `active` | `-6190.93` | `-77.27%` | `-76.72% / -77.50%` | `[-77.41%, -76.81%]` | `normal/uncertain` ×4 |
| 实拍 `tail`（P95） | `-989.85` | `-92.90%` | `-92.53% / -93.33%` | `[-93.22%, -92.63%]` | `normal/uncertain` ×4 |

---

## 4. 明确区分：已验证 / 实测不通过或退化 / 未证明与缺口

1. **已验证通过**：
   - 运行库与模型身份锁定（ORT 1.24.4 API24 / DirectML 1.15.4 / ISNet FP32）、独立重建、`selftest.mjs` 34/34、独立四场景五阶段画质等价性、以及 `paired.json`/`metrics.json` 的隐私零泄露与数值复算一致性。
   - 脱敏实拍五阶段汇总（`small: 5, medium: 3`，DML 32 次 + auto 16 次）：`max = 4.26e-6`、0 翻转、`iou = 1.0`、`sdfMaxPx = 0`、`far = 0`、`failures = {}`、`jitter = {}`。
   - 持久会话多图热态（`warm`/`active`/`tail`）在 CPU `#357 normal` 对照下测得大幅缩短耗时（热态中位约 `-94.5%` 至 `-94.9%`，属 `diagnosticOnly = true` 描述性结果，不推断正式统计显著性）。
2. **实测不通过 / 性能退化 / 触发告警**：
   - **冷启首张与单次卸载路径慢于 CPU**：合成 `coldFirst` `+18.00%`（`+227.5 ms`）、实拍 `coldFirst` `+30.36%`（`+347.1 ms`）；真实 `clearroll-host` 单次分割（默认 `unload_task`）`realHost.singles` 中 `dml`（`1822 ms`）与 `auto`（`1873 ms`）均慢于 `cpu`（`1292 ms`），主要来自 `prepare_ms` 建会话约 `1376–1420 ms` 及卸载约 `137–138 ms`。
   - **`realHost.singles` 触发 `residualAboveLimit: 16`**：`before 527.84 -> after 768.36 MiB`（`+240.52 MiB > 128 MiB`）。同表 `cpu` 臂也出现相近增量（`527.84 -> 768.35 MiB`，`+240.51 MiB`），两者 `after` 差约 `0.01 MiB`；但仅凭两臂增量相近**不能确认显存增量来源，也不能证明 DML 显存已完全释放**，按预登记门槛记为触发告警。
   - **扩展竞争首组串行对照触发 `postRegression: true`**：`extended.rows[0]`（`together=false`）由 `14.38 ms` 升至 `19.15 ms`（`+33.1% > 25%`，绝对 `+4.76 ms`）；并发组 P95 由 `18.74 ms` 升至 `25.06 ms`（整体中位未退化、`regression: false`）。
3. **未证明项与证据限定**：
   - **进程 GPU `ticks` 语义限定**：`metrics.json` 中 `diagnostics`（`73.5–74.6 ms`）与 `competition` 的 PDH GPU ticks 为**进程级累计值，包含冷建与多引擎时间，不得视作单次推理纯内核时长**。
   - **融合内部未知**：ISNet 在 ORT DML 下整体融合为 1 个 `DmlFusedNode`（`fusedCoreOpsUnobservable: true`），无法从 ORT profile 观察融合块内逐算子执行。
   - **`#357` 均衡快档未满足**：全部 DML 臂（外层墙钟合成 `1942.6–2255.2 ms`、实拍 `2029.8–2098.9 ms`，部分进程已超过 2 秒）因约 0.49 s 周期下有效 PDH 采样点数或首尾有效点跨度不足（未达 `group.py` 至少 5 点且跨度 `>= 2000 ms`），均落入 `uncertain`（尽管全部 CPU 臂均为 `normal`），两层均保持 `diagnosticOnly = true`；实拍仅 4 对（`< 8` 对确认线）且 `large (>50%)` 面积层为空（`0` 张）。
   - **实拍 8-bit 预览预量化与无真值/无盲验**：`prepare()` 经 1024 长边 8-bit sRGB 预览导出，不等价于宿主线性 float32 RAW 直送；无人工真值与盲评。
   - **竞争与运行期回退缺口**：`competition`（16 帧）`provenOverlap = false`；`extended` 仅覆盖跨进程 WDDM 竞争，未证明产品单进程内 DML+Vulkan 显存争用；`faults.py` 运行期回退实跑记录未并入 `metrics.json.recovery`。
   - **冻结反例保留**：原 [test_review_counterexamples.py](test_review_counterexamples.py) 针对冻结快照 `440a1be`（其 F-01..F-07 断言在修复后按预期不再复现），最终版本正反例由 [final_verify.test.mjs](final_verify.test.mjs) 与 [oracle.test.mjs](oracle.test.mjs) 共同提供持续可复验覆盖。
