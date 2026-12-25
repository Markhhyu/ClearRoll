# RAW-02B · 画质批复核

[本轮记录](../../../../docs/imaging-next/RAW02B.md) · [前一批](DESIGN.md) · [监控基类](../raw01_monitor/README.md)

## 可在隔离测试环境复算的部分

从仓库根目录用项目规定的互斥入口依次运行下列子命令。前三项只用合成数据。最后一项额外需要本地 tifffile。Windows 动态任务全部由同一安装的 experiment_gate.py 启动，本段四次运行均用 test 模式、唯一批号和项目双锁。

```text
python -B -m unittest discover -s engine/tests/imaging_next/raw01_monitor
python -B -m unittest discover -s engine/tests/imaging_next/raw02
python -B -m unittest discover -s engine/tests/imaging_next/raw02_flow
python -B engine/tests/imaging_next/raw02/offline_tiff.py
```

## Windows 设备准入

[QualityWatch](../raw01_monitor/quality_watch.py) 是仅供研究的画质监控器。默认 Watch 仍按空载 CPU 和 GPU 各低于 40% 验收。画质批保留所有 CPU 读数、拒绝缺失及越界读数，允许超过上述 CPU 线。GPU 准入不变。整机显存看实际容量、最高占用和排空，不再因空载极差单独否决。仅能输出 quality_only，禁止提取性能结论。

1. 先由独立复核者冻结样本类型、构建、预算和反例。真机驱动须为 measure 的直接子进程，在入口内验证活动记录、父进程、供电、设备、冲突进程和剩余磁盘。调用 guard.attach_private_job，叠加 [with_memory](../raw01d_probe/memory_guard.py)。传感器、计时、退出或写盘异常均停批。不能用单项 CPU 测试、单个布尔声明或本工具代替真实设备准入。
2. 先无宿主连续采集至少 10 秒。每个进程单独使用新监控文件，admit 取五点最高显存。以 MiB 计，要求最高占用 + 经审增量 + ceil(设备容量 × 5%) 严格小于 floor(设备容量 × 设备限额)。宿主 78%，桌面 85%。全程交流供电、单卡容量不变、温度低于 85 °C、采样间隔不超过 1 秒。物理与可提交余量各自空载大于 16 GiB，运行大于 6 GiB。
3. 逐进程隔离配置、资源、缓存与输出。follow 监控同步驱动及阶段，驱动负责逐个等待宿主、检查日志、设备错误、堆及路由。单宿主 89 秒，单驱动 119 秒。退出后调用 drain(empty)，再 finish(empty)。empty 每次都要检查进程快照及私有 Job 的活动数。5 秒内至少连续两点已退出且不高于空载最高加 128 MiB，末点再核。实拍附加首进程锚点，后续取首次与当前准入上界的较小值。整组不拆锁。最终要求逐行无异常、末行 complete、门禁 released 且退出 0。禁止续跑中断批或从中抽出成功项。
4. 同一合成输入、同版、同参数与种子，在冷启对照和可控背景 CPU 计算下逐值比较普通预览、打样、导出及嵌入 ICC。独立核实负载实际重叠。任一通道相差 1 也拒绝。全幅需另验实际堆峰值、审计错误及去探针等价。此处只核文件和返回像素。

## 保留原生像素

先从独立回执核尺寸、方向、传感器区域、几何、处理版本和色域。用 compare.tiff_pair 严格读回，按 [native.registration](native.py) 对独立 RGB16 数组抽样比较亮度梯度。中心相关须大于 0.25、超过 ±4 像素内全部其他整数位移，并高于翻转和 180° 对照至少 0.05。拒绝无纹理与歧义。该检查仅能排除一部分典型错位，不能证明没有局部畸变、子像素漂移或上游插值。

只对一个参考出口调用 compare.regions。固定使用五个 512 像素框，在其他出口切同一矩形。对每张全图及每个原生 ROI 调用 native.encode，写入全新私有目录，再读文件调用 native.verify_png，检查结构、CRC、位深、尺寸、完整流与全部 RGB16。仅支持本写入器的滤波和分块格式。所有名称、标注和本地校验值另存私有 index.json。用 [index_page.render](index_page.py) 生成离线页面，传入通过核验的组合集合、窗口及脱敏说明，缺项不填图。禁止把目录、图片、文件摘要或日志上传。算法候选窗口不能替代独立盲评。

## 如何读匿名汇总

[RAW02B.json](../../../../docs/imaging-next/RAW02B.json) 的 batches 按独立新批分组。每批 values 先 PV2 后 PV1。size 按宽、高记录。processes 是实际完成的冷启进程数，重复输出不是独立样本。温度、采样间隔、设备占用和排空偏差分别以 °C、秒、MiB、MiB 计。min_memory_mib 为物理和提交两种余量的较小值。采样峰值只能给出实际峰值下界。

| 批次 | 小图 | 中图 | 全幅合成 | S01 | 索引行 |
| --- | --- | --- | --- | --- | --- |
| 无胶片 | sm01 | sp01 | fu01 | ar01 | none |
| 无胶片首次恢复 | sr01 | — | fr01 | ac01 | recover |
| 无胶片分版恢复 | stune | — | ftune | at01 | match |
| 默认风格 | sd01 | md01 | fd01 | ad01 | default |
| 50D + 2383 | sf01 | mf01 | ff01 | af01 | film |
| 50D + 2383 恢复 | sl01 | ml01 | fl01 | al01 | lift |

1. 将普通预览与导出的 RGB16 先升至有符号 32 位再相减。绝对值总和用 64 位累加，记为 l1。over 计最大通道差 ≥514 的像素，peak 取全图最大差。proof_peak 用打样与量化为 8 位的导出比较。跨版同配方的导出差在 PV1 条目 cross，依次为总和、过线像素和峰值。
2. 实拍项的 clip 计至少一个通道触顶，black 计三个通道全零。将输出码值除以 65535，取编码域 Y = 0.2126 R + 0.7152 G + 0.0722 B。target_levels 取全图 Y 的 P05、P50、P95，采用线性分位插值。恢复配方各自检查三点容差得到 in_target。match 是预登记的尝试名，结果看布尔值。registration 在 PV1 项记录与同配方 PV2 的相关性，PV2 项是自检。
3. regions 在相同框内报告平均 Y、RGB 均值及触顶数。gradient 为水平方向相邻 Y 绝对差的均值乘 255。residual 取内部像素与上下左右四邻均值之差的绝对值中位数乘 255。后者是含纹理、锐化与曲线影响的局部残差，单张图无法分离真实噪声。不可将其当作信噪比。test_summary.py 只核匿名表内的一致性和边界，不认证照片或独立验证 GPU 执行。
