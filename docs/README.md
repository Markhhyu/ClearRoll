# ClearRoll 文档导航 / Documentation Index

查找当前功能请先看 [4.0 使用说明](../README.zh-CN.md)和[版本记录](../RELEASES.md)。安装包验证与正式发布按[发布手册](RELEASE-RUNBOOK.md)执行。带日期的设计稿、测量值和归档记录对应当时的代码，可能与当前版本不同。

- **升级与联网**。Windows 默认检查正式版，下载与安装分两次确认。关闭方法见[隐私说明](../SECURITY.md)。
- **升级后模型包**。旧模型的兼容范围和验证方式见[内容包指南](../desktop/docs/PACKS.md#0-status)。
- **导出性能**。首次导出复用、进度和停止操作见[验证清单](VERIFY-CHECKLIST.md)。

**下一代成像引擎研发**　[第五版五条研究主线](imaging-next/REVISION-5.md#route-order) · [研究进度](imaging-next/BOARD.md) · [各线课题、证据与责任人](imaging-next/WORK.md#independent) · [方向复评与长期储备](imaging-next/WORK.md#next-two) · [逐路线签收](imaging-next/WORK.md#route-signoff) · [RAW 画质验收方案](imaging-next/RAW-QUALITY-V3.md)

**历史对照**　[第四版原始判据](imaging-next/REVISION-4.md) · [第三版与修订对照](imaging-next/REVISION-3.md) · [第二版存档](imaging-next/README.md) · [灰阶定标](imaging-next/RAW02G.md) · [暗阶反转与运行时查表](imaging-next/RAW02H.md) · [暗端 LUT 局部候选验证](imaging-next/RAW02I.md) · [修改范围与约束冲突](imaging-next/RAW02J.md)

---

**产品与研究分工**　[MCP 实验边界与单项回迁](imaging-next/MCP-BOUNDARY.md) · [12 月 27 日产品计划存档](product/ROADMAP.md) · [原整组修图验收](product/PHOTO-WORKFLOW.md)。现行产品方案随 `main` 的 `docs/product/` 维护。

**成像研究**　[12 月 27 日评审增补与当时排期](imaging-next/REVIEW-20261227.md) · [同日早期增补存档](imaging-next/CYCLE-20261227.md)。保留历版逐项验收和已冻结批次限制。现行排期与方向退出见[第五版](imaging-next/REVISION-5.md#review)。

## 一、入门与用户指南

| 文档 | 说明 |
| --- | --- |
| [中文首页](../README.zh-CN.md) / [English README](../README.md) | 安装、用 Kodak Vision3 50D 比较两种印片、常见问题与交流 |
| [胶片、相纸与致谢](CREDITS.md) | 内置胶片和冲印材料清单、数据来源、上游项目和第三方许可 |
| [`RAW-SUPPORT-20261029.md`](../RAW-SUPPORT-20261029.md) | RAW 支持范围、兼容模式 vs 高光扩展模式与已知限制 |
| [`DIFFERENCES.md`](../DIFFERENCES.md) | Windows / Linux 版与上游 macOS 版的差异说明 |
| [4.0.0 逐项更新记录](releases/4.0.0.md) | 215 个 PR 的中英文明细，按功能分类 |
| [`RELEASES.md`](../RELEASES.md) | 历史版本变更记录与正式发布流程 |

---

## 二、架构与协议契约（Active Specs）

| 文档 | 说明 |
| --- | --- |
| [`desktop/HOST-PROTOCOL.md`](../desktop/HOST-PROTOCOL.md) | Tauri 前端 ↔ `clearroll-host` 子进程二进制帧协议与全部方法契约 |
| [`desktop/docs/ARCHITECTURE-RULES.md`](../desktop/docs/ARCHITECTURE-RULES.md) | 桌面端六边形分层边界与 `npm run arch --strict` 依赖守卫 |
| [`API-SPEC-callable-render-service.md`](../API-SPEC-callable-render-service.md) | 渲染服务参数 wire 契约（`params.cpp` / `engine.cpp` / `protocol.ts` 共用） |
| [`CONTRACT-frontend-backend.md`](../CONTRACT-frontend-backend.md) | §1 wire 兼容与版本协商规则 |
| [`ARCHITECTURE.md`](../ARCHITECTURE.md) | **仅参考 §1–§3（光谱物理模型与管线）与 §7.7（表面一致性）**；其余 §0/§7 为上游 macOS SwiftUI/Metal 实现 |
| [`WINDOWS-PORT.md`](../WINDOWS-PORT.md) | Windows 移植架构变更、验收摘要与已知边界 |
| [`superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md`](superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md) | F2 生产基线与历史工作包。技术选型见[第五版](imaging-next/REVISION-5.md) |
| [`superpowers/specs/2026-12-10-clearroll-f2.1-architecture-spec.md`](superpowers/specs/2026-12-10-clearroll-f2.1-architecture-spec.md) | F2.1 架构方案评审稿 v1.2（基线 `b1a21f4` / #109）：五平面/五契约、P0/P1 发现、WP-2A/2B/2C-Spike 增量、F2 未完成项对账与 Phase 3 排序（**待评审**，不替代 F2 路线图） |

---

## 三、功能规格、性能与引擎构建

| 文档 | 说明 |
| --- | --- |
| [WP-3J 负片翻拍反转实验](superpowers/specs/2026-12-12-wp-3j-negative-inversion.md) | 离线合成验证、RAW 与扫描图配对采样、暗场和平场校正、Bayer 两组绿色读数诊断 |
| [WP-3J 双档背光的光谱漂移](superpowers/specs/2026-12-13-wp-3j-negative-spectral-drift.md) | 比较片边读数匹配时的三组反转误差，验证差分光谱出现负响应时的拒绝条件 |
| [`desktop/docs/PACKS.md`](../desktop/docs/PACKS.md) | L1 内容包规格，§3.2 说明已验签 LUT 的精确版本读取与回归测试 |
| [`desktop/docs/PERFORMANCE.md`](../desktop/docs/PERFORMANCE.md) | 性能预算、参考机实测基线与测量方法 |
| [`desktop/docs/WINDOWS-INSTALLER.md`](../desktop/docs/WINDOWS-INSTALLER.md) | Windows NSIS 安装包构建、依赖收集与 DLL 检查 |
| [`desktop/AGENTS-CLI.md`](../desktop/AGENTS-CLI.md) | 用户级 Agent CLI / MCP 接口说明 |
| [`engine/LINUX_WINDOWS.md`](../engine/LINUX_WINDOWS.md) | Linux 与 Windows 交叉编译、依赖与宿主运行指南 |
| [`engine/WINDOWS.md`](../engine/WINDOWS.md) | Windows 原生 MinGW 引擎构建说明 |
| [`engine/PORT_COVERAGE.md`](../engine/PORT_COVERAGE.md) | Vulkan 引擎相对 API Spec 的功能覆盖表 |

---

## 四、维护、发布与协作规范

| 文档 | 说明 |
| --- | --- |
| [`AGENTS.md`](../AGENTS.md) | 成像与自动化约束、验证入口、数据保护、变更确认和发布要求 |
| [`docs/ENGINEERING-TRAPS.md`](ENGINEERING-TRAPS.md) | 按主题查找源码引用的 Trap 编号、实测条件及回归要求 |
| [`scripts/agent-verify.mjs`](../scripts/agent-verify.mjs) / [`live-verify.mjs`](../desktop/scripts/live-verify.mjs) / [`testBridge.ts`](../desktop/src/app/testBridge.ts) | Agent 接管与全栈自测入口：按模式编排检查并报告通过、失败与跳过项、`CLEARROLL_TEST_BRIDGE=1` 状态/像素自省与真机 WebView2 CDP 套件 |
| [`docs/RELEASE-RUNBOOK.md`](RELEASE-RUNBOOK.md) | 发版步骤、6 个文件共 7 处版本值的同步脚本（`bump-version.mjs` / `check-versions.mjs`）与安装包验收 |
| [`docs/VERIFY-CHECKLIST.md`](VERIFY-CHECKLIST.md) | 本机 vs CI 差异、PR 作业触发矩阵、Parity 门槛与 DirectML 验收清单 |
| [`CONTRIBUTING.md`](../CONTRIBUTING.md) | 贡献指南、许可规范与提交前本地验证命令 |
| [`SECURITY.md`](../SECURITY.md) | 离线隐私边界与安全漏洞私有披露途径 |

---

## 五、历史阶段归档（`docs/archive/`）

> [!NOTE]
> 以下文档为历史移植、阶段验收与里程碑快照，**仅供参考历史背景，不代表当前主线状态**。

| 归档文档 | 历史内容 |
| --- | --- |
| [`archive/RAF-102MP-TEST-20261029.md`](archive/RAF-102MP-TEST-20261029.md) | 2026-10-29 富士 GFX100RF 102MP RAF 实测记录 |
| [`archive/PR23-INTEGRATION-20261029.md`](archive/PR23-INTEGRATION-20261029.md) | 2026-10-29 上游 PR #23 合入与回归记录 |
| [`archive/MACOS-MAIN-ALIGNMENT-CHECKLIST-20261028.md`](archive/MACOS-MAIN-ALIGNMENT-CHECKLIST-20261028.md) | 2026-10-28 Windows 前端对齐 macOS 阶段清单 |
| [`archive/WINDOWS-FILM-MIGRATION-PLAN-20261028.md`](archive/WINDOWS-FILM-MIGRATION-PLAN-20261028.md) | 2026-10-28 noFilm / CineStill 迁移计划 |
| [`archive/WINDOWS_MIGRATION_VALIDATION_20261018.md`](archive/WINDOWS_MIGRATION_VALIDATION_20261018.md) | 2026-10-18 Windows 完整迁移与预览切换阶段验收 |
| [`archive/WINDOWS_FULL_MIGRATION_PLAN.md`](archive/WINDOWS_FULL_MIGRATION_PLAN.md) | 2026-10-18 Windows 功能差距评估与阶段路线图 |
| [`archive/WINDOWS_WIDE_GAMUT.md`](archive/WINDOWS_WIDE_GAMUT.md) | 2026-10-12 广色域预览与并行 RAW 验证记录 |
| [`archive/WINDOWS_FEATURE_COVERAGE.md`](archive/WINDOWS_FEATURE_COVERAGE.md) | 早期 Windows 移植阶段特性覆盖记录 |
| [`archive/PORT_PLAN.md`](archive/PORT_PLAN.md) | 早期 Vulkan 移植交接计划 |
| [`archive/PORT_NOTES.md`](archive/PORT_NOTES.md) | 早期 Vulkan 移植流水日志 |
