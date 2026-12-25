# RAW-03A · 关胶片高光触顶与分版压黑的逐阶段探针

[第三版验收](RAW-QUALITY-V3.md) · [RAW-02B 观测](RAW02B.md) · [RAW-02B 数字](RAW02B.json) · [数字摘要](RAW03A.json)

**仅研究，`product_eligible: false`。** 基线研究线 `71e3088`。本阶段只新增 `engine/tests/imaging_next/raw03a/` 下的研究工具、离树探针、测试和本文件及同名 JSON；没有读取任何实拍、指针、原日志、商业软件或主控私有目录，没有改产品默认、迁移旧作或删除 PV1，也没有推送或开 PR。全部动态运行由协调者 C 在实验门禁和 RAW02B 画质准入下执行（d75a2ae 两宿主，显式 `adjustments.enabled=true`）；本工作者只构建过离树探针并复算/汇总 C 放行的脱敏结果（`paths01.json`、`cohort01.json`、`ablate01.json`、`paths03.json`、`reverse03.json`，未访问任何实拍目录）。本文第四节数字来自合成数组或合成阶段目录，第六节来自 S01 汇总与 C 的受控臂/headroom 通知；受控臂没有产品端对应 override 对照。没有包围曝光真值，不声称恢复了真实高光细节，也不做画质优劣排名。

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
| 高光重建 | `highlight.json`、`highlight.f32` | 仅 RCD 路径：`can_recover`、`guided`、`recovered_buffer`；被裁切 CFA 样本数，重建变化方向（`recovered_changed_up` / `recovered_changed_down` / `recovered_still_base`）与限幅（`recovered_at_one` / `recovered_to_one_from_below` / `recovered_above_one` / `recovered_below_zero`）；Malvar（PV1）无此阶段。 |
| 白平衡与去马赛克 | `demosaic.json`、`demosaic.f32`、`demosaic_flags.json`、`demosaic_flags.u32` | 核实际核名 `malvar`/`rcd`、`headroom`、半幅标志；每像素位标志：相机域 R/G/B 负值、>1、兼容低/高钳位；矩阵后 R/G/B 负值、>1、兼容低/高钳位；非有限值。**RCD 的 `demosaic_flags` 由 `spk_bayer_rcd_rgb_strip` 在 `spk_bayer_chroma_denoise`/`defringe` 写 `demosaic.f32` 之前写出，故标志为 pre-chroma 边界（`flags_scope=pre_chroma_filter`，重叠行重覆写同值），`demosaic.f32` 与其 `post` 统计为去紫边/降噪后的 post-chroma 输出（`demosaic_scope=post_chroma_filter`）；Malvar 两者同阶段（`demosaic_output`）。** GPU 位 16/17（`recovered_used`、`raw_at_white`）不再由着色器填写，汇总显式列出 `gpu_flag_bits_unavailable`；`raw_at_white` 由 `raw_bayer.u16` 在 CPU 计算，`recovered_used` 由 `raw_bayer.u16` 与 `highlight.f32` 在 CPU 同坐标计算（含方向/限幅字段），旧构建的位 16/17 若非零会告警 `gpu_raw_highlight_flag_bits_ignored` 并被忽略。另有矩阵后线性缓冲的负值/超 1/零/一/非有限统计。 |
| 打印前编码（PV1 无胶片） | `print.json`、`print.f32` | 验证 ProPhoto OETF 后的打印缓冲与去马赛克缓冲的 OETF 最大绝对差；记录负值与 >1。PV2 无胶片打印直接等于线性源，不另写文件。 |
| 调色 | `grade.json`、`grade.f32`、`grade_flags.json`、`grade_flags.u32` | 核实际调色核 `spk_view_grade_linear`（PV2 线性，不钳位不量化）或 `spk_view_grade_float`/`spk_view_grade`（PV1 编码域，末尾钳位并量化到 16 位网格）。PV1 位标志记录钳位前 R/G/B 负值、>1、低/高钳位、16 位量化、钳位后任一零/三通道全零/任一 1、非有限值；另算离 16 位网格通道数。 |
| 输出矩阵与色调/色域映射 | `matrix.f32`、`cam16.f32`、`path.json` | 矩阵后（cam16 前）与 cam16 压缩后各自的负值、>1、零、一、最小/最大；记录 `matrix_applied`、`gamut_applied`、`gamut_algorithm`、`lightness_compression_active`、`source_linear`、`grade_kernel`、`export_intent`、`process_version`、`working_linear`、`adjustments_enabled`（缺省与 `view_process` 一致为真）。`gamut_applied=false`（含 `matrix_only`）时汇总把 `lightness_compression_active` 规范为 `null`，并写 `lightness_compression_applicable=false`、`lightness_compression_status="not_applicable"`，不再回显未用字段；PV1 预览（`export_intent=false`、`working_linear=false`）强制 `lc_off/lc_on` 会被分析器以 `output_arm_preview_lc_not_applicable` 明确拒绝，不改变已测导出像素。 |
| 输出限幅与量化 | `pack.json`、`packed.u16` | 用与 `spk_view_pack` 相同的编码/钳位/量化模型从最后浮点阶段重算 16 位码，报告与真实 `packed` 的不一致通道数与最大码差（像素等价）；统计任一通道 65535 的像素数/比例、三通道全零像素数/比例、每通道触顶/零计数、外圈 1/2/4/8/16 像素环与内部的触顶/全零分布；量化前负通道变 0、>1 通道变 65535、NaN 变 0、正小数/近 1 舍入到 0/最大值（按 16 位或 8 位码重算，8 位使用 `to8` 码而非硬编码 65535）的通道数。 |

`same_coordinate` 按同坐标统计各阶段掩码到最终触顶/全零的交集，例如 `raw_saturated_to_clip`、`raw_below_black_to_black`、`recovered_used_to_*`（CPU 掩码）、`camera_above_one_to_clip`、`matrix_negative_to_black`、`grade_pre_negative_to_black`、`grade_post_all_zero_to_final_black`、`prepack_negative_to_black`、`prepack_above_one_to_clip`。`first_loss` 给出传感器自身饱和数、各阶段事件计数、首个流水线钳位/量化阶段、首个使像素最终触顶/全零的阶段；**首个损失与首次跨上界不是同一概念**：`first_loss` 是逐像素流水线钳位/量化事件与最终端点同坐标交集，`above_one` 是某阶段任一通道严格大于 1 的计数；例如 PV1 同参在 demosaic/print/grade 无 `above_one`，输出 matrix 才首次 `above_one`，最终触顶还受 cam16 `lc=false` 与 pack 限幅影响；PV2 分版 cam16 `above_one=0` 但最终全黑来自对比度负/非正，并非跨上界。`comparisons` 对同坐标比较两例的触顶/全零交集与差集、变化像素数、最大码差；单变量类别（`raw_mode`、`process_version`、`output_mapping`）另给可逆候选计数（被切换消除或新增的触顶/全零像素数）。

**F07 边界注记。** PV2 默认 `DenoiseAndDefringe` 下，`spk_bayer_rcd_rgb_strip` 先写 `demosaic_flags`（条带重叠行重复写同值），随后 `spk_bayer_chroma_defringe` 才写 `demosaic.f32`；`with_chroma_delta` 的浮点舍入可在去马赛克后产生极小负值（例如 `cohort01["2"]` 的 17 个约 `-2.9e-11` 像素）。因此 `demosaic_flags` 只作 pre-chroma 边界，`demosaic.f32`/`post` 才是 post-chroma 结果；D-F07 已移除着色器对原始/恢复缓冲的错误二次读取，`channel(p)` 误用不再存在，GPU 位 16/17 作废，`raw_at_white`/`recovered_used` 由 CPU 用 `raw_bayer.u16` 与 `highlight.f32` 复算。

**路径与校验注记（F06）。** `validate_summary` 以 `checks.ok` 判断不一致，路径正常但存在非路径错误（如 `highlight_file_missing`）时输出 `checks.ok=false` 汇总而不崩溃；路径检查拦截任意盘符路径与 ARW/DNG/TIF/TIFF/PNG/NEF/CR3 扩展名；`round_zero/round_max` 按实际 16/8 位码计算。

## 三、基线源码中的候选夹点（对照 S01 汇总）

以下为 `71e3088` 源码位置，用于解释探针字段；S01 实拍归因与限制见第六节，不把源码假设当实拍结论：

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

结果：**39 项通过，0 失败，0 跳过**；`raw01d_probe` 既有 6 项测试复跑通过。覆盖要点：

- 打包模型：负值/0/1/超 1/NaN 的 16 位与 8 位结果，ProPhoto 断点 `1/512` 两侧连续、sRGB 线性段、12 位分支。
- 方向：8 种 LibRaw flip 与着色器映射逐点一致。
- Malvar 预言机：平场精确；`wb=(2,1,1,1)` 兼容模式把 R 截到 1、headroom 保留 >1.5，未触顶暗像素在两模式一致；负矩阵只在兼容模式被截到 0；高光渐变兼容最大 ≤1、headroom >1.5。
- 阶段分析反例（合成 8×6 目录）：最终任一通道触顶 3/48、三通道全零 2/48、任一通道为零 5/48；量化前负通道 2 个→0、>1 通道 2 个→65535、NaN 1 个→0、正小数舍入到 0 共 1 通道、近 1 舍入到 65535 共 1 通道；同坐标 `camera_above_one_to_clip=1`、`grade_pre_negative_to_black=1`、`grade_post_all_zero_to_final_black=1`、`prepack_above_one_to_clip=2`；首次钳位阶段为 `demosaic_camera_clamp`，首次到达最终全零的阶段为 `grade_clamp`；打包模型重算零不一致。
- 合法黑边：活跃 12×8、原始 20×16 时 `legal_border_pixels=224`，活跃区饱和 1、零 1 只按活跃裁剪统计。
- 比较与脱敏：同坐标比较得出左例独有触顶 2、右例新增全零 1、共同全零 2；`validate_summary` 拒绝路径泄漏、负计数、比例不符、超长数组、超大摘要、64 位哈希样值与摘要字段，同时允许 `path.adjustments`/`grade.adjustments` 下已知可负字段（如 `highlights=-56`）而仍拒绝未知字段和计数负值；清单/命令行两种入口均通过；合成 DNG 标签、裁剪偏移与像素字节回读通过。
- 插桩：对当前基线 7 个源码文件全部锚点唯一；重复/篡改锚点拒绝；拒绝插桩仓库本身与已插桩树；生成后原仓库文件哈希不变；着色器绑定数与 `vulkan_gpu.cpp` 内核绑定数一致（demosaic 5、RCD finish/rgb_strip 8、grade/grade_float 6，DI 与 grade_linear 不变）。两个头文件另经 `g++ -std=c++20 -fsyntax-only` 语法检查通过。
- 受控开关与 R-HEAP：生成源包含 `RAW03A_DEMOSAIC`、`RAW03A_OUTPUT`、非法值拒绝、`RAW03A_RECEIPT`、`prepack_stage` 与 `RAW01D_HEAPS`/`RAW01D_STAGES`/`audit_faults`/`pending_bytes` 锚点；`--bounded-only` 只改 `vulkan_gpu.cpp` 且不含探针或 ledger 标记；分析器核对 `malvar`+`matrix_only`、PV2 `lc_off` 路径并拒绝 `matrix_only` 仍带 cam16/压缩的错配；合成目录记录 `grade.input_vs_output` 前后变化、负值与全零变化。
- 写出契约与离树保护：探针实际写出 `raw_bayer.u16`、`highlight.f32`、`demosaic.f32`、`demosaic_flags.u32/json`、`print.f32`、`grade.f32`、`grade_flags.u32/json`、`matrix.f32`、`cam16.f32`、`packed.*`、`*.json`；分析器与合成夹具使用同一文件名，旧 `*_rgb.f32` 名会被拒绝；可选阶段元数据存在但负载缺失时报告 `*_file_missing` 而非误读；`.git` 目录/文件、重解析点祖先（联接或符号链接）、多硬链接源文件、已存在探针头均被拒绝且不改文件；`adjustments.enabled` 缺省回归与 `view_process` 默认 true 一致。跨平台测试在 Unix 用原生 `os.symlink`，Windows 用带 30 秒超时的 junction 回退且不拼接 shell 字符串；分析器测试子进程均有超时和显式 UTF-8 容错。
- 高光标志与方向：RCD 着色器不再二次读取原始/重建缓冲，GPU 位 16/17 标记为不可用；`raw_at_white` 由 `raw_bayer.u16`、`recovered_used` 由 `raw_bayer.u16` 与 `highlight.f32` 在 CPU 同坐标计算，区分重建上调/下调/保持/到 1/从下方到 1/超 1/负值；旧位非零仅告警并忽略。HighlightTap 增加空尺寸、行范围、读取边界、行重叠与不完整行检查。
- F06/F07/F08 回归：`validate_summary` 以 `checks.ok` 校验且路径正常但存在非路径错误时不崩溃；拒绝任意盘符路径与 TIF/TIFF/PNG/NEF/CR3 扩展名；8 位舍入统计按实际 8 位码重算；RCD `demosaic_flags` 标注 `pre_chroma_filter`、`demosaic.f32` 标注 `post_chroma_filter` 且合成后置负值仅计入 post；PV1 预览强制 `lc_off/lc_on` 被拒绝、`gamut=false` 的 `lightness_compression_active` 规范为 `null`/不适用。

## 五、工具阶段结论与残留（第一阶段）

**目前能说的。** 工具链已就绪：可在仓外新树生成只读回读的探针，按阶段记录原始归一化、高光重建、白平衡/去马赛克、矩阵、调色、色调/色域映射、输出限幅与量化前后的负值、超 1、触顶、三通道全零、同坐标变化与首次损失；合成反例证明分析器能区分这些事件并核对打包模型与阶段路径。基线源码里已定位兼容模式相机域/矩阵后/重建钳位、PV1 调色末尾钳位量化、PV1 预览与导出变换差异、PV2 线性调色不截断以及打包钳位等候选夹点。

**尚不能说的。** 真实 S01 已由 C 在 `d75a2ae` 两宿主上跑出（显式 `enabled=true`），本工作者只复算/汇总放行结果；能说的是编码端阶段归因与受控臂差异，不能判断哪个版本画质更好、是否恢复真实高光/暗部细节，也不能把受控臂当成产品端 override 对照。尚无包围曝光真值。

**残留与待核。**

1. C 已完成探针编译、GLSL 校验与 S01 实拍；本工作者侧仍只有锚点、绑定计数、头文件语法、合成分析和门禁内复算，不把合成当真实验收。
2. C 报告：`1`/`2` 同参分析均为 0 errors、0 path_errors、checks ok；离线打包模型与 GPU 并非逐值等价（PV1 最大差 1 码，`pack_model.close=true`、`exact=false`），而插桩/对照输出与探针 pack/TIFF 逐值等价；分析器 `actual_output` 只写匹配布尔，不回传哈希。
3. 软打样、非空几何、局部调整、3D LUT、半幅和 Cineon/DI 不在本探针模型内，分析器会拒绝或警告。
4. 每例约 2.6–2.8 GB 阶段文件；必须在私有本地目录运行、预算磁盘并在汇总后清理，禁止上传或入库。
5. `legal_black_border` 合成 DNG 依赖 LibRaw 对 `DefaultCropOrigin/Size` 的解析；S01 活跃区/合法黑边的同坐标统计待 C 后续脱敏汇总补送。
6. RCD 高光重建按条带回读；D-F07 已修复（1e3771f）：移除着色器中错误的 `channel(p)`/恢复条带 u16 二次读取，GPU 位 16/17 禁用，改为 CPU 用 `raw_bayer.u16` 与 `highlight.f32` 同坐标计算；独立修正宿主建在 `probe2-build`，旧 `probe-build`/`control-build` 保留，C 用 `probe2-build` 配 `control-build` 复跑。带 guided 的高光路径只记录 `guided` 标志与重建值统计，未单独拆引导核贡献。
7. 无包围曝光真值，任何输出都只是编码端现象；不得据此声称恢复真实高光纹理或肤色正确。
8. 受控映射开关与 R-HEAP 仅用于仓外研究构建；受控臂没有产品端对应 override 对照，不改变产品默认、旧作或 PV1 保留策略。

## 六、S01 实拍归因（C 放行脱敏汇总）

本节只复述 C 在 `d75a2ae` 对应两宿主上跑出、并放行的三份脱敏汇总（`paths01.json`、`cohort01.json`、`ablate01.json`），不访问实拍目录、不新增 GPU 运行、不复制任何哈希。结论只适用于 S01 与所给参数；无包围真值，不判断哪一版更接近真实细节或画质更好。

### 6.1 端点与路径（`paths01.json`）

全部例均 `headroom=false`（compatible16）、`gamut=true`、`same_input=true`、`has_control=true`；对照输出与探针逐值一致。

| 例 | 配方 | 核 | working_linear / lc | 最终任一通道 65535（clip） | 最终三通道全零（black） |
| --- | --- | --- | --- | ---: | ---: |
| 1 | PV1 同参 | malvar | false / false | 1,368,181 | 11 |
| 2 | PV2 同参 | rcd | true / true | 0 | 4 |
| 1tune | PV1 分版 | malvar | false / false | 0 | 0 |
| 2tune | PV2 分版 | rcd | true / true | 0 | 213,655 |
| 2tuneflat | PV2 分版、对比度 4→0 | rcd | true / true | 0 | 0 |

### 6.2 逐阶段同坐标统计（`cohort01.json`）

C 定义：`negative` 为任一通道为负；`nonpositive` 为三通道均非正；`above_one` 为任一通道严格大于 1；`black_nonpositive` 与 `clip_above_one` 分别是该阶段三通道非正 / 任一通道大于 1 与最终 black / clip 端点的同坐标交集。除特别注明外为 GPU 实测；`exposure`、`contrast`、`brightness`、`shadows`、`highlights` 为 C 的 numpy float32 离线重放（重放峰值与分类不一致数见各例）。

| 例 | 阶段 | negative | above_one | nonpositive | black_nonpositive | clip_above_one |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | demosaic | 0 | 0 | 11 | 11 | 0 |
| 1 | print | 0 | 0 | 11 | 11 | 0 |
| 1 | grade | 0 | 0 | 11 | 11 | 0 |
| 1 | matrix | 319,996 | 1,654,749 | 11 | 11 | 1,368,163 |
| 1 | cam16 | 679 | 1,368,003 | 0 | 0 | 1,368,003 |
| 2 | demosaic | 17 | 0 | 4 | 4 | 0 |
| 2 | grade | 17 | 0 | 4 | 4 | 0 |
| 2 | matrix | 128,274 | 1,641,422 | 4 | 4 | 0 |
| 2 | cam16 | 86 | 0 | 0 | 0 | 0 |
| 1tune | demosaic | 0 | 0 | 11 | 0 | 0 |
| 1tune | print | 0 | 0 | 11 | 0 | 0 |
| 1tune | grade | 0 | 0 | 0 | 0 | 0 |
| 1tune | matrix | 2,354,762 | 8,044 | 0 | 0 | 0 |
| 1tune | cam16 | 460 | 0 | 0 | 0 | 0 |
| 2tune | demosaic | 17 | 0 | 4 | 4 | 0 |
| 2tune | exposure（重放） | 17 | 1,823,009 | 4 | 4 | 0 |
| 2tune | contrast（重放） | 449,195 | 1,877,773 | 166,872 | 152,234 | 0 |
| 2tune | brightness（重放） | 449,195 | 1,877,773 | 166,872 | 152,234 | 0 |
| 2tune | shadows（重放） | 302,021 | 1,877,773 | 106,615 | 106,615 | 0 |
| 2tune | highlights（重放） | 302,021 | 1,708,346 | 106,615 | 106,615 | 0 |
| 2tune | grade（GPU） | 302,020 | 1,708,347 | 106,615 | 106,615 | 0 |
| 2tune | matrix（GPU） | 2,145,371 | 1,745,528 | 91,387 | 91,387 | 0 |
| 2tune | cam16（GPU） | 224,322 | 0 | 213,155 | 213,155 | 0 |
| 2tuneflat | demosaic | 17 | 0 | 4 | 0 | 0 |
| 2tuneflat | exposure（重放） | 17 | 1,823,009 | 4 | 0 | 0 |
| 2tuneflat | contrast（重放） | 0 | 1,823,009 | 4 | 0 | 0 |
| 2tuneflat | brightness（重放） | 0 | 1,823,009 | 4 | 0 | 0 |
| 2tuneflat | shadows（重放） | 0 | 1,823,009 | 0 | 0 | 0 |
| 2tuneflat | highlights（重放） | 0 | 48,727 | 0 | 0 | 0 |
| 2tuneflat | grade（GPU） | 0 | 48,727 | 0 | 0 | 0 |
| 2tuneflat | matrix | 14,264 | 237,780 | 0 | 0 | 0 |
| 2tuneflat | cam16 | 0 | 0 | 0 | 0 | 0 |

`2tune` 重放 `replay_peak=3.5762786865234375e-07`、`replay_nonpositive_disagree=0`；`2tuneflat` 为 `2.384185791015625e-07`、`0`。`1` 与 `2` 的最终 clip/black 同坐标交集分别等于各自计数（`clip_both` 1,368,181 / 0，`black_both` 11 / 4），`2tuneflat` 对 `2tune` 的 `black_both=0`。

**F04 口径注记（C 返修中）：** 上表 `cohort01` 的 `2tuneflat` 在 `exposure.negative=17` 之后又给出 `contrast.negative=0`、`brightness.negative=0`，与 `layer2_linear.slang` 中 `contrast==0` 为空操作不符，也与 `ablate01["2contrast"]` 的 `contrast=17`、`brightness=17`、`shadows=0` 矛盾；C 负责按单套重放逻辑重算 `cohort01` 并回填，本表先保留原值并标注冲突，不据此下结论。实际执行顺序为 `exposure -> contrast -> brightness -> shadows -> highlights -> grade(GPU) -> matrix(GPU) -> cam16(GPU)`。

### 6.3 离线分步消融（`ablate01.json`）

全部为 C 的 numpy float32 参考重放，不是最终 TIFF 计数；`input` 为 GPU 的 PV1 print / PV2 demosaic，`highlights` 为末步浮点（PV1 随后量化），`at_black` 指基线最终黑位置中三通道非正数，`peak` 为重放末端含 PV1 量化与 GPU grade 的最大浮点差，`disagree` 为三通道非正分类不一致数。各步只改标注项，其余保持分版配方。

| 例 | 阶段 | negative | nonpositive | at_black | minimum |
| --- | --- | ---: | ---: | ---: | ---: |
| 1baseline | input / exposure | 0 | 11 | 0 | 0 |
| 1baseline | contrast | 75,230 | 6,733 | 0 | −0.04628399 |
| 1baseline | brightness | 0 | 6,733 | 0 | 0 |
| 1baseline | shadows | 0 | 0 | 0 | +0.00033355 |
| 1baseline | highlights | 0 | 0 | 0 | +0.00031474 |
| 1contrast（对比度归零） | contrast | 0 | 11 | 0 | 0 |
| 1contrast | highlights | 0 | 0 | 0 | +0.00034050 |
| 1shadows（暗部归零） | contrast | 75,230 | 6,733 | 0 | −0.04628399 |
| 1shadows | brightness / highlights | 0 | 6,733 | 0 | 0 |
| 1brightness（亮度归零） | shadows / highlights | 60,917 | 4,385 | 0 | −0.04589073 / −0.04443600 |
| 1power（亮度符号保负变体） | brightness | 75,230 | 6,733 | 0 | −0.05934360 |
| 1power | shadows / highlights | 66,645 | 5,240 | 0 | −0.05898348 / −0.05734796 |
| 2baseline | input / exposure | 17 | 4 | 4 | −2.91e−11 / −3.30e−11 |
| 2baseline | contrast | 449,195 | 166,872 | 152,234 | −0.00863999 |
| 2baseline | brightness | 449,195 | 166,872 | 152,234 | −0.01351760 |
| 2baseline | shadows | 302,021 | 106,615 | 106,615 | −0.01309778 |
| 2baseline | highlights | 302,021 | 106,615 | 106,615 | −0.01257971 |
| 2contrast（对比度归零） | contrast | 17 | 4 | 4 | −3.30e−11 |
| 2contrast | shadows / highlights | 0 | 0 | 0 | +0.00042098 / +0.00040451 |
| 2brightness（亮度归零） | shadows / highlights | 208,411 | 59,460 | 59,460 | −0.00817601 / −0.00787607 |
| 2shadows（暗部归零） | highlights | 449,195 | 166,872 | 152,234 | −0.01351760 |
| 2power（亮度 max(c,0) 截零变体） | brightness | 0 | 166,872 | 152,234 | 0 |
| 2power | shadows / highlights | 0 | 0 | 0 | +0.00041422 / +0.00039783 |

`1baseline` `peak=1.531839370727539e-05`、`disagree=0`；`2baseline` `peak=3.5762786865234375e-07`、`disagree=0`；各消融步的 `at_black` 在 PV1 全为 0，在 PV2 除 `2contrast` 后段与 `2power` 后段为 0 外与基线同坐标定义一致。`1power` 是 PV1 亮度符号保负变体，`2power` 是 PV2 亮度 `max(c,0)` 截零变体（与 §6.4 一致）。`2contrast` 中 `contrast==0` 为空操作，故 `exposure=17 / contrast=17 / brightness=17`，到 `shadows` 才清为 0；这与 F04 要求的 `17/17/17/0` 一致。

### 6.4 首批归因

1. **PV1 同参 1,368,181 个触顶像素首次出现在输出矩阵之后，而不是去马赛克、打印编码或调色。** `1` 的 demosaic/print/grade 三阶段 `above_one=0`、`negative=0`，已全部在 [0,1]；matrix 阶段 `above_one=1,654,749`，其中 1,368,163 个与最终 clip 同坐标；cam16（lc=false）后仍有 `above_one=1,368,003` 且 `clip_above_one=1,368,003`，最终 1,368,181 个由输出限幅/量化落顶（比 cam16 的 above_one 多 178，属端点舍入/临界）。对照 PV2 同参（RCD，lc=true）：matrix 也有 `above_one=1,641,422`，但 cam16 后 `above_one=0`、最终 clip=0。因此该触顶差异定位在**输出矩阵产生的超 1 与 cam16 亮度压缩开关（PV1 lc=false 对 PV2 lc=true）**，不是 compatible16 下去马赛克或 Layer2 调色先产生超 1。
2. **PV1 同参 11 个全黑像素在去马赛克阶段已三通道非正并一路保持**（demosaic/print/grade/matrix 的 `black_nonpositive=11`，cam16 后为 0 但端点仍为 11）；不是输出映射新造。PV2 同参 4 个全黑在 demosaic/grade/matrix 均为 `black_nonpositive=4`，cam16 后 `nonpositive=0`，最终 4 个只能来自端点量化/舍入，量级与分版的 213,655 无关。
3. **PV2 分版 213,655 个三通道全零由 Layer2 线性调色的对比度触发。** `2tune` 中 final-black 同坐标的三通道非正数从 demosaic/exposure 的 4 增到 grade 的 106,615、brightness/contrast 重放的 152,234、cam16 的 213,155，最终 213,655（比 cam16 非正多 500，属最终量化/舍入）。对比度 4→0（`2tuneflat`）后最终 black 从 213,655 降到 0；`cohort01` 的 `2tuneflat` contrast/brightness `negative=0` 与 `exposure=17` 及 `ablate01["2contrast"]` 的 `contrast=17`、`brightness=17`、`shadows=0` 冲突，属 C 的 F04 返修项，待回填；消融 `2contrast` 的 contrast 重放为 `negative=17`、`nonpositive=4`、`at_black=4`（对比基线 449,195 / 166,872 / 152,234），matrix `negative` 从 2,145,371 降到 14,264，cam16 `negative` 从 224,322 降到 0。PV1 分版（1tune）grade `nonpositive=0`、最终 black=0，虽然 matrix `negative=2,354,762`、cam16 `negative=460`，但编码域调色的钳位/16 位量化与 lc=false 路径没有产生三通道全零端点。故分版压黑差异定位在 **PV2 线性 Layer2 对比度产生负值/非正像素，cam16（lc=true）后仍有 213,155 个三通道非正，最终输出限幅为 0；PV1 编码域调色路径不产生该全黑**。
4. **Layer2 对比度前后与亮度/暗部消融。** PV1 分版重放中 contrast 制造任一通道负值（75,230）和三通道非正（6,733），brightness 不新增负值但保留 6,733 非正，shadows +1 将其清到 0；去掉 contrast 后负值归零，去掉 brightness 后 shadows/highlights 反而保留 60,917 个负值，去掉 shadows 后 contrast 保留 75,230 个负值、highlights 保留 6,733 个非正。PV2 分版重放中 contrast 制造 449,195 个负值、166,872 个非正、152,234 个最终黑同坐标非正；brightness 保持同量级；shadows +1 将其降到 302,021 个负值、106,615 个非正、106,615 个最终黑同坐标非正，highlights 保持该水平；去掉 contrast 后 shadows/highlights 非正归零；去掉 brightness 后 highlights 非正降到 59,460；去掉 shadows 后 highlights 非正升到 166,872；`2power` 仅把亮度符号改为 max 截零后，brightness 阶段 `negative=0` 而 `nonpositive` 不变，随后 shadows/highlights 的非正与 `at_black` 都清到 0。由此在重放层面说明：基线亮度运算保留负值是 PV2 分版非正残留到 shadows/highlights 的条件之一，而对比度是主要触发项。
5. **Layer2 后与最终量化。** PV2 分版 grade（GPU）`above_one=1,708,347`，matrix 为 1,745,528，cam16（lc=true）后 `above_one=0`，最终 clip=0；PV1 分版 grade `above_one=0`，matrix 8,044，cam16 后 0，最终 clip=0。说明 cam16 能消除分版中的超 1，但不消除 PV2 线性调色产生的三通道非正（cam16 后 213,155）；最终端点量化在 2tune 再贡献 500 个全黑、在 1 同参再贡献 178 个触顶（相对 cam16 的 above_one）。

### 6.5 边界与待补

- 以上全部是 S01 在给定配方下的编码端计数与 float32 参考重放；`ablate01.json` 不是新增 GPU 运行，也不是最终 TIFF 计数；`cohort01` 的 exposure/contrast/brightness/shadows/highlights 为离线重放，其余阶段为 GPU 实测。
- 6.1–6.4 首批所有例 `headroom=false`；6.7 已补入 headroom 全幅与 14 臂同坐标；`cohort01` 的 F04 重放冲突由 C 返修，`ar01_pv1_preview`/`ar01_pv2_preview` 预览探针未在放行汇总中、已从必测清单移出；完整同坐标 cohort、修正 probe2 实测及更多工具统计仍待 C 后续脱敏汇总补送。
- 无包围曝光真值，不声称恢复真实高光纹理或暗部细节；不据此判定 PV1/PV2 画质优劣，也不改产品默认或旧作。

### 6.6 复跑、受控臂与首个损失/首次跨上界

C 通知（非本工作者运行）：d75a2ae 两宿主在实拍上显式传 `adjustments.enabled=true`；新批与 RAW02C 同参/分版四输出逐值相同，五组含 `2tuneflat` 原生对照差 0；ta03 整批门禁排空通过。S01 同参 compatible16 下 PV1 常规 clip 1,368,181，单开 lc 降为 0。受控臂核实路径与探针 pack 等于 TIFF，但**没有产品端对应 override 对照**；这些是研究臂结果，不代表产品默认或产品端可切换行为。

| 受控臂（S01，compatible16） | 最终任一通道 65535（clip） |
| --- | ---: |
| PV1 同参常规 | 1,368,181 |
| PV1 同参单开 lc | 0 |
| PV2 线性固定 RCD：matrix_only | 1,641,779 |
| PV2 线性固定 RCD：cam16 lc_off | 1,363,311 |
| PV2 线性固定 RCD：cam16 lc_on | 0 |
| PV2 强制 Malvar：matrix_only | 1,654,811 |
| PV2 强制 Malvar：cam16 lc_off | 1,368,131 |
| PV2 强制 Malvar：cam16 lc_on | 0 |

受控臂与首批一致地显示：PV2 在 `lc_off` 下仍保留大量触顶（RCD 1,363,311、Malvar 1,368,131），`lc_on` 才降为 0；`matrix_only` 下 RCD 与 Malvar 分别 1,641,779 / 1,654,811；PV1 同参单开 lc 也降为 0。这与 6.4 的“输出矩阵产生超 1 + cam16 亮度压缩开关”定位一致，但受控臂没有产品端 override 对照，不能推断产品 UI/默认会暴露这些臂。

**首个损失与首次跨上界不同。** `first_loss` 是分析器按流水线钳位/量化事件及最终端点同坐标交集给出的阶段计数（`first_pipeline_clamp_stage`、`first_pipeline_loss_stage`、`first_stage_reaching_final_clip`、`first_stage_reaching_final_black`）；`above_one` 是某阶段任一通道严格大于 1 的计数。PV1 同参在 demosaic/print/grade 阶段 `above_one=0`、`negative=0`，输出 matrix 才首次 `above_one=1,654,749`；最终 1,368,181 触顶是 cam16 `lc=false` 后仍有 1,368,003 个 `above_one` 再经 pack 限幅/量化（多 178 个端点舍入）。PV2 分版 cam16 `above_one=0`、最终 clip=0，但最终全黑 213,655 来自 Layer2 对比度产生的负/非正，而非首次跨上界。二者不可混用，也不能用 `first_loss` 直接替代跨上界阶段或最终端点归因。

**等价性口径。** C 报告 `1`/`2` 同参分析均为 0 errors、0 path_errors、`checks.ok=true`；离线打包模型与 GPU 并非逐值等价（PV1 最大差 1 码，`pack_model.close=true`、`exact=false`），而插桩/对照输出逐值等价、探针 pack 与 TIFF 输出逐值等价。分析器的 `actual_output` 只输出匹配布尔，不输出任何哈希。

**严格局限。** 本工作者只复算/汇总 C 放行的脱敏汇总，不访问任何实拍目录、不新增 GPU 运行；`ablate01` 与 `cohort01` 的 replay 阶段为 numpy float32 离线重放，不是最终 TIFF 计数；首批全部 `headroom=false`（headroom 见 6.7）；受控臂无产品端 override 对照；仅 S01 与给定配方；无包围曝光真值；不据此判定画质优劣或真实细节恢复。D-F07 修复后 GPU 位 16/17 禁用，`raw_at_white`/`recovered_used` 由 CPU 复算；旧构建的相关 GPU 标志作废，C 的端点数由 TIFF、对照和 CPU 复算确认。D-F05/D-F06/D-F07 修订见 1e3771f。

### 6.7 Headroom 全幅与 14 臂同坐标（`paths03.json`、`reverse03.json`）

C 通知：未插桩 TIFF headroom 的 PV1 同参为 82,476 clip / 11 black，PV2 同参 113/77，分版 PV2 243/213,658；ta03 六个 override 及 ta04 均排空通过。上游 Bayer 全部相同；固定去马赛克的输出干预均逐字节验证 `demosaic`/`grade`/`matrix` 不变。以下 `paths03` 14 臂与 `reverse03` 15 对均来自 C 放行汇总；旧 `probe-build` 的 RCD GPU `raw_at_white`/`recovered_used` 两个误读 flag 已作废，修正 `probe2-build` 实测待 C 另传。

| 臂 | 核 | lc | gamut | headroom | clip | black | has_control | clip_both / black_both（对 reference） |
| --- | --- | --- | --- | --- | ---: | ---: | --- | --- |
| 1 | malvar | false | true | false | 1,368,181 | 11 | true | 1,368,181 / 11 |
| 1head | malvar | false | true | true | 82,476 | 11 | true | 76,361 / 11（reference 1） |
| 1on | malvar | true | true | false | 0 | 11 | false | 0 / 11（reference 1） |
| 1tune | malvar | false | true | false | 0 | 0 | true | 0 / 0 |
| 2 | rcd | true | true | false | 0 | 4 | true | 0 / 4 |
| 2head | rcd | true | true | true | 113 | 77 | true | 0 / 3（reference 2） |
| 2mal | malvar | true | true | false | 0 | 11 | false | 0 / 11 |
| 2malmatrix | malvar | 不适用（原 JSON 回显 true 未用） | false | false | 1,654,811 | 11 | false | 0 / 11（reference 2mal） |
| 2maloff | malvar | false | true | false | 1,368,131 | 11 | false | 0 / 11（reference 2mal） |
| 2matrix | rcd | 不适用（原 JSON 回显 true 未用） | false | false | 1,641,779 | 4 | false | 0 / 4（reference 2） |
| 2off | rcd | false | true | false | 1,363,311 | 4 | false | 0 / 4（reference 2） |
| 2tune | rcd | true | true | false | 0 | 213,655 | true | 0 / 213,655 |
| 2tuneflat | rcd | true | true | false | 0 | 0 | true | 0 / 0（reference 2tune） |
| 2tunehead | rcd | true | true | true | 243 | 213,658 | true | 0 / 213,648（reference 2tune） |

`reverse03` 数值顺序为 `[仅左, 两者, 仅右]`（左臂减右臂同坐标变化）：

| 对（左 - 右） | clip [仅左, 两者, 仅右] | black [仅左, 两者, 仅右] |
| --- | --- | --- |
| 1 - 1head | 1,291,820 / 76,361 / 6,115 | 0 / 11 / 0 |
| 1 - 1on | 1,368,181 / 0 / 0 | 0 / 11 / 0 |
| 1 - 2malmatrix | 18 / 1,368,163 / 286,648 | 0 / 11 / 0 |
| 1 - 2maloff | 59 / 1,368,122 / 9 | 0 / 11 / 0 |
| 1 - 2off | 14,539 / 1,353,642 / 9,669 | 11 / 0 / 4 |
| 2 - 2head | 0 / 0 / 113 | 1 / 3 / 74 |
| 2mal - 2 | 0 / 0 / 0 | 11 / 0 / 4 |
| 2malmatrix - 2maloff | 286,702 / 1,368,109 / 22 | 0 / 11 / 0 |
| 2maloff - 2mal | 1,368,131 / 0 / 0 | 0 / 11 / 0 |
| 2maloff - 2off | 14,513 / 1,353,618 / 9,693 | 11 / 0 / 4 |
| 2matrix - 2off | 278,599 / 1,363,180 / 131 | 0 / 4 / 0 |
| 2off - 2 | 1,363,311 / 0 / 0 | 0 / 4 / 0 |
| 2tune - 1tune | 0 / 0 / 0 | 213,655 / 0 / 0 |
| 2tune - 2tuneflat | 0 / 0 / 0 | 213,655 / 0 / 0 |
| 2tune - 2tunehead | 0 / 0 / 243 | 7 / 213,648 / 10 |

**Headroom 全幅（未插桩 TIFF 计数）。**

- PV1 同参：compatible16 的 1,368,181 clip 在 headroom 降到 82,476（`1 - 1head`：仅左 1,291,820、两者 76,361、仅右 6,115），black 保持 11 且同坐标全部共享；headroom 消掉大部分触顶但仍留 82,476（76,361 与 compatible16 共享、6,115 新增），且不改变 11 个全黑。仅开 lc（`1on`）才把 compatible16 的 1,368,181 clip 全部消掉（`1 - 1on`：仅左 1,368,181），black 11 共享。
- PV2 同参：compatible16 0 clip / 4 black 在 headroom 变为 113 clip / 77 black（`2 - 2head`：clip 仅右 113；black 仅左 1、两者 3、仅右 74）；headroom 新增 113 个触顶并显著改变全黑集合，仅 3 个 black 同坐标共享。
- PV2 分版：compatible16 0 clip / 213,655 black 在 headroom 变为 243 clip / 213,658 black（`2tune - 2tunehead`：clip 仅右 243；black 仅左 7、两者 213,648、仅右 10）；headroom 基本保留 213,648 个全黑，仅移出 7、新增 10，并新增 243 个触顶。因此 headroom 不消除 PV2 分版全黑，也不是其修复。

**14 臂同坐标归因。**

- PV2 固定 RCD：`lc_off`（2off 1,363,311 clip / 4 black）到 `lc_on`（2 0 / 4）消掉全部 1,363,311 个 clip（`2off - 2`：仅左 1,363,311；black 4 共享）；`matrix_only`（2matrix 1,641,779 / 4）与 `lc_off` 相比共享 1,363,180 个 clip，matrix_only 新增 278,599、lc_off 新增 131（`2matrix - 2off`），black 4 共享。即 RCD 下矩阵-only 的额外触顶主要落在 1,363,180 共享集之外新增的 278,599 个像素；lc_on 把 lc_off 的触顶全部消掉。
- PV2 强制 Malvar：`lc_off`（2maloff 1,368,131 / 11）到 `lc_on`（2mal 0 / 11）消掉全部 1,368,131 个 clip（`2maloff - 2mal`：仅左 1,368,131；black 11 共享）；`matrix_only`（2malmatrix 1,654,811 / 11）与 `lc_off` 共享 1,368,109，matrix_only 新增 286,702、lc_off 新增 22（`2malmatrix - 2maloff`），black 11 共享。
- 去马赛克核差异：同开 lc_on 时 `2mal - 2` 的 clip 全为 0，但 black 完全不共享（Malvar 仅左 11、RCD 仅右 4）；同关 lc（lc_off）时 `2maloff - 2off` 共享 1,353,618 个 clip，Malvar 独有 14,513、RCD 独有 9,693，black 同样完全不共享（11 对 4）。说明核切换改变的是像素集合（少量触顶与全部全黑位置），而 lc 开关改变的是绝大多数触顶的有无。
- 与 PV1 同参对照：`1 - 2maloff` 共享 1,368,122 个 clip（PV1 独有 59、PV2-Malvar-lc_off 独有 9），black 11 全部共享；`1 - 2malmatrix` 共享 1,368,163（PV1 独有 18、Malvar-matrix-only 独有 286,648），black 11 共享；而 `1 - 2off` 共享 1,353,642（PV1 独有 14,539、RCD-lc_off 独有 9,669），black 不共享（PV1 仅左 11、RCD 仅右 4）。即 PV1 同参的触顶集合与“PV2 强制 Malvar + lc_off”几乎重合（仅 59 / 9 差异），与 RCD lc_off 差异较大，进一步支持“输出矩阵超 1 + cam16 亮度压缩开关 + 核/黑位集合”的分解。
- 分版：`2tune - 1tune` 与 `2tune - 2tuneflat` 都是 black 仅左 213,655、clip 无差异，再次确认 PV2 分版全黑由对比度触发，而非触顶或 PV1 编码路径。

**严格局限（补）。** `paths03`/`reverse03` 只含 C 放行的端点与同坐标计数，不含阶段分布；headroom 计数为未插桩 TIFF 结果（C 通知，`paths03` 的 1head/2head/2tunehead 数值一致）；修正 `probe2-build` 的逐阶段实测与旧 RCD GPU flag 作废后的 CPU 复算结果仍待 C 另传；受控臂无产品端 override 对照；无包围真值，不据此判断画质优劣或真实细节恢复。

**F03 时间线与几何同步。** 本节与 `RAW03A.json` 已更新到 `paths03/reverse03` 与 headroom 全幅状态，不再停留在首批状态；S01 活跃区几何按 C/审阅报告为原始 `7168×5120` 到输出 `7028×4688`，非活跃/合法边界 `3,752,896` 像素（`7168×5120 − 7028×4688`），与 `RAW02C.md` 的引用对齐。

**F08 边界。** `paths03` 中 `2matrix`/`2malmatrix` 的 `gamut=false`，原 JSON 的 `lc: true` 是 `output_default()` 未用字段的回显；分析器现将其规范为 `lightness_compression_active=null`、`lightness_compression_applicable=false`、`lightness_compression_status="not_applicable"`。PV1 预览强制 `lc_off/lc_on` 由分析器拒绝（`output_arm_preview_lc_not_applicable`）；已测导出像素与 `probe2-build` 未改。

**F09 证据边界。** `paths03` 的 14 臂中只有 8 个默认路径臂 `has_control: true`（`1, 1head, 1tune, 2, 2head, 2tune, 2tuneflat, 2tunehead`）；受控 6 臂（`1on, 2mal, 2malmatrix, 2maloff, 2matrix, 2off`）均为 `has_control: false`。因此受控 6 臂的探针算术等价性依赖默认路径 8 组的对照证据，不能声称每个受控臂都有独立未插桩对照；`required_cases` 已同步收紧，未测的 `ar01_pv1_preview`/`ar01_pv2_preview` 移出必测清单并单列未测。
