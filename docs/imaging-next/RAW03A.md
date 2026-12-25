# RAW-03A · 关胶片高光触顶与分版压黑的逐阶段探针

[第三版验收](RAW-QUALITY-V3.md) · [RAW-02B 观测](RAW02B.md) · [RAW-02B 数字](RAW02B.json) · [数字摘要](RAW03A.json)

**仅研究，第一阶段工具与合成自测，`product_eligible: false`。** 基线研究线 `71e3088`。本阶段只新增 `engine/tests/imaging_next/raw03a/` 下的研究工具、离树探针、测试和本文件及同名 JSON；没有读取任何实拍、指针、原日志、商业软件或主控私有目录，没有改产品默认、迁移旧作或删除 PV1，也没有推送或开 PR。真实数据运行由协调者 C 在实验门禁和 RAW02B 画质准入下执行；本文中的数字全部来自合成数组或合成阶段目录，不能说明 S01 的画质、噪声或真实细节恢复情况。没有包围曝光真值，不声称恢复了真实高光细节。

## 一、给 C 的最小接口与真实运行法

### 1. 生成并构建离树探针

从基线 `71e3088` 或本任务提交导出一份**仓外全新源码副本**到私有临时目录，不要直接对仓库工作树插桩。然后在仓库根执行：

```text
python -B engine/tests/imaging_next/raw03a/raw03a_instrument.py <fresh_tree>
```

脚本只改 `<fresh_tree>` 中的 7 个文件，并写入 2 个头文件：

- 修改：`engine/src/io/raw_decoder.cpp`、`engine/src/pipeline/engine.cpp`、`engine/src/pipeline/view_process.cpp`、`engine/src/gpu/vulkan_gpu.cpp`、`engine/src/shaders/vulkan/spk_bayer_demosaic.comp`、`engine/src/shaders/vulkan/spk_bayer_rcd.comp`、`engine/src/shaders/vulkan/spk_view_grade_body.glsl`。
- 新增到临时树：`engine/src/io/raw03a_tap.hpp`、`engine/src/pipeline/raw03a_gpu_tap.hpp`。

锚点必须唯一；写入前会一并拒绝：仓库或其他 `.git` 工作树及其内部副本、目标路径及祖先的联接/符号链接重解析点、源文件多硬链接或非普通文件、目标已有探针头、以及已插桩源码；任何拒绝都不写文件。插桩只新增只读回读、每像素钳位标志缓冲与受控映射开关，不改变默认像素算术；`RAW03A_STAGE_DIR` 未设置时所有回读与写文件都是空操作。默认还会套用 RAW01D R-HEAP 的 `bounded+ledger`（VMA 堆上限与审计/阶段日志）；`--bounded-only` 只对 `vulkan_gpu.cpp` 应用 `bounded`，不插桩、不启用 ledger，用于同基线无探针对照。用既有 Windows 构建脚本在该临时树以 Release 构建 `clearroll-host`（原生 RAW、宿主、Vulkan，关闭 LTO），产物只留私有目录，不打包。

本轮在仓外私有目录用 `git archive 71e3088` 导出两份全新树：探针树执行默认插桩（含 R-HEAP `bounded+ledger`），对照树执行 `--bounded-only`。两份都在 `experiment_gate.py build --wait 900` 锁内先确认交流供电、可用物理/提交内存、目标盘余量与无冲突进程，再以 Ninja + MinGW GCC/G++、`Release`、`CMAKE_CXX_SCAN_FOR_MODULES=OFF`、`SPEKTRALAB_ENABLE_LTO=OFF`、`SPEKTRALAB_BUILD_NATIVE_RAW=ON`、`SPEKTRALAB_BUILD_HOST=ON`、`SPEKTRALAB_STATIC_RUNTIME=ON`、`SPEKTRALAB_BUILD_DESKTOP=OFF`、`BUILD_TESTING=OFF`、`-j5` 独立配置与构建，依赖指向只读的 Vulkan-Headers、glslang-16.7.0、LibRaw-0.22.3 与导出编解码目录，`vulkan-1.dll` 用 System32。两个宿主及各自 `engine/resources` 留在仓外产物目录，导入表只含 Windows 系统 DLL；没有运行任何动态 GPU 或桌面操作。

### 1.1 受控映射开关、回执与 R-HEAP

以下环境变量只存在于仓外插桩构建，默认未设置时原生路径完全不变；非法值或越界请求会以错误失败，不会静默降级：

| 变量 | 取值 | 作用 | 限制 |
| --- | --- | --- | --- |
| `RAW03A_DEMOSAIC` | `malvar` / `rcd` / `default` | 强制去马赛克核，覆盖 PV 默认（PV1 Malvar、PV2 RCD） | 仅全幅；`rcd` 需宽高至少 9；半幅拒绝 |
| `RAW03A_OUTPUT` | `lc_off` / `lc_on` / `matrix_only` / `default` | 强制输出变换：cam16ucs 且亮度压缩关/开，或仅 3×3 矩阵不做 cam16 | 仅无胶片、sRGB、`proof_long_edge=0`、非线性输出、非 Cineon |
| 宿主 `decode.raw_mode` | `compatible16` / `headroom` | 原有单变量高光余量开关 | 与 RAW02B 相同 |

每次请求把实际路径写入 `path.json`（含 `demosaic_arm`、`output_arm`、`process_version`、`working_linear`、`grade_kernel`、`matrix_applied`、`gamut_applied`、`gamut_algorithm`、`lightness_compression_active`、`prepack_stage`、`adjustments` 全字段、几何/局部层/LUT 计数），并在设置 `RAW03A_RECEIPT=<私有文件>` 时把同一行追加到该回执日志。`pack.json` 记录 `prepack_stage`（`grade`/`matrix`/`cam16`），分析器据此核对包前浮点阶段并重算 16 位码。R-HEAP 兼容沿用 `RAW01D_HEAPS`（堆高水位、非本地分配与计算计数）和 `RAW01D_STAGES`（阶段池统计）以及 `memory_report` 的 `audit_faults`/`pending_bytes`。

### 2. 运行约定

- 每个宿主进程只做**一次** `open` 加**一次** `render_view` 或 `export_frame`，并为该进程新建空目录作为 `RAW03A_STAGE_DIR`。不要设置 `RAW03A_RUN`（探针支持文件名前缀，但当前分析器按无前缀文件名读取）。同一进程多次请求只保留最后一次，分析器会记录 `multiple_requests_in_process` 警告。
- 探针阶段分析要求：全尺寸 Bayer、`no_film: true`、sRGB 输出、空几何（无裁切、旋转、缩放）、无局部调整、无 3D LUT、无软打样（`proof_long_edge: 0`）。否则 `path_ok` 会报 `geometry_not_empty`、`local_layers_not_supported`、`look_lut_not_supported` 或警告，不能用于归因。
- 真实运行沿用 RAW02B 的准入：`experiment_gate.py` 的 measure 模式、项目双锁、RAW02B 画质准入与排空，一次一个进程，安全线不降。探针额外占用约：每例阶段文件峰值约 2.6–2.8 GB 私有磁盘，GPU 钳位标志缓冲 +132 MiB，宿主回读临时缓冲约 +400 MiB；先按此重新预算再开跑，跑完把阶段目录与临时构建按私有输出清理，禁止上传。
- 对照：用**未插桩**的同一基线构建（或仅 bounded 的无探针对照宿主）跑同一请求与参数，记录导出 TIFF16 的像素字节或 `render_view` 的 RGBA16 载荷，通过 `--actual-sha256`/`--actual-bytes` 交给分析器核对探针 `packed` 阶段与真实出口逐字节一致；同时 C 另核未插桩与插桩构建输出相同。分析器只在本地用摘要比对，脱敏汇总只输出匹配布尔，不带任何实拍、阶段或输出的哈希/摘要值。

### 3. 建议的案例集

| 标签示例 | 请求 | 用途 |
| --- | --- | --- |
| `ar01_pv1_export`、`ar01_pv2_export` | 无胶片同参（对齐 RAW02B `ar01`），PV1 / PV2，`export_frame` TIFF16 sRGB，`compatible16` | 同参触顶：PV1 1,368,181 像素任一通道 65535 对 PV2 零 |
| `ar01_pv2_headroom_export`（可加 PV1） | 与上一行完全相同，仅 `decode.raw_mode: headroom` | 单变量高光余量；检查触顶是否后移、暗部是否变化 |
| `ar01_pv1_preview`、`ar01_pv2_preview` | 同参，`render_view` rgba16 sRGB（`export_intent` 假） | 输出映射：PV1 显示变换（无 cam16）对导出（cam16 且亮度压缩关）；PV2 两端均输出变换（亮度压缩开） |
| `at01_pv1_export`、`at01_pv2_export` | 分版匹配（对齐 RAW02B `at01`）：PV1 `(+0.17, 10, 11, −56, 1)`，PV2 `(+0.18, 4, 13, −45, 1)`，无胶片 TIFF16 sRGB | 分版压黑：PV2 213,655 像素三通道全零对 PV1 零 |
| `at01_pv2_headroom_export` | 与 `at01_pv2_export` 仅换 `decode.raw_mode: headroom` | 分版压黑的单变量高光余量对照 |
| 映射矩阵 | 同一无胶片 sRGB 请求，按 `RAW03A_DEMOSAIC`（`malvar`/`rcd`）× `RAW03A_OUTPUT`（`lc_off`/`lc_on`/`matrix_only`）× `decode.raw_mode`（`compatible16`/`headroom`）逐项单变量运行 | 分离去马赛克核、cam16 亮度压缩、仅矩阵与高光余量；PV1/PV2 保留 Layer2 编码/线性差异，`grade.input_vs_output` 定位对比度前后与钳位 |
| `syn_*` | 用 `raw03a_synth.py --out <私有目录>` 生成合成 DNG，按上述请求跑小图 | 真机前先验路径、阶段文件、像素等价与合法黑边排除 |

`export_frame` 也可换成同尺寸 `render_view` rgba16；只要同例两端请求一致并在回执中记录实际宽度、方向、参数、解码模式、版本和路径。分版匹配的参数只用于 `at01` 描述性对照，不外推到其他图。

### 4. 汇总与归因

所有宿主进程退出后，在仓库根运行分析器（先写清单，只放标签与私有目录，不写进仓库）：

```text
python -B engine/tests/imaging_next/raw03a/raw03a_analyze.py --manifest <private/manifest.json> --out <private/summary.json>
```

清单格式：

```json
{
  "runs": {"ar01_pv1": "private/stage/ar01_pv1", "ar01_pv2": "private/stage/ar01_pv2"},
  "pairs": [["ar01_pv1", "ar01_pv2", "process_version"],
            ["ar01_pv2", "ar01_pv2_headroom", "raw_mode"],
            ["ar01_pv1_preview", "ar01_pv1_export", "output_mapping"],
            ["at01_pv1", "at01_pv2", "process_version"]],
  "actual_sha256": {"ar01_pv1": "<未插桩导出像素字节的 SHA-256>"}
}
```

分析器只输出脱敏计数、比例、阶段位标志、匹配布尔与固定枚举；**不输出任何实拍、阶段或输出的哈希/摘要值**，并拒绝本地路径、像素转储、哈希值、摘要字段或过长数组；白名单由 C 另做。C 把 `summary.json` 回传即可，DeepSeek Harness 据此填 `RAW03A.json` 的 `real_run` 并把归因写入本文；原始阶段文件、哈希和像素留在 C 的私有本地目录，不入库、不上传。

## 二、逐阶段测量内容

| 阶段 | 探针文件 | 记录内容 |
| --- | --- | --- |
| 原始归一化 | `raw.json`、`raw_bayer.u16` | 活跃裁剪 `w×h`、方向输出 `out_w×out_h`、传感器 `raw_w×raw_h` 与四边 margin、`border_pixels`；`cfa`、`black[4]`、`white[4]`、`wb_norm[4]`、`as_shot_wb[4]`、`inv_span`、`scale[4]`、`exposure_restore`、`camera_to_output[9]`；每 CFA 槽 `raw>=white`、`raw<black`、`raw==0`、`raw==black`、`max(raw−black,0)*scale > 1`、信号为零数。合法黑边（活跃裁剪之外）单独计 `legal_border_pixels`，不进入任何活跃区计数；活跃区内真实零值单列 `active_zero_pixels`。 |
| 高光重建 | `highlight.json`、`highlight.f32` | 仅 RCD 路径：`can_recover`、`guided`、`recovered_buffer`；被裁切 CFA 样本数、重建后高于原线性信号/仍等于原信号/等于 1/高于 1 的样本数；Malvar（PV1）无此阶段。 |
| 白平衡与去马赛克 | `demosaic.json`、`demosaic.f32`、`demosaic_flags.json`、`demosaic_flags.u32` | 核实际核名 `malvar`/`rcd`、`headroom`、半幅标志；每像素位标志：相机域 R/G/B 负值、>1、兼容低/高钳位；矩阵后 R/G/B 负值、>1、兼容低/高钳位；高光重建是否改动、本像素 CFA 是否触顶、非有限值。另有矩阵后线性缓冲的负值/超 1/零/一/非有限统计。 |
| 打印前编码（PV1 无胶片） | `print.json`、`print.f32` | 验证 ProPhoto OETF 后的打印缓冲与去马赛克缓冲的 OETF 最大绝对差；记录负值与 >1。PV2 无胶片打印直接等于线性源，不另写文件。 |
| 调色 | `grade.json`、`grade.f32`、`grade_flags.json`、`grade_flags.u32` | 核实际调色核 `spk_view_grade_linear`（PV2 线性，不钳位不量化）或 `spk_view_grade_float`/`spk_view_grade`（PV1 编码域，末尾钳位并量化到 16 位网格）。PV1 位标志记录钳位前 R/G/B 负值、>1、低/高钳位、16 位量化、钳位后任一零/三通道全零/任一 1、非有限值；另算离 16 位网格通道数。 |
| 输出矩阵与色调/色域映射 | `matrix.f32`、`cam16.f32`、`path.json` | 矩阵后（cam16 前）与 cam16 压缩后各自的负值、>1、零、一、最小/最大；记录 `matrix_applied`、`gamut_applied`、`gamut_algorithm`、`lightness_compression_active`、`source_linear`、`grade_kernel`、`export_intent`、`process_version`、`working_linear`、`adjustments_enabled`（缺省与 `view_process` 一致为真）。 |
| 输出限幅与量化 | `pack.json`、`packed.u16` | 用与 `spk_view_pack` 相同的编码/钳位/量化模型从最后浮点阶段重算 16 位码，报告与真实 `packed` 的不一致通道数与最大码差（像素等价）；统计任一通道 65535 的像素数/比例、三通道全零像素数/比例、每通道触顶/零计数、外圈 1/2/4/8/16 像素环与内部的触顶/全零分布；量化前负通道变 0、>1 通道变 65535、NaN 变 0、正小数/近 1 舍入到 0/65535 的通道数。 |

`same_coordinate` 按同坐标统计各阶段掩码到最终触顶/全零的交集，例如 `raw_saturated_to_clip`、`raw_below_black_to_black`、`recovered_used_to_*`、`camera_above_one_to_clip`、`matrix_negative_to_black`、`grade_pre_negative_to_black`、`grade_post_all_zero_to_final_black`、`prepack_negative_to_black`、`prepack_above_one_to_clip`。`first_loss` 给出传感器自身饱和数、各阶段事件计数、首个流水线钳位阶段、首个使像素最终触顶/全零的阶段。`comparisons` 对同坐标比较两例的触顶/全零交集与差集、变化像素数、最大码差；单变量类别（`raw_mode`、`process_version`、`output_mapping`）另给可逆候选计数（被切换消除或新增的触顶/全零像素数）。

## 三、基线源码中的候选夹点（待实跑确认）

以下为 `71e3088` 源码位置，只是探针要分辨的假设，不是对 S01 的结论：

| 环节 | 位置 | 行为 |
| --- | --- | --- |
| 原始归一化 | `engine/src/io/raw_decoder.cpp` 中 `norm_div = headroom ? dmax : dmin`、`exposure_restore = headroom ? dmax/dmin : 1`、`scale = wb_norm * inv_span`；着色器 `max(raw−black,0)*scale` | `compatible16` 按最小 WB 归一，高倍通道在相机域可超过 1；`headroom` 按最大 WB 归一并在矩阵后乘回曝光比。两者都把低于黑电平的样本截到 0。 |
| 白平衡/去马赛克 | `spk_bayer_demosaic.comp` `sample_bayer` 的 `headroom ? v : min(v,1)`；`spk_bayer_rcd.comp` `signal()` 第 59 行同类；`spk_bayer_demosaic.comp` 第 121–123 行相机域钳位、130–134 行矩阵后钳位；`spk_bayer_rcd.comp` 第 204–207 行 | 兼容模式在相机域和矩阵后都把负值/超 1 截到 [0,1]；headroom 仅 `max(...,0)`，矩阵后不截上界。色度降噪在兼容模式按余量缩放修正量（`spk_bayer_chroma_denoise.comp` 第 28–35 行）。 |
| 高光重建 | `spk_bayer_highlights.comp` 第 165 行 `headroom ? value : min(value,1)` | 兼容模式重建值也截到 1；RCD 默认走 `DenoiseAndDefringe` 色度支路。 |
| 打印前编码 | `engine/src/pipeline/engine.cpp` 无胶片 PV2 `print = source`；PV1 先经 `spk_cctf_encode_matrix` 写 ProPhoto OETF 到浮点打印 | PV1 编码域调色前先做 OETF（负值按线性段仍为负）。 |
| 调色 | `view_process.cpp` 选核；`spk_view_grade_body.glsl` 第 78 行 `floor(clamp(c,0,1)*65535+0.5)/65535`；`spk_view_grade_linear.comp` 不截断 | PV1 无胶片调色在编码 ProPhoto 域，末尾钳位并量化 16 位；PV2 在线性 ProPhoto 域，保留负值与超 1 进入输出变换。 |
| 输出映射 | `engine.cpp` 无胶片：`working_linear`（PV2）用默认输出变换（cam16ucs、亮度压缩开）；PV1 预览走显示变换（`gamut_compress.algorithm = off`），PV1 导出走输出变换且 `lightness_compression_active=false`；`view_process.cpp` `convert()` 做 CCTF 解码、3×3 矩阵与 cam16 压缩 | PV1 预览与导出变换不同；PV2 两端同为带亮度压缩的 cam16。 |
| 输出限幅与量化 | `spk_view_pack.comp` `encode()`、`encoded16()` | CCTF 编码后 `clamp(0,1)`、乘 65535 加 0.5 取整；负值经线性段后截到 0，>1 截到 65535，NaN 记 0。 |

## 四、合成用例与自测结果

工具：`raw03a_synth.py`（合成 DNG 与阶段目录）、`raw03a_model.py`（CCTF/打包/方向/Malvar 独立预言机）、`raw03a_instrument.py`（离树插桩）、`raw03a_metrics.py` 与 `raw03a_analyze.py`（阶段分析与脱敏汇总）。工具与测试模块统一使用 `raw03a_` 前缀，避免与 `raw01c_probe/instrument.py` 等锁定套件同名收集冲突。

| 合成用例 | 构造 | 已知反例 |
| --- | --- | --- |
| `highlight_gradient` | 64×32，黑 512、白 65535，R/G/B 不同增益水平渐变；含 2×2 全触顶单元与孤立触顶样本 | R、G、B 在不同 x 饱和；兼容模式相机域/矩阵后/重建钳位与 headroom 差异可精确定位 |
| `dark_steps` | 52×24，13 档竖直条带：0、512、1023、1024、1025、1026、1032、1088、4096、8192、32768、65534、65535 | `raw<black` 归零、`raw==black` 归零、暗阶极小正值可能在量化后归零 |
| `known_clip_cells` | 16×16，2×2 四 CFA 全饱和单元、三饱和样本单元、孤立饱和样本、`raw<black` 与 `raw==black` 点 | 全触顶单元与单通道触顶的恢复/触顶计数 |
| `legal_black_border` | 原始 32×24，DefaultCropOrigin (4,4)、DefaultCropSize (24,16)，边框故意填 0/65535，活跃区含已知触顶与零点 | 合法黑边不进入活跃区计数；DNG 裁剪标签写入正确 |

自测命令（全部 CPU、合成数据，经 `experiment_gate.py` test 模式）：

```text
python -B -m unittest discover -s engine/tests/imaging_next/raw03a
```

结果：**36 项通过，0 失败，0 跳过**；`raw01d_probe` 既有 6 项测试复跑通过。覆盖要点：

- 打包模型：负值/0/1/超 1/NaN 的 16 位与 8 位结果，ProPhoto 断点 `1/512` 两侧连续、sRGB 线性段、12 位分支。
- 方向：8 种 LibRaw flip 与着色器映射逐点一致。
- Malvar 预言机：平场精确；`wb=(2,1,1,1)` 兼容模式把 R 截到 1、headroom 保留 >1.5，未触顶暗像素在两模式一致；负矩阵只在兼容模式被截到 0；高光渐变兼容最大 ≤1、headroom >1.5。
- 阶段分析反例（合成 8×6 目录）：最终任一通道触顶 3/48、三通道全零 2/48、任一通道为零 5/48；量化前负通道 2 个→0、>1 通道 2 个→65535、NaN 1 个→0、正小数舍入到 0 共 1 通道、近 1 舍入到 65535 共 1 通道；同坐标 `camera_above_one_to_clip=1`、`grade_pre_negative_to_black=1`、`grade_post_all_zero_to_final_black=1`、`prepack_above_one_to_clip=2`；首次钳位阶段为 `demosaic_camera_clamp`，首次到达最终全零的阶段为 `grade_clamp`；打包模型重算零不一致。
- 合法黑边：活跃 12×8、原始 20×16 时 `legal_border_pixels=224`，活跃区饱和 1、零 1 只按活跃裁剪统计。
- 比较与脱敏：同坐标比较得出左例独有触顶 2、右例新增全零 1、共同全零 2；`validate_summary` 拒绝路径泄漏、负计数、比例不符、超长数组、超大摘要、64 位哈希样值与摘要字段；清单/命令行两种入口均通过；合成 DNG 标签、裁剪偏移与像素字节回读通过。
- 插桩：对当前基线 7 个源码文件全部锚点唯一；重复/篡改锚点拒绝；拒绝插桩仓库本身与已插桩树；生成后原仓库文件哈希不变；着色器绑定数与 `vulkan_gpu.cpp` 内核绑定数一致（demosaic 5、RCD finish/rgb_strip 8、grade/grade_float 6，DI 与 grade_linear 不变）。两个头文件另经 `g++ -std=c++20 -fsyntax-only` 语法检查通过。
- 受控开关与 R-HEAP：生成源包含 `RAW03A_DEMOSAIC`、`RAW03A_OUTPUT`、非法值拒绝、`RAW03A_RECEIPT`、`prepack_stage` 与 `RAW01D_HEAPS`/`RAW01D_STAGES`/`audit_faults`/`pending_bytes` 锚点；`--bounded-only` 只改 `vulkan_gpu.cpp` 且不含探针或 ledger 标记；分析器核对 `malvar`+`matrix_only`、PV2 `lc_off` 路径并拒绝 `matrix_only` 仍带 cam16/压缩的错配；合成目录记录 `grade.input_vs_output` 前后变化、负值与全零变化。
- 写出契约与离树保护：探针实际写出 `raw_bayer.u16`、`highlight.f32`、`demosaic.f32`、`demosaic_flags.u32/json`、`print.f32`、`grade.f32`、`grade_flags.u32/json`、`matrix.f32`、`cam16.f32`、`packed.*`、`*.json`；分析器与合成夹具使用同一文件名，旧 `*_rgb.f32` 名会被拒绝；可选阶段元数据存在但负载缺失时报告 `*_file_missing` 而非误读；`.git` 目录/文件、重解析点祖先（联接或符号链接）、多硬链接源文件、已存在探针头均被拒绝且不改文件；`adjustments.enabled` 缺省回归与 `view_process` 默认 true 一致。

## 五、第一阶段结论与残留

**目前能说的。** 工具链已就绪：可在仓外新树生成只读回读的探针，按阶段记录原始归一化、高光重建、白平衡/去马赛克、矩阵、调色、色调/色域映射、输出限幅与量化前后的负值、超 1、触顶、三通道全零、同坐标变化与首次损失；合成反例证明分析器能区分这些事件并核对打包模型与阶段路径。基线源码里已定位兼容模式相机域/矩阵后/重建钳位、PV1 调色末尾钳位量化、PV1 预览与导出变换差异、PV2 线性调色不截断以及打包钳位等候选夹点。

**尚不能说的。** 还没有运行真实 S01：本机缺 Vulkan SDK 与 LibRaw/输入编解码依赖，且真实运行由 C 执行；因此尚不能把 RAW02B 的 1,368,181 个 PV1 触顶像素或 213,655 个 PV2 三通道全零像素归到具体阶段，也不能判断哪个版本更好或是否恢复了真实细节。`RAW03A.json` 的 `real_run` 保留为待填。

**残留与待核。**

1. 插桩源码与着色器的真实编译、GLSL 校验、运行期像素等价需 C 在构建机执行；本机只做了锚点、绑定计数、头文件语法与合成分析测试。
2. 未插桩与插桩构建的最终像素逐字节等价需 C 用同一请求核对；分析器的 `actual_output` 只核对探针 `packed` 与 C 提供的真实出口字节/摘要，并只在汇总写匹配布尔，不回传哈希；白名单由 C 另做。
3. 软打样、非空几何、局部调整、3D LUT、半幅和 Cineon/DI 不在本探针模型内，分析器会拒绝或警告。
4. 每例约 2.6–2.8 GB 阶段文件；必须在私有本地目录运行、预算磁盘并在汇总后清理，禁止上传或入库。
5. `legal_black_border` 合成 DNG 依赖 LibRaw 对 `DefaultCropOrigin/Size` 的解析，需 C 用合成 DNG 冒烟确认实际活跃尺寸与 margin 后再跑实拍。
6. RCD 高光重建按条带回读；带 guided 的高光路径只记录 `guided` 标志与重建值统计，未单独拆引导核贡献。
7. 无包围曝光真值，任何输出都只是编码端现象；不得据此声称恢复真实高光纹理或肤色正确。
8. 受控映射开关与 R-HEAP 仅用于仓外研究构建；未在真实数据上运行，不改变产品默认、旧作或 PV1 保留策略。
