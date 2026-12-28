# 第四版第一轮 · 当前产品的清零后读取

**2026-12-28 · 当前 M 在 Linux lavapipe、Vulkan 1.2 下复现，单项消除了本例诊断。** 独立核验与原探针均得到 1 / 0 / 0 / 0。数值相等并未排除同步缺口。建议产品线只评议清零写入登记，本轮不追加设备测试。

[决策范围](REVISION-4.md) · [原判据和失败记录](M-FILL.md) · [执行看板](BOARD.md)

## 采集前登记 · CR-R4-387-I1

要决定是否值得让产品线单独评议清零同步。一次同条件比较足以区分指定诊断与正常行为，不能估计用户发生率。独立复核人先冻结以下反例，集成人负责准备、执行与归档。预算为本轮一个问题，两个角色，当天一次隔离作业，最长 60 分钟。主机让给产品验收。只用合成输入，无旧作、实拍或独立画质样本，也不作计时推断。

- 产品取 [M](https://github.com/Markhhyu/ClearRoll/tree/86eddf402de0ba116ff5ece3c51d6d1ed70b0df3)，研究取 [R](https://github.com/Markhhyu/ClearRoll/tree/f5794a09dd7d4dd31acd4df8963369ccbf7f163c)。M 与旧 `824f5f5e` 的 engine、assets 共有七个文件变化。两版的 GPU 源文件相同，不能复用旧构建。R 的 [main_sync](../../scripts/vulkan-study/main_sync/) 目录仍为 #387 的 `6b94159ee9601435d8f58846beb1c68728c3ad77`。仅在临时 CI 检出中改驱动的 M 常量，核实际 M HEAD，沿用原探针、构建和判定程序。
- M 的两份新归档只准有 [vulkan_gpu.cpp](../../engine/src/gpu/vulkan_gpu.cpp) 一个变化，Git 对象从 `39acc462` 到 `b8974fe6`。现代路径登记清零目标的传输写入，上传复用相同逻辑，旧路径沿用原屏障。还原该文件应恢复原清单。M 原件作为撤回对照，不加第五进程，不作运行时切换结论。
- 沿用 [Linux 环境](../../.github/workflows/imaging-vulkan.yml)，Ubuntu 24.04、同一套头与编译器、Release GNU C++20、SSE4.2、禁收缩。两次正式构建各限 900 秒、并行度 4。核实际编译与链接输入、不同程序和静态库、相同资源。一个作业内串行运行四个冷进程，每个限 60 秒，独立目录、日志与缓存。固定 lavapipe、Vulkan 1.2、严格缓冲限制，关闭应用管线缓存。禁止混用不同作业或批次。
- [探针](../../scripts/vulkan-study/smoke/smoke.cpp) 必须为 `2df932d7`。每次退出 0，标准输出为空，标准错误仅含实际分派和四对快照。由探针内数学检查和严格比较核对两次读回 (3, 0, −1, 0)、(6, 0, −1, 0)，以及预置 (3, 3, −2, 0.5) 后读取同批 16 字节清零源得到全零。不把通过断言写成原始数值转储。
- 逐条检查[完整层日志](../../scripts/vulkan-study/main_sync/diagnostics.py)。启动须指向本例设置，只有同步验证启用，无禁用项。仅容许规定的空缓存信息。指定错误必须在同一条 `SYNC-HAZARD-READ-AFTER-WRITE` 内三处指向同一非零缓冲，绑定 0、索引 0，`vkCmdFillBuffer` 传输写后 `vkCmdDispatch` 计算着色器读取，写屏障为 0。拒绝错对象、借用日志、片段拼接、错分派、混批、缺快照和保护组注错。

| 固定顺序 | 清除同步开关，实派 batched | 同步开关为 1，实派 sync |
| --- | --- | --- |
| 原 M | 至少 1 条指定错误 | 0 |
| M 加单项 | 0 | 0 |

四格按行执行。只有表中结果且全部保护项通过才提请单项评议。四格完整且全零仅记未复现。层缺失、超时、意外诊断、资源越线、身份不符或缺件即停止相关批次并保留最后通过点。先找回同一作业原件，只有查明并修复环境或工具问题，经独立复核后才允许一次全新整批。不得补单格。无论结果如何，不开启第二项设备研究。

## 三批分账

- [首批 51959255810](https://github.com/Markhhyu/ClearRoll/actions/runs/51959255810/job/160648515504) 在链接选项检查停止，未进设备。原始完整命令缺失。Windows 当时只核构建。
- [历史复验 51961224486](https://github.com/Markhhyu/ClearRoll/actions/runs/51961224486/job/160654726477) 使用旧 M，记录为 1 / 0 / 0 / 0。沿用默认构建图只查询、两个正式构建都禁链接器增量依赖的处理。
- [本轮 52322946650，尝试 1](https://github.com/Markhhyu/ClearRoll/actions/runs/52322946650/job/161822315249) 使用本卡冻结的 M。采集提交 [e0c4f82a](https://github.com/Markhhyu/ClearRoll/commit/e0c4f82ada875913f955c2123a11b242ca0a219b)，PR 的 CI 临时合并提交 `b244a6565003e6846f5f1138b8b9da850e5ed2de`。无补测或拼批。

## 核对当批原件

1. [作业入口](https://github.com/Markhhyu/ClearRoll/blob/e0c4f82ada875913f955c2123a11b242ca0a219b/.github/workflows/imaging-fill.yml#L35-L116)单独抽出 #387 步骤，以免联跑其他设备研究。全长 M 检出到 `build/m-fill-source`，只将临时驱动的 `MAIN` 从旧值改到本轮 M。CMake 3.31.6，Ninja 1.13.2，GNU 13.3.0，glslang 15.1.0，Mesa 25.2.8，验证层 1.3.275.0。仅查询的默认图含 `--dependency-file`，两条正式链接均无此项，不据此追认首批失败原因。
2. [独立核验程序](../../scripts/fill-study/independent_check.py)在同一作业中只读实物，重新计算两份源码、程序、静态库、资源、编译及链接摘要。每侧 697 项源文件，只差登记文件，282 项资源摘要同为 `c701ed2c…`，两程序分别为 `f6af8292…` 和 `a43decc9…`。同时比对 M 特有的本地化文件与宿主源码，避免仅凭 GPU 文件误认旧版。运行库由原驱动逐例前后核对，独立程序只核其清单。
3. 每格退出 0、标准输出空、四对快照完整。原探针内部通过所有严格数值断言。四份层日志各有本例激活和预期空缓存信息。唯一冲突记录中 `0x50000000005` 在对象头、读取和对象尾一致，绑定 0、索引 0，写屏障 0，序号 4、重置号 17。其余三格无错误。独立复核人另查实际作业、链接和归档的四份原流。原有 6 项测试、独立正例、重复计数、无冲突、三保护组污染、六种消息改写和两侧链接负例均通过。

| 进程 | 实派 | 层日志字节 | 指定冲突 | 快照对 |
| --- | --- | ---: | ---: | ---: |
| main-batched | batched | 1611 | 1 | 4 |
| main-sync | sync | 929 | 0 | 4 |
| delta-batched | batched | 937 | 0 | 4 |
| delta-sync | sync | 931 | 0 | 4 |

M 的[清零](https://github.com/Markhhyu/ClearRoll/blob/86eddf402de0ba116ff5ece3c51d6d1ed70b0df3/engine/src/gpu/vulkan_gpu.cpp#L881-L888)只记批次传输写入，而现代路径的[后续计算分派](https://github.com/Markhhyu/ClearRoll/blob/86eddf402de0ba116ff5ece3c51d6d1ed70b0df3/engine/src/gpu/vulkan_gpu.cpp#L1192)查询各缓冲的历史。单项让清零目标进入同一份记录。撤去此差异即回到原 M 源码，不涉及修改开关、提交预算或节点 flush。没有动态撤回或独立第二次设备运行。

## 复查和退出

- [归档 18061711949](https://github.com/Markhhyu/ClearRoll/actions/runs/52322946650/artifacts/18061711949) 的 ZIP SHA-256 为 `56451b2d314396dd2f000948eb123cd43dae4094c82b2f75f5ea8f8475625e1c`。下载件与服务端摘要相同。原 ZIP 及作业记录另行保留，CI 附件预计 2027-01-11 到期。在原包内从 `batch.txt` 对应提交和尝试，核 `m-fill/sources.json`、两侧编译与链接、四组流及回执，最后看 `independent.txt`。可执行文件与静态库仅在作业现场核过，不在下载包中。
- [库内摘录](M-FILL-R4.json)保留 27 份原始文本，包含完整层日志、设置、标准流、进程回执和构建摘要。较大的源清单、编译数据库和命令图只存摘要。用本轮 Linux Python 3.15.3 在仓库根目录执行 `python -B scripts/fill-study/replay.py`，预期 1 / 0 / 0 / 0，四个跨组替换均被拒绝。这只回放证据，不重建设备或重新采样。后续提交已撤下一次性设备入口。
- 本轮一个合成问题已达到判别目标，结束同条件采集。未验证真实硬件、Windows、Vulkan 1.0、旧作、取消、导出和可见画面，不能据此推断历史崩溃或用户损失。若产品另行立项，需从届时 M 独立准备单项和撤回，逐平台核验实际路径与上述兼容回归。无新条件不复开。
