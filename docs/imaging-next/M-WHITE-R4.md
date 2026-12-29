# 第四版第三轮 · 同名材料换版的桌面入口

2026-12-29 · CR-R4-R3-948F · [研究 PR #457](https://github.com/Markhhyu/ClearRoll/pull/457) · [第四版](REVISION-4.md) · [原判据](../../scripts/white-desktop/PLAN.md) · [采集前补充](../../scripts/white-desktop/I1a.md)

**结论**　旧作能锁定已安装的材料版本。交替打开引用不同版本的图时，M 正确加载了目标材料，却复用了前一版建的整张表，影响完整预览和当前图 TIFF。仅在依赖参考光时把光谱纳入键，两个方向的偏差都归零。撤回在构建核验时停止，未证明撤回会恢复偏差。**暂停，保持草稿，不提名。**

## 这次要分清的三件事

**升级、换图与重选。** [#416](https://github.com/Markhhyu/ClearRoll/blob/f453c84b31515705a1dd05c5acdbc3f54737b0b2/docs/imaging-next/WHITE-ROUTE.md)做过后端安装和模拟端口派发。升级会改变目录中的活动版。旧作还能引用保留的版本，编辑时[同片名保留已有引用](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/filmActions.ts#L91-L103)。所以旧图重选同名片种是负控。需要由第二张图在新目录下选片，保存后交替打开，才能把目录升级与实际切版分开。

**装入哪版、复用哪张表。** [#418](https://github.com/Markhhyu/ClearRoll/blob/d04b1391e39588f85cdba7e63745b1f98c0d4f63/docs/imaging-next/WHITE-OPEN.md)的 CPU 建表证明预热也能留下整表，但 Windows 宿主在空载准入时停止。M 普通打开仅在[未命中预取时](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/session_handlers.cpp#L1222-L1263)并发预热。桌面没有独立的预热操作。本轮只接受打开内部实际记录的预热及其后正式取表。光源名、缓存实例、四槽顺序、表对象及全表指纹相互核对。每次进程重开要重新建立归属。

**查看、当前图导出与池化导出。** [#421](https://github.com/Markhhyu/ClearRoll/blob/b2984e19a9766ceb06504c14d029beec958efc5b/docs/imaging-next/WHITE-KEY.md)直接调用旧宿主，TIFF 可复用当次印相。当前桌面的[池化导出](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/exporter.ts#L439-L493)会去掉编辑会话标识。多个逻辑通道共用一个后台宿主，[在 GPU 锁内应用当前任务的根](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/export_handlers.cpp#L1019-L1034)，再新建会话。三路分别用本路的冷开结果，池内按实际执行顺序，禁止用排队次序替代。

## 冻结的路径与对照

- R 为 `80f4948a`。从用户给出的 `67077107` 先刷新至 `05eefb82`，#451、#452 影响同步明细和定调确认。[准备检查](https://github.com/Markhhyu/ClearRoll/actions/runs/52480435561/job/162353392719)仅验源码锚点、夹具和 Web 构建。采集前 #440 合入，测试桥增加批量路径保护，导出须通过[目标与回执核验](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/exportDelivery.ts#L89-L135)。按 I1a 从 [M 073a7ad7](https://github.com/Markhhyu/ClearRoll/tree/073a7ad7195c9939ae7f5f52f26ca4d997377149) 重新导出。两个静态任务亦已复核此基线。
- 与旧 M `824f5f5e` 相比，[材料根解析](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src-tauri/src/packs.rs#L175-L206)增加可选的片名和阶段限制。普通打开与[导出准备](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/recipePrep.ts#L87-L99)仍按固定引用解析。[切版重发](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/sessionRuntime.ts#L230-L279)、[整表键](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/core/setup_cache.cpp#L31-L68)、`profile.cpp`、`pipeline.cpp`、`engine.cpp` 和 `export_handlers.cpp` 文件未变。宿主打开和重解码的变化涉及镜头校正，不能凭相同键推断桌面已复现。
- [采集候选](https://github.com/Markhhyu/ClearRoll/tree/46d9d3d33f4d6bd33e4780e2497d6e17921cfc93/scripts/white-desktop)只在托管环境临时导出的 M 中加入自动操作和旁路记录。用真实设置页相同的 `packPort.install` 进度接口和目录刷新操作，直接给出本地 ZIP 路径，跳过文件选择框。用测试桥打开、选片、设参和导出，不手写侧车、索引、根列表或请求结果。按提交对象、宿主会话、代次和请求追踪号验帧，不验屏幕显色。
- A、B 来自 Andrea Volpato 的 [spektrafilm](https://github.com/andreavolpato/spektrafilm) 公开 50D [随包数据与署名](../CREDITS.md)，沿用 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)。仅改片名为 `custom`，B 再把 D55 改为 D65。两个 payload 与 #416 的摘要相同。额外冲突包把 B 内容报成已装 A 的版本号。预期拒绝且索引逐字节不变。
- 受支持的预览长边设为 1080，源为 1104×72 的同字节合成 PNG，每版第二路径用于同版或池化对照。完整适屏要求原尺寸、`full`、RGBA16、无 ROI 且无打样。每个出口的比较分母是 79,488 个像素、238,464 个 RGB16 分量。PV1、2383、默认自动曝光、种子 948，关闭颗粒与眩光。宿主默认批调度，单一 CPU Vulkan ICD。只在复现满足判据后允许在隔离副本更改整表键并撤回。

[RAW-01 后续首差单](RAW01-ENTRY-R4.md)和 [C1 身份用例](C1-ENTRY-R4.md)只交静态准入。没有接触真实照片，未启动对应实验，C2 仍暂停。

## 分工、预算与边界

本轮在 Orca 的同一主控会话采用专项独立验证。Codex 主控负责实验、隔离、集成和唯一一份 PR。独立 Codex 在看到本轮数据前登记反例并写独立核验器，按原件复核。另两位 Codex 在不同工作树只写 [RAW-01](RAW01-ENTRY-R4.md) 与 [C1](C1-ENTRY-R4.md)。两项与桌面研究并行，互不写入彼此的文件。研究作业按前置条件串行，桌面进程逐个退出并确认宿主排空后才进入下一序列。没有本机设备试验。

重启按 [I1b 核准的采集提交](https://github.com/Markhhyu/ClearRoll/tree/2e6df20f73200d8f8cbade1245b14758f52a6f22/scripts/white-desktop)从零开始。每次桌面启动使用新的 HOME、WebKit 数据目录、工作目录、缓存和宿主，批内保留测试数据目录中的安装索引、材料和已保存作品。不清系统页缓存。首开先核实际预热步骤，再核打开时的正式取表。每条路径只和同一目标在本批、同一出口的冷开比较，统计顺序为逐行 RGB，首差从 0 起算。所有差异使用 16 位原码值。两条路径共用编辑会话，当前图导出是否复用印相按 `print_cached` 另记。两条都命中不等于两次独立建表。

## 第一批停在同版 AA 的批处理回退

[52481339145 · study](https://github.com/Markhhyu/ClearRoll/actions/runs/52481339145/job/162356718494) 从零构建，用时 1,035 秒。入场独核通过。原记录 5 次打开、9 次自定义材料查表，升级后新图锁 B，旧图及重选均锁 A。入口中 D65 命中了原先 D55 建立的表。各自冷开时，整表键指纹相同（`cb17d0cde18e0ee0`），表的内容指纹不同（`1b52bf809498fd09` 与 `5b3c133f7b27d4c9`）。这是进一步查像素的理由，单凭查表无法判定成片。

最后通过点 `base/B/checked`。AA 向正常批处理请求两个通道，两项均返回 written，实际 `workers=1`。桌面退出码为 0，但 UI 报 `Error: pool route`，缺少 done，采集器退出码为 1。未把 AA、BB 或任何后续对照计作首批通过。抓取的峰值单宿主 RSS 225,013,760 字节，最低可用内存 14,836,142,080 字节、磁盘 84,804,890,624 字节。没有耗尽内存或磁盘。

1. `device` 为 CPU 型 llvmpipe。[M 只对独显返回 Vulkan 堆容量](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/gpu/vulkan_gpu.cpp#L707-L715)，[值为零时不写字段](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/pipeline/engine.cpp#L605-L610)。`base/AA/30736.trace` 的 21 号回复有可用内存、总字节和峰值字段，缺少 `device_heap_capacity_bytes`。
2. [预算函数](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/poolBudget.ts#L26-L39)在这个条件下固定返回单通道。[批量调度](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/batchRunner.ts#L61-L91)不会调用 pool.ensure。此批只有一个交互宿主，无 `--pipeline` 进程。22 号任务无编辑会话、重新打开源图，23 号任务带 s2。两项都不能当成池化结果。
3. **结束此环境的池化路线**。这项限制独立于本次测试图尺寸，不能推广到独显。只有换到另获准且满足产品预算的独显环境，才能再评两条逻辑通道、同一后台实例的真实 GPU 顺序及交付。没有注入容量、绕过预算或强制开池。

首批工具把池化不可达也当成交互路线失败。按 [I1b](../../scripts/white-desktop/I1b.md) 先用封存的失败批做离线反例。只给 [M 原预算函数](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/poolBudget.ts)单独传缺值、零、充足这三种输入，期望分别为 1、1、2，最后一项是纯函数对照，不能证明实际双通道可达。独核还应拒绝把本批认成池化或完整矩阵。

[离线回放 52485016038](https://github.com/Markhhyu/ClearRoll/actions/runs/52485016038/job/162368714949) 经独立核验。首批 51 个文件摘要全部匹配，清单另列的 `entry/Packs/.lock` 为空，首批归档未包含该隐藏文件。核验器只接受这一个已知遗漏，不补造。原函数结果 1 / 1 / 2，12 个反例均遭拒绝。首批冷开 A 对 B，预览差 224,813 分量，首差 1、最大 8,516，当前图 TIFF 差 238,284 分量，首差 0、最大 3,144。AA 已记录的交互输出与冷 A 相同。这里只用来验证工具能区分回退和控制，未补算首批通过。

## 交互重启的结果

[52485310599 · study](https://github.com/Markhhyu/ClearRoll/actions/runs/52485310599/job/162369850820) 的入场、原版及单项对照均在同一托管作业内从零完成。Ubuntu 24.04、Mesa 25.2.8、llvmpipe LLVM 20.1.2，宿主 Vulkan 1.2 FP32。首开前无对应驻留表，打开时执行 profiles、pipeline、kernels，随后正式查表命中同一对象。基线 A 的 D55 和 B 的 D65 实际从不同版本的根加载。冷开二者的表指纹不同，键指纹相同。ABA 中步取到先建的 A 表，BAB 中步取到先建的 B 表。实际目标的引用和加载光源均正确。两次中步成片均有别于目标冷开和前一版整帧。

下表以各自出口的 RGB16 分量记录。每格依次是不同分量数、首差下标、最大绝对差，0 表示全部相同。冷开 A 与 B 互比只用于证明有区分度。其余各格和目标版的基线冷开相比。

| 对照 | 完整预览 | 当前图 TIFF16 |
| --- | ---: | ---: |
| 原版冷 A 对冷 B | 224,813 / 1 / 8,516 | 238,284 / 0 / 3,144 |
| 原版 ABA 中步 B | 222,912 / 1 / 1,916 | 237,739 / 0 / 492 |
| 原版 BAB 中步 A | 223,468 / 1 / 2,217 | 237,890 / 0 / 520 |
| 原版同版、首步、切回 | 0 | 0 |
| 单项 ABA 中步 B、BAB 中步 A | 0 | 0 |
| 单项冷开、同版、首步、切回 | 0 | 0 |
| 撤回 | 未采集 | 未采集 |

对照只在隔离导出副本应用 [#421 单项](../../scripts/white-desktop/effective.py)，在实际依赖参考光的条件下把归一光谱写入键。改前与改后源码摘要受核验。A 和 B 此时分占不同的键，中步各建对应的表，回到首版仍命中该版原表。原版 24 个输出中 4 个偏离，单项 24 个输出均等于自己的同路冷参照。24 份交互导出均为 `print_cached=true`，没有由本次导出证明另一次独立重建。完整预览与 TIFF 的输出编码及处理不同，分量差不能跨出口直接比较，也不能推断肉眼可见程度、用户发生率或性能收益。

### 撤回触发硬停止

原版、单项、撤回三个 `spk_core_setup` 均真实运行且通过。最后通过点为 `effective/BAB/checked`。在将 `withdraw/build` 记为通过之前，采集器比较了 [全部构建摘要](../../scripts/white-desktop/trial.py)。还原后的原始及观测源码、桌面程序、宿主、设置转储程序和 338 份资源均恢复。1,672 个对象中只有 `engine/CMakeFiles/spektralab_core.dir/src/core/setup_cache.cpp.o` 的摘要从 `ceffad2e…` 变为 `f3684d70…`。采集器报 `withdrawal drift` 并以状态 1 退出，未启动撤回桌面。未留该对象的字节或完整编译命令，无法确定原因。宿主字节相同不能代替原定的全部对象一致和故障再现。

**暂停。** 同名跨版错误复用已经在这条桌面交互路径上影响成片。单项结果支持继续调查整表键。缺少撤回成片证据，不提名、不移植、不追加同类样本。两批额度耗尽。只有另获预算并能先证明同工具链洁净重建可重复、保存对象与编译命令、完成原复核人的新准入，才考虑从头重跑。若入口、键或预热语义已改，应先重新判断问题是否仍成立。

两次采集作业分别为 1,035 秒和 919 秒，含构建。桌面验证步骤分别为 40 秒、137 秒。重启采样单宿主最高 RSS 235,655,168 字节，可用内存和磁盘最低 14,783,590,400 与 84,728,741,888 字节，最后记录的证据量 51,473,838 字节。两批都以失败结案。计入准备、两次前置检查和两次离线回放，至交付前共 2,093 作业秒，未达 180 分钟总限。未验证独显、Windows、屏幕显色、独立预热、真实 RAW、项目登记和实际作品质量。

### 实测后主线变化

从 `073a7ad7` 到 [`39bc2aad`](https://github.com/Markhhyu/ClearRoll/compare/073a7ad7195c9939ae7f5f52f26ca4d997377149...39bc2aade2efccdf377723a62162a53331f1206a) 又合入 #453、#454、#455、#456、#458、#461、#460、#462、#465，涉及审片、评分、桌面控制、项目及输出路径核对等。检查了 Rust 注册、库状态及项目相关差异。`engine/`、`packs.rs`、会话运行时、测试桥、导出器和预算函数均未改。动态数据只属于被冻结的 M，不能证明后续主线的其他行为。R 仍为 `80f4948a`。

[离线复算作业](https://github.com/Markhhyu/ClearRoll/actions/runs/52488232523/job/162379542201)从同一重启批 140 份原件生成[部分回执](M-WHITE-R4.json)和[独立复核记录](M-WHITE-R4.audit.txt)。主控使用原 OpenCV 对照，独立读取器拒绝了 23 个反例，逐条重建缓存归属、直接解析 TIFF 条带、ICC 与完整帧。两者均保留停批身份。

## 原件与复核入口

| 单批 | 采集提交 | ZIP SHA-256 |
| --- | --- | --- |
| [首批停点](https://github.com/Markhhyu/ClearRoll/actions/runs/52481339145/artifacts/18129535917) | `46d9d3d3` | `74d84a48ab25d7a0c08ba5fe869d1509089e64d7f163d24614f8cc4cbc0f8510` |
| [交互重启](https://github.com/Markhhyu/ClearRoll/actions/runs/52485310599/artifacts/18130388191) | `2e6df20f` | `cc69cd787e2c052d2887fa9afd81bd92bee2cb91b7d3851a8529406246e4ab0a` |

GitHub 归档保留至 2027-01-28，另留同摘要归档。按上表核对原 ZIP 后分别解压在两个空目录，保留隐藏文件和 LF。只用解压原件，不指向应用目录。以下是隔离 Linux 中的只读回放，使用小端 Python 3.11 以上，主控帧复算另需 NumPy 与 OpenCV，独立读取器只需标准库，未启动宿主。无原件时仅核随库回执。

```sh
python3 -B scripts/white-desktop/replay.py
python3 -B scripts/white-desktop/replay.py 52481339145 "$STOP"
python3 -B scripts/white-desktop/independent.py "$STOP" --stopped
python3 -B scripts/white-desktop/replay.py 52485310599 "$RESTART"
python3 -B scripts/white-desktop/partial.py "$RESTART"
```

约两分钟可先看 `progress.jsonl` 最后一行，再查 `entry/index-*.json`、`entry/Packs`、`ui.jsonl` 与同进程 `*.trace`。按 open 请求、load、lut、warm、正式取表、render_view、export_frame 顺序串到 `*.rgba` 和 `out*/`，用 `desktop.log` 逐条核原始事件。首批应只确认 B 后停在 AA，不能作为完整批通过。重启应核出 48 个已记录输出和唯一对象差。完整核验器 `independent.py "$RESTART"` 应拒绝签收。
