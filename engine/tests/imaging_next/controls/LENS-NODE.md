# 独立复核镜头横向色差

这是 [B2 九项控制](README.md)以外的探针，定位从镜头几何到全链绿色重心之间的差异。只用合成点光源，单独调用 [Pipeline::node_lens_aberrations](../../../src/pipeline/pipeline.cpp)，读回其线性浮点输出。没有经过显影、印相或扫描。单项通过仍保留原 `lens` 检查及其 0.15 像素判据。

## 编译与复跑

沿用 B0 已核准的 Windows MinGW、Release、关闭 LTO 的构建和编译器。从仓库根目录执行，`$lib` 指向该构建的 `engine` 目录，`$deps` 指向同一依赖根目录，`$work` 是本次探针的隔离输出目录。仅此诊断文件以 `-fno-access-control` 访问私有节点。不要将该选项添加到生产构建。其他宏和参数与本次构建的 `spk_vulkan_optical_dodge_burn` 目标一致。

```powershell
$src = 'engine/tests/imaging_next/controls'
New-Item -ItemType Directory -Force -Path $work | Out-Null
g++ -O3 -DNDEBUG -std=gnu++20 '-msse4.2' -DSPK_VULKAN_BACKEND=1 -fno-access-control -Iengine/include -Iengine/src -Iengine/src/core -Iengine/third_party/volk "-I$deps/Vulkan-Headers/include" "$src/lens_node.cpp" "$lib/libspektralab_engine.a" "$lib/libspektralab_core.a" "$lib/libspk_volk.a" -o "$work/lens_node.exe"
if ($LASTEXITCODE) { throw '镜头探针编译失败' }
```

独占 GPU 时段，在独立进程环境中串行运行。由外层设置时限并记录退出码、程序及资源摘要、标准输出 JSON 和标准错误。设备不支持某档时，单独列为未验证。

```powershell
foreach ($api in '1.2', '1.0') {
    $env:SPEKTRAFILM_VULKAN_API = $api
    & "$work/lens_node.exe" "$lib/resources" $api
    if ($LASTEXITCODE) { throw "镜头探针失败，Vulkan $api" }
}
```

## 对照与判定

采用[原始全链测试](../../lens_aberrations_engine_checks.py)相同的 Portra 400、Supra Endura、12 mm 规格、768×512 输入。黑底上以 (675, 256) 为中心画 3×3 的 RGB 均为 8 的点。两次都启用镜头像差，第一轮所有像差强度为零，第二轮只把红色横向色差从 0 改到 2‰。像素间距取 12,000/768 μm。红色重心沿用中心两侧各 24 像素窗口，减去局部中位数并将负权重置零。

- 退出 0 要求零强度时输入和输出逐位相同，红通道有变化且重心向外移动超过 0.2 像素，绿色和蓝色的 393,216 个样本各自全部逐位相同。用 `green_changed` 和 `blue_changed` 核对计数，`red_dx_px` 为红色重心水平位移。
- 退出 1 表示上述判据至少一项失败。退出 2 表示参数、资源、设备档、计算、输出形状、数值有限性或有效信号检查失败。未得到完整 JSON 或进程中断不算通过。
- 若该节点通过而全链仍失败，后续按共同输入逐节点复核色彩混合与显示编码。不能据此认定全链正确，或直接修改镜头几何来补偿其他阶段。
