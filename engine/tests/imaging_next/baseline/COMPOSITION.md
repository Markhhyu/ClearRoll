# B1/B2 · 普通光学笔画的同构图冷热重放

**旧判据失败。** 基于研究线 `8a3ceb3`，用原版宿主测试单幅 PV2。翻转和平移时，三条路径都复现了暖会话笔画偏离同目标冷开的位置。先暂停依赖这项一致性的印相接入。仅交付复现，不改产品，不签收 B5。

## 固定对象与判据

按 [VALIDATION](../../../../docs/imaging-next/VALIDATION.md#b1b2--同一构图通过两条操作路径到达) 和 WP-3E 的 [宿主](../../host_optical_dodge_burn.cpp)与 [Vulkan](../../gpu_vulkan_dodge_burn.cpp) 回归，使用 [composition.py](composition.py) 自建的 320×240 非对称 RGB16 PNG 灰阶渐变与平场，固定 50D + 2393、种子 12403、关闭自动曝光、颗粒、眩光、光晕、片边和日期背。仅视图几何变化，裁后重算关，`source_geometry={}`。单层普通 brush，+1.5 EV，从 (0.22, 0.28) 到 (0.26, 0.30)，半径 0.08、羽化 0.35。各端只比较同目标的解码码值，阈值为零。每次核对请求、打开与逐帧读回的全部参数，实际差量为空。

每个表面单独启动暖进程，先画 T0，再重复 T0、翻转 T1、取消翻转并平移 T2、还原 T3。T0/T1/T3 裁框左上 (0.10, 0.15)，T2 为 (0.30, 0.25)，宽高恒为 (0.60, 0.60)。每步另起一个新进程，直接画相同目标。冷指新宿主和新会话，不声称驱动或系统页缓存已清空。预览用 live，打样与 TIFF16 各自使用 full，三者均为 192×144，sRGB。会话编号可跨进程重复，用 PID 和会话编号共同辨认。

无笔只作差分底图和测量控制。首次将放大镜头模糊设为 0，预览和 TIFF16 的有笔与无笔远场最大差 1 码，换分段灰阶也未清零，按预登记停止判定。[印相分支](../../../src/pipeline/pipeline.cpp)中无笔可走融合曝光和显影，有笔则分步。回到原图，统一固定 `enlarger_lens_blur=1`，让两者在笔画之前都走放大模糊和分步曝光。未放宽阈值，未单独证明首次 1 码差的根因。

## 本机复现

Windows MinGW Release，B0 清单 `490775a63605`，宿主 `3e20c2c951cc`，输入 `32a3a4421923`（均为 SHA-256 前缀）。338 份资源、79 个二进制，受控 CTest 108/108。原生 Vulkan 1.2，33 个进程串行，每个 120 秒上限。每条路径主组 5 个进程，无笔对照 5 个，错误网格对照 1 个。所有冷开首帧均未命中，有笔均上传。暖组首次上传后四步均 `print_cached=true`、`uploaded=false`、光栅化耗时为 0。仅凭会话暖不能判命中。

下表为同目标暖冷最大绝对差，括号内为不相等的通道值数量。所有差值统计只计 RGB，单独校验显示缓冲的 Alpha 全不透明。打样统计显示缓冲，TIFF16 核对单条带 RGB16、方向和 ICC，不比较容器时间戳。

| 路径 | T0 重复 | T1 水平翻转 | T2 平移 | T3 还原 |
| --- | ---: | ---: | ---: | ---: |
| render_view RGBA16 | 0 | 34580 (6105) | 34543 (3093) | 0 |
| render_proof RGBA8，目标 TIFF16 | 0 | 135 (5900) | 135 (2967) | 0 |
| export_frame TIFF16 | 0 | 34580 (6105) | 34543 (3093) | 0 |

预览与 TIFF16 的 T1 平均绝对差为 1676.18，P95 为 17913.35。除锁定打开和逐帧读回一致，还显式检查八项源几何均为恒等值。按本夹具有效非空笔画或空列表的行为，若同时报告上传和印相命中，或未上传却报告非零光栅化时间，拒绝该回执。网格尺寸取自宿主的 `approx_view_dimensions` 和实际回复，该函数按原图长边及裁后宽高比确定尺寸，不能用裁后输出尺寸替代。

- **灵敏度。** 无笔各步冷热零差。带笔 T0 连画两次零差。取与同构图无笔图的 RGB 最大通道绝对差为权重，冷开质心均在 (0.24, 0.29) ±0.03，归一化距离超过 0.20 的远场零差。T1 暖质心约 (0.76, 0.29)，T2 仅左沿残留，约 (0.003, 0.133)。16 位最坏坐标分别为 (145,31,R)、(34,34,R)，打样为 (148,30,R)、(37,31,R)，左上从零计。
- **负例。** 保留目标底图，故意把旧笔画差分水平翻转、左移 64 上移 24 像素并裁去越界部分。两种伪造输出均被拒绝。另用镜像笔画实跑，分别替换网格摘要和像素。仅替换网格时即使像素不变也拒绝。单通道异或 2 检出 2 码差。三条路径各拒绝五例。不同构图之间的底图差异不参与通过判定。
- **定位。** 宿主报告网格 320×240、307200 字节。用同次构建的 WP-3E 对象[重算](composition_grid.cpp) CPU 浮点网格，摘要 `3f57b7a0b297`，与会话结束前的 `mask_preview` 覆盖图 `30da08391448` 核对至 UNORM8 量化精度。GPU 驻留内容未知。[宿主键](../../../host/optical_dodge_burn.cpp)包含层、主体标识和尺寸，普通笔画在这里可以复用同一平面。[引擎](../../../src/pipeline/engine.cpp)的 `view::render` 复用有效且版本相同的 `view_print`，未命中时才在 `attach_print_exposure_map` 应用当前几何。实测首差出现在 T1 命中后的输出，位置符合旧印相随后接受新视图变换的预测。未直接读出中间印相，不能由此认定所有构图或网格缓存错误。

## 重放

从仓库根目录按 [B0 原入口](../../../tools/imaging_next/README.md)在独占仓外目录 `$out` 完成 Windows MinGW Ninja 全构建、冻结与检查，沿用 `$b`、`$lock`、隔离环境，`$py` 指向研究环境 Python。以下复用该构建的测试对象，不替换宿主。输出子目录必须全新。

```powershell
$p = 'engine/tests/imaging_next/baseline'
$o = "$b/engine/host/CMakeFiles/spk_host_optical_dodge_burn.dir"
g++ -std=gnu++20 -O3 -DNDEBUG -static -Iengine/host -Iengine/include -Iengine/src -Iengine/src/core -Iengine/third_party/onnxruntime/include `
  "$p/composition_grid.cpp" "$o/local_adjust.cpp.obj" "$o/subject_mask.cpp.obj" "$o/segmentation_model.cpp.obj" `
  "$o/optical_dodge_burn.cpp.obj" "$o/__/src/core/json.cpp.obj" "$b/engine/host/libspk_host_ai.a" -o "$out/grid.exe"
if ($LASTEXITCODE) { throw 'grid probe' }
& $py -B "$p/composition.py" --manifest $lock --capture $b --grid-tool "$out/grid.exe" "$out/composition" > "$out/report.json"
$LASTEXITCODE
& $py -B "$p/composition.py" --manifest $lock "$out/composition" > "$out/replay.json"
$LASTEXITCODE
```

退出 0 表示同态一致且暖步骤全命中，1 表示实测不一致，2 表示证据或控制无效，3 表示一致但有步骤未触发印相命中。先核对完整 JSON、退出码和 `surfaces` 三项，异常中断不算复现。每个进程目录保留请求、回复、读回、原始像素和日志。报告含每步摘要、上传、命中、最大差、均值、P95、位置和质心。离线重放核对已采集文件和清单，不能替代重新运行。已有 [研究 CI](../../../../.github/workflows/imaging-next.yml) 通过 `toolchain/verify.py` 收集 [CPU 反例](test_composition.py)，不在 CI 运行 GPU 采集。

未覆盖主体、网格尺寸变化、片边或日期背启用、裁后重算开启、桌面显示、实拍及第二设备。无笔控制不作独立路线签收。
