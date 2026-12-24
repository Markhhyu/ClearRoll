# RAW01B 原生 ROI 对齐、像素差异与并排 PNG 工具

仅合成数据、纯内存的 Python 工具；不读写文件或路径、不联网、不读环境/时钟、不启动子进程，不使用 Pillow。改动仅限 `engine/tests/imaging_next/raw01b/`。

## 稳定接口

```python
def crop_native(pixels, native_origin, roi):
    # -> (裁片 ndarray, {"native": (x, y, w, h),
    #                    "rows": (r0, r1), "cols": (c0, c1)})

def pixel_diff(left, right):
    # -> {"identical": bool, "changed_pixels": int, "total_pixels": int,
    #     "max_abs": int, "mean_abs": float, "dtype": "uint8" | "uint16"}

def encode_png_rgb(pixels):
    # -> 无损、无元数据 PNG bytes

def render_pair(left, right, roi, mode):
    # -> {"png": bytes,
    #     "crops": {"left": {...}, "right": {...}},
    #     "layout": {"size": (W, H),
    #                "left": (x, y, w, h), "right": (x, y, w, h)},
    #     "diff": {...}}
```

- 模块常量：`SIDE_FIELDS`、`MODES = ("pv", "preview_export")`、`SURFACES = ("source", "preview", "export")`、`PREFERRED_ROI_WIDTHS = (384, 512, 640)`、`ERROR_REASONS`。
- 输入非法时抛 `ValueError`，消息为 `ERROR_REASONS` 中的固定原因码；不修改入参，不把原因码以外数据写入异常或返回值。
- `roi = (x, y, w, h)` 为共享全图原生坐标，非布尔整数，`x, y >= 0`、`w, h >= 1`；越界直接拒绝，不夹取、不缩放。

## 输入声明（每侧为内置 dict，恰含 10 字段）

| 字段 | 稳定约定 |
| --- | --- |
| `pixels` | 内置 `np.ndarray`（`type(pixels) is np.ndarray`），HWC RGB，`shape=(H, W, 3)` 且 `H,W >= 1`，严格 `uint8` 或 `uint16`；允许只读与跨步/负步长视图，拒绝 `MaskedArray`、`memmap` 及自定义 `ndarray` 子类（`invalid_pixels`） |
| `native` | `(x0, y0)` 原生整数原点，表示 `pixels[0, 0]` 在整幅原生帧中的坐标 |
| `native_size` | `(W0, H0)` 整幅原生帧尺寸；必须容纳 `native + pixels` 范围，两侧必须相同 |
| `upright` | 必须严格为 `True`（已正向确认） |
| `unscaled` | 必须严格为 `True`（无缩放确认） |
| `id` | 两侧必须相同，严格匹配 `^[A-Z][0-9]{2}-[A-Z][0-9]{2}$`（如 `S01-R01`） |
| `frame` | 两侧必须相同的短 ASCII 帧标签（字母/数字/`. _ -`，长度 1–16） |
| `pv` | 严格整数 `1` 或 `2` |
| `surface` | `source`、`preview` 或 `export` |
| `output` | 恰含 `{"color": "sRGB", "bit_depth": 8 或 16}`，严格 `sRGB`，位深与 `pixels` 类型一致 |

- `mode="pv"`：PV1 与 PV2 对照，两侧 `pv` 分别为 1、2，`surface` 必须相同且可为 `source`/`preview`/`export`。
- `mode="preview_export"`：同 PV 对照，左 `preview`、右 `export`，两侧 `pv` 相同；两侧仍须同为严格 sRGB、相同位深。
- `surface="source"` 仅接受原生满幅 RGB8 源图：`native=(0,0)`、`native_size` 等于数组宽高、`uint8` 且 `output.bit_depth=8`。
- 两侧必须同 `native_size`、`frame`、`id`、位深与 `output`；禁止分辨率、帧、方向（非 `upright`）、缩放（非 `unscaled`）错配。允许两侧数组原点不同，此时仍按同一全图原生 ROI 1:1 对齐裁片；半幅或缩放数据冒充原生/满幅直接拒绝。
- 私有/路径式字符串、非法标识、控制符、字典子类或缺失/多字段均被拒绝。

## 像素差异与 PNG 布局

- 差异在同 ROI 同形状同位深裁片上逐通道精确整数绝对差：`changed_pixels` 为任一通道非零的像素数，`total_pixels=w*h`，`max_abs` 为全通道最大差，`mean_abs` 为 `w*h*3` 个样本绝对差均值。
- PNG 只含 `IHDR`、`IDAT`、`IEND` 三类块，零辅助/元数据块；颜色类型 RGB(2)，位深 8/16，无交错，逐行 filter 0，16 位按网络大端序；`zlib` 级别 9，纯内存确定性输出。
- 画布位深与输入一致；两块裁片按 1:1 原像素贴入左右两栏并保留在 `layout` 返回的矩形内，标签不覆盖任何裁片像素。画布最小栏宽 120 像素用于容纳页眉换行，图像本身绝不缩放；每栏宽高等于 ROI 宽高（100%）。
- 内置 5×7 ASCII 位图字标（A–Z、0–9、空格及 `- . _ = , % /`），页眉每栏显示：
  1. `A/B ID=<id> F=<frame> PV=<1|2> <SOURCE|PREVIEW|EXPORT>`
  2. `ROI <x>,<y> <w>X<h> 100%`
  3. `OUT COLOR=SRGB BIT=<8|16>`（显式 sRGB 标注写进图头像素，不写 PNG 块）
- 页脚：`MODE=<PV|PREVIEW_EXPORT> DIFF CHANGED=<n>/<total> MAX=<max_abs>`。行间留分隔线，页眉/页脚/分隔线均在裁片矩形之外。
- 建议 ROI 宽度优先 `384`、`512`、`640`，工具不强制限制具体宽度。

## 自测

- `test_sheet.py`：标准库 `unittest` + numpy，全部内存合成；内置标准库 PNG 解析器核验签名、CRC、块序列、filter、位深及还原像素。
- 覆盖 18 组：uint8/uint16 无损与 16 位大端、三种 `pv` 表面、`preview_export` 同 PV 左预览右导出、非对称单像素差异、不同原点与 1px 偏移对齐、原生坐标边界与越界、方向/缩放/半幅冒充原生、色彩/位深错配、非法标识/帧/字段/像素数组、掩码与 ndarray 子类拒绝、只读与跨步内置数组接受、模式关系、标签不遮像素与 sRGB 图头、ROI 宽 384/512/640、辅助函数校验、纯内存无文件 I/O/不改入参/确定性、冻结版有效输入解压后整张画布像素 SHA-256 与指标回归（保留块/尺寸断言和同机字节确定性，不冻结跨系统 zlib 压缩流）。
- 通用相对命令：`python -B engine/tests/imaging_next/raw01b/test_sheet.py -v`。
- 动态自测经原实验互斥入口以 `test` 模式排队，单批限时 120 秒，不裸跑；自测纯内存不产生输出文件。
