# B1 · 同机成像回放

新增[缩略图与前景渲染准入实验](THUMB.md)及[同机配对明细](THUMB-TABLES.md)。仅限研究，保留产品默认。

从仓库根目录执行。使用 [B0 的独立构建与验证约定](../../../../docs/imaging-next/VALIDATION.md)锁定输入。输出目录必须全新并位于工作树、原图和产品资源目录之外。输入仅用 64×48 合成场景，包含灰楔、中灰、肤色色块、负通道、高光和蓝紫边界值。

## 编译测试探针

以下适用于 Windows MinGW、Release、关闭 LTO 的同一次 Vulkan 测试构建。`$lib` 指向包含测试 DLL、三个静态库和 `resources` 的构建目录。`$deps` 是本次构建使用的依赖根目录，`$work` 是本任务独立输出目录。使用与该构建一致的编译器、头文件、宏和指令集，其他环境以 `spk_vulkan_optical_dodge_burn` 的编译参数为准。

```powershell
$src = 'engine/tests/imaging_next/baseline'
New-Item -ItemType Directory -Force -Path $work | Out-Null
g++ -O3 -DNDEBUG -std=gnu++20 '-msse4.2' -DSPK_VULKAN_BACKEND=1 -Iengine/include -Iengine/src -Iengine/src/core -Iengine/third_party/volk "-I$deps/Vulkan-Headers/include" "$src/stages.cpp" "$lib/libspektralab_engine.a" "$lib/libspektralab_core.a" "$lib/libspk_volk.a" -o "$work/stages.exe"
if ($LASTEXITCODE) { throw '探针编译失败' }
```

## 固定和复验

使用装有 NumPy 的 Python 3.11+。先运行无 GPU 检查，再在无其他重负载的时段串行采集。`$py` 是 Python 可执行文件的路径。建议两轮独立新进程，按 1.2 与 1.0 分别建立基准。禁止将两档的位级对照混用。

```powershell
& $py -B "$src/test_capture.py" -v
if ($LASTEXITCODE) { throw '对照逻辑检查失败' }
$common = @('--library', "$lib/spektrafilm_engine.dll", '--resources', "$lib/resources", '--probe', "$work/stages.exe")
foreach ($api in '1.2', '1.0') {
    & $py -B "$src/capture.py" @common --api $api --out "$work/base-$api"
    if ($LASTEXITCODE) { throw '基准采集失败' }
    & $py -B "$src/capture.py" @common --api $api --out "$work/repeat-$api" --compare "$work/base-$api"
    if ($LASTEXITCODE) { throw '同机重复结果不一致或证据不完整' }
}
```

`report.json` 的 `captured` 仅意味着完成采集。再次运行 `--compare` 得到 `matched` 才能证明此范围的同机一致性。`changed` 记录首个不同的文件、最大绝对差、原值、新值和位置，退出码为 1。未完成、缺文件、实际路径不符、原始数据损坏或基准条件变化也返回非零，禁止从这类目录更新基准。同构建复跑要求 DLL 和探针摘要一致，旧探针的 `packed.u16` 也必须和当时的 DLL 输出一致。跨构建比较另立对照。固定同一驱动、工具链、参数、资源和 API。另由外层记录源码提交、构建和设备状态。

## 能证明的范围

- 每个印相模式分别新建 DLL 和探针进程，先清除继承的 `SPK_*` 与 `SPEKTRAFILM_*` 开关。参考模式只增加 `SPK_V2_REFERENCE_OPTICAL=1`，不改耦合器或光晕参考开关。这个开关也影响第四层等行为，不能代表产品增加一个印相选项的效果。实际路径由 DLL 的 `spk_progress.node_times` 校验，禁止只凭开关名称认定成功。节点计时仅作执行证据。
- DLL 逐一读取有效参数并保存七组全尺寸 RGBA16。默认下 50D + 2383、Portra 400 + Endura、C200 和 500T 必须走查表。50D + 2393 及 HP5 走光学印相，E100 只扫描胶片。核实 +1 EV 确实改变 50D + 2383 画面且恢复后像素一致。这里固定旧接口参数和成像路径，未验证桌面 Sidecar 迁移。
- 50D + 2383 另取两组双精度灰探针。`grey_exposure.f64` 为场景线性 ProPhoto RGB 中灰 0.184 的分层曝光，`grey_print_gain.f64` 为采用固定 sRGB 灰探针的印相增益。后者也是查表情况下的标定对照，不代表每个查表像素都执行光学印相。
- `stages.cpp` 通过公开阶段表重跑同一条固定输入链，保存 7 个胶片和 5 个印相阶段的 RGB 或 CMY 三通道 float32 平面。保留节点边界的 GPU 完成同步。每段重放的末端必须与原生命令整段运行时的浮点值逐字节相同，打包后还须与独立 DLL 一致。两种模式的首次差异应出现在 `print_spectral.f32`。该节点包含印相和扫描，不能据此把差异进一步归因于其中某个内核。
- 文件为小端、无头、行优先，像素文件按 `[y,x,通道]` 排列。`print_output.f32` 已按输出传递函数编码，`.u16` 为打包的 ProPhoto RGB + alpha 码值。关掉颗粒、眩光和自动曝光以保证确定性。该验证不覆盖随机效果、真实相机、空间蒙版、显示色彩管理、视觉偏好或性能。
