# 第六阶段 · 真实 RAW 成像链 GPU 计时

**换胶片时，GPU 时间主要花在胶片计算。** RTX 4070 Laptop 上，原版从请求 250D 到完整视图返回的中位数是 **474.24 ms**。诊断版的胶片派发窗口中位数为 **267.11 ms**，放相 **45.28 ms**，视图 **6.16 ms**。按每次测量先求胶片占全部派发窗口并集的比例，再取中位数，得到 **83.89%**。诊断版完整返回按图等权增加 **9.41%**。这里用原版描述延迟，用诊断版定位成本，不能把后者直接套到原版。

换照片和导出是不同的等待。原版同进程换照片时，第二次打开 RAW 的中位数为 **2,808.46 ms**，随后首帧 **867.82 ms**。原版全幅 TIFF16 导出 **451.66 ms**，其中编码写盘 **212.74 ms**。诊断版导出时，设备提交窗口并集仅 **29.40 ms**。两条路径均有显著的设备窗口外耗时，现有证据无法细分为解码、驱动、调度、文件系统或其他宿主工作的份额。

2026-12-17 北京时间 16:26:18 至 16:33:21，正式批次完成 8 组、16 对 AB/BA，另有 8 次 C，40 个独立进程全部正常退出。200 次完整视图和 40 份全幅 TIFF16 通过对应的像素与 ICC 检查。一次预跑异常与三次复现检查[单列](#构建身份复核与失败记录)。实拍仅在本地运行，复核全部原片与目录元数据未变，移除副本、导出、逐次记录和私有路径文件。**单机诊断，不签 B4/B5。**

## 宿主观察到的延迟

表内为 P50 / P95，单位 ms。A 为未插桩宿主，B 打开诊断，C 仅用 #336 的计数器。A、B 各 16 次，C 8 次，P95 均落在本组最大值。配方、顺序和边界见[采集方法](#固定采集方法)。

| 同一进程内的操作 | A 原版 | B 诊断 | C 仅计数 |
| --- | ---: | ---: | ---: |
| 首次 RAW open | 1,390.90 / 1,449.75 | 1,400.21 / 1,485.48 | 1,390.29 / 1,442.27 |
| 首帧 50D，印相未命中 | 913.78 / 964.81 | 899.73 / 1,033.06 | 924.55 / 1,008.99 |
| 重复 50D，印相命中 | 19.60 / 21.22 | 20.24 / 22.26 | 20.48 / 23.10 |
| 设置 250D | 67.58 / 69.20 | 67.73 / 626.92 | 68.05 / 68.94 |
| **换胶片 250D，未命中，完整返回** | **474.24 / 532.71** | **491.28 / 705.96** | **468.31 / 527.31** |
| 设置回 50D | 87.16 / 161.86 | 141.04 / 261.24 | 130.81 / 214.06 |
| 恢复 50D，未命中 | 502.23 / 614.06 | 507.75 / 573.10 | 521.76 / 592.32 |
| 全幅 TIFF16，命中 | 451.66 / 559.35 | 427.35 / 704.20 | 468.26 / 563.37 |
| 其中编码写盘 | 212.74 / 272.86 | 204.48 / 480.33 | 222.40 / 330.32 |
| 换照片，第二次 RAW open | 2,808.46 / 3,159.95 | 2,631.02 / 3,061.89 | 2,742.32 / 3,038.49 |
| 新照片首帧 50D，未命中 | 867.82 / 992.28 | 880.43 / 1,343.82 | 860.25 / 905.70 |

首帧、换片与恢复的未命中都执行了胶片和放相，命中帧与导出均未执行这两段。设参本身有 36 次上传提交，不计入换片 render_view。按次用完整返回减去宿主 render，再取中位数，A 为 2.23 ms，B 为 2.72 ms。这个差值包含调用与响应边界成本，不能单独归给管道传输，也不覆盖桌面排队、桥接、画布上传或呈现。

## 换胶片的分段对照

单位仍为 ms。宿主分段沿用 #336 的 `trace_stages_ms`，包含主机工作和可能的同步。GPU 分段按录制作用域合并时间戳。二者的节点边界和异步执行时刻不同。每行最后一列为一次换胶片的工作量。

| 区间 | A 宿主 | B 宿主 | B 设备 | 派发或传输 |
| --- | ---: | ---: | ---: | ---: |
| 胶片 film | 352.66 / 387.02 | 337.98 / 503.87 | 267.11 / 400.30 | 38 |
| 放相 print | 76.36 / 122.73 | 125.07 / 224.65 | 45.28 / 61.79 | 6 |
| 视图 view | 2.71 / 10.28 | 7.00 / 34.56 | 6.16 / 8.66 | 5 |
| 打包 pack | 15.05 / 17.79 | 13.18 / 15.99 | 0.012 / 0.018 | 1 |
| 回读 readback | 4.74 / 7.03 | 6.71 / 24.53 | 0.59 / 1.31 | 1 次，7.32 MiB |
| 宿主 render 与设备提交并集 | 471.59 / 530.44 | 488.61 / 701.94 | 326.58 / 489.07 | 18 次提交 |

胶片段中最重的三个内核按同名派发窗口并集的 P50 排序，分别是 `spk_iir_df_acc_push`（10 次，106.22 ms）、`spk_iir_h_tiled_push`（10 次，76.79 ms）和 `spk_lincomb3_push`（9 次，50.79 ms）。放相中 `spk_minilab_image_push` 为 15.56 ms，`spk_spectral_epilogue_push` 为 13.55 ms。视图中 `spk_view_grade_linear` 为 3.61 ms，`spk_view_resize` 两次为 2.43 ms。内核名末尾的 `_push` 不能证明使用了推送描述符。本次推送调用为零。

## 提交、等待和搬运

B 的原生计时。单位 ms，每列独立计算 P50 / P95。派发与提交列为每进程次数。CPU 等待列包含已有同步等待与传输槽回收等待，不含映射缓冲的 memcpy。

| 请求 | 派发 / 提交 | GPU 派发并集 | GPU 提交并集 | CPU 提交 | CPU 等待 | CPU 回读拷贝 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 首次 open | 243 / 131 | 25.52 / 33.79 | 34.74 / 51.31 | 3.53 / 3.98 | 69.62 / 94.51 | 0.003 / 0.006 |
| 首帧 | 54 / 28 | 360.32 / 487.62 | 370.16 / 504.34 | 1.09 / 1.19 | 466.97 / 594.83 | 1.54 / 1.85 |
| 命中 | 6 / 2 | 7.16 / 8.98 | 7.80 / 9.62 | 0.07 / 0.11 | 15.77 / 17.68 | 0.44 / 0.53 |
| 设置 250D | 0 / 36 | 无派发 | 0.51 / 0.52 | 0.50 / 12.04 | 3.06 / 30.91 | 无回读 |
| 换胶片 | 50 / 18 | 318.45 / 470.76 | 326.58 / 489.07 | 1.70 / 2.49 | 396.32 / 555.13 | 1.63 / 3.65 |
| 设置回 50D | 0 / 36 | 无派发 | 0.51 / 0.51 | 4.58 / 7.44 | 7.65 / 17.05 | 无回读 |
| 恢复 | 50 / 18 | 321.45 / 410.17 | 329.03 / 422.12 | 2.29 / 2.75 | 390.31 / 479.42 | 1.77 / 2.28 |
| 导出 | 4 / 5 | 14.11 / 16.92 | 29.40 / 32.12 | 0.73 / 1.84 | 37.01 / 40.17 | 43.19 / 47.40 |
| 换照片 open | 243 / 107 | 24.25 / 34.22 | 32.59 / 50.80 | 11.32 / 13.32 | 71.01 / 123.63 | 0.009 / 0.019 |
| 新照片首帧 | 54 / 22 | 378.37 / 509.59 | 390.13 / 532.46 | 3.24 / 4.13 | 480.88 / 630.24 | 6.24 / 36.65 |

- **换片等待与 GPU 执行大幅重叠。** 首次提交到最后回收跨度 486.14 / 699.74 ms。计算队列窗口与同步等待相交约 326.57 / 489.05 ms。逐次计算交集占等待的比例，中位数 84.75%。CPU 的 396.32 ms 等待和 GPU 的 326.58 ms 不能相加。最长单批设备窗口 160.55 ms。
- **视图回读与全幅回读走了不同路径。** 换片只有计算队列提交，回读走同步路径。13 个批次混有不同工作，63 次上传约 395 KiB、5 次填充约 1,508 MiB，不能用整批时长反推传输带宽。设参单独上传约 4.98 MiB。两次 open 各有 176 次上传，合计每次约 72.87 MiB。首帧另有一次约 19.54 MiB 的设备内拷贝和两次共约 26.86 MiB 的读回。
- **全幅导出有 CPU 与传输重叠。** 计算队列两次提交，设备窗口 14.13 / 16.94 ms。传输族双槽分 3 次读回约 188.53 MiB，设备窗口 15.13 / 15.33 ms。未测到两队列提交窗口重叠。分块读回与宿主 memcpy 的交集约 5.00 / 5.09 ms。编码写盘是导出中已单列耗时最大的宿主段，剩余时间不能全部归给回读。

## 诊断开销与可信范围

按图配平 B−A，毫秒和百分比分别计算。区间为百分比的整组重采样范围，AB 和 BA 列分别为两种顺序内的配对中位数。分位数之差与配对变化回答不同问题。

| 请求 | 等权变化 ms | 等权变化 | 2.5% 至 97.5% | AB | BA |
| --- | ---: | ---: | ---: | ---: | ---: |
| 换胶片完整返回 | +40.16 | +9.41% | +7.24% 至 +26.54% | +13.90% | +14.94% |
| 换胶片宿主 render | +40.25 | +9.43% | +7.29% 至 +26.30% | +13.73% | +15.12% |
| 首帧 | −3.75 | −0.44% | −1.84% 至 +2.87% | −0.87% | +0.41% |
| 命中 | +0.54 | +2.70% | −2.00% 至 +8.46% | +0.55% | +3.35% |
| 全幅导出 | −25.67 | −5.07% | −9.59% 至 +12.93% | −2.92% | −3.48% |
| 换照片后首帧 | +16.66 | +2.07% | +0.16% 至 +13.27% | +4.35% | +1.99% |

换片最差单对 +63.26%，最差组 +38.63%，B 的 P95 比 A 高 173.25 ms。导出区间跨零，B 的 P95 也比 A 高，不能据中位数下降推断插桩带来加速。宿主进程从启动到结束累计 CPU 时间 A 为 5,890.63 / 6,218.75 ms，B 为 12,226.56 / 12,781.25 ms，C 为 7,265.63 / 8,937.50 ms。包含计时外快照和多线程累计工作，无法仅凭此值区分查询、记录、驱动或等待策略的成本。B 的设参用时也有长尾，未剔除异常值。

### 设备、分配与记录完整性

- Vulkan 加载器 1.4.341，设备 API 1.4.351，驱动报告值 2584608768。实际使用 API 1.2，设备探针与 FP32 核验通过。计算队列族 0、传输族 1，均为 64 有效位，周期 1 ns/tick。这是设备声明的刻度，不能解释为 1 ns 的测量准确度。16/16 个 B 进程取得 DEVICE 与 10 MHz QPC 校准，每进程 4 对，最大偏差的 P50 / P95 为 21 / 24 ns。
- 最老锚点约 10.14 秒，窗口最大越界 128.35 微秒，远大于初始采样偏差。换片与导出各 16 次均满足跨时钟比较条件，最大越界分别为 21.0、33.6 微秒。换照片后首帧 4 次超限，标记 `clock_disagreement`，仅余 12 次可对齐。各自时钟域的统计仍用全体 16 次。相交量均为估计值，尤其不适于微秒级排队归因。
- B 实收 **35,520 个可用查询**，含启动数学探针。11,280 次派发、6,480 次提交，无未计时提交。每进程含启动与第二张照片，共 705 次派发、405 次提交，传统描述符分配、更新和绑定各 705 次，创建布局 34 次，最多 9 个绑定，池 1 个，重置 402 次。C 总派发 5,640、总提交 3,240。按图核对 B/C 各阶段增量与整程布局和调用，全部一致。B 的两轮还逐图核对了内核调用、线程、工作组以及传输次数与字节。A 没有计数器，无法直接证明其分批逐次相同。
- 40 次启动前 GPU 利用率中位 7.5%、最高 25%，温度中位 61 °C、最高 63 °C，最低空闲显存 4,227 MiB。A/B/C 的设备堆累计分配峰值均为 **3,351.25 MiB**。进程峰值 RSS 的 P50 / P95 依次为 601.82 / 604.38、600.23 / 601.29、601.82 / 602.64 MiB。设备堆口径为引擎记账的进程高水位，无法拆为节点峰值，也不包括驱动内部全部占用。

本地脱敏汇总 `aggregate.json` 的 SHA-256 为 `875e07674581929691e9de55f549a576514be9f8356ae48f1593a0de78ff5af6`。取 `A/B/C.metrics` 核对宿主分位数，`overhead` 核对配对，`timeline.phases` 下的 `nodes`、`cpu`、`transfers`、`alignment` 和 `alignment_unavailable` 核对时钟与可用性。时间线单位 ns，宿主时间单位 ms。清理前已复算配对、分位数、调用和查询总量。逐图证据不随汇总留存。

## 如何读两条时间线

[外部生成器](../../scripts/vulkan-study/gpu_nodes.py)校验原文件、上次覆盖结果和诊断模板的 LF 摘要及唯一锚点。仓外只有五个文件发生变化。引擎的 `film_started`、`print_started`、两处 `pack_started`、`print_total` 和视图处理入口给录制线程设作用域。作用域跟随派发保存，退出恢复。复用同一内核时按实际调用处区分。pack 合并印相后打包和视图末端打包，读取由拷贝事件单列。打开与启动的其他计算保留为 other。没有打开细粒度节点日志。

- **设备侧。** [外部查询模板](../../scripts/vulkan-study/gpu_trace.inc)用 [Vulkan 时间戳](https://docs.vulkan.org/refpages/latest/refpages/source/vkCmdWriteTimestamp.html)。整批从 TOP 到 BOTTOM，派发前后标记 COMPUTE_SHADER，传输使用该队列允许的阶段。报告的是时间戳间隔，可能含流水线气泡和依赖停顿，不能解释为着色器独占或处理器利用率。时间戳本身也有扰动。每批 512 槽，另给两个传输槽各一对。计算族在命令中[重置](https://docs.vulkan.org/refpages/latest/refpages/source/vkCmdResetQueryPool.html)，纯传输族只在明确支持且启用了 hostQueryReset 时[宿主重置](https://docs.vulkan.org/refpages/latest/refpages/source/vkResetQueryPool.html)，否则只保留该队列的次数、字节和 CPU 记录。
- **完成与证据。** 按原提交、等待与自适应预算执行。计算批在预算采样后解析，分块传输在原双槽回收点等到完成再读。未引入屏障、额外提交、强制切批、等待或空闲操作。读取 [64 位结果和逐槽可用性](https://docs.vulkan.org/spec/latest/chapters/queries.html)，不用 WAIT。未就绪、容量不足、废弃和未回收状态均不得成为成功样本。计时内只在内存收集，已有 memory_report 调用集中输出自上次以来的事件。采集器检查热区无记录、快照序号、累计查询数及各批派发与原 CRVK 增量。
- **时钟。** [解析器](../../scripts/vulkan-study/gpu_trace.py)分别检查实际计算族与传输族。有效位接受 36 至 64，零表示不可测。周期须有限且为正。先用整数按位宽取模差，再乘每 tick 的纳秒数。回绕周期须大于主机窗口的 1.25 倍加 1 微秒，时长超出窗口的容差取 100 微秒与窗口 5% 中较大者。同队列按本实现的提交次序验证，派发窗口必须在本批之内。校准可用时以较窄位宽的半周期约束跨队列并集。没有共同锚点时不合并多队列时长，不推测跨域延迟。缺少计算时间戳时保留降级原因，实拍验收拒绝报成功。
- **宿主侧。** [时间线](../../scripts/vulkan-study/gpu_timeline.py)分开报告 CPU 提交调用、原等待调用和映射内存到宿主缓冲的 memcpy。提交窗口跨度从首次提交前到最后一次回收，可能含中间 CPU 工作。用 [KHR 或 EXT 校准](https://docs.vulkan.org/refpages/latest/refpages/source/vkGetCalibratedTimestampsKHR.html)取得 4 对主机和设备时间，第一对作锚，取最大的 maxDeviation。Windows 在各快照以两次 steady_clock 夹测 QPC。对齐容差包含校准偏差、半个夹测区间及各一 tick。半周期不明或设备区间越出宿主窗口超过此容差加 100 微秒时放弃对齐。该容差没有覆盖全程漂移。同步等待窗口由结束时刻和实测等待时长估计，分块传输的延后回收不充当同步等待。
- **统计边界。** 取设备提交窗口并集、内核窗口并集及各节点并集，分别报告。传输按命令的有效字节计，上传含 LUT。混合提交不拆成独立搬运时长。GPU 与 CPU 可能重叠，CPU 等待可包含几乎整段 GPU 工作。不能把这些数或各段分位数相加，也不能把差额直接归入调度、总线或桌面。

## 构建身份、复核与失败记录

2026-12-17，Windows 11 x64 26200，RTX 4070 Laptop GPU。Python 3.15.3、CMake 4.4.4、Ninja 1.13.2、GCC 16.2.0、glslang 16.7.0，Vulkan-Headers 1.4.371。核对编译命令中的 GNU C++20、Release `-O3`、SSE4.2 和 `-ffp-contract=off`，关闭 LTO。诊断代码 [ddf34b4](https://github.com/Markhhyu/ClearRoll/commit/ddf34b457ec9a5420d160cb385db18784bcfac36) 的外部五份生成结果复算一致。以下为本次构建 SHA-256，编译环境或嵌入路径变化会影响二进制。

| 对象 | SHA-256 |
| --- | --- |
| A | `a03de93827929fb1fedbaed915a5d19cc207fb03a3a1a16f6d4e69b697cf3774` |
| B | `94d3a43439e928f97fe075f8d9cb8114cb5d1a549bff4eba30877927c8850240` |
| C | `9325957d6a5d7a50ca52e584c8fe83a3f600151f954b9721ab33f6cb2f53e08c` |
| 三套资源 | `84d663ed56dd949d8aedbb6439c4a6224bdcdca8272199a1a62051190bf7149d` |

**换照片曾异常退出。** 诊断预跑在完成 37 个进程后，于仅计数 C 的第二次 open 收到 EOF，退出码 `0xC0000374`。当即停止，整批未出统计。C 使用 #336 的独立宿主，没有新增时间戳。原条件下同一对输入连续复测 3 次，导出、换照片和首帧均通过，私有临时目录已清空。没有定位异常源，也没有证据表明下述诊断修正能修复 C 的异常。不能把复测成功解释为解决稳定性问题。

正式采集前，按独立评审意见让 CPU 回读记录与批事件同锁取出、解锁后输出。另修订校准点附近的有符号偏移、第二份副本的优先清理与输出父目录校验，收紧作用域、查询总量和拷贝事件验证。从头执行配平日程，C 二进制不变。两个批次与三次复现检查互不拼接。

| 验证层 | 执行范围 |
| --- | --- |
| 无需 GPU | Python 原有探针 22、RAW 覆盖 23、RAW 采集 11、新诊断 78，共 134 项。包含独立 21 项，覆盖非法位宽、回绕和多圈、过期槽、未提交批、跨队列重叠、缺校准、错误帧、隐私及失败即停。Ruff、版本、仓库卫生和 4 项守护检查单列 |
| Windows 本机 | A 和最终 B 各 107 项 CTest 通过，均无跳过。原探针 CTest 1 项、B1 两档回执与 9 项 CTest、设备丢失锁存注入通过。原 1.2/1.3/1.4 × 三档精度 9 组全测，FP32 逐位一致。合成 DNG 强制 8 MiB 暂存分块，三组结果吻合，B/C 换片 50 次派发、12 次提交，导出 4 次派发、7 次提交。实拍采用默认暂存上限 |
| [Linux 研究 CI](../../.github/workflows/imaging-vulkan.yml) | 自动跑离线套件、原 B1 和 Vulkan 矩阵，保留原强制路径和校验层失败条件。另编译外部 [C++ 合成探针](../../scripts/vulkan-study/smoke/smoke.cpp)，在 lavapipe 核对开关、查询可用性、输出和提交。能力不足时标明跳过，未测路径不能记作通过。CI 不取用实拍、实拍宿主或私有记录 |

[首次 CI](https://github.com/Markhhyu/ClearRoll/actions/runs/50012270701) 的新增合成步骤在未启用时间戳的对照进程即触发 `VUID-VkWriteDescriptorSet-descriptorType-00333`。引擎的 CPU 设备容量探针主动越过 lavapipe 声明的 128 MiB 储存缓冲范围。仅给新增步骤设置已有的 `SPEKTRAFILM_VULKAN_STRICT_LIMITS=1`，遵守声明上限。两次合成派发、数学探针、读回比对和校验层失败判据仍须执行。原矩阵、B1、本机实拍均不改。

未在 Windows 使用 Vulkan 校验层。未触发真实设备丢失，未验证长时压力、取消恢复、桌面画布、Linux 实拍、共享显存或第二设备。没有逐节点中间浮点数组对照和主观画质盲评。

## 离线复跑

### 两分钟抽查

仓库根目录，Python 3.13 至 3.15。以下只检验离线合成反例、生成器及采集契约，不读取图库。检查测试数和退出状态，不能凭导入成功判断 GPU 可用。

```powershell
$src = 'scripts/vulkan-study'
python -B "$src/test_raw_overlay.py" -v
python -B "$src/test_raw_study.py" -v
python -B -m unittest discover -s $src -p 'test_gpu_*.py' -v
```

### 本地构建与采集

外部全新目录 `$run`、已核验的头文件目录 `$headers`、依赖目录 `$deps`、glslang 可执行文件 `$glslang`、Python 解释器 `$py`、单独存放八份匿名副本的 `$copies` 由本地保管人提供。Windows x64、PowerShell 7.4+、MinGW GCC、Ninja、CMake、Vulkan-Headers 1.4.371 和 nvidia-smi，设备限 RTX 4070 Laptop。先确保无其他重任务。使用独立进程执行，不在含原片的目录里运行。以下连续重建同一外部目录，逐臂保存静态宿主和资源。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$src = 'scripts/vulkan-study'
New-Item -ItemType Directory -Path $run | Out-Null
New-Item -ItemType Directory -Path "$run/infra" | Out-Null
foreach ($key in 'TEMP','TMP','APPDATA','LOCALAPPDATA','CLEARROLL_TEST_DATA_DIR',
         'CLEARROLL_RETOUCH_CACHE_DIR','WEBVIEW2_USER_DATA_FOLDER','XDG_CACHE_HOME',
         '__GL_SHADER_DISK_CACHE_PATH','RUFF_CACHE_DIR') {
    [Environment]::SetEnvironmentVariable($key, "$run/infra")
}
$env:CMAKE_BUILD_PARALLEL_LEVEL = '3'
$env:OMP_NUM_THREADS = '4'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:__GL_SHADER_DISK_CACHE = '0'
$env:CLEARROLL_RESEARCH_ARM = $null
$env:CLEARROLL_GPU_TRACE = $null
$env:SPEKTRAFILM_VULKAN_API = $null
$env:GIT_LFS_SKIP_SMUDGE = '1'
git archive --format=tar -o "$run/src.tar" 3b8fc0a -- CMakeLists.txt engine assets license
& $py -B -m tarfile -e "$run/src.tar" "$run/src" --filter data
cmake -S "$run/src" -B "$run/build" -G Ninja -DCMAKE_BUILD_TYPE=Release `
    "-DSPEKTRALAB_DEPS_DIR=$deps" "-DSPEKTRALAB_VULKAN_HEADERS=$headers" `
    "-DSPEKTRALAB_GLSLANG=$glslang" "-DPython3_EXECUTABLE=$py" `
    -DSPEKTRALAB_BUILD_NATIVE_RAW=ON -DSPEKTRALAB_BUILD_HOST=ON -DSPEKTRALAB_BUILD_DESKTOP=OFF `
    -DSPEKTRALAB_REQUIRE_VULKAN=ON -DSPEKTRALAB_ENABLE_LTO=OFF -DSPEKTRALAB_STATIC_RUNTIME=ON `
    -DBUILD_TESTING=ON -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DCMAKE_CXX_FLAGS=-ffp-contract=off
function Save-StudyHost([string]$label) {
    New-Item -ItemType Directory -Path "$run/$label/engine/host" | Out-Null
    Copy-Item -LiteralPath "$run/build/engine/resources" -Destination "$run/$label/engine/resources" -Recurse
    Copy-Item -LiteralPath "$run/build/engine/host/clearroll-host.exe" -Destination "$run/$label/engine/host/"
}
cmake --build "$run/build" --parallel 5
Save-StudyHost A
ctest --test-dir "$run/build" --no-tests=error -j 1 --timeout 180 --output-on-failure
& $py -B "$src/raw_overlay.py" --output "$run/overlayC" > "$run/C.json"
$gpu = 'engine/src/gpu/vulkan_gpu.cpp'
Copy-Item -LiteralPath "$run/overlayC/$gpu" -Destination "$run/src/$gpu"
cmake --build "$run/build" --target clearroll-host --parallel 5
Save-StudyHost C
& $py -B "$src/gpu_nodes.py" --output "$run/overlayB" > "$run/B.json"
foreach ($dir in 'gpu','pipeline') {
    Copy-Item -Path "$run/overlayB/engine/src/$dir/*" -Destination "$run/src/engine/src/$dir/"
}
cmake --build "$run/build" --parallel 5
Save-StudyHost B
ctest --test-dir "$run/build" --no-tests=error -j 1 --timeout 180 --output-on-failure
& $py -B "$src/gpu_study.py" --plain "$run/A" --trace "$run/B" --counts "$run/C" `
    --copies $copies --out "$run/results"
```

核对计划、构建身份与日程，确认 40 个进程均正常退出、没有 failure.json 且 report.json 为 measured。逐次记录与时钟轨迹仅用于本机复核。按授权核对原片完整性，清除副本、导出、临时缓存、路径文件及逐图记录。只留不含单图标识、图像、路径或 EXIF 的汇总。

## 问题与对照

[#336](VULKAN-RAW.md) 记录的胶片、放相等耗时以宿主单调时钟为准，包含在节点边界等待 GPU 的时间。这次在同一原生链上核对 Vulkan 查询、CPU 提交与等待、宿主分段及请求至完整响应。范围限 [3b8fc0a](https://github.com/Markhhyu/ClearRoll/commit/3b8fc0ab9e08047fb6621e52121fd17aa8484ff8) 的原版 1.2 传统描述符集路径。未触碰生产源码、着色器、默认算法、配方、精度、原基准及发布流程。

本页的 A/B/C 表示**诊断开销**。与上次比较 1.4 推送描述符时的字母含义不同。三个独立宿主均要求原生 Vulkan、数学探针成功、FP32、相同设备及资源。检查原引擎自动分批、着色器、节点 flush 和同步路径。

| 组 | 每组进程 | 构建和开关 | 可以验证的内容 |
| --- | ---: | --- | --- |
| A 原版 | 16 | 干净源码，`SPEKTRAFILM_VULKAN_API=1.2` | 无新增计数或查询。验证后端、结果和原始宿主计时，没有派发计数 |
| B 诊断 | 16 | [节点生成器](../../scripts/vulkan-study/gpu_nodes.py)调用[诊断覆盖](../../scripts/vulkan-study/gpu_overlay.py)，`CLEARROLL_RESEARCH_ARM=C` 与 `CLEARROLL_GPU_TRACE=1` | 1.2 计数、GPU 查询与 CPU 时间线，B−A 含全部新增测量成本 |
| C 仅计数 | 8 | [上次覆盖](../../scripts/vulkan-study/raw_overlay.py)，仅 `CLEARROLL_RESEARCH_ARM=C` | 每图追加一次，交叉检查 B 的派发、描述符及提交量，无权充当配平的开销对照 |

## 固定采集方法

沿用 [RAW 配方与统计协议](VULKAN-RAW.md#固定顺序与终点) 和 [原日程](../../scripts/vulkan-study/raw_pairs.py)。获准目录只读。顶层 ARW 按文件大小再按名称升序排列，以 `floor(i × n / 8)` 为第 i 段起点，段内取从零起的 `floor(段长 / 2)` 项。副本按段编号，逐份比对。测前、测后核对所有顶层 ARW 的内容摘要以及目录项的大小、修改时间和属性。原片位置不传给宿主。逐图信息、像素和私有诊断均不归档。

[采集器](../../scripts/vulkan-study/gpu_study.py) 先冻结三套宿主与资源身份、配方及顺序。第一轮组序 1、6、3、8、5、2、7、4，奇数 AB、偶数 BA。第二轮按组倒序并交换次序，最后沿第一轮组序运行 C。每次独立进程和匿名副本，独立临时目录、缓存和导出，线程数 4，关闭应用管线磁盘缓存和节点计时。冷指本进程首次使用，系统页缓存、驱动缓存、功耗及温度未复位。

1. 核实 hello 和 probe，再单计全分辨率 RAW open。PV2、50D + 2383，关闭自动曝光、颗粒、光晕和眩光。首次 50D 印相未命中，同片重复须命中且画面完全一致。
2. 单计 250D 设参并读回配方。**换胶片**的主终点从发送 250D 的 render_view 前至完整读回响应头和像素，不含设参、读回参数、诊断快照、哈希。核实印相未命中、画面改变、代次与追踪标识、处理版本、全图、长边 1200、sRGB RGBA16、行宽及长度。换回 50D 须未命中且还原首帧。印相命中位不能证明建表或坐标缓存的状态。
3. 恢复后同会话全幅 TIFF16 导出须命中印相。计至完整回复，另记编码写盘。校验尺寸、格式、ICC 和全部未压缩 RGB 条带。跨臂、跨轮逐位比较视图和导出像素。
4. **换照片**在导出后关闭原会话，同进程按编号循环打开下一张。分列 probe 后的 open 和新会话首张 50D 返回，后者须未命中且等于该图在独立进程的首帧。两次计时之间包含核验，不拼成桌面端到端总时延。

每次启动前要求 GPU 忙碌率低于 30%、空闲显存至少 2560 MiB、温度低于 85 °C，磁盘可用至少 5 GiB。最多等 60 秒，宿主进程限 180 秒，整批限 45 分钟。超时、设备丢失、调用漂移、错误帧或像素不符即停。只对完整日程作汇总，修正重跑另开整批，失败位置和计数仅在本机核查。

P50 用中位数，P95 取 `ceil(95 × n / 100)` 秩，在每臂 16 次时等于最大值。先在每对上算 B−A 和 100 × (B−A) / A，再按图取两种顺序的中位数，最后对八图等权取中位数。区间沿用八图整组有放回的精确枚举，保留每组的两种顺序，仅描述敏感性。没有将连续帧当作独立批次。没有执行桌面指令到正确全帧画布提交的测量，也没有 A/A 批数校准、独立验证场次或第二台设备。**不作 [B4](VALIDATION.md) 性能裁决或 [B5](WORK.md#route-signoff) 签收。**
