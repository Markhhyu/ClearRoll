# ClearRoll 开发指南

ClearRoll 是 Windows / Linux 桌面胶片暗房，版本见 `desktop/package.json`。从[文档导航](docs/README.md)查专题。修改前看 §5 的数据保护和 §7 的变更与发布要求，按 §3 选择验证。

## 一、成像与自动化

### 1. 成像数据来源

- 特性曲线、密度、颗粒、偶合器、光晕、滤色片和扫描参数须可追溯。优先采用厂商数据表，其次查论文、标准和参考实现。按[数据来源](engine/resources_product/NOTICE.md)记录依据与方法，估算标为 `estimated`。与上游的差异须命名、解释并补回归测试。
- 场景动态范围压缩在胶片前处理，输出余量在放相后处理，最终观感由 Layer 2 调整。禁止改实测胶片或相纸数据掩盖其他阶段的问题。
- 保持 81 × 5 nm 光谱网格、对数曝光轴、中灰探针和节点边界 `flush`。`engine/tests/parity_upstream.py` 的浮点误差和离群比例上限分别为 `3e-5`、`1e-5`。

### 2. Agent 操作与 MCP

编辑、审片、对比、导出等核心操作须能执行、读回并验证。先复用[桌面测试桥](desktop/src/app/testBridge.ts)及 [CLI / MCP](desktop/AGENTS-CLI.md)，不足时补对应接口、schema、测试和文档。纯布局、文案或焦点变化用界面测试覆盖。核心操作缺少可复跑的验证路径时不合入。

- 设计选片、定调、逐张微调和批量交付时，评估能否通过 MCP 串联整组流程。优先组合现有工具，与手动流程比较人工步骤、总耗时、成片质量和误操作风险，再结合维护成本决定是否新增接口、自动化到哪一步。
- 先验证预览和人工确认，再评估无人值守处理。批量写入须限定授权对象与操作，能逐张核对结果、取消和恢复。遇到判断不可靠、版本冲突或超出授权的项目，保留原状并交给用户处理。只有端到端实测证明收益稳定、风险可控，才考虑在获准范围内自动执行。

### 3. 研究收益与停止条件

- **先看新增收益。** 提议或继续优化、研究前，明确用户问题、当前基线、值得采用的最低改善或须排除的风险。估计下一轮即使成功，完整操作能改善多少，成功与失败分别会改变什么决定。结果不改变取舍或收益不抵成本时，停止并不再推荐续测。
- **收益小或不确定时，必须在对话中列明。** 追加投入前向用户简列预期收益及依据、继续与停止的风险、预计新增时间（含实现和复验）、其他成本（设备、维护、会推迟的工作），给出继续、暂停或结束的判断及理由。即使决定停止也要说明。区分实测和估算，无法估计时注明原因。只有证据充分、收益明显且风险可控时，才可省略这份明细。
- **主动做决定。** 在已有授权和预算内自行取舍，无需等用户回复。收益不明时，仅在低成本对照可能改变决定时才做。超出授权或触及须确认的变更仍须先确认。
- **同一问题共用预算。** 开始前限定时间、样本和设备用量。跨轮次、子任务和并行人员累计，拆题、换方案或加人不重置预算。
- **看完整结果。** 性能计入准备、排队和收尾，兼看常用批量的累计等待和偶发卡顿。画质看同条件样张，正确性看可复现反例。局部跑分提高或接近目标线不足以续测。不得为收尾降低判据，或跳过画质、文件完整性、编辑安全和兼容性等必要验证。
- **在原记录中收尾。** 对照目标和累计投入，写明结束、暂停、提请产品评估或继续的理由。达标或收益不足即结束，预算耗尽、条件缺失或重复试验无法区分方案时暂停。保留基线、失败证据和重启条件。继续或重启须说明哪些新证据可能改变决定、为何值得追加投入及剩余或新增预算。

## 二、代码与资源

- `desktop/` 使用 Tauri 2、React、TypeScript 和 Rust。桌面端经管道调用 `engine/host/` 的 `clearroll-host` 处理 LibRaw 解码和文件输出。智能消除由独立的 `clearroll-inpaint-worker` 执行。运行时不依赖 Python。
- 胶片渲染只走 C++20 和 Vulkan Compute，入口为 [pipeline.cpp](engine/src/pipeline/pipeline.cpp)。ABI 边界保持 `noexcept`。[架构说明](ARCHITECTURE.md)参考 §1–§3 和 §7.7，历史实验须对照当前实现。
- 主体分割走 ONNX Runtime。**BiRefNet Lite 和 ISNet 可同时安装，只能启用一个**。Windows 自动模式优先 DirectML，可回退 CPU。以 `subject segmenter` 日志确认实际模型和后端。
- 改通信字段时，同一提交同步 [API](API-SPEC-callable-render-service.md)、[宿主协议](desktop/HOST-PROTOCOL.md)、[类型](desktop/src/shared/protocol.ts)、`params_schema` 及两端测试。比对真实 `hello` 和 `capabilities` 响应。
- 桌面分层见[前端规则](desktop/docs/ARCHITECTURE-RULES.md)，Windows 构建见[移植说明](WINDOWS-PORT.md)。改动 `main.cpp`、`session.ts`、`RightRail.tsx` 或 `Canvas.tsx` 时按职责提取相关模块。
- 双语文案在 `assets/i18n/`，胶片目录由 `scripts/gen-stock-catalog.py` 生成到 `assets/FilmStocks/`。依赖须兼容 GPL-3.0-or-later，胶片、相纸和冲印 LUT 保留 [CC BY-SA 4.0 独立署名](docs/CREDITS.md)。

## 三、构建与验证

从仓库根目录运行基础检查，再按影响范围叠加下列验证。具体命令、环境差异和专项套件见[验证清单](docs/VERIFY-CHECKLIST.md)。

```powershell
node scripts/check-versions.mjs
node scripts/check-hygiene.mjs
node --test scripts/guardrails.test.mjs
```

| 改动 | 提交前验证 |
| --- | --- |
| 文档、脚本、截图 | 核对事实、链接、示例与渲染，脚本示例核对实际输出。 |
| 前端与交互 | `npm --prefix desktop run check`，按影响跑 Playwright 和真机操作。 |
| CLI / MCP | `npm --prefix desktop run build:agent`，核对命令、参数、状态读回及涉及的真实宿主路径。 |
| Rust / Tauri | 按验证清单跑 Clippy 和 `cargo test --locked`，进程、协议、迁移及缓存补集成测试。 |
| 引擎、宿主、着色器 | 重建受影响目标并跑 CTest。成像改动加物理及参考图对照。显示或解码改动跑 `desktop/src/shared/surfaces.test.ts` 并真机看图。 |

### §3.5 真机证据

产品和研究的实拍测试只选当前主流微单，排除小众型号和非主流历史机型。依据近期用户使用情况或市场资料选择代表机型，在报告中注明理由。仅为覆盖受影响的 RAW 格式、分辨率或处理路径增加机型。缺少合适样片时标明未验证，不用范围外机型补位。合成用例可用于定位和回归，不能替代实拍验收。

交互、显示、渲染及 AI 画质变更须用隔离的真实桌面程序和获准的大 RAW 副本验证。记录宿主、样张条件、参数、结果和约两分钟的复核步骤。回归先复现再验证修复，提交信息记录实际检查。模拟网页只能验证界面和状态。

## 四、技术注意事项（Traps）

改动前按下表查阅[完整条目与历史实测](docs/ENGINEERING-TRAPS.md)。编号供源码和测试引用，不重排。

| 涉及范围 | 必查条目 |
| --- | --- |
| [光谱和颗粒](docs/ENGINEERING-TRAPS.md#光谱和颗粒) | Trap 1 固定随机性，Trap 2 处理缺测 NaN，Trap 6 主链保留 float32，Trap 8 验证偏度，Trap 9 检查分块接缝，Trap 13 紫色重建误差 |
| [色彩和冲印](docs/ENGINEERING-TRAPS.md#色彩和冲印) | Trap 11 编码等价性，Trap 12 场景线性 ProPhoto RGB，Trap 21 中灰用 sRGB，Trap 22 参数边界，Trap 30 曝光补偿，Trap 31 彩色宽容度 |
| [Vulkan 和性能](docs/ENGINEERING-TRAPS.md#vulkan-和性能) | Trap 17 同会话交错测量，Trap 18 缓冲与缓存，Trap 19 保留 flush，Trap 20 矩阵方向，Trap 36 提交预算与设备丢失 |
| [协议和验证](docs/ENGINEERING-TRAPS.md#协议和验证) | Trap 15 真实协议差异，Trap 16 覆盖目标分支，Trap 23 解码方向，Trap 24 临时 Storage，Trap 26 核实执行范围 |
| [桌面与文件](docs/ENGINEERING-TRAPS.md#桌面与文件) | Trap 27 画布叠加色，Trap 28 读取实际色域，Trap 32 输入框快捷键，Trap 33 各表面裁切与旋转一致，Trap 34 批量导出锁，Trap 35 编辑记录隔离 |

已归档编号为 3、4、5、7、10、14、25、29。Trap 7 中同色域 CAT02 矩阵的兼容要求仍须保留。

## 五、工程与数据保护

- 自动保存、缓存和测试不得写入原片目录。测试优先用合成图，实拍原片只读，私人样片不得上传或入库。隔离 `CLEARROLL_TEST_DATA_DIR`、`APPDATA`、`LOCALAPPDATA`、`WEBVIEW2_USER_DATA_FOLDER` 和测试用 Storage。本机路径、硬件与代理配置只放在未入库的 `AGENTS.local.md`。
- 子进程须有超时、父进程异常退出回收和统一 stderr 日志。磁盘缓存和日志须限量或轮转。
- 指针、滚轮和拖动用局部预览，避免逐事件触发全局写入、React 更新、同步布局或全量 SVG 重建。结束时提交的交互验证移动期间零全局写入，实时联动验证节流频率和最终值。
- AI 画质变更用小主体、多人、复杂背景、逆光及高像素 RAW 做目视对照。缓存或调度优化固定输入、参数和种子，核对像素、复用、耗时、取消和超时。出现画质差异按画质变更验收。
- 界面与 `screenshots/` 不符时在提交中说明。替换 `Screenshot_English.webp` 或 `Screenshot_ZH_HANS.webp` 须先获准，禁止重采样 1:1 颗粒样图。

## 六、验证报告

[统一验证脚本](scripts/agent-verify.mjs)生成的报告保留已执行、未执行和复核方法三部分。核查 `verify-report.json` 及对应提交的实际 CI 作业，区分通过、失败、跳过和模拟验证。只收集用例、零用例或缺少真实宿主均不能算作真机通过。

## 七、变更确认与发布

### 需提前确认的变更

新增 AI 推理或后处理方案，改变成像模型、高频交互架构或子进程生命周期，或扩大联网、数据写入或删除范围时，先向维护者说明影响、保护措施和验收方法。获准后实施，按 §3 和 §5 验证，通过 PR 交付。

### 打包与发版

- 获准打测试包后，按指定提交和平台集中构建，保持 `publish_windows=false`。正式版和预发布须另获明确授权，之后才能改版本、写正式条目、推标签、创建或发布 Release。
- 按[发布手册](docs/RELEASE-RUNBOOK.md)和 [RELEASES.md](RELEASES.md) 执行。发布说明按语言、变更类型、功能大类、条目排列，中文在前，五级标题用 `&emsp;` 缩进。两种语言都要覆盖全部 PR 和直推提交。发布后回读正文和附件，验证更新与下载。
