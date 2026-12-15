# B1 · 相纸扫描光谱积分

用 Portra 400 + Endura 初始化引擎，直接给 `Pipeline::node_scan_spectral` 输入受控的相纸 CMY 密度，读取未适应、未编码的线性 XYZ。分别保留空扫描光源参数（Endura 默认 D50）和显式 D65，查看光源参数均留空。每次建新的 Pipeline。每个 CMY 分量取 0、0.0625、0.25、0.5、1、1.75、2.5 的笛卡尔积，共 343 点，全部可精确表示为 float32。包括纸白、单染料、等密度及混合染料。端点用于数值压力测试，不保证实际冲印能生成所有组合。

## 双精度参照与门槛

直接读取 Endura JSON、常量包中的原始光源谱 `I` 和 CIE 1931 2° 配色函数。与引擎共用数据和解析器，独立计算积分，不使用引擎的光源归一化、预烘焙权重和 GPU 的 exp2 算法。对三刺激值中的每个通道 `k` 计算

```text
D(λ) = base(λ) + Σ density[j] · dye[j](λ)
N[k] = Σ(405…695 nm) I(λ) · 10^(-D(λ)) · cmf[k](λ)
W    = Σ(380…780 nm) I(λ) · cmf[Y](λ)
XYZ[k] = max(N[k] / W, 0) + 1e-10
```

等间隔 5 nm，步长因子相消。按现有引擎约定，任一染料数据缺失即整行不贡献分子，包括仅部分缺失的 700 nm。分子保留 59 行，分母保留全部 81 行。光源谱整体缩放相消。覆盖区间变化须复核数据，当前探针拒绝通过。

- 每种光源的 1,029 个线性 XYZ 值均须有限，最大绝对误差 ≤ `1e-5`。这是归一化 XYZ 的预设数值预算。单位量级的 81 项同号 float32 累加一阶误差约为 `81 × 2^-24 ≈ 4.8e-6`，另留余量给密度乘加、权重量化及指数函数。它不代表感知阈值或所有设备的严格误差上界。
- 用同一组 GPU 结果分别与错光源、只保留 59 行分母的错误参考对照。对应最大绝对误差须分别大于 `1e-3` 和 `1e-4`，与通过门槛拉开至少两个和一个数量级。任一负对照区分度不足即失败。
- 输出单份 JSON，包含两组最大误差、均方根误差、最差通道及所在样本、纸白和两项负对照。仅进程成功退出且两组均通过时接受。资源、实际 API、参数、覆盖或读取失败均返回非零。

这里只检查给定输入和共享数据下的节点计算。未经过曝光、负片、印相查表或光学放大、色适应、显示变换和输出量化。不能据此确认光谱数据的物理准确性、推断灰块最终显示差异的原因，或豁免 B2 的灰块整链失败。

## Windows 复验

沿用 [B1](README.md) 的 MinGW Release 无 LTO 构建、变量和隔离输出约定。单独编译诊断文件，`-fno-access-control` 仅供该文件调用私有节点，生产库及其他目标不加此选项。在无其他诊断开关的专用 PowerShell 进程内从仓库根目录运行，串行记录两档结果。保留源码版本、同次构建库与资源、驱动及工具哈希。

```powershell
$src = 'engine/tests/imaging_next/baseline'
New-Item -ItemType Directory -Force -Path $work | Out-Null
$env:TEMP = $env:TMP = $work
g++ -O3 -DNDEBUG -fno-access-control -Wall -Wextra -std=gnu++20 '-msse4.2' -DSPK_VULKAN_BACKEND=1 -Iengine/include -Iengine/src -Iengine/src/core -Iengine/third_party/volk "-I$deps/Vulkan-Headers/include" "$src/scan_spectral.cpp" "$lib/libspektralab_engine.a" "$lib/libspektralab_core.a" "$lib/libspk_volk.a" -o "$work/scan_spectral.exe"
if ($LASTEXITCODE) { throw '探针编译失败' }
Get-FileHash "$work/scan_spectral.exe" -Algorithm SHA256
$env:SPEKTRAFILM_VULKAN_PIPELINE_CACHE = 'off'
foreach ($api in '1.2', '1.0') {
    $env:SPEKTRAFILM_VULKAN_API = $api
    & "$work/scan_spectral.exe" "$lib/resources" $api > "$work/scan-$api.json"
    if ($LASTEXITCODE) { throw "扫描节点验证失败 $api" }
}
```
