# 在两个主线派生构建上复核 PV2 局部性

先读[快照](PLAN.md)、[执行判据](RUN.md)和[结果](../../../docs/imaging-next/M-SUBJECT.md)。本目录不启动产品、不调设备。合成自测用研究锁定 Python 与 NumPy，在仓库根运行。

```powershell
$p = 'scripts/subject-study/gpu'
python -B -W error::RuntimeWarning -m unittest discover -s $p
```

准备真实设备对照时，按预案建立全新的外部目录并核实剩余容量。运行 `python -B "$p/snapshot.py" $new`，为每臂另建记录入口。示例中 M 的观察副本由下列命令产生，R 同理。

```powershell
python -B "$p/make_observer.py" M "$new/M/probe.cpp" "$new/M/observed"
```

1. 各自配置 src。按项目 Windows Vulkan Release、静态运行库、OpenMP、C++20、关闭 LTO 和预编译头，使用同一套编译器和依赖。构建 spektralab_engine、spektralab_core、spk_volk、spk_host_ai 和 spektralab_vulkan_resources。分别将 probe.cpp 或 observed/record.cpp 作为入口，配合同一臂的 host/local_adjust.cpp、host/subject_mask.cpp、host/segmentation_model.cpp，链接上述四库。该批探针入口和这三个宿主文件均定义 SPK_VULKAN_BACKEND=1，以 -O3、-DNDEBUG、-msse4.2、-ffp-contract=off、-fopenmp 编译。记录实际构建、链接映射、运行库、源和资源，不要混用两臂的产物。
2. 仅在门禁准入后，按 UM、UR、OM、OR 依次在独立环境运行，前两者使用原入口，后两者记录共同尺寸。每次唯一位置实参是本臂编译后含 SPIR-V 的 vulkan 目录。工作目录为全新的 `<batch>/<role>/cases/rgb`。用独立的临时用户目录、空缓存和无模型环境。清空继承的设备及实验开关，启用 `SPEKTRAFILM_TRANSFER_TIMINGS=1`、`SPEKTRAFILM_VULKAN_PIPELINE_CACHE=off`，沿用默认 64 MiB 暂存上限、不强制切分。不要把记录版设成产品宿主。
3. 监护者按判据同步记录原始 stdout 与 stderr，原生 Windows CRLF 不换行转换。在每个 cases 下放置同名无扩展名文件以及 run.json。其字段严格为 role、exit、seconds、stdout 和 stderr。最后两项为原始字节数。上层另验来源、版本、环境、进程顺序、驱动、资源采样和排空。收据不能替代这些验证。无这些证据只可离线检查内容一致性。
4. 原探针硬断言、受监护进程、顺序和设备已核对时，用完整批路径和独立取得的 GPU 设备名执行回放。需要两组测量各 12 个 RGB 浮点文件。预期主线反例存在，R 局部修整在笔画外保持，近场跨版本仍有数值差异。

```powershell
python -B -W error::RuntimeWarning "$p/replay.py" $batch $gpuName
```

若只有两组纯合成数字，执行 `python -B "$p/subject_frames.py" $mRgb $rRgb` 只复算共同尺寸的像素关系。原图、机器记录和本机输出一律不提交。
