# DIR-17 双轴分块状态延续 CPU 原型（tiled17）

本文件只说明本次新增的三个文件：

- `tiled17.py`：独立 CPU 合成 FP32 双轴分块状态延续原型。
- `test_tiled17.py`：纯离线 CPU 单测（不启动子进程、GPU、Vulkan、设备或网络）。
- `TILED.md`：本说明。

动态验证统一通过 `experiment_gate.py` 串行双锁执行。

## 1. 目标与非目标

目标是验证：在 **37×341 非整除小图**上，对横轴（x）和纵轴（y）都做真实分块，
通过跨块携带精确的 binary32 双浮点（double-float）IIR 状态，在 CPU 上得到与
独立全幅参考 **逐位（按 IEEE binary32 原始字节，含符号零）一致** 的最终输出。

非目标与边界：

- 只是 CPU Python 合成原型，不是 GPU/Vulkan/设备实现，不做性能、带宽、
  占用率或溢写推断。
- 不把预算或逻辑字节模型当作实测内存/显存；不授权大图、产品默认改动或
  生产准入。
- 只对测试覆盖的合成输入、过滤器和分块几何声明逐位一致；不外推到任意
  大图、任意浮点环境或任意分块顺序。
- 不实现或暗示任何 GPU 分块调度、实际显存分配或真实设备边界。

## 2. 复用 iir11 数学与合成用例

`tiled17.py` 复用 `iir11` 的既有数学与校验：

- `iir11._prepare_coefficients`：3 通道系数双浮点对与 `active_effective`。
- `iir11._df_mul_f`、`iir11._df_mul`、`iir11._df_add`：与全幅参考相同的
  binary32 双浮点递推运算。
- `iir11.mix_accumulate`：最终与旧 accumulator 混合的精确 FP32 步骤。
- `iir11.input_arrays` / `iir11.run_full_output`：合成输入与独立全幅参考。

默认合成用例 `default_case()`：

- 尺寸：`37×341`（`width=37, height=341`），混合模式 seed 2026，输入与
  `old_acc` 来自 `iir11.input_arrays`。
- 非平凡过滤器：`sigmas=(3.2, 6.0, 10.0)`，
  `active=(True, True, True)`，`weight=(0.25, 0.5, 0.75)`，
  `fused_fma=True`。
- 默认分块：`tile_width=17, tile_height=23`，两个方向都不整除：
  - x 分块 `[0,17) [17,34) [34,37)`，尾带宽度 3，接缝 x=17、34；
  - y 分块 15 块，最后一块 `[322,341)`，尾带高度 19，接缝 y=23、46、…、322；
  - 共 `3×15=45` 个真实 tile，端点、尾带和 16 条接缝都在测试中逐位核对。

单通道非平凡过滤器测试使用
`sigmas=(2.5, 0.0, 0.0)`、`active=(True, False, False)`、
`weight=(0.5, 0.5, 0.5)` 和 `tile_width=11, tile_height=13`
（x 尾宽 4，y 尾高 3，接缝 x=11/22/33，y=…/338），同时验证关闭通道只做
`mix_accumulate(old_acc, weight, frame)` 的旁路。

## 3. 双轴分块状态延续算法

### 3.1 横向（x 轴）分块

对每一行、每个有效通道，按 x 方向 tile 进行两遍：

1. **前向扫描**：从左到右逐 tile 用 `iir11` 双浮点递推计算前向状态
   `(w1,w2,w3)` 与当前行前向输出 `fwd_row`；在每个 x tile 边界记录并携带
   精确状态 `(w1,w2,w3)`（`rec_hf`）。
2. **后向扫描**：从最右 tile 到最左 tile，直接读取该行前向输出 `fwd_row`
   并以 `(y1,y2,y3)` 做后向递推；最右 tile 的初值来自该行最右列前向输出
   `last_forward`，向左逐 tile 携带精确后向状态 `right_carry`（`rec_hb`）。

横向输出写入水平平面临时存储（内存 arena 或可选 `tempfile.TemporaryFile`）。
关闭通道直接复制输入值（与 `iir11._horizontal_plane` 一致）。

### 3.2 纵向（y 轴）分块

从临时水平平面逐行读取，按 y 方向 tile 进行两遍：

1. **前向扫描**：从上到下逐行计算纵向双浮点递推，在每个 y tile 边界记录并
   携带精确前向状态（`rec_vf`），并记录底行前向输出 `bottom_forward`。
   每行纵向前向输出 `vertical_row` 按行 **原地覆盖** 水平平面临时存储
   （内存 arena 或同一 `TemporaryFile` 的同一行偏移），因此水平平面不再
   需要额外一份完整副本，临时存储仍为 `O(width*height)` 且可回收。
2. **后向扫描**：从最底 tile 到最顶 tile 读取已覆盖为纵向前向平面的临时
   存储行：
   - 最底 tile 用 `bottom_forward` 初始化 `(y1,y2,y3)`，向上逐 tile 携带
     精确后向状态 `backward_state`（`rec_vb`）；
   - 最终用 `iir11.mix_accumulate(old_acc, weight, v[0])` 写入输出。

关闭通道旁路为 `mix_accumulate(old_acc, weight, source)`，与全幅参考一致。

### 3.3 跨块携带与负控

报告中的 `cross_tile_carries` 统计四类状态的数量、字数、非零字数及 SHA-256：

- `horizontal_forward` / `horizontal_backward`：行数 × (x_tiles-1) × 有效通道数；
- `vertical_forward` / `vertical_backward`：`y_tiles-1` 个边界 × 有效行数。

`run_tiled(..., fault=...)` 提供两个负控：

- `reset_x_carry`：在横向后向扫描的每个非最右 tile 重置携带状态；
- `reset_y_carry`：在纵向后向扫描的每个非最底 tile 重置携带状态。

正常分块必须与全幅参考逐位一致；负控必须在接缝附近产生非零 mismatch。

`run_tiled(..., collect_carry_states=True)` 额外返回每个内部接缝的六字
（6 个 binary32 字）状态映射 `carry_states[(axis, "+"|"-", seam)]`：

- `("x", "+", s)`：横向前向在接缝 `s` 之前（处理完 `x=s-1`）的逐行/逐通道状态；
- `("x", "-", s)`：横向后向处理完接缝右侧首列 `x=s` 后的状态；
- `("y", "+", s)`：纵向前向在接缝 `s` 之前（处理完 `y=s-1`）的逐列/逐通道状态；
- `("y", "-", s)`：纵向后向处理完接缝下方首行 `y=s` 后的状态。

该映射是可选调试/报告数据，不计入 arena 工作集或外部数组存储；
`carry_state_report_bytes` 单独记录其逻辑字节。测试用 `iir11` 全幅
`trace_states=True` 及转置列参考逐字核对全部状态字。

## 4. 可回收临时存储、工作集与外存

`TempArena` 以逻辑字节（每字 4 字节）记录临时缓冲区：

- `iir11._validate_buffer` 生成的全幅校验副本 `validated_frame` /
  `validated_accumulator`（通过 `adopt` 纳入计数；帧副本横向结束后释放，
  accumulator 副本纵向结束后释放）；
- 水平输出行缓冲 `horizontal_row` 与水平前向输出行缓冲
  `horizontal_forward_row`（横向结束后释放）；
- 纵向读行缓冲 `row_read_buffer`（`array('f')`，按行原地填充，不产生
  逐行新列表副本）与输出行缓冲 `vertical_row`；
- 纵向状态 `vertical_forward_state`、`vertical_bottom_forward`、
  `vertical_backward_state`。

当前实现不再保存 `left_states` 列表，也不构造 `vals` 聚合列表；状态摘要
直接从状态数组按六字记录，`read_row` 复用同一个 arena 追踪的 `row_read`
缓冲。`working_set.buffer_breakdown` 列出上述各缓冲的逻辑字节，
`includes`/`excludes` 显式列出计入与排除项；小规模 Python 元组/簿记开销
在局限中说明为未计入。

运行结束断言 `live_bytes == 0`、`allocated_bytes == reclaimed_bytes`、
`live_buffers == []`。水平平面临时存储有两种模式：

- `memory_arena`（默认）：水平平面通过 arena 分配，纵向结束后释放并计入
  `working_set.peak_bytes`，且只在工作集计一次；
  `external_storage.temporary_storage_bytes == 0`，
  `temporary_storage.accounted_in == "working_set"`；
- `tempfile`（`use_temp_file=True`）：水平平面写入 `TemporaryFile`，不占
  该 arena 工作集，且只计入 `external_storage.temporary_storage_bytes`，
  `temporary_storage.accounted_in == "external_storage"`；
  纵向前向扫描在同一文件同一行偏移原地覆盖为纵向前向平面；
  `temporary_storage.temp_file_write_bytes` 记录两次行写入的累计字节，
  `temp_file_bytes` 记录文件存储量 `O(width*height)`；文件在运行结束时
  关闭并由 OS tempfile 机制回收。

`accounting` 汇总 `working_set_peak_bytes`、`external_array_bytes`、
`external_temp_bytes` 与 `combined_logical_bytes`，并固定
`horizontal_plane_double_counted=False`：水平平面在 `memory_arena` 模式只
进入工作集，在 `tempfile` 模式只进入外部存储，绝不同时计入两处；调用方
input/accumulator/output 数组也只进入外部存储。

报告字段：

- `working_set`：`allocated_bytes`、`reclaimed_bytes`、`peak_bytes`、
  `live_bytes`、`live_buffers`、`buffer_breakdown`、`includes`、`excludes`、
  `horizontal_plane_accounted_here`、`model_only=True`、`measured=False`。
- `temporary_storage`：模式、字节数、`accounted_in`、是否回收/关闭、临时
  文件字节数与累计写入字节数。
- `external_storage`：输入、旧 accumulator、输出数组的逻辑字节数、
  `temporary_storage_bytes`（仅 tempfile 模式非零）、`total_external_bytes`。
- `accounting`：工作集峰值、外部数组、外部临时字节、无重复计数的合计逻辑
  字节。
- `endpoint_tail_seam`：x/y 接缝、尾带宽高、端点行列字数。

这些都是 **逻辑模型字节**，不是进程 RSS 或设备实测；Python 列表对象开销
未计入。`memory_arena` 模式下水平平面本身是 `O(width*height)` 临时存储，
因此工作集峰值包含它；`tempfile` 模式把该部分转为外部临时文件，工作集峰值
降低，但外部存储仍为 `O(width*height)`。

## 5. 验证方式（由主控离线执行）

`test_tiled17.py` 覆盖：

1. 默认 37×341 用例在 17×23 分块下与独立 `iir11.run_full_output` 全幅参考
   按原始 binary32 字节逐位一致；首末行、首末列、尾带 tile、全部 x/y 接缝
   均单独核对。
2. 单通道非平凡过滤器 + 11×13 分块（两个方向均非整除）逐位一致，并核对
   关闭通道旁路。
3. 四类跨块携带计数、非零状态与摘要；`reset_x_carry`/`reset_y_carry`
   负控产生 mismatch；`collect_carry_states=True` 时逐字核对每条内部接缝的
   六字前向/后向状态与独立全幅 trace 一致。
4. `memory_arena` 与 `tempfile` 两种临时存储模式的回收、工作集、外部存储
   与临时文件关闭；`tempfile` 模式工作集峰值低于内存模式，且纵向前向平面
   原地覆盖水平平面而不增加一份完整临时平面。
5. 输入、分块、fault、accumulator 别名等参数校验；默认报告明确
   `model_only=True`、`measured=False`、`budget_measured=False`、
   `large_image_authorized=False` 与限制清单。
6. QA17-10 严格校验：`bitwise_compare` 与 `endpoint_tail_seam_report` 拒绝
   空数组、长度不等、同长但长度不等于 `3*width*height`（双短/双长）、
   非有限值、布尔值、float32 溢出与大整数；`all_exact` 同时核对
   `compare["all_finite"]`。
7. QA17-11 记账校验：工作集包含 `_validate_buffer` 全幅副本、
   `row_read_buffer`、行/状态缓冲，`buffer_breakdown` 可逐项核对；
   `memory_arena` 模式下水平平面只在工作集，`external_storage` 临时字节为 0；
   `tempfile` 模式下只在外部存储，工作集不重复计入；`accounting` 合计等于
   工作集峰值 + 外部总字节，`horizontal_plane_double_counted=False`。

## 6. 接口摘要

- `tiling_plan(width, height, tile_width, tile_height)`：返回 tile 网格、
  x/y 范围、接缝、端点/尾带字数。
- `synthetic_case(...)` / `default_case()`：构造 37×341 合成用例。
- `reference_full(...)`：调用 `iir11.run_full_output` 的独立全幅参考。
- `run_tiled(frame, width, height, sigmas, active,
  weight=(0.25, 0.5, 0.75),
  accumulator=None, *, tile_width=17, tile_height=23, fused_fma=True,
  use_temp_file=False, temp_dir=None, fault=None,
  collect_carry_states=False)`：返回
  `{"output": [...], "report": {...}}`。
- `bitwise_compare(actual, expected)`：严格校验非空、等长、有限、非布尔、
  无 float32 溢出的 binary32 字列表后按原始字节比较。
- `endpoint_tail_seam_report(actual, expected, width, height,
  tile_width, tile_height)`：先校验几何字数等于 `3*width*height` 及上述
  字校验，再输出端点、尾带、接缝逐位报告，`all_exact` 包含 `all_finite`。

## 7. 明确局限

- CPU Python 原型；没有 GPU/Vulkan/设备执行、提交、监测或性能测量。
- 仅覆盖合成 37×341 小图及测试过滤器/分块；不授权大图或产品默认变更。
- 逻辑字节不是实测内存；不含 Python 对象开销、分配器碎片或系统页行为。
- 工作集/外部存储记账覆盖已列出的验证副本、读行缓冲、行/状态缓冲与临时
  文件；小规模 Python 簿记/元组未计入；水平平面只计一次、不重复计数。
- 不推断 spill、occupancy、带宽或真实设备工作集；预算数字不是实测。
- 水平平面临时存储为 `O(width*height)`；内存模式会把它保留到纵向结束，
  `tempfile` 模式只是转为外部临时文件，并未消除该量级。
- 逐位一致性只在 `iir11` 同款 binary32 双浮点算术与已测试用例/分块下验证。
