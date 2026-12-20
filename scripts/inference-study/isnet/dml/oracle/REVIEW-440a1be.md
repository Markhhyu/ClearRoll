# CR-65F-DML-80D7 · 冻结快照 `440a1be` 静态审查与可执行反例报告

- **任务编号**：`CR-65F-DML-80D7`
- **审查对象**：冻结快照 `440a1be7313fd389fcf5e08fedce8cfc9fbe2208`（`native/`、主控 Python 与 `replay.py`）
- **审查依据**：[PREREGISTRATION.md](PREREGISTRATION.md)、[verifier.mjs](verifier.mjs) 与 `AGENTS.md` / `ENGINEERING-TRAPS.md`
- **执行边界**：纯静态代码审计 + 内存合成输入可执行反例（[test_review_counterexamples.py](test_review_counterexamples.py)）；零编译、零 GPU、零模型加载、零接触私有数据或外部目录。

---

## 总览表（按严重性与位置集中编号）

| 编号 | 分级 | 类型 | 关键位置 | 简述 |
| --- | --- | --- | --- | --- |
| `F-01` | **S0 阻断** | 阻断 | `native/build.mjs:230-252`、`engine/host/ai/ort_session.cpp:638`、`trial.py:51` | CPU `CreateSession` 未插桩导致 `sessionCreates == []`，`trial.identity()` 在所有 `ep="cpu"` 臂必崩 |
| `F-02` | **S0 阻断** | 阻断（错卡） | `trial.py:27-33, 81-95, 173-196`、`host.py:103-142` | `trial.adapter()` 仅排除了 WARP 未检查独显/目标 LUID，核显会被静默接受；`singles()` 不核对 DirectML 适配器 |
| `F-03` | **S0 阻断** | 阻断（节点放置） | `native/probe.cpp:1027-1029, 2166-2175`、`trial.py:72-78` | `DmlFused` 节点键碰撞把多融合节点压成 1 个；`profile` 缺 `>=80%` DML 与 `>=90%` Conv 放置率门槛，1 节点 DML + 249 节点 CPU 假通过 |
| `F-04` | **S0 阻断** | 阻断（`#357`/配对） | `replay.py:72-86, 133-161` | `replay.summary()` 将 `abnormal/normal` 混杂对与 `uncertain` 静默并入配对区间；缺 `active`/`coldFirst` 配对与方向/P95 门控 |
| `F-05` | **S1 阻断** | 阻断（异步/显存/竞争/舍入） | `replay.py:41, 92-130`、`trial.py:173-196`、`synthetic.py:78-145` | 缺 GPU-vs-Host 异步漏计校验、缺 4096 MiB 显存/64 MiB 热漂移/128 MiB 卸载回收及 Vulkan 退化门控；`overlap_floor` 零容差遇 `%.3f` 舍入崩溃 |
| `F-06` | **S1 阻断** | 阻断（静默回退/Trap 16） | `synthetic.py:55-76`、`native/probe.cpp:718-745, 1816-1823, 2112` | `recovery()` 中 `channels/nan/inf` 在预检即退出未触及 ORT 运行期回退（无效守卫）；缺严格错卡拒绝；`auto` 跳过 `DirectML.dll` 来源核验 |
| `F-07` | **S1 阻断** | 阻断（隐私） | `native/probe.cpp:365-391`、`synthetic.py:176-177` | `Redactor::apply()` 遇空格截断，含空格路径尾部及 RAW 文件名泄露；不脱敏主机名/相对 RAW 名；导出 JSON 前无隐私扫描 |
| `F-08` | **S2 证据限定** | 证据限定（`#357`） | `telemetry.py:148`、`state/tools/group.py:15-16` | 短于 2 秒的 DML 臂仅采 1–3 点，结构性落入 `uncertain`，单凭 DML 进程内采样无法证明 `normal/normal` |
| `F-09` | **S2 证据限定** | 证据限定（画质） | `quality.py:13-22, 51, 104`、`trial.py:67, 157-167`、`native/selftest.mjs:377-391` | `prepare()` 将实拍经 8-bit sRGB 预览量化；`quality.compare()` 缺椭圆回退标记且 20% 次主体边界对 1 像素敏感；`selftest.mjs` `areaRel` 误用形态学前蒙版并漏第 5 阶段 |
| `F-10` | **S2 证据限定** | 证据限定（竞争/分类） | `synthetic.py:78-145`、`trial.py:185-190`、`native/probe.cpp:1145-1148` | `compete()` 跨进程竞争不等价于产品进程内 DML+Vulkan 显存争用；`singles()` 未采推理中峰值显存；`>=512 MiB` 易误把大 UMA 核显判为 `discrete` |

---

## 一、阻断项（Blockers，正式采集前必须修复）

### `F-01` [S0 阻断] CPU 会话创建未插桩导致 `trial.identity()` 在所有 `ep="cpu"` 臂必崩
- **位置**：`native/build.mjs:230-252`、`engine/host/ai/ort_session.cpp:638`、`trial.py:51`
- **根因**：`build.mjs` 仅在 GPU 提供方循环内的第一个 `CreateSession`（`ort_session.cpp:604`）插入 `probe_obs::record_session_create(...)`，未插桩 CPU 路径的第二个 `CreateSession`（`ort_session.cpp:638`）。当 `ep="cpu"` 时 `ntries == 0`，GPU 循环不执行，`report.json` 中 `session.sessionCreates` 恒为空列表 `[]`；但 `trial.py:51` 对所有 `ep` 无条件断言 `len(s["sessionCreates"]) == 1 and s["sessionCreates"][0]["ok"]`。
- **影响**：主控 `diagnostics()`、`recovery()`、`paired()` 与 `controls` 只要执行 `ep="cpu"` 即抛出 `ValueError("incomplete or inconsistent trial")`；`auto` 开会话回退至 CPU 时也漏记 CPU `CreateSession`。
- **反例证明**：见 [test_review_counterexamples.py](test_review_counterexamples.py) `test_f01_cpu_session_creates_crash`。

### `F-02` [S0 阻断 · 错卡] `trial.adapter()` 允许核显通过，`singles()` 不核对 DirectML 适配器
- **位置**：`trial.py:27-33, 81-95, 173-196`、`host.py:103-142`
- **根因**：
  1. `trial.adapter(r)` 仅校验 `index == 0`、`not isSoftware` 及非 `0x1414/0x008c` / WARP，**从未检查 `adapterClass == "discrete"` 或预期独显 LUID**。在 DXGI `EnumAdapters1(0)` 为核显的混合显卡笔记本上，`adapter()` 与 `extract()` 会以 `deviceMatch=True` 静默通过。
  2. `trial.singles()` 中的 `local_memory()` 将所有适配器显存直接求和（`sum(readings)`），`host.segment_times()` 仅匹配 stderr 字样 `subject provider=DirectML`，未比对 DirectML 实际适配器 LUID 与 Vulkan 设备 `self.gpu`。
- **反例证明**：见 `test_f02_igpu_accepted_as_dml_adapter`（直接调用 `trial.adapter()` 传入核显记录通过，而 `verifier.mjs` 正确拦截 `WRONG_ADAPTER_LUID` / `WRONG_ADAPTER_CLASS`）。

### `F-03` [S0 阻断 · 节点放置] `DmlFused` 键碰撞失真计数，且 `profile` 缺少 80%/90% 节点放置门槛
- **位置**：`native/probe.cpp:1027-1029, 2166-2175`、`trial.py:72-78`
- **根因**：
  1. `probe.cpp:1028` 在 `op_name` 以 `"DmlFused"` 开头时执行 `node_key = op_name`，覆写原本唯一的 `name`。当 ORT DirectML 生成多个共享 `op_name == "DmlFusedNode"` 的融合子图节点时，全部融合节点被折叠成 `placements["DmlFusedNode"]` 单个键，导致 `dmlNodes` 与 `dmlNodeRatio` 严重失真（例如 50 DML + 10 CPU 从 83.3% 坍缩为 9.1%）。
  2. `probe.cpp:2166-2175` 与 `trial.py:72-78` 在 `profile` 模式仅要求 `dmlNodes > 0` 与 `dmlNodeDurUs > 0`，未校验冻结门槛 `dmlNodeRatio >= 0.80` 与 `dmlComputeRatio >= 0.90`；若 1 个节点落 DML、249 个节点落 CPU，两者均判通过。且 `probe.cpp:2167` 对 `epArg == "auto"` 跳过 DML 节点非零校验。
- **反例证明**：见 `test_f03_node_placement_collision_and_cpu_offload_pass`。

### `F-04` [S0 阻断 · `#357` 状态与配对统计] `replay.py` 混池 `abnormal/normal` 与 `uncertain`，缺全成本配对与决策门控
- **位置**：`replay.py:72-86, 133-161`
- **根因**：
  1. `replay.paired()` 与 `replay.summary()` 仅统计 `states` 频次，不拦截 `abnormal/normal` 跨档位混杂对、不拒绝全批 `uncertain/uncertain` 或仅 `abnormal`（20W 降频 CPU）的确认结论，违背 [PREREGISTRATION.md](PREREGISTRATION.md) §4.3。
  2. `replay.summary()` 仅对 `warm`、`outer`、`tail` 做配对，遗漏 `active`（冷建 + 全部调用）与 `coldFirst`（冷建 + 首张）配对区间；且未强制检查 AB/BA 两层方向一致与 `tail` 非劣上界 `<= 0%`。
- **反例证明**：见 `test_f04_replay_pools_mixed_357_and_direction_disagreement`。

### `F-05` [S1 阻断 · 异步计时、显存复用、竞争门控与 `overlap_floor` 舍入崩溃]
- **位置**：`replay.py:41, 92-130`、`trial.py:173-196`、`synthetic.py:78-145`
- **根因**：
  1. **异步漏计未校验**：`replay.validate()` 允许 `ticks = 5000 ms`（PDH GPU 引擎耗时）而 `sum(runSyncMs) = 6 ms`，`probe.cpp` / `trial.py` 也未在 `profile` 模式比对 `sum(runSyncMs) >= dmlNodeDurMs - 0.5`。
  2. **显存与热漂移无上限**：`replay.validate()` 仅校验宿主工作集 `peakMiB <= 6144`，对 `local` 专用显存峰值（`<= 4096 MiB`）、`maxDrift` 热工作集漂移（`<= +64 MiB`）均无门槛，且未采集逐次显存序列；`trial.singles()` 未校验 `after - before <= 128 MiB` 卸载回收。
  3. **Vulkan 竞争无时延退化门控**：`synthetic.compete()` 仅记录 `before`/`after`，未断言后段 Vulkan 中位时延非劣上限。
  4. **`overlap_floor` 零容差崩溃**：`probe.cpp` 对 `elapsedSinceSessionOpenMs` 与 `fullCallMs` 独立做 `%.3f` 格式化，相邻调用间隔 `< 1 µs` 时可能产生 `windows[i+1][0] = windows[i][1] - 0.001`，触发 `replay.py:41` 的精确 `check(last <= a)` 抛出 `ValueError`。
- **反例证明**：见 `test_f05_async_vram_drift_and_overlap_rounding`。

### `F-06` [S1 阻断 · 静默回退与 Trap 16 无效守卫]
- **位置**：`synthetic.py:55-76`、`native/probe.cpp:718-745, 1816-1823, 2112`
- **根因**：
  1. `synthetic.recovery()` 注入的 `channels`（2 通道）、`nan`、`inf` 均在 `probe.cpp:load_input()` 阶段（早于 `session.open()`）即返回退出码 2，**从未到达已打开的 DML 会话**，因此未实测 `OrtSessionWrapper::run_single_float` 的运行期失败保留与 CPU 重建恢复（Trap 16）。
  2. `recovery()` 未测试 `allow_fallback=false` 下的非法设备严格拒绝（须不回退 CPU）。
  3. `probe.cpp:1816-1823` 仅在 `allowFallback == false && epArg == "dml"` 时校核 `directmlLoaded` 与 `directmlFromOrtDir`，`epArg == "auto"` 选到 DirectML 时跳过该检查；`probe.cpp:2112` 误写 `modeArg != "auto"`（`modeArg` 永不为 `"auto"`）。
- **反例证明**：见 `test_f06_recovery_trap16_and_auto_dml_guard`。

### `F-07` [S1 阻断 · 隐私脱敏漏洞]
- **位置**：`native/probe.cpp:365-391`、`synthetic.py:176-177`
- **根因**：
  1. `Redactor::apply()` 的盘符/UNC 擦除循环在遇到**首个空白字符**时停止，任何含空格的 Windows 路径（例如用户目录或相册含空格且大小写与入参不同或来自运行库报错）会保留空格后的用户名尾段、文件夹名与 RAW 文件名。
  2. `Redactor::apply()` 不擦除主机名（`DESKTOP-<id>`/`LAPTOP-<id>`）、相对 RAW 文件名或 `file:///` URI；`synthetic.py` / `trial.py` 导出 JSON 前未执行任何隐私扫描。
- **反例证明**：见 `test_f07_redactor_space_path_leak`。

---

## 二、证据限定项（Evidence Limitations，须在结论边界显式声明或后续补强）

### `F-08` [S2 证据限定] 短时 DML 臂在 `#357` 分类器下的结构性 `uncertain`
- **位置**：`telemetry.py:148`、`state/tools/group.py:15-16`
- **说明**：`group.classify()` 要求 `>= 5` 个有效采样且跨度 `>= 2000 ms`，而 `telemetry.py` 仅在探针进程存活期间每 `0.49 s` 采样一次。热态 6 次 DML 调用总时长常低于 2 秒，只能采 1–3 点，因此 DML 臂将结构性落入 `"uncertain"`。确认快档配对须配合配对前/后独立 `#357` 锚点或显式以同对 CPU 臂档位配合外部干扰门控界定，不得把 `uncertain` 当作已确认快档。

### `F-09` [S2 证据限定] 画质链路边界与 `selftest.mjs` 口径差异
- **位置**：`quality.py:13-22, 51, 104`、`trial.py:67, 157-167`、`native/selftest.mjs:377-391`
- **说明**：
  1. `trial.prepare()` 通过 `render_view(tier="preview", long_edge=1024, format="rgba8", display="srgb", no_film=True)` 将实拍量化为 8-bit sRGB（`encoded=1`）再送入 `probe.exe`，与生产宿主直接喂入线性 float32 RAW（`encoded=0`）存在输入精度边界差异。
  2. `trial.py:67` 在 `ellipseFallbacks != 0` 时直接异常中断而非记录 `FALLBACK_ELLIPSE_DIVERGENCE`，且 `quality.compare()` 独立调用时无椭圆回退标记；`quality.components()` 以精确 `v * 5 >= largest` 判定次主体，当次主体恰好在 20% 附近发生 1 像素抖动（如 200 vs 199 px）会触发 `lost=1`（见 `test_f09_quality_secondary_boundary_and_selftest_bugs`）。
  3. `native/selftest.mjs:377-379` 用形态学前 `a.mask` 计算 `areaRel`（应为最终蒙版 `a.sdf > 0`），遗漏第 5 阶段发丝/远场检查，且第 391 行模板字符串漏写 `$`。
  4. `replay.plan(real=True)` 仅 4 对（低于 8 对确认线），实拍时延仅作探索描述（与 `ISNET-DML.md` 一致，后续复算须维持该限定）。

### `F-10` [S2 证据限定] 跨进程 Vulkan 竞争边界、`singles()` 峰值显存盲区与 UMA 分类启发式
- **位置**：`synthetic.py:78-145`、`trial.py:185-190`、`native/probe.cpp:1145-1148`
- **说明**：
  1. `synthetic.compete()` 将 Vulkan（`clearroll-host.exe`）与 DirectML（`probe.exe`）分置两个进程，仅验证同卡跨进程 WDDM 竞争，不等价于产品进程内共享显存池的 DML+Vulkan 竞争。
  2. `trial.singles()` 仅在 `h.subject()` 之前与 `unload_task` 之后各采一次 `local_memory()`，未观测单次分割期间的显存峰值。
  3. `probe.cpp:1145` 以 `dedicatedVideoMemoryBytes >= 512 MiB` 划分 `discrete`/`integrated`，会把预留 `>= 512 MiB` UMA 显存的现代核显误标为 `discrete`。

---

## 三、正面确认（未发现问题的关键保护点）

- `replay.py:32` 的 `sorted(seq)[(95 * len(seq) - 1) // 100]` 对所有正整数 `len(seq)` 严格等价于最近秩 `ceil(0.95 * N) - 1`。
- `telemetry.py:51-59` 完整隔离 `TEMP/TMP/USERPROFILE/APPDATA/LOCALAPPDATA/CLEARROLL_TEST_DATA_DIR/WEBVIEW2_USER_DATA_FOLDER`，不污染用户主目录或原片目录。
- `host.py` 的 RPC 帧校验（`test_protocol.py`）与 `replay.py` 的 `unique` 重复键拦截有效阻止协议/JSON 歧义。
- `trial.py:219-222` 对交替不同输入的概率图哈希做了跨输入碰撞检测，能拦截陈旧输出缓冲复用。
