# #396 / R2 · LibRaw 有效区与逐槽黑位

[冻结计划](PLAN.md) · [完整数字记录](../../../tests/imaging_next/raw_phase/observations.jsonl) · [离线测试](../../../tests/imaging_next/raw_phase/test_raw_phase.py)

2026-12-28（UTC+8），研究快照 `9fb59147`，Windows x64，CMake 4.4.4、
Ninja 1.13.2、MinGW GCC 16.2.0、Release、OpenMP 5.2 限一线程、Python 3.15.3。
只采一次原生矩阵，80 个程序生成的 48×40 DNG，每格两个进程各一次打开。
合成码值、颜色位置和黑位有已知答案。没有真实画质、相机覆盖率或默认设置结论。

**发现**　48 个请求奇数起点的样本都被 LibRaw 裁至下一偶数，右下边界不变。
`FC(0,0)` 对应裁后首点，生产输出与真值一致。重复黑位表却仍从裁前起点读取。
下表中的误差是已知黑块码值减生产槽黑位，单位为 DN，未经限幅或白平衡。

| 请求 (上,左) | 落地 (上,左) | 有效区原点相对请求 | 四槽空间黑位真值 | 四槽残差 |
| --- | --- | --- | --- | --- |
| (0,0) | (0,0) | (0,0) | 512,576,704,960 | 0,0,0,0 |
| (2,2) | (2,2) | (0,0) | 512,576,704,960 | 0,0,0,0 |
| (1,2) | (2,2) | (1,0) | 704,960,512,576 | +192,+384,−192,−384 |
| (2,1) | (2,2) | (0,1) | 576,512,960,704 | +64,−64,+256,−256 |
| (1,1) | (2,2) | (1,1) | 960,704,576,512 | +448,+128,−128,−448 |

每行含 8 个四槽黑位样本和 8 个统一黑位对照。统一黑位 40/40 对齐。
四槽表始终读回 `[512,576,704,960]`，偶起点 16/16 对齐，奇起点 24/24 错位。
对应 96 个槽、28,740 个活动区位置。位置数按该槽实际覆盖的像素数累计，
包含奇数宽高的末行末列。没有执行渲染，不能将其解释为成片中可见异常的像素数。

## 从源码到实测

- [tiff.cpp](../../../third_party/libraw-arw6/files/src/metadata/tiff.cpp#L1275-L1336)
  解析单平面 BlackLevel，另在 [50829](../../../third_party/libraw-arw6/files/src/metadata/tiff.cpp#L1685-L1689)
  读取 ActiveArea。固定测试的 `CFAPattern` 和黑位表都相对 ActiveArea 左上。
  [identify.cpp](../../../third_party/libraw-arw6/files/src/metadata/identify.cpp#L1283-L1285)
  区分两绿，[open.cpp](../../../third_party/libraw-arw6/files/src/utils/open.cpp#L924-L948)
  调整边距和 filters。锁定库 `libraw/libraw.h:312–315` 的 FC 按行低三位、列低一位
  索引两位字段，未另加边距。
- 直接库臂与生产臂共用未改动的
  [configure_compatible](../../../src/io/raw_decoder.cpp#L105-L137)。
  [probe.cpp](probe.cpp) 在一个编译单元中包含原解码源，以调用同一内部配置。
  直接臂在 open 和 unpack 后各检查 1,280 个 FC 编号。
  约定 Gr 是与红同一行的绿，Gb 是与蓝同一行的绿。本组实测编号分别为 1、3。
  [生产解包](../../../src/io/raw_decoder.cpp#L974-L1018) 合并为 G 后四相各 20 格，
  另以不同乘数检查两绿仍有各自的增益。实调 FC 再加请求边距会错 48 格。
  落地起点全偶，重加落地边距与不加等效，不能区分其他格式或真正奇数落地的约定。
- 153,600 个原始码值含 54,040 个区外哨兵，97,304 个有效码值逐一吻合，未混入
  哨兵。56 个落地窗口有奇数边长。[剪切位图](../../../src/io/raw_decoder.cpp#L294-L332)
  共核 97,792 位（含填充），四点均饱和的块标记 320 像素，单槽和三槽饱和不标记。
  白位为统一 32767，四个 `linear_max` 均为零。没有单独测每通道不同的白位。
- 本组重复黑位的原始 `cblack[0..9]` 在 open、unpack 均为
  `[0,0,0,0,2,2,512,576,704,960]`，公共黑位 0。生产按相同空间位置查表并叠加
  公共和通道项，与传入字段算术一致。统一黑位时公共项为 512，额外项全零。
  生产缩放分母分别是 32767、32255，四槽浮点增益逐位符合统一分母。
  这不能证明空间黑位已对齐，也未定位适合在哪个组件修复。
- [pins.py](pins.py) 校验 5 个解码源文件及头文件、`LibRaw.cmake` 与库内 101 个
  C++ 文件及头文件，路径和内容均计入，换行统一为 LF。#406 旧研究快照 `19467f20`
  的上述仓内输入一致。两个产品快照 `824f5f5e`、`813cf06f` 与本次研究只在
  `raw_decoder.cpp` 这处配置调用有差异，产品恒传 false，研究传 half_size。
  本次 half_size=false。此次未构建或运行产品快照、宿主、GPU 或桌面。

## 离线复算

从仓库根目录运行，只需 Python 3.13 或更新的研究环境和标准库。

```sh
python -B -m unittest discover -s engine/tests/imaging_next/raw_phase -v
python -B engine/tools/imaging_next/raw_phase/analyze.py engine/tests/imaging_next/raw_phase/observations.jsonl
```

公开记录只含合成编号、合成输入摘要、数值和固定库标识。未发布原始文件、
进程信息、机器路径或日志。单行存一格，`geometry` 依次为原宽高、上左边距、
裁后宽高和翻转码。两个采样平面均按行紧排为小端 uint16，保存实测字节的 SHA-256
以及与生成器真值逐字节 XOR 的 zlib / Base64 残差。复算时还原实测字节并核摘要。
`*_bits` 为 float32 的 uint32 位模式，`clipped` 为原始 32 位掩码字。
`black_aligned=false` 保留本次反例。离线测试另用人工改动的记录检查判别能力，
不会附加到原生样本。

## 原生回归

在获准的独立构建目录使用仓库校验过的 LibRaw 0.22.3 加完整 overlay。
以下示例假设已设置 `LIBRAW`（只读源码目录）和 `BUILD`（本次新目录）。
可用仓库的 [Windows](../../../setup-libraw.ps1) 或 [Linux](../../../setup-libraw.sh)
准备脚本校验本地已有的固定压缩包。本次 Windows 采集未下载依赖。

```sh
cmake -S engine/tools/imaging_next/raw_phase -B "$BUILD" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DSPEKTRALAB_LIBRAW_SOURCE="$LIBRAW" -DSPEKTRALAB_LIBRAW_OPENMP=ON
cmake --build "$BUILD" --target raw_phase --parallel 2
ctest --test-dir "$BUILD" --no-tests=error --output-on-failure -V
```

原生 CTest 调用 [capture.py](capture.py) 的 `--probe`、`--out` 和 `--reference`，
先跑全新合成矩阵，再逐格比较封存数据。禁止传入相机文件。输出位于
`$BUILD/evidence`，已存在时拒绝。首采使用相同采集入口，省略当时还不存在的
`--reference`，之后只跑了离线 CTest 和复算。回归匹配表示观察结果可复现，
不代表黑位对齐。新结果如有差异须先复核，禁止覆盖原批或据此自动改变生产代码。
