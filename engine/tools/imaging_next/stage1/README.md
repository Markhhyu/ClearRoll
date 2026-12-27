# CR396-STAGE1 · 输入侧合成探测与拒绝依据（返修）

[研究记录](../../../../docs/imaging-next/STAGE1-INPUT.md) · 独立复核 Codex 先验冻结（本地 audit 目录，不入库） · [第三版规划](../../../../docs/imaging-next/REVISION-3.md) · [RAW 画质验收](../../../../docs/imaging-next/RAW-QUALITY-V3.md)

本目录只做 CPU 离线合成检查、静态源码锚点核对和公开数字复算。不打开真实 RAW、相机目录、私人素材或任何原片路径，不启动 GPU、桌面程序、构建或安装包。它不签发真实资格、真实签收或提名，不改产品默认，不重启已停批，不把合成阈值当真实阈值。首版 `ca8a0759` 已被独立复核拒收，本目录为集中返修版本，待同一独立复核 Codex 复验。

| 文件 | 作用 |
| --- | --- |
| `highlight_qualify.py` | R1 真实高光参考资格筛查：严格字段/标识符/ISO 校验、重复 pair_id 拒绝、按独立组计数、正控与冻结反例；无授权独立组时返回外部等待 |
| `cfa_probe.py` | R2 CFA 到共同线性网格的合成探测：有效区奇偶相位、逐通道黑白位、短曝单通道剪切、去马赛克支持域跨遮挡、长曝无信号（按实际插值支持域）、正权重有效分母、运动遮挡/照明漂移/几何误差独立探针 |
| `region_gate.py` | R2 纸面正控门控：区域权重、分母阈值、δ、A/A、保护项、独立组 95% 上界；所有真实签收与提名恒为假，缺项/非法输入不计算区间、不删组 |
| `raw01d_audit.py` | R3 RAW01D 预算零余量边界、原版/R-HEAP 分离、版本/路径/身份字段负控、方向绑定的预览/TIFF16 比较、样本值校验、阈值边界、S02 与 S01 PV2 停批分列 |
| `print_stop_audit.py` | R4 #395 限定首笔结构、六臂分派/采样/融合字段、深拷贝预期、扩展停批算术与显式声明；合成夹具不签收 |
| `source_audit.py` | 只读核对 19467f20 树内实际源码路径、分派条件、失败条件与资源/支持域锚点 |
| `stage1_report.py` | 汇总、自检并独占新建确定性 `stage1-receipt.json` |

## 复跑

从仓库根目录使用研究锁定环境（Windows Python 3.15.3，NumPy 2.5.5）。以下 PowerShell 示例可直接执行并新建唯一隔离目录：

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B -m unittest discover -s engine/tests/imaging_next/stage1 -p "test_*.py" -v
$out = Join-Path ([IO.Path]::GetTempPath()) ("cr396-stage1-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $out | Out-Null
python -B engine/tools/imaging_next/stage1/stage1_report.py --out $out
```

本机 Orca 的动态批次仍必须由已安装的统一跨 Run 门禁整批执行并保留项目锁；标签每次唯一：

```powershell
$gate = Join-Path $env:USERPROFILE '.agents\skills\orca-workflow\scripts\experiment_gate.py'
$run = 'CR396-R-' + [guid]::NewGuid().ToString('N')
$out = Join-Path ([IO.Path]::GetTempPath()) ("cr396-stage1-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $out | Out-Null
python -B $gate --run $run --kind test --wait 1800 -- `
  python -B engine/tools/imaging_next/stage1/stage1_report.py --out $out
```

若不在该 Orca 本机，直接运行上面的 unittest 与报告命令即可；本仓库不要求所有开发者安装个人技能。`--out` 以独占方式新建 `stage1-receipt.json`：目标已存在时拒绝覆盖、不写文件并返回非零（3）；该保护只拒绝已有目标，不验证目录隔离、ACL、符号链接或远程位置，调用方须自行选择本机隔离输出目录。`evidence_sha256` 只绑定回执字节，不证明结论正确；独立复核者应另用独立环境复跑并比对。

## 边界

- R1：本轮无获准独立组，合格数未知，立即外部等待；312 张、918 同快门对和 24 道公开合成题都不是新真值；授权/用途/联合去重/双人核准是外部输入，本工具不签发真实资格或联名签收。
- R2：合成同位 RGB、1/16 像素与全部纸面夹具都不能签真实误差或提名；缺 A/A、零/负/低于阈值分母、非有限值、负误差、保护线或 δ 未锁定、权重非法、掩码缺失/不一致/按输出重选、非法/重复组，均不评分且不计算区间、不删组。合成归一化按逐槽 `(white-black)` 除法，R 实际以统一 `maximum-black` 缩放并另记逐槽黑白位；合成仅 3×3 双线性，不覆盖 RCD/高光引导/色度降噪/重采样/条带 halo 的真实支持域。禁止补造 δ 或沿用合成阈值。
- R3：原版 PV1/PV2 全幅增量均不准入；R-HEAP 2560/3520 只作历史算术可容纳，不是现批许可；严格预算要求剩余大于 0，`3477.24/4050.40` 与 `3476/4049` 均拒绝；版本/路径/身份错配、半幅/适屏、异会话帧、来源/代次/方向、ICC/配方、预览/打样、TIFF16/8 位混用、压缩 TIFF16、部分文件、非法样本均拒绝；S02 +1064 与 S01 PV2 额外 +349>256 分列并维持停批，不续跑。
- R4：#395 仅单张限定首笔公开数字与结构审计；B 必须由 C 请求激活后经验证的全零图承担，普通 0 EV 清除不能代替；六臂分派/采样/融合字段严格核对；扩展停批超线 36/84/97，整批无效；+94 排空合格不能放行；不补格、不拼批、不续跑旧批；重启须新独立稳定环境或能区分波动来源的新法并重议预算与安全线；合成夹具不签收，完整 P1/P2/P3/真实偏好未获准。
