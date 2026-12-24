# RAW-01 路径判别工具

仅比较合成声明的纯函数工具；不读文件、不扫描目录、不访问私人素材或路径、不联网、不读时钟和环境、不启动子进程，不是实机测量。改动仅限 `engine/tests/imaging_next/raw01/`。

## 接口

```python
def classify(expected: dict, observed: dict) -> dict:
    # {"status": "pass" | "fail" | "unknown", "reasons": tuple[str, ...]}
```

- 纯函数，零 import，不修改入参，不抛异常；`reasons` 为升序去重的原因码元组，不含入参值或路径，`pass` 时为空。
- `expected`、`observed` 必须都是内置 `dict`（不接受 `dict` 子类；顶层返回 `expected_invalid`/`observed_invalid`，`frame` 记 `frame_*_unknown`）。
- `expected` 须含全部 12 个顶层键，缺键记 `*_expected_unknown`；出现额外键记 `expected_unsupported_field`，但仍继续比较已知字段，不吞 PV、模式或帧错配。`observed` 允许额外测量键。
- 键缺失、`None`、类型或枚举不符均为未知，绝不通过；期望缺测不得由观测补齐。

## 必需字段

| 字段 | 取值/校验（严格类型，布尔不冒充整数） |
| --- | --- |
| `pv` | 非布尔整数 `1` 或 `2`；其他版本一律未知 |
| `kernel` | `rcd`、`malvar`、`2x2`，或 `libraw:<算法>`；算法仅限 `linear`、`bilinear`、`vng`、`ppg`、`ahd`、`dcb`、`aahd`、`afd`、`vcd`、`mixed`、`lmmse`、`amaze`、`dht`、`rcd`、`xtrans`、`half_size` |
| `fallback` | `none`、`gpu_disabled`、`pixel_changing_config`、`gpu_unavailable`、`gpu_error` |
| `frame` | 恰好七键字典：`sample`、`session`、`generation`、`sequence`、`build`、`resources`、`extent` |
| `surface` | `preview_fit_first`、`preview_full_quality`、`preview_1to1`、`preview_half_fast`、`proof`、`tiff16`、`export_base`、`export_film` |
| `raw_mode` | `compatible16` 或 `headroom` |
| `half_size` | 严格布尔 `True`/`False`（`0`/`1`、字符串均非法） |
| `src_width`、`src_height` | 非布尔整数且 `>= 1`（源尺寸；`9` 为包含边界） |
| `cancelled` | 严格布尔 `True`/`False` |
| `cache_revision` | 非空合成 ID 字符串 |
| `output_pixel_class` | 非空合成 ID 字符串（仅等价类 ID，不含像素） |

`frame` 子键：`sample`、`session`、`build`、`resources` 为非空合成 ID；`generation`、`sequence` 为非布尔整数且 `>= 0`；`extent` 为 `full` 或 `half`。`frame` 逐子键校验和比较：缺子键、多子键或子值非法记 `frame_*_unknown`，但仍在其余有效子键上检出 `frame_mismatch`（已知代次/图错配不被缺子键吞掉）。

合成 ID 不得含空白、C0 控制符、DEL、C1 控制符（U+007F–U+009F）、`/`、`\`，也不得为保留缺测词 `unknown`、`unmeasured`、`missing`、`null`、`none`、`undefined`、`n/a`、`na`。

## 原因码与判定

- 输入级：`expected_invalid`、`observed_invalid`、`expected_unsupported_field`、`expected_inconsistent`、`observed_inconsistent`。
- 每个顶层字段 `<d>` 三种：`<d>_mismatch`（双方有效但不等）、`<d>_expected_unknown`、`<d>_observed_unknown`；全部固定于有限集合 `REASON_CODES`。
- 逐字段、逐帧子键收集原因；存在任一 `*_mismatch` 则 `fail`，否则有任何未知/非法/不支持/不一致则 `unknown`，全部匹配才 `pass`。缺测与已知错配并存时两者都保留，`fail` 优先，不吞缺测。

## 内部一致性（仅校验单侧声明）

对 `expected`、`observed` 各自检查；只使用有效且已给出的字段，缺字段不掩盖仍可确定的不一致。违反任一条记该侧 `*_inconsistent`：

1. 表面与半幅：`half_size=True` 只允许 `preview_half_fast` 或单独的 `preview_fit_first`；`preview_half_fast` 只允许 `half_size=True`；`preview_full_quality`、`preview_1to1`、`proof`、`tiff16`、`export_base`、`export_film` 不允许 `half_size=True`。`preview_fit_first` 单独处理，不绑定半幅。已知 `frame.extent` 与 `surface` 的矛盾不依赖 `half_size`：`extent=half` 配全尺寸表面，或 `extent=full` 配 `preview_half_fast` 均不一致；缺失 `half_size` 时，已知半幅核（`2x2`、`libraw:half_size`）配全尺寸表面，或已知全幅核（`rcd`、`malvar`、`libraw:<非 half_size>`）配 `preview_half_fast` 也记不一致。
2. `half_size=True` 与 `frame.extent == "half"` 一致。
3. 路径配对：
   - GPU 半幅：`half_size=True`、`fallback == "none"`、`kernel == "2x2"`。
   - CPU 半幅：`half_size=True`、`fallback != "none"`、`kernel == "libraw:half_size"`。
   - GPU 全幅：`half_size=False`、`fallback == "none"`；`pv == 2` 且 `src_width >= 9`、`src_height >= 9` 时 `kernel == "rcd"`，其他全幅（PV1 或宽高任一小于 9）为 `kernel == "malvar"`。
   - CPU 全幅：`half_size=False`、`fallback != "none"`、`kernel == "libraw:<非 half_size 算法>"`。
   - `kernel` 以 `libraw:` 开头当且仅当 `fallback != "none"`。
4. 部分已知矛盾仍须标记，例如：`pv=1` 全幅 `rcd` 即使缺宽度也为不一致；宽度 `8` 的 `rcd` 即使缺高度也为不一致；全幅 `2x2` 即使缺 `pv` 也为不一致。
5. `cancelled=True` 不得带有效 `output_pixel_class`（有交付像素即不一致）；缺少或非法输出类按缺测记未知，不通过。

`cancelled`、`raw_mode`、`cache_revision` 等其余字段只按声明值比较；工具只验声明，不证明实机路径。

## 自测与执行

- `classify.py`：纯标准库、零文件 I/O。
- `test_classify.py`：标准库 `unittest`，全部内存合成数据；覆盖有效分支、全部字段与帧子键单字段双向突变、缺测/`None`/非法布尔/未知版本/控制符/无效 LibRaw 算法名/`dict` 子类、缺测不覆盖错配、缺子键仍检出帧错配、表面与半幅、CPU/GPU 半幅与全幅、部分已知一致性、取消带交付像素、原因码有限且不泄漏入参、不改入参、屏蔽 `open`。
- 通用相对命令：`python -B engine/tests/imaging_next/raw01/test_classify.py -v`。
- 动态自测经本地实验互斥入口以 `test` 模式排队执行上述相对命令，单批限时 120 秒，不裸跑；本模块自测为纯内存，不产生输出文件。
