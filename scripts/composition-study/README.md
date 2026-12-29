# #391 · 当前主线默认批调度下的合成对照

## R2-391-v1 · 先登记，再采证

第四版第二轮仅检查普通笔画的构图正确性。M 为 `c03f20d31079bd78f83a27a2c83254439b3860a7`，R 为 `f5794a09dd7d4dd31acd4df8963369ccbf7f163c`。实现和集成由主控负责。独立 Codex 先冻结反例、预算和停止条件，再从原始文件验收。历史依据见 [#391](../../docs/imaging-next/M-COMPOSITION.md)、[同目标判据](../../docs/imaging-next/VALIDATION.md#b1b2--同一构图通过两条操作路径到达) 和 [第四版](../../docs/imaging-next/REVISION-4.md)。

**能改变判断的证据**　只有原版在默认批调度下复现、单项消除其指定错误且未消除另一错误、无关对照不变、撤回恢复、独立复算成立，才支持将该原因单独交正确性评议。无组合臂。不修改产品树、清零同步、缩略图、参数默认值或素材。未复现时不报修复。不作产品提名、性能收益或实拍判断。

- 原版 M、仅缓存 C、仅网格 G、撤回 U。用 #391 的逐字节算法分别应用缓存 6 块与网格 4 块，每次逆向还原。使用同一临时 Ninja 构建目录和依赖，保存每份新链接的宿主和清单，增量编译检查引擎对象确实重建。撤回要求与 M 源码、对象和宿主摘要相同。每次均比命令和资源，运行两个指定 CPU CTest。
- 单一 GitHub 托管 Ubuntu 作业限 60 分钟。仅首个草稿事件一次，四臂串行，各一个新宿主，13 个隔离会话、23 次渲染请求（含一次取消）。每宿主限 119 秒，采样峰值 RSS 限 2,560 MiB，系统可用物理内存和有限 cgroup 余量至少 6 GiB。记录剩余交换空间、提交差和 overcommit 模式，严格提交模式另限提交差至少 6 GiB。Linux 非严格模式没有与 Windows 等价的提交保证。监测子进程，记录退出和日志排空。单 llvmpipe、Vulkan 1.2、FP32、批调度日志，禁用管线磁盘缓存，保留 CPU 驱动公布的缓冲上限。
- 预览沿用 [合成夹具和参数](../../engine/tests/imaging_next/baseline/composition.py)。320×240 非对称图，PV2、50D 与 2393、种子 12403、关闭随机效果和片边日期、恒等源几何。192×144 RGBA16。A 裁框左上 (0.10, 0.15)，F 仅水平翻转，P 仅平移至 (0.30, 0.25)，宽高均为 0.60。每个目标各有无笔和有笔冷参照。冷指独立新会话首次渲染、印相未命中。有笔时首次上传，重复命中，切回与 A 冷帧全等。A→A→F→A 与 A→A→P→A 分开。健康笔心 (0.24, 0.29) 各轴误差不超过 0.03，半径 0.20 外零差。M/G/U 在变化时错误命中且对同目标冷帧非零差，F 笔心横轴约 0.76，P 残留横轴小于 0.03、纵轴约 0.123。C 变化和切回均重印，同目标逐字节一致。
- 首帧沿用 [optical_canvas](../../engine/tests/host_linear_print.py) 的 320×214 PNG、135 超扫、帧种子 7 和机身种子 3。334×309 ProPhoto 线性 RGB32F，预期网格 320×296。对照首次、再绘、重复，以及另开先无笔预热再加笔。M/C/U 首帧 320×214，随后恢复，首差须在笔心半径 0.20 内，G 首帧起与稳定有笔参照全等。无笔仅测灵敏度。
- A 与另一幅同尺寸 B 同时打开。发送 A 旧请求、指定进度号取消、B 新请求后才收回复。允许排队或运行中取消，分别记录。要求旧终态 cancelled 且无载荷，B 与重复及冷 B 字节一致且区别于 A。记录发出与收包次序。未验证桌面覆盖和输入事件。
- 只允许上述受控负例。预料外错帧、未知身份、版本漂移、设备或资源报警、控制不成立、证据缺失立即停相关批及依赖。保留失败和最后通过点。没有新条件、预算和独立复核不再启动，不补样、不拼批。未测主体、实际显示、旧作、打样、导出、硬件 GPU 及实拍。

## 首批停在撤回构建 · R2-391-v1-BLOCK1

[首批作业](https://github.com/Markhhyu/ClearRoll/actions/runs/52470080348/job/162319576758) 在撤回检查处停止。两次按字节还原成功，四组 8 项 CTest 通过，撤回对象和宿主摘要与 M 不同。未进入宿主采集，不能说已复现。保留 [原件](https://github.com/Markhhyu/ClearRoll/actions/runs/52470080348/artifacts/18124071376)，ZIP SHA-256 为 `978dca29c6e89cac872e57664c03d4bf6fe8a4159c292c03f651eabb4ae7c3c6`。

[构建信息](https://github.com/Markhhyu/ClearRoll/blob/c03f20d31079bd78f83a27a2c83254439b3860a7/engine/src/pipeline/engine.cpp#L732-L739) 把编译日期和时间写进对象。经原独立复核人确认，只准一次新的完整作业。先用 [admission.py](admission.py) 核旧批没有采帧，M/U 源、资源、命令一致，且只有 engine.cpp.o 变化。通过才在新构建中把编译时钟固定为 M 提交时间 1798524913，四臂核 hello.build_info，运行环境不传构建时钟。作业限 60 分钟，其余预算、判据和停止条件不变。不得排除时间戳所在对象或降低撤回要求。若再阻断，保留草稿并暂停。旧批不贡献新批任何样本。

重启前 M 前进至 [1160ca63](https://github.com/Markhhyu/ClearRoll/commit/1160ca63f76a57a27dca80e0655645bcd35813da)。#445 仅改桌面层。远端构建前复核祖先关系和全部输入树，保持 c03f20d3 的版本标识、归档与编译时间，重新执行全部研究检查。相同输入只能覆盖本实验的宿主部分。

## 离线复核

从仓库根目录使用 [R 的锁定 Python 环境](../../engine/tools/imaging_next/toolchain/pyproject.toml)。下列均为隔离测试环境内的子命令，Windows 按本机统一实验互斥入口与项目锁执行。无需打开宿主、照片或图形设备。

```text
python -B scripts/print-study/test_comp.py -v
python -B scripts/composition-study/test_controls.py -v
python -B scripts/composition-study/replay.py
```

前两条分别覆盖历史 10 项和新增 6 项离线测试。第三条核对仓内两份原始 JSON、88 帧摘要、4 个取消终态及 6 个替换反例。它不从摘要还原像素。

完整重算须先取[本轮报告](../../docs/imaging-next/M-COMPOSITION-R4.md)所列作业 52471640727 第一次尝试的原件，将整个 ZIP 解至新建的仓外目录，保留所有原始文件和目录名。下列占位符替换成解压后直接含 batch.txt 的目录。

```text
python -B scripts/composition-study/independent.py <evidence>
```

独立复算直接解析四组 rows.json、二进制像素、进程和构建记录，重建三份输入，核对同目标冷开、范围、变更集合与撤回，再拒绝 15 个定向反例。输出 JSON 中 C 的 changed 只有 flip2 和 pan2，G 只有 grid0，U 为空。首批作业 52470080348 仅有构建失败记录，单独用 admission.py 读取，不填入任何新批文件。程序检查文件内容和版本，证据来源另核作业、归档编号和摘要。

[原采集工作流](https://github.com/Markhhyu/ClearRoll/blob/0be88c1df112e9431e0c6bb72591e9cfec77158b/.github/workflows/imaging-composition.yml)只供复查。收尾已移除构建和设备采集入口。后续研究 CI 仅作离线检查。
