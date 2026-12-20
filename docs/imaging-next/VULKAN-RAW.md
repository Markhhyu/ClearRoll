# 从 Vulkan 1.4 探针到 RAW 换片实测

**本机没有证实推送描述符加速。** 2026-12-17 在 Windows x64 的 RTX 4070 Laptop GPU 上用真实 RAW 对照。修订版在换片时用 800 次核心推送取代传统路径的分配、更新和绑定各 800 次。按图等权，完整画面返回耗时变化为 **−1.51 ms（−0.38%）**，八组中五组变快，零组改善超过 5%。P95 反而增加 30.63 ms。建议保留现有产品路径。

修订版完成 8 组、16 对 Vulkan 1.4 换片和 8 次额外的 Vulkan 1.2 对照。40 个独立进程无跳过、无失败，160 幅视图和 40 份全幅导出的像素对照通过。以下各表只统计修订版，首批诊断另列。

## 实测结果

下表时间单位为毫秒。正号表示 B 更慢。各臂独立分位数用来描述等待时间。配对差先在同一对象、同一对上相减，不能用两列 P50 相减替代。

| 终点 | A P50 / P95 | B P50 / P95 | 等权差 | 相对差 | 整组重采样 95% 区间 |
| --- | ---: | ---: | ---: | ---: | ---: |
| **换片后完整返回** | 394.35 / 429.56 | 392.02 / 460.19 | −1.51 | −0.38% | −3.54% 至 +6.07% |
| 同一请求宿主内 `render` | 392.30 / 427.97 | 390.45 / 454.87 | −1.25 | −0.32% | −3.53% 至 +5.65% |
| 恢复后全幅 TIFF16 返回 | 567.88 / 775.82 | 505.52 / 674.27 | −70.92 | −11.37% | −17.13% 至 +13.36% |

| 配对相对差 | AB 中位 | BA 中位 | 16 对 P95 | 最差图组 |
| --- | ---: | ---: | ---: | ---: |
| 换片后完整返回 | −0.35% | −0.33% | +17.67% | +9.13% |
| 宿主内 `render` | −0.39% | −0.17% | +16.85% | +8.88% |
| 全幅 TIFF16 返回 | +5.36% | −23.55% | +80.65% | +37.45% |

换片的两种顺序相差 0.01 个百分点。全幅导出的两种顺序方向相反，相差 28.91 个百分点。40 次导出都在恢复后执行，均确认命中印相缓存。导出包含编码和写盘，不能把变化归因于描述符，也不能外推到冷启动导出。

### 其他观测量

| 阶段 | A P50 / P95（ms） | B P50 / P95（ms） |
| --- | ---: | ---: |
| RAW 打开 | 1265.13 / 1317.47 | 1261.10 / 1303.82 |
| 50D 首次预热 | 866.92 / 950.16 | 868.38 / 1026.86 |
| 同片印相缓存命中 | 19.14 / 20.64 | 18.90 / 21.96 |
| 设参为 250D | 66.63 / 76.67 | 66.89 / 85.99 |
| 恢复 50D 后返回 | 482.59 / 586.84 | 492.61 / 662.53 |
| 换片请求的胶片阶段 | 315.00 / 338.66 | 313.41 / 345.87 |
| 放相 | 56.94 / 72.48 | 58.28 / 110.12 |
| 视图 | 1.02 / 12.96 | 1.11 / 7.57 |
| 打包 | 15.27 / 15.67 | 15.17 / 16.08 |
| 回读 | 2.43 / 4.29 | 2.48 / 8.09 |
| 全幅导出编码写盘 | 268.15 / 548.96 | 246.22 / 417.88 |

打开、预热、缓存、设参和恢复按请求至完整返回计时。胶片到回读五项来自换片请求的 `trace_stages_ms`，编码写盘取导出回复的 `timings_ms.encode_write`。各段包含主机调用与同步等待，不等同于 GPU 时间戳。没有把各段分位数相加，也没有将剩余时间拆算为排队、复制或桥接。

| 整个进程的资源 | A 中位 / 最大 | B 中位 / 最大 |
| --- | ---: | ---: |
| 用户态与内核态 CPU 时间（ms） | 2820.31 / 3187.50 | 2804.69 / 3281.25 |
| 工作集峰值（MiB） | 601.33 / 601.92 | 601.57 / 601.85 |
| 引擎报告的设备堆分配峰值（MiB） | 3351.25 / 3351.25 | 3351.25 / 3351.25 |

CPU 时间从创建到退出，后两项由导出后的 `memory_report` 读取。设备堆分配量不代表整机显存用量。测量窗口为北京时间 14:40:19 至 14:43:55。主控串行独占本任务的重负载，未关停其他应用。40 次启动前的 GPU 忙碌率为 1% 至 20%（中位 1%），温度 56 至 62 °C，可用显存 4221 至 4765 MiB。测量期间未并行构建或运行本任务的其他 GPU 测试。

### 路径与验证证据

同一宿主，Vulkan-Headers 1.4.371、GCC 16.2、C++20、Release、SSE4.2、关闭 LTO 和浮点收缩，Python 3.15.3。加载器 1.4.341，物理设备 1.4.351，核心入口可用，`pushDescriptor=1`，`maxPushDescriptors=32`，本次用到的最宽布局为 9。A、C 不启用推送，B 仅额外启用此特性。下表累计到导出完成，整程含启动探针。换片与导出单独按前后快照相减。

| 路径 | 进程 | 池 / 重置 | 布局 / 推送布局 | 分配 / 更新 / 绑定 | 核心推送 | 派发 / 提交 | 换片派发 / 提交 | 导出派发 / 提交 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 16 | 16 / 4368 | 544 / 0 | 6528 / 6528 / 6528 | 0 | 6528 / 4416 | 800 / 288 | 64 / 80 |
| B | 16 | 0 / 0 | 544 / 544 | 0 / 0 / 0 | 6528 | 6528 / 4416 | 800 / 288 | 64 / 80 |
| C | 8 | 8 / 2184 | 272 / 0 | 3264 / 3264 / 3264 | 0 | 3264 / 2208 | 400 / 144 | 32 / 40 |

首版合成预检拒绝了误启用推送特性的 A，上限也曾被写成布尔值。修订后确认三臂模式、上限、真实调用、错误臂拒绝及缓存清理，再开始实拍。外部 797 份文件按 Git 对象核对，处理 CRLF 和 LFS 后仅预期的 Vulkan 覆盖不同。普通模式 CTest 107/107 通过，无跳过。以下 SHA-256 供复核本次构建，重新构建的二进制可能受路径和时间戳影响。

| 对象 | SHA-256 |
| --- | --- |
| 外部覆盖源码 | `85756f2e5ce61df25f15d29d0017ae5f74dbaf05f8c2298333f9a054e0617704` |
| 宿主 | `22855de3781ff31dd96cb1bb8df30ab222117136de152900c71283825172d018` |
| 资源清单 | `84d663ed56dd949d8aedbb6439c4a6224bdcdca8272199a1a62051190bf7149d` |

未测桌面指令至画布提交、纯 GPU 分段、取消、压力和丢失恢复、第二驱动、共享显存、Linux 实拍或 Windows 校验层。没有正式 B4 批数校准或 B5 跨设备签收。此次逐位对照只涵盖返回的像素与导出 ICC，没有做主观画质盲评或中间浮点数组的逐节点对照。

### 首批与复验的关系

首批在北京时间 14:28:38 至 14:32:09 完成，40/40 进程通过像素和路径检查。同图三臂的派发、提交和布局数量经单独核对均一致。首批换片 A、B 的 P50 分别为 392.50、394.24 ms，按图等权 +0.79 ms（+0.20%，区间 −0.95% 至 +1.63%）。全幅导出 +40.72 ms（+9.23%，区间 −0.74% 至 +12.57%），AB 和 BA 分别为 +3.55% 和 +13.98%。首批没有单独记录导出印相命中位及编码写盘时长。

独立评审发现，首次插桩在 `pool_stats()` 写入计数，大图执行 `trim_idle_for_phase()` 时也可能刷新日志。为移出这部分开销，修订版只在 `memory_report` 专用的 `device_heap_capacity_bytes()` 查询时输出。保留原子计数，增加同组调用量、失败归因和导出缓存检查。复测前冻结同样的样本、顺序和判据，只重复一次完整流程。首批数据保留作诊断，两个批次不合并，不能把差异归因于单一改动。

## 测量边界

本次沿用 [#335](https://github.com/Markhhyu/ClearRoll/pull/335) 所在研究线的合入提交 `765e717`。原有往返探针不参与本次计时。宿主用 LibRaw 打开实拍副本，再运行原生 PV2 胶片、放相和视图链。八份获准副本来自按文件字节长度排序的八等份，每份取中位。等份不能保证场景独立，也不能代表其他相机或所有负载。

[生成器](../../scripts/vulkan-study/raw_overlay.py) 校验基线文件的 LF SHA-256 和每个替换位置，只在外部生成 `engine/src/gpu/vulkan_gpu.cpp`。同一个 Release 宿主按进程环境变量 `CLEARROLL_RESEARCH_ARM` 切换。没有设置时沿用原 API 选择逻辑。指定臂后不允许实例、设备或特性回退。检查加载器、实际设备 API、时间线信号量、标量块布局、设备名、厂商、设备号、驱动、数学探针和 `hello` 的 native-vulkan / float32。主比较两臂均查 1.4 核心特性、上限和实例与设备入口。只在 B 申请 `pushDescriptor`。上限须覆盖引擎的 16 个槽位，布局和派发再查实际数量。

| 臂 | Vulkan | 描述符及验证 |
| --- | --- | --- |
| A | 1.4 | 普通布局，一个池，每次派发对应一次分配、更新和绑定 |
| B | 1.4 | 全部为核心推送布局，每次派发一次 `vkCmdPushDescriptorSet`，池、重置、分配、更新和绑定均为零 |
| C | 1.2 | 强制现代路径和传统集，置于配对之后，仅作像素对照 |

未启用 KHR 推送扩展，未调用其别名。原着色器、既有 `vkCmdPushConstants`、稀疏绑定、采样查表、FP32、缓冲复用、屏障、节点 `flush` 和自适应提交预算均保留。B 继续按逻辑集和绑定数量切批。计数在调用处累加，在请求外通过 `memory_report` 查询设备堆容量时记录快照，比较每次渲染和导出前后的差。同组还须核对三臂派发数、提交数、布局总数和最大绑定数。启动数学探针不能满足这些增量门槛。成功提交数含传输队列。计数有开销，两臂执行的原子加法次数不同。

### 固定顺序与终点

[采集器](../../scripts/vulkan-study/raw_study.py) 按文件名排序后赋予序号。首轮组序为 1、6、3、8、5、2、7、4，奇数组 AB，偶数组 BA。次轮倒序并交换两臂。C 沿首轮组序各跑一次。每次新进程、新匿名副本、新缓存目录，关闭引擎磁盘管线缓存与节点诊断，设置 `OMP_NUM_THREADS=4`。操作系统页缓存、驱动内部状态、温度和频率无法完全复位。

1. 校验副本、宿主和资源，`probe` 后单计 `open`。固定 [RAW 重放配方](../../engine/tools/imaging_next/raw_replay.py)，PV2，50D + 2383，关闭自动曝光、颗粒、光晕和眩光。
2. 首次 50D 印相未命中作为预热，同片重复一次须命中且逐位一致。换 250D，独立记录设参，读回配方，再计一次印相未命中的 `render_view`。主计时从发送请求前到完整读回返回头与像素。包含宿主处理和管道传输，不含设参、参数确认、快照及哈希。印相未命中不证明建表或坐标层也未命中。
3. 每次核对代次、追踪标记、处理版本、尺寸、行宽和字节数。画面为 `full`、长边 1200、sRGB RGBA16。换片像素须改变，恢复 50D 须未命中且逐位还原。恢复后同会话执行 `export_frame`，全分辨率、sRGB TIFF16，须命中印相缓存。单计至导出返回，另读 `encode_write`。检查尺寸、格式、ICC 与所有无压缩 RGB 条带，不要求文件元数据相同。
4. 跨臂和重复进程的 SHA-256 比较只在内存进行。每次退出清掉副本、导出、日志和临时缓存。起跑前检查空闲显存至少 2560 MiB、占用低于 30%、温度低于 85 °C、磁盘至少 5 GiB，最多等待 60 秒。每进程限 180 秒，整批预算 45 分钟。超时、错帧、设备丢失、路径或像素不符即停，保留已有记录、失败阶段、执行位置、退出码和可用的最后计数。修正后须另开完整批次，禁止从失败批补数。

[配对统计](../../scripts/vulkan-study/raw_pairs.py) 始终计算 B − A 和 100 × (B − A) / A。用有理数计算配对统计，在写出 JSON 时转为浮点数。两种量分别先取同图 AB、BA 两对的中位，再对八组等权取中位。各臂分位数来自 16 次实际耗时，顺序层各 8 对。P95 取上取整秩，当前样本量下等于最大值。区间按整组有放回抽八组，以 6,435 种多重集及排列权重枚举全部 8⁸ 种抽法，取中位变化的 2.5% 和 97.5% 分位。没有 A/A 校准、独立场次证明和检出率验证，区间仅作敏感性描述。−5% 仅为[研究参照](VALIDATION.md)，没有产品裁决。

## 离线复跑

使用已就绪的 Windows x64 GCC、Ninja、CMake、Python 3.15.3、Vulkan-Headers 1.4、glslang 与引擎依赖。在仓库根目录、独立 PowerShell 7.4+ 进程中操作。`$run` 是全新外部目录，`$deps`、`$headers`、`$glslang` 分别指向已经核验的依赖根、头文件 include 和编译器，`$py` 指向解释器。使用单张 RTX 4070 Laptop GPU 和可用的 `nvidia-smi`。先确认没有其他重负载。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
New-Item -ItemType Directory -Path $run | Out-Null
New-Item -ItemType Directory -Path "$run/infra" | Out-Null
foreach ($key in 'TEMP','TMP','APPDATA','LOCALAPPDATA','CLEARROLL_TEST_DATA_DIR',
         'WEBVIEW2_USER_DATA_FOLDER','XDG_CACHE_HOME','__GL_SHADER_DISK_CACHE_PATH') {
    [Environment]::SetEnvironmentVariable($key, "$run/infra")
}
$env:CMAKE_BUILD_PARALLEL_LEVEL = '3'
$env:OMP_NUM_THREADS = '4'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:__GL_SHADER_DISK_CACHE = '0'
$env:CLEARROLL_RESEARCH_ARM = $null
$env:SPEKTRAFILM_VULKAN_API = $null
$env:GIT_LFS_SKIP_SMUDGE = '1'
git archive --format=tar -o "$run/src.tar" 765e717 -- CMakeLists.txt engine assets license
& $py -B -m tarfile -e "$run/src.tar" "$run/src" --filter data
& $py -B scripts/vulkan-study/test_raw_overlay.py
& $py -B scripts/vulkan-study/test_raw_study.py
& $py -B scripts/vulkan-study/raw_overlay.py --output "$run/overlay" > "$run/overlay.json"
$gpu = 'engine/src/gpu/vulkan_gpu.cpp'
Copy-Item -LiteralPath "$run/overlay/$gpu" -Destination "$run/src/$gpu"
cmake -S "$run/src" -B "$run/build" -G Ninja -DCMAKE_BUILD_TYPE=Release `
    "-DSPEKTRALAB_DEPS_DIR=$deps" "-DSPEKTRALAB_VULKAN_HEADERS=$headers" `
    "-DSPEKTRALAB_GLSLANG=$glslang" "-DPython3_EXECUTABLE=$py" `
    -DSPEKTRALAB_BUILD_NATIVE_RAW=ON -DSPEKTRALAB_BUILD_HOST=ON -DSPEKTRALAB_BUILD_DESKTOP=OFF `
    -DSPEKTRALAB_REQUIRE_VULKAN=ON -DSPEKTRALAB_ENABLE_LTO=OFF -DSPEKTRALAB_STATIC_RUNTIME=ON `
    -DBUILD_TESTING=ON -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DCMAKE_CXX_FLAGS=-ffp-contract=off
cmake --build "$run/build" --parallel 5
ctest --test-dir "$run/build" --no-tests=error -j 1 --timeout 180 --output-on-failure
& $py -B scripts/vulkan-study/raw_study.py --build "$run/build" --copies $copies --out "$run/results"
```

`$copies` 仅指向另一个获准目录内的八份匿名 ARW 副本。输出目录须尚不存在，不能与构建树、仓库、输入目录重叠。先查 `plan.json` 的顺序、配方、宿主和资源摘要，再查 40 份 `run-*.json` 的阶段增量与 `matched`。只有进程零退出、无 `failure.json` 且 `report.json` 为 `measured` 才算完成。每图配对差只在本机的 `switch.groups`、`render.groups` 和 `export.groups` 复核。不要上传这些记录、输入、图像或宿主日志。
