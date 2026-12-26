# DIR-27 IIR 预登记（可冻结计划）

基线 `e1b521c`。仅研究，产品保持 A；沿用 `PLAN-IIR25`、`PLAN-DIR26` 的算法、着色器、分片、检查点和保护，不改算法、不重建探针。复用已锁定的 DIR-26 构建（`D26-build` 与 `D26-build.lock`，`build_lock_ref = D26-build.lock`；核 CPU 绑定由主控 `cpu_binding.validate()` 提供）。本文件与 `plan27.py`、`verify27.py`、`test_verify27.py` 构成可冻结的最小接口。

## 1. 档位与优先顺序

1. **优先第一档 1021×1031**：新批，完整合格臂 V18/V20/V24 主机 H/V24 设备 D；exact、reset-x、reset-y 各自独立 CPU 参考；重点核接缝两侧、行列尾带和断开负控。
2. **优先第二档 2048×2048**：仅 V20 与 V24 主机 H；V18（256 MiB 固定上限）与 V24 设备 D 不得进入本档任何名单、启动或配对。
3. 其余档 37×341、512²、1024² 仅作 A/A 校准与负控/回归；37×341 单片不得证明多片。
4. 每档新批独立；旧记录只回放，不拼批、不补样、不重开失败批。

累计实配沿用：V18 固定 256 MiB 独立上限；V20、V24 动态分块含暂存累计实配 ≤4194304 B；V24 请求 ≤3932160 B；外部数组单列。逐字 FP32（含有符号零）、接缝两侧、片界两侧、尾带、断开目标缝两侧有变化、独立 CPU 参考绑定全部沿用 `verify25`。

## 2. 采样与退出保护（沿用上轮）

- 新批完整准入：4608 MiB 预筛（安静/密筛/交接），每进程 4096 MiB `stable`/`admit`，4 主点 + 40 间检 + 4 传感器 + 末次双读；READY 后 6 s 与 DRAINED 后 1.45 s 实测等待；两窗至少 5 点、跨度 ≥550 ms；每进程至少 30 点；`ticks == samples + pre_first_missing`。
- 使用 `meter26.Owner`（保留首错 `ownerFailure`）、`meter26.StrictQuery(owner.CheckedQuery(q), token, guard.adapter, tm.INSTANCE)`、`meter26.reading(values, guard.adapter, seen)`；首正后缺测立即失败；首正前缺测逐点 >1000 ms 立即停止并保留前缀；首个正值、最大间隔、尾段 >250 ms 记警、>1000 ms 失败（不扣等待）。
- 停采先等在途查询/线程收尾，子进程仍存活时验证归属，再发 X；保留 `sampler_stop_ms`、`handoff_verify_ms`、`x_send_ms`、`proc_wait_return_ms`、`summary_clock_ms` 及 `sample_times_ms`、`window_cutoff_ms`；窗 cutoff 必须满足 `ready_wait_ms <= cutoff1 <= g_start`、`start_to_wait_ms + drained_wait_ms <= cutoff2 <= sampler_stop_ms`、末样 <= `sampler_stop_ms`；逆序零公差；尾段计到 `proc.wait` 返回同一点。
- 新 P0 独立标签 `p0iir`（不得占 `g0`）：新批连续两次 37×341 V20 exact，完整准入，`approval.approved('controls')` 后运行；正式档需 P0 资格与前档签收。失败批 `valid=0`、`entries=[]`，保留首错/次错/`unknown_start`/`ownerFailure`/清理状态；`clean` 强制且 `finally` 重核；清理失败不覆盖主异常。
- 主控提供 `approval.approved('controls')`、`approval.approved('p0iir')` 及前档签收；所有运行由主控在 `experiment_gate.py` 原双锁串行门内执行。

## 3. 冷启 / 预热 / 连续分层（每档新批）

每档固定顺序（见 `plan27.schedule(index)`）：

1. **cold（冷启层）**：每档新批第 1 个 IIR 子进程，V20 exact，单遍 `repeat_count=1`，完整准入；只计首样/缺测/窗口/证明，**排除出性能配对与 A/A**。
2. **warm（预热层）**：第 2 个 IIR 子进程，V20 exact，单遍 `repeat_count=1`，完整准入；**排除出性能配对与 A/A**。
3. **continuous（连续层）**：此后全部正式进程，按固定顺序：
   - qualification：每个合格臂 × exact/reset-x/reset-y，单遍；
   - normal：固定 `NORMAL_PAIRS=2` 次正逆配对，每次先正序 `eligible_arms` 再逆序 `reversed(eligible_arms)`，单遍 `repeat_count=1`；
   - repeat：固定 A/A 块，四臂档 H,D,D,H，2048² 档 H,H，每进程同输入恢复后 `repeat_count=3`。

cold/warm 的 4+40、末次双读、窗口和首尾均保留并校验；任何 cold/warm 失败同样封存该批，不进入连续层。cold/warm 不进入 5% 配对、不进入 A/A、不进入性能中位数。

## 4. 独立 A/A 校准与留出

- 固定 `repeat_count=3`，同进程输入恢复后三遍，逐遍与首遍比对；每块墙钟取 `repeat_wall_ms`，漂移 = max−min，分母取上中位（偶数取上中位），阈值冻结为 `AA_DRIFT_THRESHOLD=5%`，>5% 记漂移警示；合并六遍同式单报。
- **校准集（calibration）**：档 37×341、512²、1024² 的 V24 H/D 块（四臂档 H,D,D,H）。
- **留出集（holdout）**：档 1021×1031 H/D 与 2048² H（2048 H,H）；留出档独立于校准档，`aa_calibration_tiers` 与 `aa_holdout_tiers` 不相交。
- 校准仅作描述/基线观察并标记不稳定，`calibration_used_for_threshold=false`（留出同样不用于阈值，`holdout_not_used_for_threshold=true`）；**不得用校准或留出结果放宽 5% 阈值，不得在留出上拟合/调参/选块**。`threshold_fraction` 冻结为 0.05；`threshold_frozen=true`；`disjoint=true`；holdout 与 calibration 分列报告。校准任一臂 >5% 只标记该臂不稳定，不改变阈值；留出 >5% 独立标记，不能据此改阈值或补块。
- A/A 不替代原整程 5% 筛选；AA15 校准/独立留出不作为放行依据（`aa15_release_claimed=false`）。

## 5. 固定重复正逆配对与原整程双向 5%

- normal 配对固定 2 次重复（`NORMAL_PAIRS=2`），每次正序/逆序各一进程，每进程 `repeat_count=1` 单遍，固定顺序不跳序、不删点。
- 每个候选臂（H/D；2048² 仅 H）在同一 repetition、同一方向与 V20 配对；整程取原 1 ms 精度 `process_ms`，量至该进程 summary 点，不含 summary 之后的外部清理/最终 bind/关闭，不扣任何等待。
- 单对降幅 `1 - candidate_process_ms / v20_process_ms`；原 5% 规则对每个固定对逐对应用。**双向 5% 声明要求该臂正序 2 对全部 ≥5% 且逆序 2 对全部 ≥5%**；同时报告正/逆序中位、最小值和全部 4 对，不允许事后挑对或改分母。任一方向未全过即未通过原整程双向 5%；不改用块内墙钟、有效工作或 A/A 分母。

## 6. 分解口径（只报告，不改变整程判据）

- **V20 解包波动**：对 V20 continuous 每进程从 `dir21_breakdown` 取 `host_unpack_ms`、`host_unpack_calls`、`host_unpack_bytes`、每次/每 MiB 解包、占 `total_cost_ms` 比例，并列 `host_map/unmap/pack`、`submit_to_wait_ms`、`pure_wait_ms`、读写传输字节；按方向/分层报告范围、范围/中位。`host_unpack_ms` 嵌套在 `total_cost_ms` 内，不能从整程扣减或替代整程。
- **V24 同步、等待与排空**：从 `timing_breakdown` 取 phase A/B 墙钟（B 为含搬运/等待的重算包络，不能当纯计算）、`sync`（提交至等待返回/围栏等待/提交数）、`transfer_unpack`、`drain_ms`，并从行取 READY/DRAINED 实测等待与 `guard_windows_ms`；同步在提交等待内、B 含搬运与等待、等待与排空分列，嵌套范围不重复求和；`process_ms` 量至 summary 且始终为整程主判据。`read_transfer_calls` 保持缺测，不冒用 `host_unpack_calls`。
- V18 打包在 READY 前；无独立重算/排空项保持缺测；不把嵌套量相加，不把分项当独立墙钟。

## 7. 停止与失败

任何启动后失败、缺测、硬停、清理失败或非零退出即封存该序列，`valid=0`，不补臂、不拼接、不推进依赖档；保留首错/次错/`unknown_start`/`ownerFailure`/可核前缀/清场。仅零启动纯资源排除按原规则另行处理。每个新批最多原预登记次数；任何指标不达线不得用后续档替补。所有执行由主控统一门禁与独审，IIR 作者不运行测试、编译、复验或设备。

## 8. 执行入口、锁定构建与批次签收

- 入口沿用上轮结构：`p0_27.py` 仅接受标签 `p0iir`（门禁 `D27-p0iir-a`），两次连续 37×341 V20 exact 新批完整准入；正式 `entry27.py` 门禁为 `D27-g4a-a`、`D27-g3a-a`、`D27-g1a-a`、`D27-g2a-a`、`D27-g0a-a`，固定执行顺序为 **g4a → g3a → g1a → g2a → g0a**（1021×1031、2048² V20/H、512²、1024²、37×341）。
- 所有批次（含 P0）均核 `approval.approved('controls')`；正式档还核 `approval.approved(前一标签)` 与 `prior_exit(前一标签 + '-a')` 零退出及同版。第一档 g4a 的前一标签为 `p0iir`，其后依次为 g4a、g3a、g1a、g2a；不使用旧审批键或旧文件。
- 复用 `dir-26/D26-build.lock` 与 `dir-26/D26-build`：逐项核对锁中**全部旧源**摘要与**全部旧产物**摘要，任一缺失/变更即拒绝；不重新编译、不改算法。当前新接口（`dir-27/iir` 的 plan27/verify27/entry27/p0_27/test_verify27/offline27/说明，`dir-27` 的 common19/approval/words/cpu_binding/pins23/entry/binding/vkbind/adapter.lock/controls.release，repo vram 的 verify25/runner25/meter26/iir24）由 `verify('D', ...)` 冻结为 pin，并与旧锁摘要一并写入各批 freeze/记录，前档同版比较。
- 每档固定为 cold 1 + warm 1 + qualification（合格臂×3 模式）+ normal 2 次正逆配对 + A/A 块（四臂 H,D,D,H；2048 H,H）：1021/1024/512/37 档共 34 条，2048 档 18 条；保留每进程 100 s、每组 900 s 与倒数 100 s 保护，组 900 s 最终耗时含验证、日志关闭、末次 bind 与清场且必须 <900；失败记录保留实际耗时或 null；不扣任何等待/退出时间。
- `cpu_binding.validate()` 返回的可信 files 传入参考绑定与记录校验，拒绝同时篡改 binding 与内嵌 manifest 的反例；所有执行由主控串行门禁、原双锁与独审完成。
