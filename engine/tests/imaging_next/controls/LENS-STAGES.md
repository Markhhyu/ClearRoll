# 从红色横向色差到成片绿色重心

本项在 [镜头节点检查](LENS-NODE.md) 的基础上，追踪[原始镜头测试](../../lens_aberrations_engine_checks.py)中仅改变红通道的用例。它与 [B2 九项控制](README.md) 分开运行，保留原测试及其失败。仅用合成输入，无原片或用户配方读写。

## 对照

- 基准为关闭镜头像差。实验只打开镜头像差并将红通道横向色差设为 +2‰。独立反向对照改为 −2‰，检验成片变化是否随红色位移改变方向。
- 输入为 768×512 的线性 ProPhoto RGB 黑底，(675, 256) 处有一个三通道值均为 8 的 3×3 点。使用 12 mm 规格、Portra 400、Supra Endura 和参考光学印相。禁用自动曝光、颗粒、光晕与眩光。按原配方输出 Display P3 编码值。
- 每个条件都从公开 C API 回读有效参数，调用 `spk_render("full")`，按真实行跨度取 RGBA16。另以同一静态库、同一设备和同一 Vulkan 档重建管线，检查普通路径与分阶段回放各自的打包结果是否和对应 C API 全帧逐位相同。仅验证本次 B0 构建的 C API 和内部阶段，未覆盖桌面预览、其他程序版本或实拍。
- 对照 [Pipeline](../../../src/pipeline/pipeline.cpp) 的实际镜头节点与整个预处理输出，校验几何、曝光和解码没有额外改变本例。按启用情况单独回放场景宽容度、场景曲线、融合的光谱重建与曝光补偿、互易律，再核对其与 `film_scale_and_expose` 的结果。保留显影耦合计算需要的第二张平面，整段显影和印相的浮点末帧分别对照正常路径。

## 编译和实跑

从仓库根目录执行。沿用 B0 的 MinGW Release 构建、关闭 LTO，`$lib` 指向已核验的构建目录下的 `engine`，`$deps` 是其依赖根，`$work` 是本次独立输出。只编译这个诊断文件，`-fno-access-control` 只用于此文件访问私有节点，不修改产品库或公共头。

```powershell
$src = 'engine/tests/imaging_next/controls'
New-Item -ItemType Directory -Force -Path $work | Out-Null
g++ -O3 -DNDEBUG -std=gnu++20 '-msse4.2' -DSPK_VULKAN_BACKEND=1 -fno-access-control -Iengine/include -Iengine/src -Iengine/src/core -Iengine/third_party/volk "-I$deps/Vulkan-Headers/include" "$src/lens_stages.cpp" "$lib/libspektralab_engine.a" "$lib/libspektralab_core.a" "$lib/libspk_volk.a" -o "$work/lens_stages_v2.exe"
if ($LASTEXITCODE) { throw '探针编译失败' }
```

使用独立进程环境，先移除继承的 `SPK_*` 与 `SPEKTRAFILM_*` 诊断开关。独占设备时段，按档串行运行，由外层记录超时、程序摘要、执行环境、标准错误和退出码。

```powershell
$env:SPK_V2_REFERENCE_OPTICAL = '1'
foreach ($api in '1.2', '1.0') {
    $env:SPEKTRAFILM_VULKAN_API = $api
    $line = & "$work/lens_stages_v2.exe" "$lib/resources" $api
    $code = $LASTEXITCODE
    if ($code -notin 0, 1 -or !$line) { throw "回放未完成，Vulkan $api" }
    $line | Set-Content -LiteralPath "$work/trace-$api.json" -Encoding utf8
    Write-Output "Vulkan $api exit $code"
}
```

退出 **0** 要求原 +2‰ 用例红色重心相对基准绿色向外移动大于 0.2 像素，成片绿色位移绝对值严格小于 0.15 像素。退出 **1** 代表回放可信，但原红色或绿色判据失败，须保留完整报告。退出 **2** 表示参数、设备、阶段、仅红色几何位移、数值有效性或全帧一致性检查失败。缺少报告、超时和未完成不算通过。反向成片指标单独报告，不改变原正向用例的结论。原测试其余用例仍需单独执行。

## 读报告

`stages` 为 +2‰ 相对基准的结果，`reverse.stages` 是 −2‰ 相对同一基准的结果。每个 `changed` 数组记录整帧三个分量分别有多少个样本的位模式变化。`dx_px` 的每个分量都是在同一 49×49 窗口扣除各自中位背景、只保留正权重后计算的水平重心差。没有正信号时记为 `null`。仅用 10⁻⁶ 像素识别诊断中的首次数值移动，原 0.15 像素门槛只判最终绿色。

| 观察位置 | 第二分量的含义 |
| --- | --- |
| `input` 至 `film_prefix`，以及启用的场景曲线 | 场景线性 ProPhoto G。镜头节点两次反向实验都要求红色按预定方向移动超过 0.2 像素，绿蓝每个浮点值逐位相同 |
| `upsample_expose` 至 `film_blurs` | 第二感光层的线性曝光。RGB 联合决定重建结果。这里出现变化不能解读为镜头移动了绿色平面 |
| `film_log_and_curves` 至 `film_grain` | 负片 CMY 密度中的 M |
| `print_spectral`、`print_glare` | 扫描 XYZ 中的 Y |
| `print_linear`、`print_scan_finish` | 线性 Display P3 G。前者包含 XYZ 转换及适用的色域处理，后者含扫描后处理 |
| `matrix_only_control` | 只取相同的输出矩阵作独立对照。此行不送回计算链，实际输出仍执行原编码着色器 |
| `print_output`、`spk_render_full` | 编码后的 Display P3 G，分别为打包前浮点和量化后的 16 位码值 |

`first_second_component_change` 和 `first_second_component_motion` 跟踪**第二分量**。`first_output_green_change` 与 `first_output_green_motion` 只看重新得到线性输出 RGB 后的绿色。重心使用强度加权，换通道、非线性变换或编码都可能改变重心。不同域的重心之差不能直接解释为某一步的几何位移。

`base_window_rgb`、`window_rgb` 与 `reverse.window_rgb` 按 RGB 分列。记录打包前超出 [0,1] 的数量及量化后正好为 0 或 65535 的数量。触及端点不等同于发生裁切。若任一通道存在越界，应先检查未打包值。`green_reverses` 只表示两次成片绿色偏移反号，不能单独排除所有偏差或证明色彩模型的物理准确度。

## 本轮观测与未决问题

在 B0 的同一套原生库和同一设备上，集成人分别以 Vulkan 1.2 和 1.0 重放。两档的关闭、正向、反向三组末帧均与对应 C API 逐位相同。下表取第二分量的水平重心差，单位为像素。两档在所列精度一致。数字供复现定位，不用作新阈值。

| 位置 | +2‰ | −2‰ |
| --- | ---: | ---: |
| 镜头节点 G | 0 | 0 |
| 分层曝光第 2 层 | −0.014758 | +0.015374 |
| 负片曲线后 M | +0.197578 | −0.196330 |
| 扫描 XYZ 的 Y | +0.248363 | −0.250860 |
| 首次返回线性 Display P3 的 G | +0.185545 | −0.189233 |
| 扫描后处理完成时 G | +0.142610 | −0.147015 |
| 输出矩阵单独对照 G | +0.142610 | −0.147015 |
| 编码后、打包前 G | +0.276657 | −0.280953 |
| 最终 RGBA16 的 G | +0.276661 | −0.280950 |

第二分量的像素差和重心差都最先出现在 `upsample_expose` 的第二感光层。此处已从 RGB 进入感光响应。首次回到输出 RGB 时绿色重心已与基准不同。扫描后处理、输出矩阵单独对照和最终编码显示，输出编码显著改变了这一强度加权指标。原正向绿色判据仍然失败。

在 49×49 窗口，绿色浮点打包前越界样本数分别为基准 28、正向 27、反向 27。打包后相应数量的样本落在 0，均无 65535。打包前后绿色重心差的变化均小于 0.00001 像素，此次主要偏移在打包前就存在。后续应补不同点亮度及不越界的场景，验证结论能否延伸到其他范围。本次无法凭此区分符合预期的显影及编码作用与实际算法错误。
