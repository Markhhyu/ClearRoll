# CR396-STAGE1 · 输入侧合成探测与拒绝依据

[研究记录](../../../../docs/imaging-next/STAGE1-INPUT.md) · 主控先验冻结 R1–R4（本地 audit 目录，不入库） · [第三版规划](../../../../docs/imaging-next/REVISION-3.md) · [RAW 画质验收](../../../../docs/imaging-next/RAW-QUALITY-V3.md)

本目录只做 CPU 离线合成检查、静态源码锚点核对和公开数字复算。不打开真实 RAW、相机目录、私人素材或任何原片路径，不启动 GPU、桌面程序、构建或安装包。它不签收路线，不改产品默认，不重启已停批，不把合成阈值当真实阈值。

| 文件 | 作用 |
| --- | --- |
| `highlight_qualify.py` | R1 真实高光参考资格筛查：正控、快门/ISO/中灰/高光细节/用途/联合去重/双人核准/许可/关联/真值来源反例；无授权独立组时返回外部等待 |
| `cfa_probe.py` | R2 CFA 到共同线性网格的合成探测：有效区奇偶相位、逐通道黑白位、短曝单通道剪切、去马赛克支持域跨遮挡、长曝无信号、共同掩码/分母和 A/A |
| `region_gate.py` | R2 区域权重、分母阈值、δ、A/A、保护项、独立组 95% 上界与“合成不能签真实误差”门控 |
| `raw01d_audit.py` | R3 RAW01D 预算上限、原版/R-HEAP 分离、版本/路径错配负控、阈值边界、预览与 TIFF16、排空和 S02 停批 |
| `print_stop_audit.py` | R4 #395 限定首笔签收、B 臂要求与 0 EV 清除反例、扩展停批算术和重启条件 |
| `source_audit.py` | 只读核对 19467f20 树内实际源码路径、分派条件与失败条件锚点 |
| `stage1_report.py` | 汇总以上结果、自检并写出确定性 `stage1-receipt.json` |

## 复跑

从仓库根目录使用研究锁定环境（Windows Python 3.15.3，numpy 2.5.5）：

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B -m unittest discover -s engine/tests/imaging_next/stage1 -p "test_*.py" -v
python -B engine/tools/imaging_next/stage1/stage1_report.py --out <隔离输出目录>\receipt1
```

动态批次必须由统一实验门禁整批执行（示例）：

```powershell
python -B <orca-workflow 安装目录>\scripts\experiment_gate.py `
  --run CR396-R-stage1-report1 --kind test --wait 1800 -- `
  python -B engine/tools/imaging_next/stage1/stage1_report.py --out <隔离输出目录>\receipt1
```

`--out` 只接受本机隔离输出目录；工具本身不写仓库或原片目录。`stage1_report.py` 的 `evidence_sha256` 绑定整份合成回执；独立复核者应另用独立环境复跑并比对，而不是复用本机摘要自签。

## 边界

- R1 结论：本轮没有获准独立组，合格数未知，立即外部等待；312 张、918 同快门对和 24 道公开合成题都不是新真值。
- R2：合成同位 RGB 与 1/16 像素合成只验证机制，不能签真实误差；缺 A/A、零/低于阈值分母、非有限值、保护线或 δ 未锁定、两臂按输出重选掩码，均不评分；独立组 95% 上界等于或高于 −δ 不提名。禁止补造 δ 或沿用合成阈值。
- R3：原版 PV1/PV2 全幅增量均不准入；R-HEAP 2560/3520 只作历史算术可容纳，不是现批许可；版本与路径错配、半幅/适屏、异会话帧、ICC/配方、预览/打样、TIFF16/8 位混用均拒绝；S02 排空 +1064 与额外汇总 +349>256 维持停批，不续跑。
- R4：#395 仅单张限定 A/B/C 首笔归因；B 必须由 C 请求激活后经验证的全零图承担，普通 0 EV 清除不能代替；扩展停批首个失败超线 36 MiB、恢复峰值超线 84 MiB、极差超线 97 MiB，整批无效；+94 排空合格不能放行；不补格、不拼批、不续跑旧批，重启须新独立稳定环境或能区分波动来源的新法并重议预算与安全线。
