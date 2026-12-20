# 6.5E · 一帧在桌面端复制了几次

研究基线为 [#340](https://github.com/Markhhyu/ClearRoll/pull/340) 的 `18ea65d`。范围限 [独立工具](../../scripts/frame-study/)、仓外覆盖和合成 CI。产品默认、成像、UI、协议和宿主生命周期保持原样。[6.5B 的同宿主二开](RAW-REOPEN.md)继续停批。7A 暂停，B4、B5 不签收。

## 默认请求与容量

[设置](../../desktop/src/state/settings.ts)的预览长边初值为 2560。[适屏](../../desktop/src/state/displayRecipe.ts)取预览和画布长边的较大值，受纹理上限约束，原生尺寸够小时以 0 表示原尺寸。full 适屏且宿主声明支持时选 RGBA16。live、软打样和放大到高于预览档的细节视图可选 RGBA8。[调度](../../desktop/src/state/sessionRuntime.ts)仅在 full 有显示键时请求保留。有些操作另走线性视口，不把此表外推到所有表面。

| 帧预算 | 字节 | Windows 单槽 | Linux 单槽 | 按大小可写显示缓存 |
| --- | ---: | --- | --- | --- |
| 2560 × 1707 RGBA16 | 34,959,360 | 可 | 可 | 可 |
| 3840 × 2560 RGBA16 | 78,643,200 | 可 | 超限 | 超限 |
| 3840 × 2560 RGBA8 | 39,321,600 | 可 | 可 | 可 |

1. [前台宿主](../../desktop/src-tauri/src/host.rs)尝试创建[三槽环](../../desktop/src-tauri/src/shm_ring.rs)，映射为 64 B 头加 3 × 144 MiB（Windows）或 3 × 40 MiB（Linux）。quiet、模拟或创建失败不能假定有环。映射容量不等于驻留内存。
2. [宿主](../../engine/host/main.cpp)在没有本地层或走 GPU 本地层时可提供写入目标。[GPU 读回](../../engine/src/pipeline/view_process.cpp)申请四字节对齐的空间。直接预留要求载荷至少 64 KiB、容量足够且有空槽。未预写时，[RPC](../../engine/host/rpc_transport.cpp)还会尝试复制到共享槽，失败才随 stdout 发像素。单看 Rust 的 SHM 标志无法区分直接写与二次尝试。
3. [桌面桥](../../desktop/src-tauri/src/lib.rs)对成功的至少 256 KiB 载荷发帧号，WebView 通过 [spkframe](../../desktop/src/host/frameReply.ts)取一次。小帧随 IPC 返回。[原版](../../desktop/src-tauri/src/frame_transport.rs)把共享槽复制为 WebView 需要的 Vec，再为符合保留条件的帧克隆一份。管道收到的 Owned 可直接移动，若保留也要克隆。pending 限 24 帧、512 MiB、30 秒，已服务缓存引用限两份、15 秒。live、proof、preview_image、mask_preview、明确关闭保留以及超过 64 MiB 的帧不享受此引用。不能把 WebView、GPU 与系统内部复制算作已消除。
4. [显示缓存](../../desktop/src/state/displayCache.ts)默认 RAM 128 MiB，单图 64 MiB。大图写盘延后 120 ms，排队只留最新项。先试帧号写入，未命中可重发。清空时换代，旧读不能回填。[原生键](../../desktop/src-tauri/src/frame_cache.rs)含 schema、规范路径和文件修订、类别、配置、引擎及资源指纹。配置还区分解码、几何、色域、格式、档位、长边、材料和编辑。嵌入相机预览用固定标识。引擎指纹进程内记忆，不能推断运行中替换资源会即时失效。落盘校验长度、图像元数据与 SHA-256。显示图不能代替解码、取样或导出。
5. [胶片条](../../desktop/src/state/thumbs.ts)已按需请求长边 320 的二进制 RGBA，再经 [Blob URL](../../desktop/src/image/thumbnail.ts)显示。320 × 213 RGBA8 有 272,640 B，刚过 256 KiB，宽幅裁切则可能低于阈值。应分别评估小图请求数、转码和废弃率。大帧已有按 ID 获取机制，进一步按需取图需处理过期、释放和交互时序。本轮未改缩略图、请求调度或默认精度。

## 验收边界

冻结前用独立合成夹具验证正常结果与十个错误变体。候选必须在真实槽上验证 WebView 字节独立、保留时仍租用、缓存读取直接借用、释放后可立即复用。覆盖错尺寸、同长度不同格式、异色域、旧帧号、槽再用、超时、切换、清空和压力。WebView 取帧和缓存引用均只消费一次。不能因缩短取帧而允许串图、阻塞写入者或改变像素。

[计时边界](ROUND-05.md)沿用调度至画布提交。要求同一 trace、同一选图、唯一 full、presented、尺寸格式和像素一致。客户端含宿主与等待，不能用客户端减引擎指认复制耗时。整体取每帧 schedule_ms + requestMs + present_ms，requestMs 已取整。Rust take 单独计时，磁盘写入与读回不相加。仅做描述统计，不据此宣称 L2 达标或真实屏幕显示延迟下降。

## 原型与复核

[候选](../../scripts/frame-study/candidate.rs)在 WebView 取帧时只把共享槽物化一次。缓存写入通过守卫直接借用原始槽，直到 store 返回。保留队列限一份，待取、保留、正在复制和外借的物理租约在一次插入处理后合计至多两槽。压力下先舍弃已保留引用，再物化旧 pending，仍不足时物化新帧。消费者拿走的守卫不能强收。过期在后续调用时清理，没有额外定时器，调用停滞时仍可能持槽。空闲槽保证只针对本实例管理的稳定态，不涵盖宿主同时写入或已发布未交付的槽。

[接线](../../scripts/frame-study/binding.rs)把原有 view trace 作为请求键，在派发前取前台宿主代次和视图 generation。只在桌面内部参数副本中记录代次，不发给宿主。收到结果时，核对请求和返回的 generation、trace，从原载荷独立记录槽、长度、图像描述与帧号。消费时用当前环、当前视图代次、调用方 trace、尺寸、格式和色域复核。该机制不认证前端提供的磁盘键。只读单进程单图测试未触发真实宿主重启，换代、并发和清空用合成测试覆盖。超过 256 B 或空的原型键被拒绝。精确删除一代只清除已有项，推进代次才拒绝随后迟到的旧代。

只有可识别的 full 视图借用 SHM，非视图辅助图仍按原版保留复制，避免无关变动。视图身份缺失、Owned 或自行物化后不复用，前端仍能取走显示字节，缓存未命中可重发。接线在缓存清空、观察到宿主换代时清理登记，已借出的守卫仍由消费者释放。记录中的 insert retain 只是原保留策略意向，是否成功看同一 ID 的 store 和缓存读回。辅助图仍沿用原版按 ID 消费的信任边界。压力下物化旧 pending 或新来帧仍可能在互斥锁内复制，Windows 最多一个槽大小，未验证并发尾延迟。

### 两分钟内的合成复核

从仓库根目录运行，使用已有的 Python、Rust 和 C++20 编译器。Windows PowerShell 示例用全新目录。Linux 换成相应临时路径和可执行文件名，见[两平台研究 CI](../../.github/workflows/imaging-frames.yml)。

```powershell
$out = New-Item -ItemType Directory (Join-Path $env:TEMP ([guid]::NewGuid()))
rustc --edition=2021 --test scripts/frame-study/candidate_tests.rs -o "$out/check.exe"
& "$out/check.exe" --test-threads=1
cargo test --locked --manifest-path scripts/frame-study/check/Cargo.toml --target-dir "$out/check" -- --test-threads=1
g++ -std=c++20 -O2 -Iengine/host -Iengine/src/core scripts/frame-study/writer.cpp engine/host/shm_ring.cpp engine/host/rpc_transport.cpp engine/src/core/json.cpp -o "$out/writer.exe"
python -B scripts/frame-study/wire.py "$out/writer.exe" --timing
python -B scripts/frame-study/test_pairs.py
```

[传输测试](../../scripts/frame-study/wire.py)把原宿主的 C++ RPC 和槽写入器编进轻量进程，接收端是 Python 创建的真实系统映射和管道，头与忙状态为注入。校验 64 KiB 前后、槽上限及多一字节、指定两种帧、三槽占用，检查每个字节和槽状态。没有胶片渲染或真实桌面。Rust 套件另用桌面原版映射和租约模块。

### Windows 真机复跑

先按[验证清单](../VERIFY-CHECKLIST.md)构建该基线的独立 Windows Vulkan 宿主，令 `$hostDir` 含 `clearroll-host.exe`，同目录 `engine` 为构建生成的 `engine/resources` 完整副本。确保目录独享，测试期间不同时编译或运行其他重负载。脚本默认只生成合成 PNG。每个桌面运行目录必须不存在。

```powershell
npm --prefix desktop ci --no-audit --no-fund
npm --prefix desktop run build:web
python -B scripts/frame-study/stage.py "$out/A"
python -B scripts/frame-study/stage.py "$out/B" --candidate
$env:CARGO_TARGET_DIR = "$out/target"
$env:CARGO_PROFILE_DEV_DEBUG = "0"
foreach ($arm in 'A','B') {
    cargo build --locked --manifest-path "$out/$arm/desktop/src-tauri/Cargo.toml" --features tauri/custom-protocol --bin clearroll
    if ($LASTEXITCODE) { throw "build failed" }
    Copy-Item "$out/target/debug/clearroll.exe" "$out/$arm"
    if (Test-Path "$out/target/debug/WebView2Loader.dll") {
        Copy-Item "$out/target/debug/WebView2Loader.dll" "$out/$arm"
    }
}
python -B scripts/frame-study/fixture.py "$out/input"
foreach ($arm in 'A','B') {
    node scripts/frame-study/observe.mjs "$out/$arm/clearroll.exe" $hostDir "$out/pilot-$arm" "$out/input/frame.png"
    if ($LASTEXITCODE) { throw "pilot failed" }
}
python -B scripts/frame-study/compare.py "$out/A/clearroll.exe" "$out/B/clearroll.exe" $hostDir "$out/paired"
```

[仓外生成器](../../scripts/frame-study/stage.py)使用当前检出的源文件及同一份构建的前端，A 和 B 都有相同的单次打开保护和 stderr 计时点。[自动化](../../scripts/frame-study/observe.mjs)通过隔离 WebView2 测试桥和宿主，记录前台 trace 与 WebView 收到的像素 SHA-256，比较 .spfc 内容与两次真实 frame_cache_read。两次读均在刚写完后，不能代表物理冷盘。读取不同配置、类别等五个变体应未命中，重复消费同一帧号应失败。变体是对原生键函数的受控输入，不声称这些字段都会由 UI 原样发出。复核时可只跑两臂预热，确认 full 的 take、store、摘要和提交状态。整批需另留时间，原始记录保存在各自隔离目录。

## 第一版的反例与修订

`e020e4e` 的独立交叉评审复跑预登记夹具并发现八项问题。第一次预跑缺少 WebView2Loader.dll，补齐后固定等 1.8 秒仍早于一次写盘。两次都只用了合成图，均不计入样本。改成等指定帧号回执才开始配对。

- F01。首版对非目标辅助帧也关闭保留。真实桌面预跑中原版帧 1 和 4 有 store，候选没有。首版完整原始批的默认档 4 对总等待 P50 为 962.95 → 1995.80 ms，3840 档 2 对为 1243.85 → 3698.15 ms。数据说明比较被干扰，不能把差异归因于租约。修订版恢复辅助帧保留，两臂新增重发标记。
- F02、F03。改为在插入时独立登记身份，不再从被测队列回读期望值。接入真实宿主代次、清空与换代，失败可交还载荷。补[适配器测试](../../scripts/frame-study/check/adapter.rs)。
- F04、F05、D02。物化后清掉旧槽号，限制键长度，新增单调视图代次和旧结果拒绝。F07 的锁内物化保留为风险。
- F06、F08。比较器拒绝引擎时间长于客户端、写入路线不匹配或缓存重发。CI 统一解释器，三槽加入两槽忙反例，用非均匀字节重测。

## 修订版实测 · 2026-12-18 北京时间

**不建议切换。** 借用一个槽可以省掉一次保留复制。默认档合成测试的 Rust 取帧配对中位差为 −4.69 ms，但调度至画布提交为 +5.40 ms。候选单次写盘可占住槽超过一秒。真实输入的一对总等待增加 526.9 ms。两类结果不合并，不能据此估计实际平均退步，也无法用某一段解释全部等待。

Windows x64、独显、Vulkan、WebGPU、Display P3。MinGW GCC 16.2 Release 宿主、LTO 关闭，版本 0.1.0。桌面前端 Vite 构建，Rust 1.100.1 dev、无调试信息、嵌入前端，非发行性能。两臂同一宿主与资源，资源目录为本次构建生成。WebView2Loader.dll 随程序放置。MinGW 链接提示多份清单，测试程序均实际启动并正常退出。合成批开始时 GPU 利用率 8%，只是瞬时快照。未测共享显存、Linux 图形桌面、WebGL2、长期压力、物理显存峰值或实际屏幕亮起时间。

| 文件 | SHA-256 |
| --- | --- |
| 宿主 | `7dbdb38f413331b21fd010ee3b5657bd2109ac15c972a0a1f53fa8d65d40b2c7` |
| 原版加观测 A | `90a9fe4951443c3d84ff07ea8048d4ac056041caf6dc9138a125aa370e65ab22` |
| 候选加观测 B | `d166d49965528879f5873a1555b0b289514fd81a9f51571e952a2f437f069940` |

### 合成图经真实桌面

00:01:23 至 00:03:32。每臂先做一次不计入的预跑，之后一个新进程、一个新配置目录只开一次图。4320 × 2880 合成 PNG。默认 4 对 AB、BA、AB、BA，3840 档 2 对 AB、BA。应用与显示缓存冷启动，驱动、文件系统和系统缓存未清。各组两臂帧流量、写入尺寸集合、像素摘要一致，无重发。默认适屏实收 2560 × 1707 RGBA16，共 34,959,360 B。每个进程按键读回两次，5 个变体均未命中，旧引用不能重用。3840 档实收 3840 × 2560 RGBA16，78,643,200 B。两个尺寸均走 Windows 共享槽，仅前者保留目标帧，超限没有写盘。每列依次为 P50 / P95 / 样本方差，单位 ms / ms / ms²。P50 用中位数，P95 用最近秩，在此样本量下等于最大值。第三列差值先逐对相减，分位数不相加。

| 档位与环节 | A | B | 配对 B−A |
| --- | ---: | ---: | ---: |
| 默认 · Rust 取帧 | 13.066 / 13.856 / 0.241 | 8.398 / 8.553 / 0.021 | -4.686 / -4.326 / 0.231 |
| 默认 · 引擎 | 291.471 / 322.752 / 254.165 | 315.478 / 318.879 / 176.579 | 24.007 / 29.017 / 851.802 |
| 默认 · 客户端 | 507.650 / 545.900 / 389.607 | 528.250 / 533.600 / 217.687 | 21.800 / 26.800 / 1180.267 |
| 默认 · 外层请求 | 508.000 / 546.000 / 391.000 | 528.500 / 534.000 / 223.333 | 22.000 / 27.000 / 1195.000 |
| 默认 · 调度 | 426.950 / 440.300 / 49.663 | 415.950 / 428.400 / 42.209 | -10.800 / 1.000 / 103.433 |
| 默认 · 接收到提交 | 12.300 / 12.300 / 0.090 | 12.150 / 12.600 / 0.122 | 0.050 / 0.300 / 0.063 |
| 默认 · 调度至提交 | 953.850 / 984.800 / 382.489 | 956.900 / 974.200 / 374.733 | 5.400 / 28.100 / 1428.976 |
| 默认 · 写缓存 | 565.371 / 654.798 / 7365.105 | 564.492 / 1408.137 / 198799.678 | 2.218 / 892.589 / 236915.028 |
| 默认 · 命中 1 | 3445.100 / 4073.600 / 114532.067 | 3376.800 / 3694.100 / 43618.683 | -180.050 / 359.100 / 169702.489 |
| 默认 · 命中 2 | 3470.750 / 3849.500 / 61629.729 | 3458.050 / 3514.500 / 5859.209 | 6.050 / 217.700 / 96822.497 |
| 3840 · Rust 取帧 | 18.661 / 18.682 / 0.001 | 18.945 / 19.096 / 0.046 | 0.284 / 0.457 / 0.060 |
| 3840 · 引擎 | 314.809 / 321.026 / 77.318 | 307.838 / 310.488 / 14.039 | -6.970 / -3.402 / 25.465 |
| 3840 · 客户端 | 833.350 / 852.100 / 703.125 | 828.550 / 843.900 / 471.245 | -4.800 / 29.300 / 2325.620 |
| 3840 · 外层请求 | 833.500 / 852.000 / 684.500 | 828.500 / 844.000 / 480.500 | -5.000 / 29.000 / 2312.000 |
| 3840 · 调度 | 404.650 / 404.800 / 0.045 | 406.650 / 408.400 / 6.125 | 2.000 / 3.600 / 5.120 |
| 3840 · 接收到提交 | 24.050 / 24.100 / 0.005 | 24.450 / 24.500 / 0.005 | 0.400 / 0.400 / 0.000 |
| 3840 · 调度至提交 | 1262.200 / 1280.900 / 699.380 | 1259.600 / 1273.300 / 375.380 | -2.600 / 29.800 / 2099.520 |

### 一张匿名实拍经真实桌面

00:03:41 至 00:04:12。只读匿名副本，同图默认适屏，AB 两个独立进程各打开一次。各一次 full 提交，2560 × 1708 RGBA16，共 34,979,840 B，均走 SHM。WebView、落盘、各自两次按键读回的像素 SHA-256 一致。目标 B 的引用来自租约。每臂 5 项失效验证通过。只有一对，未估计方差或尾部分布。未做实拍换图、同宿主重开或真实重启。

| 环节（ms） | A | B |
| --- | ---: | ---: |
| Rust 取帧 | 18.60 | 22.86 |
| 引擎 / 客户端 | 931.96 / 1291.1 | 867.48 / 1816.6 |
| 调度 / 外层请求 / 接收到提交 | 7.4 / 1291 / 11.8 | 8.2 / 1817 / 11.9 |
| 调度至提交 | 1310.2 | 1837.1 |
| 写缓存 | 2115.84 | 2513.28 |
| 命中 1 / 2 | 4085.6 / 3407.5 | 4025.0 / 3891.7 |

### 槽忙与管道回退

Windows 上独立合成进程，已使用过的映射，非均匀字节，34,959,360 B。8 对空闲与三槽忙，顺序交错配平。写入段包含生成字节与刷新管道，整体另含启动、接收和 Python 物化，像素核对在计时外。两槽忙可使用余下一槽。三槽忙、槽上限多一个字节和 65535 B 均走管道，65536 B 和单槽上限可直接写。沿用上表的 P50 / P95 / 方差记法。

| 环节 | 空闲 | 全忙 | 配对全忙减空闲 |
| --- | ---: | ---: | ---: |
| 写入 | 11.54 / 11.66 / 0.04 | 43.93 / 44.62 / 0.34 | 32.47 / 33.18 / 0.29 |
| 整体 | 27.87 / 69.97 / 224.25 | 58.40 / 61.89 / 3.35 | 30.81 / 35.93 / 237.52 |

这些差异包括分配和操作系统管道开销，不能推断同一帧在生产 UI 中回退的代价。未在实拍中强制制造槽忙。
