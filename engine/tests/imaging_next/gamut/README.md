# G1 条件性离线诊断

先核对[预注册](PLAN.md)。只读两个冷进程各自的 30 份数值文件，逐项对照 B5 独立摘要，再核重复绑定和原始输出。仅有单批、两批不一致或同步更换数据都会停。此工具不创建输入、不启动引擎、不写结果。普通自测只用内存合成数值。以下为仓库根目录的子命令，使用研究环境和既有 CPU 互斥门禁。

```text
python -B -W error::RuntimeWarning -m unittest discover -s engine/tests/imaging_next/gamut -p test_g1.py -v
python -B -W error::RuntimeWarning engine/tests/imaging_next/gamut/g1.py <含A和B的目录>
```

摘要打印全局极值、两中心的有符号差、筛查分母及命中数。加 `--full` 查看每行和全体并列极值、连续区间以及色相。所有区间形如 `[行号,起点,终点]`，两端均含，边以左列编号。仅 `cpu_cam16_max_error` 使用点的列号。

## 数组复核

在本目录导入 `g1` 后，调用 `report, a = g1.analyze(root)`。完整报告可直接写入 JSON。数组均为数值或布尔型，主控可在独立结果目录用 `numpy.savez_compressed(path, **a)` 另存。除绑定外，点数组前两维为 10 × 4097，边为 10 × 4096，RGB 保留末维三个分量。行 0…4、5…9 分别是中心 A、B 的同偏、R、G、B 和两点差方向。该编号与两个冷开目录 A、B 相互独立。

- `source`、`M_linear`、`C_linear` 为线性输入、矩阵出口、CAM16 出口的原始 FP32 值提升到 FP64。`M_code`、`C_code`、`X_code` 为读回的 16 位码。各自的 `delta_` 前缀表示有符号相邻差，`width` 为实际入射步幅的无穷范数。
- `M_`、`C_` 下的 `toe`、`encoded`、`clipped`、`rounded` 是 sRGB 低段选择、编码未裁、已裁、量化的 FP64 旁算。`residual` 是实测码减旁算码。`gap_` 为各阶段 ΔC−ΔM，线性和归一化编码阶段各用原单位。`contribution_encoded`、`contribution_clip`、`contribution_round`、`contribution_residual` 均为码值单位，有符号和对应 `gap_code`。第一项包含前段已发生的放大，不得解释为单独的编码器贡献。
- `amplification` 为各通道 |ΔC|−|ΔM|。`norm_gap` 为最大绝对差的两臂之差。三种 `flag_` 布尔数组逐边对应报告中的 `screens`。某条边被筛出只表示超出四个端点的量化旁算误差界。
- `matrix`、`to_xyz`、`to_rgb`、`k`、`grid` 对应已核绑定。`cpu_` 为按原式重算的核内假设，包括 `xyz100`、`J`、`Jp_before`、`Jp`、`den`、`t`、`C`、`Mp`、`l0/lf/h0/h1/hf`、四角、`Cmax`、`d`、`d_new`、`Mp_new`、`t2`、`inverse_den` 和 `predicted`。逆分母仅在 `cpu_inverse_active` 为真时解释。`cpu_error` 为预测值减设备 C 的线性出口。
- `M_hue`、`C_hue` 分别从两个实际线性出口旁算 CAM16 色相。核内沿用原对立轴角度做计算。报告将 C 色度为零或两对立轴均零视作无彩，`hue_valid` 为假，角度及跨越它的边记 NaN。可查 `cpu_post_` 核对 C 出口旁算分母、色度和对立轴。只在有效端点间算最短有符号圆周差。

这些记录能比较同边的矩阵、CAM16 和编码出口。FP64 复算与设备可能存在明显差异，不能据此确认核内分支、历史首因、整图效果或 G2 准入。
