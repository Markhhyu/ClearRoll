# RAW-02I 操作协议 · 暗端局部可回退候选（D）

## 范围与边界

仅研究、仅合成与公开资源；限 `kodak_portra_400__kodak_portra_endura_pp.lut3d`（Portra 400 → Portra Endura，ProPhoto RGB，65³）暗端局部，一个可回退候选，先冻结后验证；不改产品、默认、原表文件、实测资料或光学参考；不跑 GPU、不访问私人照片、真实路径映射、旧实验目录或原始日志。旧 H 原 `l/gray_-8` 7 点 q FAIL 与 `k/gray_-8`、`l/gray_-8`、`l/gray_-7`、`l/gray_-5` 四块纸面严档例外保留，q 门槛 `1e-5`、纸面 `1e-5`（严档 `2e-6`）等阈值不变，不增加或放宽。正式生成/验证（连续等分量剖面、实际恢复、边界与彩色光学保护）由 C/A 独立执行，且待 A 独立先验冻结、C 确认后才进行；本轮仅冻结设计、静态工具与合成正反例，不查看保护结果、不调参、不试第二个候选；算法不通过则原样收口。冻结算法、11 格与 48 顶点固定不变；正式 `generate`/`apply`/`verify`/`rollback`/`changes`/`identity` 必须核对公开 H 文件 SHA-256 身份，非法同头异表一律拒绝；合成单测通过内部低层函数接合成表，不触正式 H 文件生成。

历史阶段说明：本文开头及中段出现的“待冻结/待放行/待 A 先验冻结、C 确认”等表述记录前期阶段；A 先验已冻结、C 已放行离线单候选正式生成，正式生成与复验见文末，后续 G3 合成验证结论亦见文末及集成 `RAW02I.md`。

本文件与 `engine/tests/imaging_next/raw02i/{candidate.py,test_candidate.py}` 为 D 独占文件；冻结书与合成/分析输出仅写仓外 D 隔离输出目录。

## 问题核查与参考边界

公开 `RAW02H.md`/`RAW02H-OPS.md` 与 `RAW02H-CORNERS.csv`、`RAW02H-PATH.csv`、`RAW02H-SECTION.csv` 表明：暗端第一格 `(0,0,0)` 混合角点 010/100/110 的扫描 Y 约 0.00707–0.00730，高于已知暗端全部光学参考 Y（`RAW02G-PATCHES.csv` 中 `o/t/v` 模式最大 `t/gray_-4` 0.006104609）；000/001/111 近已知 `v/gray_-8/-5`，中心 Y 0.005481916，无同坐标实测光学参考。

**未知参考不杜撰**：光学参考只在已测 patch 输入上存在；问题格 8 个角点与中心的网格坐标没有对应实测光学参考，不把最近邻、插值或包络伪造成参考值，也不用其作为候选目标。已知 `o/t/v` 暗端灰阶参考 Y 单调上升，仅用于确认方向与边界。问题格混合角点偏亮导致三线性纸面密度出现格内亮峰。

**剖面步长与测量口径**：H `RAW02H-SECTION.csv` 只有 65 行（`index` 0..4，步长 0.0625 格单位），每条剖面 64 步，仅作暗端振荡的定性证据。冻结书/分析中的 148 个负步进不是 H 的 64 步剖面计数，而是 D 自有加密再采样：q0 在 [0,4] 线性取 1601 点（1600 个区间，Δq0=0.0025 格单位），q1=q0·inv_span[1]/inv_span[0]、q2=q0·inv_span[2]/inv_span[0]，以 81 波长 FP32 顺序扫描计算 XYZ 第二分量 Y，统计相邻采样满足 `Y_{n+1} < Y_n - 1e-12` 的步数。

**块中位数与代表点区分**：H 报告的相邻灰阶回落表是每块 36 点的块中位数（例如 r −6→−5 ΔY=−0.000576821、k +0.5 −7→−6 ΔY=−0.000419985、l −0.5 −6→−5 ΔY=−0.000420971）；本协议冻结书/分析引用的实际回落对 Y 来自 `RAW02H-PATH.csv` 的代表点 `gpu_xyz_1`（r/gray_-6→-5 0.005519405→0.004942567；k/gray_-7→-6 0.005099323→0.004679334；l/gray_-6→-5 0.005099323→0.004678351），不是块中位数。两者方向一致但数值不同，冻结邻域由加密等分量剖面负步进格与代表点回落线段格并集确定，不把代表点或块中位数混用。

## 冻结最小必要邻域

取等分量暗端剖面 q0∈[0,4] 出现负 Y 步进的所有格与实际回落对线段穿过的所有格之并集，共 11 格、48 顶点：

- 冻结格：`(0,0,0),(1,0,0),(1,0,1),(1,1,1),(2,1,1),(2,1,2),(2,2,2),(3,2,2),(3,2,3),(3,3,3),(4,3,3)`。
- 冻结顶点为上述格的全部 8 角点并集（48 个，按 `(i,j,k)` 升序）；具体清单见冻结书及 `candidate.frozen_vertices()`。
- 冻结区外所有字节（含 28 字节头与全部未列顶点）逐位不变；冻结区内对角顶点 `(t,t,t), t=0..4` 保留原字节不变；仅冻结区内非对角顶点可改写。

## 唯一算法（冻结，不调参）

算法身份：`RAW02I-D-dark-end-diagonal-envelope-clamp-v1`。

1. 输入 `source: bytes`：必须为 `28 + 65³×3×4` 字节，头 28 字节等于公开 `RAW02H-ID.json` 的 side/lo/hi 域头，payload 为有限小端 FP32 `(65,65,65,3)`；不修改输入。
2. 公开常量从仓库读：`docs/imaging-next/RAW02H-CONSTANTS.csv` 的 `inv_span`、`lo`、`scan_chd`、`scan_base`、`scan_ixs`、`scan_ep`（以及全部已加载公开 FP32 常量）；每个常量按小端 FP32 字节 SHA-256 逐一比对 `docs/imaging-next/RAW02H-ID.json` 的 `constants`，形状/长度/有限性合法但摘要不符（含扫描常量被同形有限值替换）一律拒绝；域与表身份取 `RAW02H-ID.json`；扫描 Y 按 RAW-02H 的 81 波长 FP32 顺序累加（与 `raw02h_evidence.scan` 相同），不使用 GPU 或旧实验数据。
3. 以原表自身中性暗对角顶点 `D_t = source_lut[t,t,t]`（`t=0..5`）为包络锚点。对冻结区非对角顶点 `v=(i,j,k)`：
   - `r1 = float32(inv_span[1]/inv_span[0])`、`r2 = float32(inv_span[2]/inv_span[0])`；
   - `u = (i + j/r1 + k/r2) / (1 + 1/r1 + 1/r2)`；
   - `t0=floor(u)` 夹取到 0..4，`w=u-t0`，`D_u = (1-w)D_t0 + w D_t1`（FP32）；
   - `Y_target = scan_y(D_u)`，`Y_orig = scan_y(P_orig)`。
4. 若 `Y_orig <= Y_target`：该顶点保持原字节。若 `Y_orig > Y_target`：对三通道相同的纸面密度偏移 `δ>=0` 做确定性二分（保留通道差，不直接中性化）：
   - `low=0.0`、`high=1.0`；若 `scan_y((P_orig+high).astype(float32)) > Y_target` 则 `high*=2.0`，上限 `64.0`；仍不可达则 `ValueError`；
   - 固定 64 次二分：`mid=(low+high)/2`，若 `scan_y((P_orig+mid).astype(float32)) > Y_target` 则 `low=mid`，否则 `high=mid`；
   - 取 `δ=high`，`P_new = (P_orig.astype(float64)+δ).astype(float32)`，仅写回该顶点 12 字节。
5. 输出复制输入全部字节，仅覆盖实际改变的冻结非对角顶点 12 字节；头、冻结区外、冻结对角顶点逐位保持；确定性、无随机、无外部状态。
6. 旧 H 验收边界、阈值与例外保持不动；候选不声称修复旧 H 例外。

## 接口与工具

- 最小接口：`generate(source: bytes) -> bytes`（公开常量从仓库读；不修改原表；正式调用必须通过公开 H 文件 SHA-256 身份校验，同头异表拒绝）。
- `frozen_cells() -> tuple`、`frozen_vertices() -> tuple`：冻结格与 48 顶点清单。
- `public_header() -> bytes`：公开 28 字节域头（供合成源构造与校验）。
- `changes(source, candidate) -> list[dict]`：按 `(i,j,k)` 升序返回实际修改点，含旧/新 FP32 值与 12 字节十六进制；若候选改了冻结区外或冻结对角顶点则拒绝；正式调用要求公开 H 文件 SHA-256 身份。
- `identity(source, candidate=None) -> dict`：确定性身份（算法名、公开表名/文件摘要、头/源/输出摘要、冻结区/修改清单摘要、修改数、冻结格列表）；未给 candidate 时生成；正式调用要求公开 H 文件 SHA-256 身份。
- `apply(source, destination) -> dict`：非覆盖应用；目标已存在直接 `FileExistsError` 且不改原文件；写入后回读核对，返回身份与写入字节数；正式调用要求公开 H 文件 SHA-256 身份。
- `verify(source, candidate) -> dict`：校验长度/头/有限性/仅冻结顶点/对角保持/确定性重生成一致/回退还原；不通过抛 `ValueError`；正式调用要求公开 H 文件 SHA-256 身份。
- `rollback(source, candidate) -> bytes`：从 source 恢复全部冻结顶点并校验逐字节还原 source；篡改冻结区外或头时拒绝；正式调用要求公开 H 文件 SHA-256 身份。
- 合成单测内部低层入口：`_generate_detail`、`_changes`、`_identity`、`_verify`、`_apply`、`_rollback` 的 `require_public_hash=False` 仅用于合成表；公开函数不提供绕过身份校验的开关。

## 合成自测与边界

`test_candidate.py` 仅用公开头/常量与合成 65³ payload，不读私人图、原日志、旧实验目录或 GPU；可执行正反例覆盖：

- 正例：合成亮混合角点被统一密度偏移压到原表对角包络；通道差保持；头、冻结区外、冻结对角顶点逐位不变；修改点清单与输出字节一致；重复生成逐字节相同；身份确定性；`verify`/`rollback` 通过。
- 反例/边界：已等于包络或比包络更暗的合成源生成结果逐字节不变（零修改）；非覆盖应用拒绝已存在目标且保留原内容；冻结区外/头/对角篡改被 `changes`/`verify` 拒绝；冻结非对角篡改被确定性 `verify` 拒绝但可由 `rollback` 还原 source；错误类型/长度/头/非有限源与输出拒绝；同头异表（合成 payload 带公开头但 SHA-256 非公开 H 文件身份）被公开 `generate`/`apply`/`verify`/`rollback`/`changes`/`identity` 一律以 `ValueError` 拒绝，且 `apply` 不创建目标文件。
- 公开常量摘要反例：对每个已加载公开 FP32 常量做同形有限值替换后，`_validate_public_constant_digests` 均以 SHA-256 不符拒绝；`_load_public` 对同形有限但摘要不符的 `scan_chd` 临时副本拒绝（不修改仓库原表或 H 数据）。

统一门禁合成测试 `run_4c3bf7b875aa-I-D-07`：6/6 通过（exit 0）；工具集中修订后 `run_4c3bf7b875aa-I-D-10`：7/7 通过（exit 0，含公开常量摘要不符拒绝）。前期（I-D-07 及之前）未对公开原表运行正式生成，未做连续剖面/实际恢复/边界/彩色光学保护验证，未查看保护结果、未调参；冻结书已落盘 D 隔离目录。

### 正式离线单候选生成（A 先验冻结、C 放行）

在 A 先验冻结且 C 仅放行离线单候选正式生成后，未改数学、代码或参数，按冻结算法 `RAW02I-D-dark-end-diagonal-envelope-clamp-v1`（11 格/48 顶点）用 a6a6793 工具对公开原表 `kodak_portra_400__kodak_portra_endura_pp.lut3d` 正式重现（门禁 `run_4c3bf7b875aa-I-D-08` exit 0）：

- 源 H 文件 SHA-256：`b62650ec01430f17755467b602f6cf10fb887666dbf358f386e7586bb2225d26`（与 `RAW02H-ID.json` `file_sha256` 一致）。
- 候选文件：D 隔离目录 `RAW02I-D-candidate.lut3d`，3,295,528 字节；候选 SHA-256：`cbdb6deef658429c298300ad568cf0901ef1df1438f65e602989e13872e2b478`。
- 修改数：34 个冻结非对角顶点（均在 11 格/48 顶点内；清单见 D 隔离目录 `RAW02I-D-formal-generation.json`）；28 字节头、冻结区外及冻结对角顶点逐位不变。
- 生成两次逐字节一致、身份确定性一致；非覆盖 `apply` 写入成功且二次 `apply` 被 `FileExistsError` 拒绝并保持原文件；`verify` 通过且 `rollback_exact=true`；`rollback` 逐字节还原源 H 文件（源 SHA-256 一致）。
- 同头异表反例（同 28 字节头、不同 payload SHA-256）被公开 `generate`/`changes`/`identity`/`verify`/`rollback`/`apply` 全部以 `ValueError` 拒绝且不创建目标；正式篡改反例中冻结区外/头/对角篡改被 `verify`/`rollback` 拒绝，冻结非对角篡改被确定性 `verify` 拒绝且 `rollback` 仍逐字节还原源文件。
- 工具集中修订后复验（门禁 `run_4c3bf7b875aa-I-D-11` exit 0）：新工具同一版本派生表与 cfce788 记录候选 SHA-256 逐字节一致（`cbdb6deef658429c298300ad568cf0901ef1df1438f65e602989e13872e2b478`），修改数 34；非覆盖应用/verify 通过，回退仍逐字节还原源 H 文件；原候选文件与正式生成记录证据保留未覆盖。
- 边界：仅正式生成/验证该单个冻结候选的离线生成与工具链；未测试任何其他拟议方案、未跑 GPU、未查看 C 结果或保护验证、未调参；连续等分量剖面/实际恢复/边界/彩色光学保护由 C/A 独立验证；旧 H 原 `l/gray_-8` 7 点 q FAIL 与 `k/gray_-8`、`l/gray_-8`、`l/gray_-7`、`l/gray_-5` 四块纸面严档例外及各阈值保持不变；未推送。

### G3 合成验证结论与边界

后续独立合成验证中该单候选 G3 合成失败（合成验证未通过），因此未放行 GPU 或实拍，无相关图册；候选仅保留为离线单候选生成与工具链证据，不采用、不进入产品/默认/资源。合成证据与归因见 `RAW02I.md`；本候选未运行 GPU 或实拍。
