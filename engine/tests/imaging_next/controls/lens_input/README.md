# RAW-08 · 镜头匹配、光斑与坐标验证

[原始计划](PLAN.md) · [合成光学真值](SCENE.md) · [边界与尺寸](EXTENT.md) · [随包配置](PROFILE.md) · [批次结果](../../../../../docs/imaging-next/RAW08-B2.md)

本目录只提供合成材料、原生探针和离线复算。不读取个人照片，不采集硬件信息，不替代独占、温度、显存、排空、退出码和实际源文件身份的验收。正式批由保管人执行，评审者另写无项目依赖的数值复核，原始回执及独立脚本留在本地。仅执行下面的单测即可验证工具的受控正反例，不用设备。

```powershell
python -B -m unittest discover -s engine/tests/imaging_next/controls/lens_input
```

## 准备同一构建

命令以仓库根目录为起点，Python 使用项目锁定的 NumPy。原测试在小端 IEEE FP32 的 x86-64 构建上进行，禁止 fast-math 和乘加收缩改变原始逐步舍入。换编译器、数学行为、输入数据库、着色器或机器均须重新绑定与裁决。

1. `$s` 指本目录，`$engine` 指同源的 engine 目录，`$cpuSrc`、`$gpuSrc` 是各自全新的空源码目录。下列步骤只提取有来源校验的核对照和 guarded dispatch。CPU 使用原始壳，GPU 壳额外验证实际调度计数和双段调度的首段尾部。未纳入原基准的 24 MP 计时或会话。
2. 使用同一构建的 C++20 编译器，原批为优化模式、SSE4.2、`SPK_VULKAN_BACKEND=1`。头搜索目录为构建的 engine/generated，源码的 host、include、src、src/core、third_party/volk 以及同版本 Vulkan-Headers/include。两版壳分别从各自源码目录编译，名称都为 lens_native.cpp。分别链接宿主对象 lens_correction、lens_db、platform 与该版本的 spektralab_engine、spektralab_core、spk_volk 静态库。原工具链以 OpenMP、静态链接、库组和系统 shell32、ws2_32 完成。核对链接图和对象清单。
3. `lens_panel.cpp` 用同一组对象和库。只读坐标的三个程序 `lens_coordinates.cpp`、`lens_rows.cpp`、`lens_profiles.cpp` 各自单独链接原生 lens_db 对象。不得把测试对象加入宿主或替换构建树中的文件。资源参数为原构建已合并、包含 lensfun 与 vulkan 的目录绝对路径。
4. 不在产品工作目录执行。每个探针在独立、可写、全新空目录运行，输出名称不可重用。不要把脚本标准输出当作输入参数或现场回执。材料、源代码、二进制、资源清单、原始日志和输出分别固定身份。CPU 和 GPU 进程各自以独立随机 32 位小写十六进制字符串绑定收据。

```powershell
python -B "$s/lens_reference.py" "$engine" "$cpuSrc"
Copy-Item -LiteralPath "$s/lens_native.cpp" -Destination "$cpuSrc/lens_native.cpp"
python -B "$s/lens_guard.py" "$engine" "$gpuSrc"
```

## 采集约定

以下路径都由操作者在仓库外设置。用 `lens_input.materialize(Path(...))` 在 CPU、GPU 两个数据目录各生成一份 db/scene.xml 和四份二进制输入。只读坐标的前两项使用相同 db/scene.xml，不需要输入图。后两项读取随包数据库。

| 程序 | 本目录外的工作目录与参数 | 读回检查 |
| --- | --- | --- |
| CPU 壳 | CPU 目录，参数为 `cpu RES TOKEN_C` | 定向原始标准输出到同目录 `stdout`，标准错误须空。拒绝 4 项后逐帧读回 44 份 lens-N.bin |
| GPU 壳 | 先在另一目录以 `guard RES TOKEN_TEST` 做自测。放行后，GPU 目录以 `gpu RES TOKEN_G` 运行 | Vulkan 1.2，仅在测试子进程设置 `SPEKTRAFILM_VULKAN_PIPELINE_CACHE=off`，[禁用管线缓存](../../../../src/gpu/vulkan_gpu.cpp#L2409)。单独保存 stdout、stderr。设备名应精确匹配预登记项。不得把当前输出倒填成预期 |
| lens_coordinates | 只有合成数据库，不带参数 | coordinates.bin 的 13 个小端 double 依次为倍率、逆倍率、单位、中心 xy、有效焦距、两项畸变、两项横差、三项暗角，随后是 256×384×6 个 FP32 |
| lens_rows | 只有合成数据库，不带参数 | sizes.bin 每组为五个 uint32（宽、高、三行）、八个 double（上述前六项和两项横差）、三行 FP32。顺序见 [EXTENT](EXTENT.md) |
| lens_profiles | 参数 `RES`，不放合成数据库 | pt.bin 每档先写全部原标定和一条插值后记录（焦距、有效焦距、三项系数），各为五个 double。每尺寸再写五个 uint32、九个 double（前六项和三项重标定畸变系数）及三行 FP32。顺序见 [PROFILE](PROFILE.md) |
| lens_panel | 参数 `RES` | 每行按序为编号、机身命中数、镜头候选数、首分同分数、选中、逐字相同、GM、A063、效果位、已应用、采用假设物距、缺焦距、目录名称。位值 1 为畸变，2 为横差，4 为暗角 |

坐标依次为 R、G、B 的 x、y，每个位置六个小端 FP32。图像采用原方向的线性工作 RGB，随后是低位在前的标记。每个原生工具须退出 0。部分记录、非法浮点、空白信号、身份或健康异常均不可当作反例通过。禁止自动续采，恢复条件见原计划。

## 离线复查

从独立保存的收据提供预期参数。以下命令不创建原生进程，只核验采集的合成输入和输出并向新文件写一次完整报告。外部身份核验仍由保管人负责。

```powershell
python -B "$s/lens_replay.py" --cpu "$cpu" --gpu "$gpu" --device "$expectedDevice" --cpu-token "$tokenC" --gpu-token "$tokenG" --coordinates "$coord/coordinates.bin" --sizes "$sizes/sizes.bin" --profiles "$profiles/pt.bin" --out "$freshReport"
```

报告包含两条路径分别的每个窗口、每帧位图和双精度核比较、后端差异、梯度分层及坐标归因。CPU 包中参考误差字段是无核比较的固定占位，不代表 CPU 数值误差为零。CPU 和 GPU 各自通过时退出 0。本批应完成写入但退出 1，核对 CPU 的 `failed` 应正好是 joint 36–43，GPU 应为空。缺报告、异常栈或输出不完整不能当作这一特定失败。该状态不授予任何新路径、实拍或 B5 资格。

**复现同一失败需再核这些字段。** 不能只比较退出码或失败名称。

- CPU 的 `joint.max_anchor_error` 不超过 2×10⁻⁵，`joint.wrong_clipped=1`，八个斜坡帧各 9,793 个标记。按顺序归一后，同路径方向间的位图差均为零。
- 顶层 `joint.native_replay_mismatches` 八项全 0，`joint.analytical_mismatches` 八项全 1。原生逐列累加的 `models.accumulate.probes` 只有 (43,45)，两种直接列号的 `truth_mismatch` 均为 0。
- GPU 的 `joint.wrong_clipped=0`，八个斜坡帧各 9,792 个标记。逐帧对照还须核 36–43 位图各差 1，其他帧差 0。若只出现锚点失败、额外标记移动到了别处或多条路径同时错误，都不能称为复现本例。
