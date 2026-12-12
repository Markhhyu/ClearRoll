# WP-3J② · Windows HDR 模式下的 WebView2 增益图显示验证

**这台机器上的 WebView2 能将实验 JPEG 的高光送到 Windows 合成窗口。** 同一灰阶的最亮一格，普通 JPEG 读回约为 SDR 参考白的 0.800 倍，带增益图的 JPEG 为 4.000 倍。五张 RAW 的 HDR 成品在窗口中都保留了高于参考白的像素。

本实验使用独立 WebView2 窗口中的两个 `<img>`。它未经过 ClearRoll 正式编辑画布、打样或正式导出界面。窗口读回不能说明面板实际亮度、色准、细节可见度或其他设备的显示效果。正式产品保持原有行为。

## 测量边界

- Windows 11 版本 26200，已安装 WebView2 Runtime 158.0.4370.61。显示配置回读为 HDR 已启用且活动，10 位输出，系统 SDR 白设置为 80 nit。工具不会更改系统设置。
- 沿用[高光压力测试](2026-12-12-wp-3j-hdr-peak-stress.md)的 Q98 sRGB 底图、同尺寸 RGB Q95 增益 JPEG 和 libultrahdr 1.5.1。对照图直接使用底图。封装时验证首帧像素、ICC、EXIF，关闭峰值修正。
- 探针使用临时 WebView2 配置和内嵌图片。只对自建窗口的句柄调用 Windows Graphics Capture，关闭光标采集，以 FP16 RGBA 读回。等待两图解码完成及两次动画帧回调，另检查顶栏的就绪标志。窗口尺寸和帧格式须匹配。
- 按同一帧 CSS 白色块的 RGB 分量归一化。检查中性灰和 `dynamic-range: high` 标志。任一通道严格大于 1.01 计一次超白。这里给参考白附近的系统转换留出 1% 容差，不能直接和上轮严格大于 1 的计数比较。
- 参照值是同一个成品的 libultrahdr 解码结果。误差按全图逐通道绝对差统计，包含解码与 Windows 窗口合成的共同差异。最高阶灰块允许 2% 相对差加 0.01 绝对差，专门验证这条支持 4 倍信号的路径。其他亮度设置或余量较低的设备可能达不到该结果。

## 实测结果

先将同一张 SDR 灰阶放在左右两侧，逐通道最大差为 0。然后右侧切换为带增益图的成品。下表取各色块中央 16×32 区域所有 RGB 分量的中位数。

| 输入线性值 | 0.18 | 0.50 | 1.00 | 1.25 | 1.50 | 2.00 | 3.00 | 4.00 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| SDR 底图 | 0.153 | 0.332 | 0.503 | 0.559 | 0.597 | 0.666 | 0.754 | 0.800 |
| HDR 成品 | 0.180 | 0.500 | 0.999 | 1.248 | 1.496 | 1.999 | 3.007 | 4.000 |

实拍按 [#228 的原片次序](2026-12-12-wp-3j-hdr-peak-stress.md)导出长边 512 像素，PV2 后期曝光 +2 EV。两轮五张图的统计逐项相同。SDR 侧各张均为 0 个超白像素。计数和峰值均按窗口 / 参考库排列。

| 编号 | 尺寸 | 超白像素 | 峰值 | 误差 P95 | 最大误差 |
|---|---|---:|---:|---:|---:|
| 1 | 512×342 | 13599 / 13549 | 3.568 / 3.563 | 0.001716 | 0.009392 |
| 2 | 512×341 | 3510 / 3510 | 2.829 / 2.834 | 0.000466 | 0.010176 |
| 3 | 341×512 | 14423 / 14400 | 3.564 / 3.566 | 0.001572 | 0.008181 |
| 4 | 512×342 | 166 / 165 | 2.269 / 2.264 | 0.000645 | 0.005014 |
| 5 | 512×342 | 6286 / 6278 | 3.500 / 3.506 | 0.000707 | 0.007445 |

## 在 Windows x64 复跑

打开 Windows HDR，在要验证的主屏上留出至少 1024×544 物理像素的空间。实测使用单屏。准备 Rust、WebView2、Python 3.12、NumPy、Pillow，以及[实验宿主与编解码器](2026-12-12-wp-3j-hdr-map-scale.md#复跑)。从仓库根目录执行。探针在独立目录构建，不随应用打包。GNU 工具链下将本次构建的 x64 加载器放到探针旁边。

```powershell
python -B scripts/test_hdr_display.py -v
$target = 'build/hdr-display'
cargo build --locked --manifest-path scripts/hdr_display/Cargo.toml --target-dir $target
$exe = "$target/debug/hdr-display.exe"
$loader = Get-ChildItem "$target/debug/build" -Recurse -File -Filter WebView2Loader.dll |
    Where-Object { $_.Directory.Name -eq 'x64' } | Select-Object -First 1
if ($loader) { Copy-Item -LiteralPath $loader.FullName -Destination "$target/debug/" }
python -B scripts/hdr_display.py --display $exe --uhdr $uhdr
python -B scripts/hdr_display.py --display $exe --uhdr $uhdr --host $hostExe --probe $probeExe --resources $resources --raw $photo
```

灰阶命令会短暂显示两个测试窗口，检查 `control_max` 及 `sdr_steps`、`hdr_steps`。实拍每次显示一个窗口，原片复制到临时目录并校验哈希。只打印数字，不保存窗口截图。对含明显高光的样本，检查 `sdr.above_white` 为零、`displayed.above_white` 大于零，并将 `displayed.peak` 与 `decoded.peak` 对照。若灰阶未通过，先检查当前屏幕的 HDR 状态、参考白设置、WebView2 和可用显示余量。面板亮度需用仪器单独测量。
