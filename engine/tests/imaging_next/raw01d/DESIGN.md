# RAW01D 全幅成片交叉核验与分阶段预算工具

状态：已按冻结口径实现小型纯内存工具，接受内存中的合成 RGB16 数组与声明字典（`np.ndarray`、HWC RGB、`uint16`），不接收文件路径，不读写图片或派生像素，不联网、不读时钟、不启动子进程；依赖 `numpy` 与标准库。设计依据为 RAW-01C 的色域归因与真实桌面复核结论。

## 1. 固定接口

```python
def frozen_spec(pv, *, input_id="SYN-01", frame="F01",
                native_size=(8, 6), upstream_id="UP01"):
    """返回指定 PV 的固定臂/比较对 spec；PV1、PV2 分别独立调用。"""

def classify_declaration(expected, observed):
    # -> {"status": "pass"|"fail"|"unknown",
    #     "reasons": tuple[str, ...]}

def roi_stats(left, right, roi, *, chunk_rows=None):
    # 共享原生 ROI=(x,y,w,h)；按行分块统计，不保留整幅差缓冲
    # -> {"crops": {"left": {...}, "right": {...}},
    #     "diff_sum": int, "changed_pixels": int, "total_pixels": int,
    #     "max_abs": int, "mean_abs": float, "dtype": "uint16"}

def verify_cross(records, spec, roi, *, chunk_rows=None):
    # 单一 PV 独立核验；records: arm_id -> record dict
    # -> {"status": "pass"|"fail"|"unknown",
    #     "reasons": tuple[str, ...],
    #     "declarations": {arm_id: {"status", "reasons"}},
    #     "comparisons": {pair_id: {...}},
    #     "summary": {...}}

def budget_account(spec):
    # -> {"status": "pass"|"fail"|"unknown",
    #     "reasons": tuple[str, ...],
    #     "limit_mib": int, "reserve_mib": int,
    #     "conservative_mib": number, "headroom_mib": number,
    #     "stages": {name: {"measured_increment_mib": int,
    #                       "conservative_increment_mib": int}}}
```

- 固定 `REASON_CODES` 有限原因码；三态优先级 `fail > unknown > pass`。`*_mismatch`、控制零差失败、预算少报/盲区不足/超限/余量不足为 `fail`；缺测、未知、非法输入、未覆盖预算为 `unknown`。
- `spec` 固定字段：`{"pv": 1|2, "identity": {"input_id", "frame", "native_size", "upstream_id"}, "arms": {arm_id: 期望声明}, "pairs": {pair_id: {"left","right","role"[, "left_ref","right_ref"]}}}`；结构错误记 `spec_invalid`，配置违反固定语义记 `spec_constraint`，`expected` 额外键记 `expected_unsupported_field` 且不得静默通过。
- 严格冻结：PV1/PV2 的臂集合、每个臂的完整期望声明、比较对集合及每对的 `left`/`right`/`role` 必须与 `frozen_spec(pv, ...)` 的冻结模板完全一致；反向对的 `left_ref`/`right_ref` 也固定在模板中。缺失/额外臂或比较对、交换左右、自配对 A/A、交换/替换/增删 reference 以及任何臂声明或角色篡改均拒绝（语义篡改记 `spec_constraint`，结构缺项/多项记 `spec_invalid`）。

## 2. 固定记录字段与语义

记录为内置 `dict`，固定字段：

- 图像/身份：`pixels`、`native`、`native_size`、`input_id`、`frame`、`pv`、`variant`、`cache_state`、`repeat`、`full_frame`、`output`。
- 配方/上游：`stock`、`paper`、`seed`、`auto_exposure`、`grain`、`glow`、`haze`、`upstream_id`。
- 仅 `variant="instrumented"` 必须有分派声明：`surface`、`transform`、`gamut_compress`、`lightness_compression_active`。

严格口径：

- `pixels` 仅内置 `np.ndarray`（`type(pixels) is np.ndarray`），`dtype=uint16`，HWC RGB，`H,W >= 1`；允许只读及正/负重步长跨步视图；拒绝 `MaskedArray`、`memmap`、子类（`invalid_pixels`）及非 `uint16`（`invalid_dtype`）。
- 全帧原生：`native_size` 与 `pixels.shape` 的 `(W,H)` 一致，`native == (0,0)`，`full_frame is True`；错位、半幅、缩放或形状不符拒绝（`native_mismatch`/`not_full_frame`/`full_frame_mismatch`）。
- 同版同图同帧：`pv == spec["pv"]`，全部臂同一 `input_id`、`frame`、`native_size`、`upstream_id` 且与 `spec["identity"]` 一致；`input_id`/`frame`/`upstream_id` 为短 ASCII 标识，禁用保留字 `unknown/missing/unmeasured/null/none/undefined/n/a/na`。
- 配方固定：`stock=="50D"`、`paper=="2383"`、`seed==211`（非布尔整数）、`auto_exposure is False`、`grain is False`、`glow is False`、`haze is False`；上游开关交叉只允许声明臂上的固定开关差异。
- 输出固定：`output == {"color": "sRGB", "bit_depth": 16}`；混位深/色域拒绝。
- 原版对照：`variant=="original"` 无插桩记录不需要分派字段，也不把其附带的分派值当作已观测分派；只核对其身份/配方/全帧/像素及与参考臂的像素相等，声明表不输出或声称原版分派。`variant=="instrumented"` 缺分派字段记 `*_observed_unknown`，不通过。
- 声明与身份逐项独立检查；即使某臂缺像素或像素非法，其它臂已知的身份/配方/帧/分派错配仍产生 `*_mismatch` 并使 `fail` 优先于缺测 `unknown`；缺测、非法、越界 ROI 等不得 `pass`。

## 3. PV1/PV2 固定臂与比较对

`frozen_spec(1)` 与 `frozen_spec(2)` 各自固定 12 个臂、10 个比较对；`verify_cross` 每次只接受一个 `pv`，禁止跨 PV 混用。字段含义：`surface=preview|export`，`transform=display|output`，`gamut_compress=off|on`，`lightness_compression_active` 为实际分派布尔。

| 版本 | off 臂分派 | on 臂分派 | 说明 |
| --- | --- | --- | --- |
| PV1 | preview/export 均 `display/off/False` | preview/export 均 `output/on/False` | 原始预览 `display/off`、导出 `output/on`、亮度固定关；导出的 off 用 `display/off` |
| PV2 | preview/export 均 `output/off/True` | preview/export 均 `output/on/True` | 原始两侧 `output/on` 亮度开；off 仍走 `output`（CAM16 执行）且只关色度膝点，亮度保持开 |

- 四组开关对：`same_off`（同关）、`same_on`（同开）、`off_on`（关开）、`on_off`（开关）。同关与同开两侧像素必须零差（PV2 同开同时是零基线原始终点）；开关对两侧各自逐侧对参考：`on_off` 左对 `export_on`、右对 `preview_off`，两个参考差都必须为零（`reverse_reference_mismatch` 否则 `fail`），并返回 `left_ref_diff_sum`/`right_ref_diff_sum`；reference 只允许冻结模板中的固定映射，不接受自定义替换。
- 基线：PV1 的基线为 `off_on`（原始预览 off / 导出 on）；PV2 的基线为 `same_on`（原始两侧 on，固定零差）。跨对/反向对相对基线算 `eliminated_ratio`、`residual_ratio`、`residual_sum`；基线为零时这些比例字段为 `None`，`ratio_defined=False`，`ratio_status="undefined_baseline_zero"`，`summary["ratio_undefined_reason"]="baseline_zero"`，不除零、不误报消除；`zero` 与原版/暖读/恢复控制仍须零差。
- 其余控制均两侧零差：`original` 角色（原版无插桩 vs 插桩原始，预览/导出各一对；任一非零 `original_mismatch`）、`aa` 角色（暖读 A/B 重复，预览/导出各一对；`aa_nonzero`）、`restore` 角色（恢复 vs 原始，预览/导出各一对；`restore_mismatch`）。同关/同开/零基线控制非零记 `zero_nonzero`。
- `comparisons` 每项固定含 `left`、`right`、`role`、`diff_sum`、`changed_pixels`、`total_pixels`、`max_abs`、`mean_abs`、`dtype`；基线/跨/反向另含比例字段（零基线为 `None`）；反向另含两侧参考字段。`summary` 固定含 `baseline_pair`、`baseline_diff_sum`、`ratio_defined`、`ratio_undefined_reason`、`zero_ok`、`original_ok`、`aa_ok`、`restore_ok`、`reverse_reference_ok`。

## 4. ROI 分块统计

- `roi_stats` 要求两侧 `native_size` 相同，不同抛 `ValueError("native_size_mismatch")`；原生坐标 `roi=(x,y,w,h)` 两侧同坐标裁切，允许不同 `native` 原点，越界抛 `roi_out_of_bounds`。
- 默认按 64 行分块并受 8 MiB 临时 int32 块预算约束，`chunk_rows` 可显式指定正整数；每块计算 `diff_sum`、任一通道非零的 `changed_pixels`、`max_abs`，`mean_abs = diff_sum / (w*h*3)`；不物化整幅差数组。`verify_cross` 使用全帧记录上的同一 ROI 分块路径。

## 5. 分阶段预算保守核算

`budget_account(spec)` 固定 schema：

```python
spec = {
    "mode": "host" | "desktop",         # host: 78% 上限；desktop: 85% 上限
    "total_mib": 1000,                  # 正有限数
    "idle_samples_mib": [100, 105, 103, 102, 101],  # 必须恰 5 样本
    "stages": {
        "stage_name": {
            "measured_increment_mib": 100,
            "resident_mib": 100,        # 新增常驻
            "overlap_mib": 10,          # 重叠
            "temporary_mib": 5,         # 临时
            "driver_mib": 5,            # 额外驱动
            "blind_mib": 10,            # 盲区，至少 ceil(实测增量 10%)
        },
    },
}
```

- 取五样本空载最大值；`limit_mib = floor(total_mib * 78/100)`（host）或 `floor(total_mib * 85/100)`（desktop）；`reserve_mib = ceil(total_mib * 5/100)`（额外 5 个百分点预留，向上取整）。
- 每阶段独立合计 `ceil(新增常驻)+ceil(重叠)+ceil(临时)+ceil(额外驱动)+ceil(盲区)`，实测增量向上取整；`blind_mib >= ceil(measured_increment_mib / 10)`，且阶段保守增量不小于向上取整后的实测增量（否则 `budget_blind_insufficient` / `budget_underreported`）。
- 跨阶段取最大阶段保守增量，不跨阶段重复累加：`conservative_mib = max_idle + max_stage + reserve_mib`，`headroom_mib = limit_mib - conservative_mib`。仅当 `headroom_mib > 0` 才通过；`<0` 记 `budget_over`，`==0` 记 `budget_no_headroom`，均为 `fail`。
- 拒绝漏项（缺 stage/字段/五样本不足记 `budget_missing`）、负数/布尔/非有限/非法类型或额外字段（`budget_invalid`）；未提供实测增量不得通过（`unknown`，不满足 `pass`）。`stages` 返回每阶段 `measured_increment_mib` 与 `conservative_increment_mib`。

## 6. 稳定接入示例

从仓库根目录可直接复跑（PV2 用 `vf.frozen_spec(2)`，其基线 `pv2_same_on` 为零基线，比例字段为 `None` 且 `ratio_defined=False`）：

```python
import sys
sys.path.insert(0, "engine/tests/imaging_next/raw01d")
import film_cross as vf
import numpy as np

spec = vf.frozen_spec(
    1, input_id="SYN-01", frame="F01", native_size=(4, 3),
    upstream_id="UP01",
)
base = (
    (np.arange(4 * 3 * 3, dtype=np.int64) % 200)
    .astype(np.uint16)
    .reshape(3, 4, 3)
)
offsets = {
    "pv1_preview_off": 0, "pv1_export_off": 0,
    "pv1_preview_on": 12, "pv1_export_on": 12,
    "pv1_original_preview": 0, "pv1_original_export": 12,
    "pv1_warm_preview_a": 0, "pv1_warm_preview_b": 0,
    "pv1_warm_export_a": 12, "pv1_warm_export_b": 12,
    "pv1_restore_preview": 0, "pv1_restore_export": 12,
}

def record(arm_id):
    arm = spec["arms"][arm_id]
    item = {
        "pixels": base + np.uint16(offsets[arm_id]),
        "native": (0, 0),
        "native_size": spec["identity"]["native_size"],
        "input_id": spec["identity"]["input_id"],
        "frame": spec["identity"]["frame"],
        "pv": spec["pv"],
        "variant": arm["variant"],
        "cache_state": arm["cache_state"],
        "repeat": arm["repeat"],
        "full_frame": True,
        "stock": "50D", "paper": "2383", "seed": 211,
        "auto_exposure": False, "grain": False, "glow": False,
        "haze": False,
        "upstream_id": spec["identity"]["upstream_id"],
        "output": {"color": "sRGB", "bit_depth": 16},
    }
    if arm["variant"] == "instrumented":
        item.update(
            surface=arm["surface"],
            transform=arm["transform"],
            gamut_compress=arm["gamut_compress"],
            lightness_compression_active=arm[
                "lightness_compression_active"
            ],
        )
    return item

records = {arm_id: record(arm_id) for arm_id in spec["arms"]}
result = vf.verify_cross(records, spec, (0, 0, 4, 3))
assert result["status"] == "pass"
assert result["comparisons"]["pv1_off_on"]["diff_sum"] == 12 * 3 * 4 * 3
assert result["comparisons"]["pv1_on_off"]["eliminated_ratio"] == 0.0
assert result["summary"]["ratio_defined"] is True

budget = vf.budget_account({
    "mode": "host",
    "total_mib": 1000,
    "idle_samples_mib": [100, 105, 103, 102, 101],
    "stages": {
        "open": {
            "measured_increment_mib": 100,
            "resident_mib": 100,
            "overlap_mib": 10,
            "temporary_mib": 5,
            "driver_mib": 5,
            "blind_mib": 10,
        },
    },
})
assert budget["status"] == "pass"
assert budget["limit_mib"] == 780
assert budget["reserve_mib"] == 50
assert budget["conservative_mib"] == 285   # 105 + 130 + 50
assert budget["headroom_mib"] == 495      # 780 - 285
```

## 7. 输入边界与示例复跑

工具只接受内存中的 RGB16 合成输入；`test_film_cross.py` 覆盖固定 PV1/PV2 分派与 off 膝点语义、PV1/PV2 分别交叉、原版像素-only（无分派不伪称）、暖读 A/A、恢复、反向逐侧参考、零基线比例 `None`/无定义、同关/同开/控制非零拒绝、严格冻结臂/比较对/reference 篡改拒绝、身份/帧/输入/上游/配方/全帧/声明拒绝、缺测与错误优先级、ROI 分块、预算上下取整/跨阶段取最大/边界与非法输入拒绝及纯内存确定性。第 6 节示例只生成内存数组，可按文档直接复跑。
