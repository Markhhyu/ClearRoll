# RAW-02H 操作协议 · minilab NumPy FP32 节点回放（D）

## 范围与边界

仅研究、仅合成与公开资源；不改产品、构建、运行时资源或默认值；不跑 GPU；不访问私有图、原始日志或旧实验目录（含 RAW-02G 输出）；不预设 LUT 有错。正式 LUT 身份、实际采集与纸 CMY 之后 XYZ 主表由 C 负责，A 冻结前只做合成自测；本轮 D 独占 `engine/tests/imaging_next/raw02h/raw02h_replay.py`、`test_raw02h_replay.py` 与本文件。所有动态（含 CPU 测试）经统一 `experiment_gate.py --run run_4c3bf7b875aa-H-D-* --kind test --wait 1800` 执行。

## 实现映射（`engine/src/shaders/vulkan/spk_minilab.comp`）

默认 buffer 三线性路径；`SPK_LUT_IMAGE` 的 `texelFetch` 路径使用相同角点顺序与标量展开式，`SPK_LUT_LINEAR` 的硬件 sampler 归一化坐标路径不在本回放内。输入/常量/输出均为 NumPy FP32；float64 输入先转 FP32；复数、非有限输入或非有限中间值显式 `ValueError`，不静默传播。

### 常量绑定（`constants` 字典，均为一维展平 `numpy.float32`）

| 键 | Vulkan 绑定 | 布局与长度 | 推导 |
| --- | --- | --- | --- |
| `chd` | `ChannelDensity` | `3*NL`（按 `(NL,3)` 行主序） | NL 由长度/3 推 |
| `ixs` | `IllumSens` | `3*NL` | 长度须等于 `chd` |
| `base` | `BaseDensity` | `NL` | 长度须等于 NL |
| `ep` | `Epilogue` | 6（增益 0..2、偏移 3..5） | 固定长度 6 |
| `x` | `XAxis` | `3*K`（`(K,3)` 交错） | K 由长度/3 推；逐通道非降 |
| `inv` | `InverseSteps` | `3*(K-1)`（`(K-1,3)` 交错） | 严格等于 `3*(K-1)`；K=1 为空 |
| `y` | `YAxis` | `3*K` | 长度须等于 `x` |
| `lo` | `Lo` | 3 | 固定长度 3 |
| `inv_span` | `InvSpan` | 3 | 固定长度 3，必须严格为正 |

`lut` 形状 `(S,S,S,3)`，`S>=1`；按 shader 行主序 `lut[i,j,k,ch]`，其中 `i=q0` 对应通道 0、`j=q1` 对应通道 1、`k=q2` 对应通道 2。额外未知键忽略。

### 逐级公式与轴序

1. 底片光谱积分：`d_l = c0*chd[l,0] + c1*chd[l,1] + c2*chd[l,2] + base[l]`，`t_l = exp2(-d_l * 3.321928094887362)`，按 `l` 升序逐项累加 `a_ch += t_l * ixs[l,ch]`（与 shader 循环同序）。
2. 放大机增益偏移和取对数：`v_ch = log(max(a_ch*ep[ch] + ep[3+ch], 0) + 1e-10) / log(10)`（FP32）。
3. 曲线：逐通道 `interpolate`；先判 `v <= x[0,ch] -> y[0,ch]`，再判 `v >= x[K-1,ch] -> y[K-1,ch]`；内部用右偏二分（`x[mid] <= v` 时 `lo=mid+1`，否则 `hi=mid`），`low=lo-1`，`frac=(v-x[low])*inv[low]`，`positive=y[low]+frac*(y[low+1]-y[low])`。`x` 逐通道须非降（允许重复：真实表由 double 1e-9 步距转 FP32 可出现重复），右偏查找选最右重复节点；`inv` 严格为 `(K-1)*3`（对应 K-1 段，K=1 时为空），不是 K*3；不假设等步长；`K=1` 恒返回该通道唯一 y。
4. 表域：`raw=(positive-lo)*inv_span`（归一化未钳）；`clamped=clamp(raw,0,1)`；`outside=(raw<0)|(raw>1)`（逐通道，端点 0/1 在域内）；`q=clamped*(S-1)`（格单位）；`cell=floor(q)`（int64 底点 `[i0,j0,k0]`）；`frac=q-cell`。
5. 顶点/权重：`i1=min(i0+1,S-1)`、`j1=min(j0+1,S-1)`、`k1=min(k0+1,S-1)`；`vertices` 按 `000,001,010,011,100,101,110,111`（第一/二/三位分别对应 q0/q1/q2，k 变化最快），`weights` 同序为 `w0*vv0*u0, w0*vv0*u1, w0*vv1*u0, w0*vv1*u1, w1*vv0*u0, w1*vv0*u1, w1*vv1*u0, w1*vv1*u1`（`w0=1-fx,w1=fx` 等）。
6. `paper` 按 shader 标量展开顺序：先 `u`（q2）混 c000/c001 等，再 `vv`（q1），最后 `w`（q0）；不是先做通用矩阵乘法。

## 接口

### `replay(negative, constants, lut) -> dict[str, ndarray]`

- `negative`: `(N,3)` CMY 密度（N 可为 0）。
- `constants`: 上表全部 9 个键；`lut`: `(S,S,S,3)`。
- 返回键：`a, v, positive, raw, clamped, outside, q, cell, frac, paper` 各 `(N,3)`；`vertices` `(N,8,3)`；`weights` `(N,8)`。浮点键为 FP32，`outside` 为 bool，`cell` 为 int64。`a` 与 `v` 为曲线前阶段，`raw` 为未钳归一化坐标，`q` 为格单位，`cell/frac/vertices/weights/paper` 为三线性阶段。

### `sample(positive, constants, lut) -> dict[str, ndarray]`

`positive` 为曲线后 `(N,3)` log-positive；`constants` 至少提供 `lo`/`inv_span`（完整字典亦可，其余键忽略）；返回 `positive, raw, clamped, outside, q, cell, frac, paper, vertices, weights`。供中性轴、固定坐标轨迹与逐级对照。

### 逐级辅助接口

- `epilogue(negative, constants) -> {"a": (N,3), "v": (N,3)}`：仅底片光谱积分/放大机增益偏移和取对数，`constants` 至少含 `chd, ixs, base, ep`。
- `interpolate(v, constants) -> (N,3)`：仅逐通道曲线，`constants` 至少含 `x, inv, y`。
- `stage_residuals(result, reference, keys=None) -> dict[str, dict]`（别名 `residuals`）：默认比较两字典在 `REPLAY_KEYS` 中的公共键；每个阶段报告 `shape_ok, exact, differing_count, total_count, max_abs, mean_abs, result_finite, reference_finite, finite, result_dtype, reference_dtype`。浮点阶段用 FP64 计算 FP32 差的幅值；bool/int 阶段按不等计数；形状不匹配不抛异常而是标记 `shape_ok=false`；显式 `keys` 缺失则 `ValueError`。

### 校验

- 缺键、常量非一维、长度不匹配（含 `inv` 不等于 `3*(K-1)`）、`x` 逐通道下降、`inv_span` 非正、`lut` 形状/通道数错误、`negative`/`positive` 非 `(N,3)`、复数、非有限输入或中间值（`d`、`-d*log2(10)` 指数、`t`、`a/v/positive/raw/q/paper`，以及 `a*gain+offset` 在被 `max(...,0)` 掩盖前的响应）均抛 `ValueError`。
- `N=0` 返回对应空形状；不修改输入数组；输出 FP32（`outside` bool、`cell` int64）。

## 合成自测与证据

`test_raw02h_replay.py` 仅用内存合成常量/LUT，不读任何私有图、LUT 文件、旧实验目录或 GPU。覆盖：

- 输出键/形状/dtype、权重和为 1、`paper` 与顶点权重重建一致；
- 轴序（不对称 LUT 的 cell、8 顶点顺序、权重顺序与标量 `paper`）；
- 曲线端点、非均匀步长 `inv`、严格 `3*(K-1)` 长度（拒绝旧 K*3）、`x` 非降/重复右偏、`K=1` 空 `inv`、逐通道不串轴、`inv_span` 非正拒绝；
- 解析表与中性轴（单调恒等/线性表）；`epilogue` 解析公式与负响应钳制；
- 域边界：raw 小于/等于/大于 0/1，`outside`、`clamped`、`q`、`cell`、`frac`、角点夹取；
- 非有限输入/常量/LUT、错误形状/长度/缺键、复数、溢出中间值显式拒绝；正/反测试覆盖大有限 `c*chd` 正溢出、有限 `d` 但 `-d*log2(10)` 溢出、`exp2` 上溢、`a*gain+offset` 为 ±inf（含 `-inf` 在 `maximum` 前拒绝）以及合法负响应钳制、`exp2` 下溢与有限大响应仍接受；
- 与独立标量参考实现逐样本对照；`sample` 与 `replay` 下游逐键相等；`epilogue`/`interpolate` 阶段一致性；`stage_residuals` 精确/扰动/bool/int/形状不匹配/非有限/空数组；float64 输入转 FP32；空批。

统一门禁合成测试 `run_4c3bf7b875aa-H-D-05`：14/14 通过（exit 0）。A 冻结且 C 采集完成后，在 D 隔离目录仅使用 C 主树暂存的 `RAW02H-CONSTANTS.csv`、`RAW02H-PATH.csv`、`RAW02H-ID.json` 与 D 树公开 LUT（`kodak_portra_400__kodak_portra_endura_pp.lut3d`，文件摘要与头信息同 ID 一致）调用 `replay`/`sample` 对 16 个实际代表点回放（门禁 `run_4c3bf7b875aa-H-D-06` exit 0）：与 `trace_a/v/positive/raw/q` 及 `gpu_paper` 的逐级最大绝对误差为 a `1.788e-7`、v `6.333e-8`、positive `2.384e-7`、raw `1.007e-7`、q `6.445e-6`、paper `1.907e-6`；`sample` 与 `replay` 下游逐键最大差 0，`outside`/`cell` 不一致 0。边界：以上仅为 16 个代表点（r/k/l 各 `gray_-8..-4` 与 `u/uniform`），不等同全 1920 点或全样本验收；q 门槛保持 `1e-5` 不变；`l/gray_-8` 块全样本已知 7 点超 q `1e-5`（代表点 q 误差 `6.445e-6`，块内最坏 `1.934e-5`），ID `coordinate_exceptions` 为 `l/gray_-8: 7`，`strict_paper_exceptions` 仍列 `k/gray_-8`、`l/gray_-8`、`l/gray_-7`、`l/gray_-5`。本次未跑 GPU、未访问本机采集/原始日志/真实图像/旧目录、未改代码；实际 GPU 执行与归因见集成 RAW02H.md。

术语说明：本文中的“底片光谱积分”“放大机增益偏移和取对数”仅指 D 阶段的 NumPy FP32 离线回放节点命名；实际 GPU 执行与归因见集成 RAW02H.md。
