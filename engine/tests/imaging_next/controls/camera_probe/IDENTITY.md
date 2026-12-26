# C/B1 合成 DNG 身份字段回读

原 [七例预检](PLAN.md) 保留失败和停批。新夹具只检查文件内容，不调用 LibRaw、宿主或设备，不执行机型匹配。它不能证明某个空字段会被接受、拒绝或回填，也不放行 C1。

## 固定的八格

文件名按 271（Make）、272（Model）、50708（UniqueCameraModel）从高位到低位排列。每项都是存在的 TIFF ASCII 标签，计数包括末尾的一个 NUL。表中 `""` 是计数为 1、内容只有 NUL 的空串。缺标签、计数为零和空格都不等价。

| 文件 | 271 | 272 | 50708 |
| --- | --- | --- | --- |
| `000.dng` | `""` | `""` | `""` |
| `001.dng` | `""` | `""` | ILCE-7M4 |
| `010.dng` | `""` | ILCE-7M4 | `""` |
| `011.dng` | `""` | ILCE-7M4 | ILCE-7M4 |
| `100.dng` | SONY | `""` | `""` |
| `101.dng` | SONY | `""` | ILCE-7M4 |
| `110.dng` | SONY | ILCE-7M4 | `""` |
| `111.dng` | SONY | ILCE-7M4 | ILCE-7M4 |

[生成器](identity_grid.py) 独立构造原 07 的固定字段和 128 × 96、16 位 RGGB 合成坡度，只复用 [WP-3I](../../../wp3i_fixtures.py) 的 TIFF 打包。每格一个小端 IFD，26 项，方向 1，单条带 24,576 字节。条带起点为 438 加上三位分别乘 6、10、10 的和，包含按字对齐的存储。前两个字符字段全空时，000 和 001 可单独检查 50708 是否影响读回。

独立回读按偏移解析原文件，拒绝乱序、重复、缺项、非法数据位置、非零填充、附加 IFD 和多余字节。以 000 为准，逐格比对其余字段的类型、计数、内容及整条 CFA。仅允许身份字段变化及相应的必要存储偏移。两端锁定原批完整 SHA-256 并另用[测试](test_identity_grid.py)比对原生成器的完整字节。

| 本次 | 原批 | SHA-256 |
| --- | --- | --- |
| 000 | 07 | `0a204d5626279882c919b6e56289cd462be65f67459a3c20495225b3d0781280` |
| 111 | 01 | `2342cb6779445b2972b8a04bd57fcf44a1857646f75656e38904efb20d811825` |

## 复核

从仓库根目录在原实验门禁中运行。生成目标须为仓外专用新目录，目录内仅保留八个 DNG。标准输出的 JSON 应另存目录外。独立回读不调用写入器。

```text
python -B engine/tests/imaging_next/controls/camera_probe/identity_grid.py generate <new_dir>
python -B engine/tests/imaging_next/controls/camera_probe/identity_grid.py verify <existing_dir>
python -B -W error::RuntimeWarning -m unittest discover -s engine/tests/imaging_next/controls/camera_probe -p test_identity_grid.py -v
```

生成与回读均返回 `bit_order`、`cfa_sha256`、`synthetic=true`、`decoded=false` 及按文件名排列的 `rows`。每格含 `bits`、`file`、`make`、`model`、`unique_camera_model`、`bytes`、`strip_offset`、`sha256`。任一缺失或不符均停止，不能拼接批次。测试中的故意错误只修改内存副本，覆盖单字段错误、格号互换、整批同步漂移和单个传感器字节变化。

后续若获独立复核，原生解码器和仓内封装应各自按格保留返回码、实际读回字段及失败阶段。只对其余两位相同的配对讨论某字段的影响，发生交互时逐组报告。首个可打开的组合不能替代原 07，也不能据标签推断机型适配成功。
