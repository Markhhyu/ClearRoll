# B1/B2 · Windows 桌面主体与局部光学笔画

## 结论与停批记录

**在主体层内修整笔画未通过。** 从 `eca58e3` 的产品代码构建。完整批第一幅在 R0 停止，送显缓冲笔迹远场最大差 467，冻结上限为 0。独立重开复跑在同一步再次停止，诊断版同时统计该步已生成的 TIFF16。蒙版按修整方向变化超过 1 码的点为 6868，峰值 255。修整确实生效，但影响超出局部范围。后续 R 撤销及完整批其余样本未测。下文给出可公开复现的合成网格反例。本轮不修改产品，不解锁 B5 或 7A。

| R0 相对 S0 的独立复跑 | 峰值 | 变化像素 | 质心距线段 | 远场最大差 |
| --- | ---: | ---: | ---: | ---: |
| 送显 RGB16 | 21336 | 282146 | 0.001116 | **467** |
| TIFF16 | 24208 | 1901466 | 0.001114 | **433** |

**主体和普通笔分在两层时通过。** 停批后另开独立组合批，按原判据仅去掉 R0 和随后的撤销。两横两竖，无盲样或替补。40 个进程，100 个暖态和 36 个独立冷开目标，逐步得到 136 个全质量送显帧和 136 份导出。遥测记录 38 次中间帧丢弃，最终提交无错误。每个表面各 48 对暖态回环、36 对暖冷同目标比较，最大差与不等通道数均为 0。实测编辑笔画层 EV，未拖动已有笔迹。只对普通层绘制使用真实 WebView 指针事件，未用物理鼠标。

| 组合批汇总 | 最小信号峰值 | 最少变化像素 | 笔迹最大质心距 | 笔迹远场最大差 | 最低翻转 IoU | 最低平移 IoU | 最高原位 IoU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 送显 RGB16 | 2235 | 32021 | 0.042953 | 0 | 0.916801 | 0.928165 | 0.351679 |
| TIFF16 | 2839 | 224998 | 0.042931 | 0 | 0.916775 | 0.928539 | 0.351158 |

信号统计包含 O−B、S−B、C−B、C−O、C−S 和编辑前后。笔迹统计仅含 O−B、C−S、编辑前后。IoU 使用 S−B 的非零支持集。组合批 44 次主体蒙版读回，二值覆盖率 9.55% 至 46.83%。每次暖态 S0 的宿主日志均已出现 ISNet 模型就绪及两次成功 CPU 推理记录，未见颜色回退。检查的是日志尾部计数，不能当作整个进程的推理总数。

本机默认启用 BiRefNet Lite，合成预演自动模式首个 S0 等待超时，无法确认后端。CPU 预演两次遇系统提交额度下的 Vulkan 内存分配失败。实拍前改用本机已有、按清单校验的 ISNet 1.0.0，隔离设置指定 CPU。未对 BiRefNet 或 DirectML 给出实拍结论。GNU 调试桌面链接有资源清单合并警告，实际桌面启动及原生宿主握手通过。

[逐步匿名统计](subject_observations.jsonl)只含组合批。运行 `subject_summary.py` 可核对步骤、缓存、推理、输出信号和回环统计，不能从汇总反推原始像素。现有 [研究 CI](../../../../.github/workflows/imaging-next.yml) 自动收集 [合成反例](test_subject_desktop.py) 和 [汇总复算与篡改测试](test_subject_summary.py)，不启动实拍、桌面或模型，网格探针另行手动执行。

## 判据与边界

只做单幅 PV2。沿用 [#352 抽样](RAW-COMPOSITION.md)，首层普通 ARW 按文件名大小写折叠、原名排序，每方向从零起点的 1/4、3/4 下取整处开始，按内容去重，横竖交替。解码后确认方向。没有历史指纹，无法证明跨批原片身份。仅主体差分面积或峰值不足按盲样记录，同向补样。其余硬判据失败即停，不能靠换图通过。

Windows Tauri 调试程序 + 同树 Release Vulkan 宿主。固定 50D、2393、种子 12403、放大机模糊 1，关闭自动曝光、颗粒、纸粒、光晕、眩光、扫描模糊和锐化、反差蒙版、片边、日期背及裁后重算。设 sRGB 预览偏好、1080 预览档，实际 Fit 输出随画布大小变化。T0 的裁框为 (0.10, 0.15, 0.60, 0.60)，T1 水平翻转，T2 取消翻转并将左上移至 (0.30, 0.25)，T3 还原 T0。读取保存的几何与送显几何。片边和日期背关闭时，源几何依 [桌面映射](../../../../desktop/src/shared/filmEdge.ts) 取恒等值，未独立抓包。

| 记号 | 路径 | 预期 |
| --- | --- | --- |
| B | 无层 | 不同构图底图两两平均绝对差 >64 码，暖构图变更仍命中印相 |
| O | 普通光学笔 +1.5 EV | 画框坐标 (0.22,0.28) 到 (0.26,0.30)，半径 0.08、羽化 0.35，笔心不跟随内容 |
| S | 主体光学层 −1 EV，羽化 0.35 | 随内容运动，实际分割且有非空覆盖和非零输出 |
| C | S 与 O 两层相加 | C−S 分离笔画，C−O 分离主体。普通笔作为独立层参与曝光 |
| R | 对 S 直接添加同一笔修整 | 笔心蒙版覆盖 ≥128 时减去，反之添加。与 S 比较，不等同于 C |

用现有测试桥和同一 WebView 的帧存储、遥测及 `maskPreview`。通过界面按钮添加普通层，向该测试实例唯一的 WebView 渲染子窗口定向发送 Win32 鼠标消息，要求可信按下、移动、抬起事件和读回路径，端点、线段容差 0.005。其余设参、组合、修整、历史和导出通过桥接。编辑前用 `beginGesture`，历史导航不调用它，以免推入新快照并清空重做。等待 `imageVersion`、绘制计数和渲染计数增加，最新事件为 `presented`、全质量稳定、非忙碌且无遥测错误。该事件表示画布提交，不证明物理屏幕扫描。[`displayDraw`](../../../../desktop/src/image/displayProfile.ts) 仅追踪显示配置对象变化，不能用作帧号。记录过期丢弃，拒绝把过期或中间帧当作最终帧。

- 比较实际送显缓冲和同目标未压缩 RGB TIFF16，检查条带、方向 1、sRGB ICC 和原生 60% 裁后尺寸。相同目标回环和独立冷开逐通道零差。不同目标不要求像素相等。
- 暖 B、O 分别走四个构图。清空、添加 S。完整批还做 R、撤销回 S。组合批只测独立的双层语义。C 在 T0 将笔画改为 +0.75 EV、撤销、重做、再撤销、清空、撤销清空、仅改名称触发重复，再走 T1–T3。移除普通层后复核 S 和 T1–T3。冷开计划逐目标重建 B、O、C 的 T0、T1、T2，复用实际笔迹，每进程只开一次副本，清空应用缓存不代表清空驱动或系统页缓存。
- 逐像素最大通道绝对差作为权重，16 位峰值 ≥256、变化 ≥64 像素。按宽度归一化、校正纵横比的差分质心距笔迹 ≤0.08，距线段大于 0.08 + max(0.04, 6/短边) 处最大差为 0。S−B 非零面积占比 2%–85%，翻转对齐 IoU ≥0.85，原质心水平偏心 ≥0.05 时镜像误差 ≤0.06 且位移 ≥0.08。平移按左 1/3、上 1/6 四舍五入，在重叠区域 IoU ≥0.80 且高于原位。S、C 的实测覆盖须非空、非满且二值左右不对称比例 >0.001，用于排除对称椭圆回退。不能据此判断语义分割精度。
- 独占索引只启用 ISNet，要求 `subject segmenter` 和成功的 `subject provider`，拒绝颜色回退、冷开预测缓存命中。O、C 构图切换须重印，C 重复须命中且无新增推理。桌面 `reprinted` 对应宿主 `print_cached`。桌面不透传网格上传和光栅化明细，仅合成反例覆盖这些字段。未验证物理显示、独立打样、其他设备、其他模型的实拍、B5 或 7A。

## 复算与判别边界

独立评审按匿名记录复算上表，并发现检查器会漏掉部分编辑步骤的伪命中和非主体步骤的伪推理。采集器和复算器已补查每一步，新增同时篡改前后两份记录的反例。原组合批用相同统计记录复核，未重采或更改阈值。暖态仅 B1、B2、B3 和重复操作命中。首次加主体前及独立冷开 B、O 不应出现主体推理。清空组合后日志仍含前一步的历史推理，只要求计数不增加。桌面检查最终提交事件的印相标志，未单独证明被丢弃的渐进请求的缓存状态。

组合笔画信号、定位与远场检查可以拒绝笔画完全消失、镜像或错位。主体与笔迹部分重叠时，仍可能遗漏笔画被局部裁去的情形。未逐像素证明叠加公式，未单独冷开纯主体 S，未证明重复时宿主光栅化次数为零。

## 局部修整的最小反例

下列探针直接调用本次宿主对象中的 [rasterize_print_exposure_grid](../../../host/local_adjust.cpp)。合成一张只有垂直边界的距离场，把笔画放在左侧，检查右半幅 EV 网格。这是定位用的 CPU 合成反例，不计作模型或实拍验收。

```powershell
$p = 'engine/tests/imaging_next/baseline'
$o = "$b/engine/host/CMakeFiles/spk_host_optical_dodge_burn.dir"
g++ -std=gnu++20 -O3 -DNDEBUG -static -Iengine/host -Iengine/include -Iengine/src -Iengine/src/core -Iengine/third_party/onnxruntime/include `
  "$p/subject_refinement.cpp" "$o/local_adjust.cpp.obj" "$o/subject_mask.cpp.obj" "$o/segmentation_model.cpp.obj" `
  "$o/optical_dodge_burn.cpp.obj" "$o/__/src/core/json.cpp.obj" "$b/engine/host/libspk_host_ai.a" -o "$out/refinement.exe"
if ($LASTEXITCODE) { throw 'grid probe' }
& "$out/refinement.exe"
```

| 网格 | 独立笔画远场最大差 | 主体修整远场最大差 | 远场变化点 | 近场峰值 |
| --- | ---: | ---: | ---: | ---: |
| 768 × 512 | 0 | 0 | 0 | 1 |
| 1536 × 1024 | 0 | 0.0000513792 | 184320 | 1 |

本次退出 2，表示远场零差失败。退出 1 表示探针前提不成立。未修整主体直接采样距离场，加入修整后 [build_refined_subject_mask](../../../host/local_adjust.cpp) 先将整层采样到最长边 1024 的平面，再通过 `shape_weight` 回采。探针证明只用 CPU 光栅化就能触发远场变化，不能据此断言实拍的所有差异都来自此处，也未判断人眼可见性。保留原门槛，暂停依赖主体修整远场不变的结论。

## 复跑

仅在独占的 Windows x64 本机、获得同样素材授权后执行。需要 GPU、WebView2、空闲的回环端口 5173、已缓存的 npm 和 Cargo 依赖。按 [B0](../../../tools/imaging_next/README.md) 在全新仓外目录完成本树 Release 构建、清单与受控 CTest。使用它的 `$out`、`$b`、`$lock` 和研究工具链解释器 `$py`。在仓库根目录另开一次性 PowerShell。每一步先核对退出状态。不要在共享屏幕、录屏或 CI 中打开私人图片。

`$model` 为已有 ISNet 1.0.0 的版本目录，含 manifest.json 和 files。仅接受与[仓库兼容清单](../../../../desktop/src-tauri/src/packs/isnet-v1.fixture.json)及四份文件摘要完全相符的本地副本。测试实例独立启用 CPU，不改变用户安装。指针文件 `$pointer` 仅含已授权本地目录绝对路径，UTF-8，仓外保存。原目录、临时目录及仓库必须分离。

```powershell
$p = 'engine/tests/imaging_next/baseline'
& $py -B -m pytest -q -p no:cacheprovider "$p/test_subject_desktop.py" "$p/test_subject_summary.py" "$p/test_raw_composition.py" --basetemp "$out/pytest-new"
& $py -B "$p/subject_summary.py"
npm --prefix desktop ci --offline --ignore-scripts --no-audit --no-fund
$env:CARGO_TARGET_DIR = "$out/cargo"
$env:CARGO_PROFILE_DEV_DEBUG = '0'
cargo build --offline --locked --manifest-path desktop/src-tauri/Cargo.toml --bin clearroll
New-Item -ItemType Directory "$out/stage","$out/private","$out/paired" | Out-Null
Copy-Item "$b/engine/host/clearroll-host.exe" "$out/stage/"
Copy-Item "$b/engine/resources" "$out/stage/engine" -Recurse
$opts = @('--model',$model,'--build',$b,'--manifest',$lock,'--host',"$out/stage",
          '--exe',"$out/cargo/debug/clearroll.exe",'--root-file',$pointer)
& $py -B "$p/subject_desktop.py" @opts --scratch "$out/private" > "$out/refinement.jsonl"
# 单独复测两个独立光学层
& $py -B "$p/subject_desktop.py" @opts --scratch "$out/paired" --paired > "$out/paired.jsonl"
```

每批退出 0 且末行 `completed` 为 `[2,2]` 才完整。读到 `stop` 或退出 2 即失败。只有 `start` 没有 `step` 的操作不算通过。渲染等待上限 120 秒，冷开进程上限 180 秒。采集使用每幅只读副本，每进程独立模型索引、应用数据、缓存、WebView2、Storage 和导出，Win64 Job 回收子进程。只在进程间经回环交换测试数据，禁用启动更新检查，外部 Web 请求指向不可用的本机代理。结束须核实原目录未改、测试进程退出、私有目录为空，意外退出时单独核对后清理。不要提交原始输出或指纹。加 `--synthetic` 在另一个全新目录用合成 PNG 排查桌面采集器，保留调试文件供本地检查，该分支不作实拍判定。

两分钟复核可以先跑 [CPU 反例](test_subject_desktop.py) 和上面的网格探针。实机复核首个目标时，等首帧完整显示，按 T0 构图，启用主体层，再按 O 笔迹修整主体，检查两次 `presented` 的画布缓冲和同目标 TIFF16。预期信号应局限在笔迹附近。本次观察到远场差异，整批需要更长时间。
