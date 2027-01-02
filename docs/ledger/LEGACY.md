# 既有架构计划与遗留工作包

[回到台账](README.md) · [F2 原始 30 行](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L115) · [F2.1 评审稿](../superpowers/specs/2026-12-10-clearroll-f2.1-architecture-spec.md#L556) · [早期重构审计](../superpowers/specs/2026-12-10-clearroll-refactor-audit.md#L690)

原表的 23 个一级工作包含子项，按明细共有 30 行。27 行标记完成，3 行标记进行中。下表保留原文状态。完成一次可行性评估或开发自动化，不能推出功能已启用或现版真机通过。技术选型与现行优先级见[第五版](../product/ROADMAP-5.md)。

## 尚需决策或验收的部分

以下保留 F2 原任务和缺口。第五版按[当前范围](../product/ROADMAP-5.md#scope)执行。A-03、A-08 中历史作品跨版回放与升级暂缓，仍要验证当前作品锁定的材料、缺包拒绝、打样与导出一致。设备、协议与平台兼容要求不变。

**五线分工。** [研究交接](RESEARCH.md#independent)统一维护去向。A-02 接 RAW 成像。A-07 与 A-10 的交互部分接实时暗房，旧裁切算法因像素超限淘汰。A-01、A-04～A-06、A-08 的显示部分接专业摄影工作流，A-05 的扫描参考可供胶片科学独立核验。A-09、A-10 的多端维护接工程基础设施。A-03、A-11、A-12 保留材料身份、发布与格式的原触发条件。

| 编号 | 目标 | 状态 | 证据 | 下一步与通过条件 |
| --- | --- | --- | --- | --- |
| A-01 | WP-2C-4 显示与输出隔离 | 设备待验 | [Windows](../VERIFY-CHECKLIST.md#L243) · [Linux](../VERIFY-CHECKLIST.md#L317) | 异 ICC 双屏移动窗口，分开核查画布、系统合成和文件。WebKitGTK 真机另验，软件 Vulkan 和浏览器截图不足以通过。 |
| A-02 | WP-3I 双光源与镜头 | 样本待验 | [校色清单](../VERIFY-CHECKLIST.md#L488) · [#430](https://github.com/Markhhyu/ClearRoll/pull/430) | S-1/S-2 补色卡及独立光源实测，S-3 复核真实 Opcode。手动镜头重开与 DCP 精度分开，合成误差不能替代拍摄。 |
| A-03 | WP-3J 精确 LUT 版本 | 限定完成 | [#207](https://github.com/Markhhyu/ClearRoll/pull/207) [#208](https://github.com/Markhhyu/ClearRoll/pull/208) [#209](https://github.com/Markhhyu/ClearRoll/pull/209) · [内容包](../../desktop/docs/PACKS.md) | 核当前作品重开、缺包拒绝、0% 恢复、打样和导出一致性回归。其余子项独立判断。 |
| A-04 | WP-3J HDR 显示 | 试验，默认关闭 | [显示、峰值、裁切](../VERIFY-CHECKLIST.md#L265) · [评估](../superpowers/specs/2026-12-12-wp-3j-hdr-evaluation.md) | 用受支持的 HDR 链路核实峰值、重采样、切回 SDR 与成片一致性，单独评估启用收益。 |
| A-05 | WP-3J 负片翻拍 | 缺配对实物 | [反转](../superpowers/specs/2026-12-12-wp-3j-negative-inversion.md) · [光谱漂移](../superpowers/specs/2026-12-13-wp-3j-negative-spectral-drift.md) | 等同卷实扫与翻拍、暗平场和双档背光，核灰轴与肤色，保留负响应反例。 |
| A-06 | WP-3F 大图库及旁车 | 自动化已记，真机范围待核 | [原表第 140 行](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L140) · P-15、P-19 | 核真实大库首开、增量刷新、筛选恢复与可选 XMP。已有图库交互不能证明所有规模和跨应用兼容性。 |
| A-07 | WP-2E 区域渲染 | 评估结束，保留全帧 | [原决策](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L131) | 只有新实测表明全帧瓶颈和值得承担的收益才重开，验证边界、颗粒与缓存等价。 |
| A-08 | F2.1 色彩与过程版本 | 评审稿，部分已有实现 | WP-1C、1F、2C-1 至 2C-4 · A-01 | 逐路径检查主画布、指定打样、导出与当前修订重开。保留未来版本拒写，记录 PV1、PV2 适用范围。 |
| A-09 | F2.1 参数单源与双端一致 | 待按当前契约对账 | WP-2A、2F-1 · [#434](https://github.com/Markhhyu/ClearRoll/pull/434) · P-02 | 对照实际 hello、参数表、schema、类型、原生和参考端。设计稿的 8 项是旧基线，新增字段需两端回归。 |
| A-10 | F2.1 交互、缓存与多端维护 | 分流复核 | WP-1D、2D、2F-2、3A、3B · Q-09 | 四页及版本已有对应实现，先查工作流瓶颈。GPU 重建、设备丢失、传输与缓存沿用分项测试，性能只按同机对照。 |
| A-11 | F2.1 发布材料与依赖记录 | 发版前核对 | [署名](../CREDITS.md) · [发布清单](../RELEASE-RUNBOOK.md) | 核实际打包依赖、源码与说明、可选模型提示和资源许可，旧评审问题不自动视为现版缺陷。 |
| A-12 | 旧迁移清单与格式范围 | 仅留历史，按反例重开 | [归档导航](../README.md) · [RAW 限制](../../RAW-SUPPORT-20261029.md#L42) | 旧 macOS 对齐表 25 个未勾项不自动排期。Nikon HE/HE*、非标准 Bayer 等按现行解码路径核实，有受支持工作流的可复现差异再入池。 |

## 原工作包索引

表内编号可回到原始验收及分支说明。早期审计的六个问题分别由 A-08、WP-3B、WP-3A、A-02、A-09 和 A-04 承接。F2.1 作为评审材料保留，未把整个提案重新排入开发。

| 原编号 | 原表标记 | 交付范围 |
| --- | --- | --- |
| [WP-1A](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L115) | 已完成 | Vulkan 缓存落盘 + Host 安全网 + Headroom 优化 |
| [WP-1B](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L116) | 已完成 | FrameTransport 去克隆 + WebGPU 纹理复用 + SQLite 复用 |
| [WP-1C](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L117) | 已完成 | PhotoDocument 契约，processVersion + 未来版本保护 + 模型哈希 + 剪贴板补全 |
| [WP-1D](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L118) | 已完成 | 画布 GPU 丢失重建 + ScrubSlider 节流 + 中性灰审片背景 |
| [WP-1E](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L119) | 已完成 | 直方图分通道角标 + 无标签 16-bit TIFF 显式输入配置 |
| [WP-1F](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L120) | 已完成 | 统一作品准备边界 + 修试片台漏消除 + 显影画布软打样 |
| [WP-1G](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L121) | 已完成 | 协议 / MCP 版本 / 文档漂移与零引用依赖清理 |
| [WP-2A](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L122) | 已完成 | Schema SSOT 代码生成骨架 + 4 段 P95 性能仪表盘 |
| [WP-2B](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L123) | 已完成 | Vulkan 1.2 硬件加速底座（PushConstants / VkImage LUT / AsyncStaging） |
| [WP-2A-1](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L124) | 已完成 | 性能场景与缓存命中分组 |
| [WP-2C Step 0](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L125) | 已完成 | Slang 跨端试验 |
| [WP-2C-1](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L126) | 已完成 | 成像版本贯穿配方与宿主。PV1 回归 |
| [WP-2C-2](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L127) | 已完成 | 浮点印相、线性 Layer 2 与蒙版单源 |
| [WP-2C-3](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L128) | 已完成 | WebGPU 实时 Layer 2 |
| [WP-2C-4](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L129) | 进行中 | OS 显示 ICC 和合成验证 |
| [WP-2D](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L130) | 已完成 | 渲染阶段、缓存依赖与输出边界 |
| [WP-2E](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L131) | 评估完成 | 全帧缓存缩放基线与 ROI 可行性 |
| [WP-2F-1](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L132) | 已完成 | Rust CLI/MCP 迁移的包体和兼容性评估 |
| [WP-2F-2](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L133) | 已完成 | 拆 main.cpp/session.ts/packs.rs + 封堵 arch-check + CSS Token 化 |
| [WP-2F-3](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L134) | 已完成 | 共享资产、Linux ORT、ggml-vulkan 内存直传和 Shader 热重载 |
| [WP-3A](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L135) | 已完成 | 暗房四页右栏、Solo Mode、L/J 审片、Radix 右键和拍立得单图设置 |
| [WP-3B](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L136) | 已完成 | 锁胶片比相纸 + 印放试条 + 虚拟副本（Variants）+ 持久化快照 |
| [WP-3C](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L137) | 已完成 | 线性渐变手柄 + O 蒙版叠加 + 布尔蒙版 + 亮度/颜色范围蒙版 + 局部黑白 |
| [WP-3D](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L138) | 已完成 | 8 通道 HSL 混色器 + 三向同屏色轮 + 参数化曲线 / TAT 吸管 |
| [WP-3E](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L139) | 已完成 | 放大机物理级局部加光/减淡（OpticalDodgeBurnNode） |
| [WP-3F](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L140) | 开发与自动化验收完成 | 图库 EXIF 索引 + 秒开 Loupe + 对比/参考视图 + 可选 XMP + 按需大库懒加载 |
| [WP-3G](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L141) | 已完成 | Mitchell/Lanczos3 缩图 + Mipmap + 16-bit PNG / AVIF / WebP / JXL / EXR |
| [WP-3H](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L142) | 已完成 | GPU RCD 去马赛克 + 高光恢复 + 轻量色度降噪 + 传统修复画笔 |
| [WP-3I](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L143) | 进行中 | DNG 双光源 / Adobe .dcp 输入 + 无反内嵌镜头 Opcode + 手动选镜 |
| [WP-3J](../superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md#L144) | 进行中 | 消费 L1 LUT 包 + 真 HDR 评估 + 物理级真底片翻拍反转 Spike |
