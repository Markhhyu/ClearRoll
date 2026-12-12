# WP-3J② · 从双帧 JPEG 独立重建 HDR

2026-12-12 · [路线图](2026-12-10-clearroll-evolution-roadmap.md) · [成品读回](../../../scripts/hdr_readback.py) · [合成测试](../../../scripts/test_hdr_readback.py)

**保留 RGB Q95 作为设备验图候选，Q100 作为精度对照。** 五张实拍、每张三种编码，共 15 份成品。仅读取 JPEG 两帧和各自的 APP2 数据，所有成品都能重建超白。对同一个浮点目标，RGB Q95 的全图 P95 比参考库 Q100 低 46.9% 至 72.1%，RGB Q100 逐张误差更低。这个结论限于这批样片。

## 能验证什么

[第一轮评估](https://github.com/Markhhyu/ClearRoll/pull/211)的重建参数来自参考库。本次读回只依赖 Pillow 和 NumPy。Pillow 负责 MPF 定位和两张 JPEG 的像素解码。脚本从各帧独立提取 ISO 数据，按 [Skia 的字段顺序](https://github.com/google/skia/blob/main/src/codec/SkGainmapInfo.cpp)读取大端有理数，按[显示余量与增益公式](https://github.com/google/skia/blob/main/include/private/SkGainmapInfo.h)在底图的线性 sRGB 空间合成。输入无需原片、编码配置或参考库产生的元数据文本。

仅接受实验用的双帧、同尺寸 4:4:4 JPEG、内嵌 `sRGB built-in` 底图、0.0 版正向三通道增益、独立分母和底图色彩空间。底图从 YCbCr 转为浮点 RGB 后线性化，增益码按通道 gamma 的倒数解码。参考库生成的第二帧为 YCbCr，候选使用 RGB 分量。普通 JPEG、缺失数据、分母为零或不支持的布局会报错。配置名称检查只用于筛选本实验的输入，无法证明任意 ICC 的色度值正确。

## 原尺寸实测

沿用第一轮五张 RAW、+2 EV、PV2、sRGB Q98 底图。由 [cbcb231 的测试脚本](https://github.com/Markhhyu/ClearRoll/blob/cbcb231/engine/tests/host_hdr_full.py)重新生成候选和对照。重跑时 15 份成品的大小、原解码器超白像素数、P95、P99.9 与最大差均与第一轮逐项相同。下表为本次独立读回，参考白为 1，显示余量为 4。

- 左侧三项 P95 相对于同一份压缩前线性目标，目标逐通道限制在 0 至 4。统计所有 RGB 通道的绝对差。成品重建值保留超调。
- 最后两项比较两种解码器对同一 Q95 成品的输出。参考库输出为线性 RGBA 半浮点，忽略 alpha。这一差值包含解码、舍入和表示精度的影响。

| 样片 | 尺寸 | 参考库编码 Q100 P95 | RGB Q100 P95 | RGB Q95 P95 | Q95 超白像素 | 解码器间 P95 | 解码器间最大差 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 · ARW | 7028 × 4688 | 0.048113 | 0.009693 | 0.025541 | 3,259,680 | 0.002089 | 0.012853 |
| 2 · CR3 | 8191 × 5463 | 0.014185 | 0.002203 | 0.006142 | 993,240 | 0.000567 | 0.008545 |
| 3 · NEF | 4040 × 6064 | 0.042763 | 0.007147 | 0.018625 | 2,157,258 | 0.001763 | 0.008661 |
| 4 · ARW | 6024 × 4024 | 0.016671 | 0.003041 | 0.007373 | 40,896 | 0.000641 | 0.009290 |
| 5 · CR3 | 6264 × 4180 | 0.025239 | 0.003154 | 0.007046 | 959,019 | 0.000538 | 0.008821 |

第 1 张 Q95 在三种显示余量下的读回结果如下。超白按任一通道大于 1 计数。权重按对数余量插值并限制在 0 至 1。峰值 4.147091 高于目标上限 4，实际输出映射仍需处理超调。

| 显示余量 | 增益权重 | 线性峰值 | 超白像素 |
| ---: | ---: | ---: | ---: |
| 1 | 0 | 1.000000 | 0 |
| 2 | 0.5 | 2.004388 | 2,360,522 |
| 4 | 1 | 4.147091 | 3,259,680 |

## 复跑

在独立 Python 3.12 环境中安装 `numpy==2.3.5 Pillow==13.0.0`。从仓库根目录运行。合成测试直接构建含 MPF 和两段 APP2 的 17 × 131 JPEG，覆盖跨分块读回、RGB 通道顺序、负增益、非单位 gamma、偏移和损坏参数。无需下载样片。

```powershell
python -B scripts/test_hdr_readback.py -v
foreach ($boost in 1, 2, 4) {
    python -B scripts/hdr_readback.py $jpeg --headroom $boost
    if ($LASTEXITCODE) { throw "HDR readback failed" }
}
```

将 `$jpeg` 指向第一轮脚本使用 `--sweep --save-to` 保留的 `candidate-95.jpg`，再比较 `reference.jpg` 和 `candidate.jpg`。测试用例要求无增益时保持底图，已知四倍增益色块在两倍余量下得到两倍白度，超过上限后不再增加。对实际照片请核对返回的尺寸、增益图分量、权重和超白区域。

### 可选的逐像素对照

使用第一轮的 libultrahdr 1.5.1 命令行工具可生成独立的对照平面。请选择新的临时路径。每个解码器要用相同的成品、尺寸和显示余量。

```powershell
& $uhdr -m 1 -j $jpeg -o 0 -O 4 -z $control
if ($LASTEXITCODE) { throw "Reference decode failed" }
python -B scripts/hdr_readback.py $jpeg --headroom 4 --control $control
```

`--control` 接受小端 RGBA16F。若需复核相对于浮点目标的三列误差，在第一轮脚本的临时目录清理前，从其测试宿主的 `probe` 目录取出对应的 `pre-gamut.rgb32f` 和该次生成的 JPEG，追加 `--target $plane`。目标必须为同一帧、同一方向、相同宽高的小端 RGB32F。脚本校验字节数，无法识别同尺寸的错配照片。不要提交带 EXIF 的成品和原始浮点数据。

原尺寸比较会为每份对照分配每像素 12 字节的误差数组。独立读回覆盖文件解析和数值重建。尚未测试操作系统的 HDR 合成、实际屏幕和不同查看器对 RGB 增益图的支持。设备验收时请在同一屏幕上切换 HDR，核对回退画面，并放大第 1 张的高光边缘查看超调。
