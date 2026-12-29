# Windows 4.1.0 宿主对照

在本机串行执行一次。脚本只使用已安装的 `clearroll-host` 管道协议和隔离目录。
需要 Python、NumPy、psutil 和 tifffile。按本机实验规则在设备互斥入口内运行，
例如用 `--kind measure` 包裹以下命令。四个参数均为绝对路径。

```powershell
python -B scripts/decision-study/proof/probe.py --host $exe --resources $engine --source $copy --out $newFolder
```

`$engine` 指向安装目录内含 `profiles` 和 `vulkan` 的 `host/engine`。
`$copy` 只用获准的离线 RAW 副本或合成 Bayer DNG。新目录须位于仓库、
安装目录和副本所在目录之外。10 个宿主进程逐个关闭，逐次检查插电状态、
可用内存、CPU 和其他宿主，单进程超时 90 秒，启动及宿主调用共用 240 秒预算。
TIFF 含源元数据，仅在隔离目录内逐张写出，读回后删除。宿主意外中断时检查
本批目录残留。保留的 `summary.json` 不含源路径、源摘要、原始回执或图像。

## 如何判读

- `complete` 为真仅表示采集完成。失败批不拼接。对每个构图和表面，
  `hot_vs_cold.pixels` 统计 RGB 任一分量不同的像素，`components` 统计分量数，
  `max` 是最大绝对码差，三项应为零。
- 沿用 [R4](../../../docs/imaging-next/M-COMPOSITION-R4.md) 热缓存组的 PV2、
  50D/2393、+1.5 EV 偏心笔画、固定种子和归一化裁框，关闭超扫。
  新进程首帧直接请求目标，要求未命中且首次上传网格，随后无笔底图验证笔画生效。
  另一个进程从原框出发。live RGBA16 先重复，再变更构图，最后切回，重复与切回应全等。
  TIFF16 单独以 full 输出原框和变更框，比较解码后的 RGB，避开文件元数据。
  每组都记录印相缓存命中和网格上传，要求网格尺寸稳定。
  `cold_stroke`、`hot_stroke` 只用于定位预览中的笔画。中心为相对无笔底图的最大通道码差
  加权质心，`far` 为距目标 (0.24, 0.29) 超过 0.20 的最大码差。
- 编辑对照独立沿用 `fd62bad3` 的 `linear_reject.py` 参数。两个进程的首帧与参数须一致。
  一组先提交交叉膝点，两组都设置 `exposure_baseline_ev=1`。开启自动曝光时，
  干净组应接受这个值但仍用测光结果，像素不变。拒绝后应有 `rollback=true`、
  `next_accepted=true`、`next_params_match=true` 且 `next_vs_clean.pixels=0`。
  未获接受时没有第二张可比较的帧，记作 `null`。

合成冒烟可用 [host_smoke.py](../../../engine/tests/host_smoke.py) 的
`write_dng_without_preview(path, 320, 240)` 在独立目录生成输入。
本脚本不覆盖桌面窗口、落盘编辑记录或超扫网格首帧。
