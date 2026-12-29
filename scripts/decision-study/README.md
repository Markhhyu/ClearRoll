# 六项实测的复核入口

[判据](CRITERIA.md) · [证据、结果与取舍](../../docs/imaging-next/DECISION-STUDY.md) · [交付中断](recovery/README.md) · [组图与手调](group/README.md) · [笔画和状态](proof/README.md)

## 运行边界

这是一套本地研究工具。只在允许使用的副本和外部新目录运行，不接触工作中的项目。实拍阶段不在 CI 执行。仅带走匿名数值。脚本退出成功表示采集或对照完成，产品可能出现错误，须查看对应统计。失败批不拼接，不以改样本通过验收。

Windows 上使用 Node 26、产品 desktop 已安装依赖、Chrome、Python 3.11 或更高版本，需 numpy、tifffile、Pillow、psutil。先关闭其他桌面和宿主。在研究仓库根目录逐条用设备互斥工具运行以下命令。选定产品检出 f98c4c0e，安装版 4.1.0。传入的路径均使用绝对路径。

- `$product` 为产品仓库根目录，`$install` 为安装根目录，`$exe` 为其 clearroll.exe。
- `$lab` 是专用的仓库外私有目录，`$raw` 是其下已隔离的六份只读用途副本 A.arw 至 F.arw 所在目录，`$a`、`$b` 指向前两份副本。每个子命令都需独立新目录，只有试片核对复用先前生成的六张 JPG。
- 只有解包实验需要额外的 [J641 构建说明](https://github.com/Markhhyu/ClearRoll/blob/fd62bad322865588d1dca42601a8b9dc08ee21e4/scripts/desktop-compare/README.md)。`$study` 为该实验宿主，`$resources` 是匹配的 engine 资源目录，`$dng` 为另一个目录中的 6000×4000 无压缩合成 DNG。只使用完整并行选项。没有该宿主就跳过此项，不将产品回退当作命中。

```powershell
node scripts/decision-study/recovery/run.mjs $product "$lab/recovery"
python -B scripts/decision-study/desktop.py delivery --desktop "$product/desktop" --photo $b --exe $exe --out "$lab/delivery"

python -B scripts/decision-study/real.py trials --install $install --raw $raw --out "$lab/trials"
node scripts/decision-study/group/verify.mjs --desktop "$product/desktop" --assets "$lab/trials" --out "$lab/trials"

python -B scripts/decision-study/proof/probe.py --host "$install/clearroll-host.exe" --resources "$install/host/engine" --source $a --out "$lab/proof"

python -B scripts/decision-study/desktop.py exposure --desktop "$product/desktop" --photo $b --exe $exe --out "$lab/exposure"
python -B scripts/decision-study/verify.py "$lab/exposure/report"

python -B scripts/decision-study/real.py decode --study $study --resources $resources --raw $raw --dng $dng --out "$lab/decode"
python -B scripts/decision-study/cancel.py --study $study --resources $resources --raw $raw --out "$lab/cancel"
```

## 判读与清理

- [桌面驱动](desktop.py)在临时目录组装产品 live-verify.mjs 与本目录的两个 .mjs.in 片段。替换位置依赖该提交，换版须重新核验。只在专用环境启动程序、临时测试桥和浏览器配置。交付测试会在程序关闭后用本轮另一个成片替换本轮第一张输出，检查路径、硬链接和原登记，绝对不要改为已有项目。查看 report/result.json 中替换前后状态、时间、配方关联和过滤列表行数。生产环境应能发现冲突。
- [曝光复核](verify.py)要求 13 个 TIFF16，检查尺寸、ICC、曝光方向、3 次归零和一次换片返回。保存时采用桌面导出接口。自动对比 RGB 像素，不比文件时间、元数据或预览与导出的绝对码值。
- [解包](real.py)只在输出目录派生尾块损坏副本，异常退出检查残留。summary.json 中各图各模式的 matches 顺序为 live、full、原尺寸 TIFF 的解码像素和 ICC。参照是同图首个模式，首行自比不计数。命中须另查 marks。损坏对照需整批正常结束并检查最后两行。取消实验用独立宿主，发送两次 open 后等待约 30 ms，按进度号先撤排队项再撤在途项，打印回执和两条请求结束的耗时。若没有同时命中两种状态则该次无效。
- 输出含原片副本、衍生图、截屏、参数、日志及浏览器临时数据。发生超时或异常时先确认本批进程已退出。对照副本清单核实原片未变，保留脱敏数据后按归属清理本批私有目录。不要提交原始报告或媒体。
