# RAW01C 同输入色域变换归因工具

纯内存 numpy RGB16 工具：对同一线性输入、同一全图原生坐标 ROI 的多个输出做精确像素绝对差、消除比例与残差归因，并逐侧校验身份与实际分派声明。仅合成数据；不读写文件、图片或路径，不联网、不读时钟、不启动子进程；不修改产品，仅新增 `engine/tests/imaging_next/raw01c/`。

## 稳定接口

```python
def classify_declaration(expected, observed):
    # 独立期望声明 vs 实际观测声明 -> {"status": "pass"|"fail"|"unknown",
    #                                   "reasons": tuple[str, ...]}

def roi_abs_diff(left, right, roi, *, chunk_rows=None):
    # left/right 为图像记录 dict；roi=(x,y,w,h) 共享全图原生坐标
    # -> {"crops": {"left": {...}, "right": {...}},
    #     "diff": HWC uint16 逐通道 |L-R|, "diff_sum": int,
    #     "changed_pixels": int, "total_pixels": int,
    #     "max_abs": int, "mean_abs": float}

def attribute(records, plan, roi, *, chunk_rows=None):
    # records: arm_id -> 记录 dict；plan 为冻结臂/比较对声明
    # -> {"status": "pass"|"fail"|"unknown",
    #     "reasons": tuple[str, ...],
    #     "declarations": {arm_id: {"status", "reasons"}},
    #     "comparisons": {pair_id: {...}},
    #     "summary": {...}}
```

- 模块常量：`FROZEN_PLAN`（冻结臂与比较对）、`REASON_CODES`（有限原因码全集）、`DECLARATION_FIELDS`、`SCALAR_DECL_FIELDS`、`REQUIRED_RECORD_FIELDS`、`ROLES`、`DEFAULT_CHUNK_ROWS=64`。
- `roi_abs_diff` 对非法记录/数组/位深/原点/尺寸/ROI/越界抛 `ValueError`（固定原因码）；`attribute` 对缺测、非法、越界、声明/身份错误返回 `unknown`/`fail` 状态与原因，不抛异常；`classify_declaration` 恒返回三态结果。
- 状态判定：任一 `*_mismatch`、`output_mismatch`、`plan_constraint` 或 `aa_nonzero` 为 `fail`；其余原因（缺测、未知、非法、越界、`baseline_zero` 等）为 `unknown`；无原因为 `pass`。`reasons` 升序去重，只含 `REASON_CODES` 中固定代码，不携带入参值。

## 输入声明

每个比较使用共享 `roi = (x, y, w, h)`（内置 tuple/list、非布尔整数，`x,y >= 0`、`w,h >= 1`）。每条 arm 记录为内置 dict，必需字段：

| 字段 | 约定 |
| --- | --- |
| `pixels` | 严格内置 `np.ndarray`（`type(pixels) is np.ndarray`），HWC RGB，`dtype=uint16`，`H,W >= 1`；允许只读、正/负步长跨步视图；拒绝 `MaskedArray`、`memmap`、自定义子类（`invalid_pixels`）及任何非 `uint16` 位深（`invalid_dtype`） |
| `native` | `(x0, y0)` 非布尔整数，像素 `[0,0]` 的全图原生坐标；允许各臂原点不同 |
| `native_size` | `(W0, H0)` 整幅原生尺寸；容纳 `native + pixels`，所有臂必须一致 |
| `input_id` | 短 ASCII 匿名输入编号（字母/数字/`._-`，1–32 字符），不得为保留缺测字（`unknown`、`unmeasured`、`missing`、`null`、`none`、`undefined`、`n/a`、`na`，大小写不敏感），所有臂必须相同 |
| `frame` | 短 ASCII 帧标签，同样禁用上述保留字，所有臂必须相同 |
| `pv` | `1` 或 `2` 非布尔整数 |
| `surface` | `preview` 或 `export` |
| `transform` | 实际分派变换 `display` 或 `output` |
| `gamut_compress` | `off` 或 `on` |
| `lightness_compression_active` | 严格布尔 |
| `cache_state` | `cold` 或 `warm` |
| `output` | 内置 dict（恰含 `color`、`bit_depth`）；实际接受域为可打印 ASCII 色彩名与 8/16 位深，冻结声明与全臂必须严格 `{"color": "sRGB", "bit_depth": 16}`；混色彩/ICC 或混位深记 `output_mismatch`，缺失/非法记 `output_*_unknown` |

- 缺失必需字段记 `missing_measurement` 及对应 `*_observed_unknown`，并保持状态不通过；记录额外非必需键忽略。`expected` 声明额外键（不在 `DECLARATION_FIELDS`）记 `expected_unsupported_field` 且不得通过；`observed` 额外键忽略。
- 实际分派声明逐字段对比 `plan["arms"][arm_id]`：期望或观测非法/缺测记 `*_expected_unknown`/`*_observed_unknown`（`output` 记 `output_*_unknown`），有效值不等记 `*_mismatch`（含 `output_mismatch`）。
- 同输入身份跨全部臂比较：`input_id`、`frame`、`native_size` 各自不同记 `*_mismatch`；即使某臂缺 `pixels` 或像素非法，仍逐臂检查该三项身份，已知错配 `fail` 优先于缺测/非法 `unknown`。`roi_abs_diff` 遇到两侧 `native_size` 不同直接以 `native_size_mismatch` 拒绝。原始像素索引按各臂 `native` 与共享 `roi` 1:1 裁切，不缩放。

## 冻结臂与比较对（`FROZEN_PLAN`）

所有 PV1 臂 `lightness_compression_active=false`，输出 sRGB RGB16；`transform` 与 `surface` 相互独立：`display` 可用于 preview 或 export 且必须 `gamut_compress=off`；`output` 可用于 preview 或 export。真实反向试验是导出走 `display_transform`，故 `pv1_export_off` 必为 `surface=export, transform=display, gamut_compress=off`。

| arm | pv | surface | transform | gamut_compress | lightness | cache |
| --- | ---: | --- | --- | --- | --- | --- |
| `pv1_preview_off` | 1 | preview | display | off | false | cold |
| `pv1_export_on` | 1 | export | output | on | false | cold |
| `pv1_export_off` | 1 | export | display | off | false | cold |
| `pv1_preview_on` | 1 | preview | output | on | false | cold |
| `aa_warm` | 1 | preview | display | off | false | warm |
| `aa_cold` | 1 | preview | display | off | false | cold |
| `pv2_preview` | 2 | preview | output | on | true | cold |
| `pv2_export` | 2 | export | output | on | true | cold |

| pair | left | right | role | 说明 |
| --- | --- | --- | --- | --- |
| `pv1_off_on` | `pv1_preview_off` | `pv1_export_on` | baseline | PV1 普通 off / 导出 on 原始基线 |
| `pv1_off_off` | `pv1_preview_off` | `pv1_export_off` | counterfactual | 两边同 off（导出走 display/off） |
| `pv1_on_on` | `pv1_preview_on` | `pv1_export_on` | counterfactual | 两边同 on |
| `pv1_on_off` | `pv1_preview_on` | `pv1_export_off` | counterfactual | 反向 on/off（导出 display/off） |
| `warm_cold_aa` | `aa_warm` | `aa_cold` | aa | 暖冷 A/A，必须零差 |
| `pv2_reference` | `pv2_preview` | `pv2_export` | reference | 仅同 PV2 参照，亮度压缩开 |

- `plan` 为内置 dict，恰含 `arms` 与 `pairs`；每对恰含 `left`/`right`/`role`；恰有一个 `baseline`。`plan` 结构错误记 `plan_invalid`；臂期望含额外键记 `expected_unsupported_field`；配置违反冻结规则记 `plan_constraint`（含：PV1 开亮度压缩、PV2 非参照或关亮度、基线左 preview/display/off 配右 export/output/on、反事实仅允许 `display/off+display/off`、`output/on+output/on`、`output/on+display/off`、参照非 preview/export 或非同 PV2、`display` 配 `gamut_compress=on`、反事实或基线左右颠倒、A/A 非一暖一冷或除缓存外声明不同）。
- 交换左右记录必须逐侧匹配各自 arm 的期望声明：交换 `pv1_preview_off` 与 `pv1_export_on` 记 `surface/transform/gamut_compress_mismatch`；交换暖冷臂记 `cache_state_mismatch`；交换 PV2 两臂记 `surface_mismatch`；整体交换 A/A 计划侧并保持记录对应 arm 仍可逐侧匹配。
- A/A 对 `diff_sum!=0` 记 `aa_nonzero` 并 `fail`；PV2 参照只报告差值（`summary.pv2_reference_diff_sum`），不强制为零但只允许冻结 PV2 参照声明。

## 像素绝对差、消除比例、残差与分行分块

- 计算在共享 ROI 同原生坐标裁片上以整数绝对差完成：逐通道 `|int32(L)-int32(R)|`，通道绝对差总和为 `diff_sum`，`changed_pixels` 为任一通道非零的像素数，`max_abs` 为最大绝对差，`mean_abs = diff_sum/(w*h*3)`。
- **分行分块**：`roi_abs_diff` 与 `attribute` 均按行块迭代计算（默认 `DEFAULT_CHUNK_ROWS=64`，并按 `CHUNK_TARGET_BYTES=8 MiB` 限制单块临时 int32 字节），不物化全幅 int64 差数组；`attribute` 不保留整幅 `diff`，只累计统计量，`roi_abs_diff` 仅分配最终 `uint16` 输出 `diff`。`chunk_rows` 可选覆盖块高，结果与分块方式无关。
- `comparisons[pair_id]` 固定含：`left`、`right`、`role`、`diff_sum`、`changed_pixels`、`total_pixels`、`max_abs`、`mean_abs`、`dtype="uint16"`。`counterfactual` 另含：`eliminated_ratio = (baseline_sum - diff_sum)/baseline_sum`、`residual_ratio = diff_sum/baseline_sum`、`residual_sum`、`residual_changed_pixels`、`residual_max_abs`。
- 基线零时绝不做零除：`eliminated_ratio`、`residual_ratio` 均为 `None`，记 `baseline_zero`（`unknown`，不通过），残差绝对量仍报告。
- `summary` 固定含：`baseline_pair`、`baseline_diff_sum`、`aa_diff_sum`、`aa_zero`、`pv2_reference_diff_sum`（无对应角色时为 `None`；多个 A/A 或参照对取最大差值用于汇总）。

## 交接例子

从仓库根目录可直接复跑；各臂 declaration 直接取 `FROZEN_PLAN` 期望，其中
`pv1_export_off` 为 `surface=export/transform=display/gamut_compress=off`：

```python
import sys
sys.path.insert(0, "engine/tests/imaging_next/raw01c")
import attribute as att
import numpy as np

base = (
    (np.arange(240 * 320 * 3, dtype=np.int64) % 20000)
    .astype(np.uint16)
    .reshape(240, 320, 3)
)
records = {
    arm_id: {
        "pixels": base.copy(), "native": (0, 0), "native_size": (320, 240),
        "input_id": "SYN-01", "frame": "F01",
        **att.FROZEN_PLAN["arms"][arm_id],
    }
    for arm_id in att.FROZEN_PLAN["arms"]
}
records["pv1_export_on"]["pixels"] = base + np.uint16(12)
records["pv1_preview_on"]["pixels"] = base + np.uint16(4)
records["pv1_export_off"]["pixels"] = base + np.uint16(2)
# A/A 与 PV2 参照两端像素相同。
result = att.attribute(records, att.FROZEN_PLAN, (0, 0, 320, 240))
assert result["status"] == "pass"
assert result["comparisons"]["pv1_off_on"]["diff_sum"] == 2_764_800
assert result["comparisons"]["pv1_off_off"]["eliminated_ratio"] == 5 / 6
# 全幅 320x240 分 4 块（64/64/64/48 行）计算：
# pv1_off_off diff_sum=460,800；pv1_on_on diff_sum=1,843,200,
# eliminated_ratio=1/3；pv1_on_off diff_sum=460,800, eliminated_ratio=5/6；
# warm_cold_aa 与 pv2_reference diff_sum=0；aa_zero=True。
```

动态自测仅经原实验互斥入口以 `test` 模式排队执行相对命令 `python -B engine/tests/imaging_next/raw01c/test_attribute.py -v`，单批限时 120 秒，不裸跑；纯内存不产生输出文件。
