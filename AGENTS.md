# ClearRoll 开发指南

ClearRoll 是 Windows / Linux 桌面胶片暗房，版本见 `desktop/package.json`。从[文档导航](docs/README.md)查专题。修改前看 §5 的数据保护和 §7 的交付规则，按 §3 选择验证。

## 一、成像与自动化

### 1. 成像数据来源

- 特性曲线、密度、颗粒、偶合器、光晕、滤色片和扫描参数须可追溯。优先采用厂商数据表，其次查论文、标准和参考实现。按[数据来源](engine/resources_product/NOTICE.md)记录依据与方法，估算标为 `estimated`。与上游的差异须命名、解释并补回归测试。
- 场景动态范围压缩在胶片前处理，输出余量在放相后处理，最终观感由 Layer 2 调整。禁止改实测胶片或相纸数据掩盖其他阶段的问题。
- 保持 81 × 5 nm 光谱网格、对数曝光轴、中灰探针和节点边界 `flush`。`engine/tests/parity_upstream.py` 的浮点误差和离群比例上限分别为 `3e-5`、`1e-5`。

### 2. Agent 操作

编辑、审片、对比、导出等核心操作须能执行、读回并验证。先复用[桌面测试桥](desktop/src/app/testBridge.ts)及 [CLI / MCP](desktop/AGENTS-CLI.md)，不足时补对应接口、schema、测试和文档。纯布局、文案或焦点变化用界面测试覆盖。核心操作缺少可复跑的验证路径时不合入。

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

## 七、交付与发布

### 提交和合并

- 新增 AI 推理或后处理方案、改变成像模型、高频交互架构或子进程生命周期、扩大联网、数据写入或删除范围前，说明影响、保护措施和验收方法，确认后实施。
- 先核对分支、工作树、相关 PR 与文件归属。并行任务隔离工作树、构建和测试输出，不操作其他会话的工作区。只提交本任务文件，沿用仓库 Git 身份，缺失时停止并告知维护者。
- 文档、文案、局部界面和低风险小修复通过 §3 检查后默认**直推 `main`**。刷新 `origin/main`，确认仅含本任务提交，使用 `git push origin HEAD:main`。远端前进时先整合并重测，禁止强推。
- 较大功能、跨模块重构、上述需确认的改动及分支保护要求的变更**走 PR**。按独立验收目标拆分，必要检查通过且满足评审要求后，核对授权、目标分支和最新提交再合并。提交变化后重新核对。单次任务有明确交付要求时按该要求执行。

### 推送后的本地清理

直推成功或 PR 合并后，在本次交付内完成以下步骤。仅推送开发分支、PR 尚未合并时保留现场。

1. `git fetch origin --prune` 后确认提交已进入 `origin/main` 并核对 CI。本地 `main` 干净且可快进时同步。
2. 检查 `git branch -vv`、`git worktree list` 和最新指向，用 `git merge-base --is-ancestor <分支> origin/main` 确认本任务临时分支已完整合入。检查未跟踪与忽略文件，保护样片、实验结果、安装包和共享链接目标。
3. 从保留的工作树用 `git worktree remove` 移除本任务已闲置且干净的临时工作树，再用 `git branch -d` 删除对应本地分支。复查并说明遗留原因。保留主线、研究、存档、未合入、在用、归属不明或指向变化的对象。禁止强删，删除远端分支须另获授权。

### 打包与发版

- 日常提交不打包。测试包须单独获准，按指定提交和平台集中构建，保持 `publish_windows=false`。正式版和预发布须另获明确授权，之后才能改版本、写正式条目、推标签、创建或发布 Release。
- 按[发布手册](docs/RELEASE-RUNBOOK.md)和 [RELEASES.md](RELEASES.md) 执行。发布说明按语言、变更类型、功能大类、条目排列，中文在前，五级标题用 `&emsp;` 缩进。两种语言都要覆盖全部 PR 和直推提交。发布后回读正文和附件，验证更新与下载。
