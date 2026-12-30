# R-05 · 目标有片边和联动调整时能否复用风格？

**这张 RAW 在两种片边设置下都保留了原调整。** 保持负片不变，把印片从 2383 换成 2393，放相从 +1.25 挡改为来源的 +0.75 挡。135 片边的 50D 和 120 方幅的 Portra 400 都保留了取景、暂存的原裁剪、片边设置、滤色、预闪、曝光与白平衡。Portra 400 原本生效的扩展动态范围（EDR）也继续生效。

**换负片时要先看联动。** 另外四个目标状态如果只做配方投影，都会产生可以继续处理的副本。用产品的风格比较函数先检查，才能发现片边文字变化、失去画幅支持或 EDR 的实际开关变化。本轮未对四个拒绝项执行应用。

2026-12-30 · [研究规划](REVISION-5.md#quality) · [台账](WORK.md#r05-offline) · [离线复核](../../scripts/v5-quality/README.md#style-edge)。接续 [#518](https://github.com/Markhhyu/ClearRoll/pull/518) 合入研究线 `121ac432` 后的[非零目标实测](R05-STYLE-PROOF.md)，将[只读联动反例](R05-PRINT-STYLE.md)推进到真实保存记录和同修订交付。固定产品 `4f6d289d`，与另一个工作树正在开发的导出页确认保护分开。

**后续。** [#519](https://github.com/Markhhyu/ClearRoll/pull/519) 已合入 `1245a536`。[三张中断实验](R05-STYLE-BATCH.md)另测多目标写入、手改与条件撤销，未复用本轮片边目标做组写。下文保留单张验收时的边界。

<a id="setup"></a>

## 怎么复现

1. 沿用 [P-44](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/docs/product/P44-PROOF.md) 的公开 Sony A7 IV 横向 ARW 隔离副本，7028 × 4688，覆盖高像素主流微单 Bayer 路径。另一份独立输入为[同规格合成色卡](../../scripts/v5-quality/README.md#style-proof)，只提供已保存的风格。**同一张目标先后构造两种设置**，来源相应地先保存 50D 再保存 Portra 400。没有使用两张不同的实拍目标。
2. 使用之前同一产品提交的 Windows 调试桌面、WebView2 和发布配置的 Vulkan 宿主，复制到独立目录，核对程序与 338 份运行资源。沿用上次有非默认清单合并告警的构建，未打包。使用隔离的编辑存储和导出目录。LibRaw 全源就绪、PV1、内置材料、手动曝光、种子 211、关闭随机颗粒、光晕、眩光和镜头校正。无项目变体。原图只读，写入限研究副本。
3. 目标负片基准 −0.5 EV、旧补偿 +0.5 EV，成片曝光 +0.25 EV，自定 6400 K、色调 3。黄、品红偏移 +0.125、−0.125，预闪 0.01。来源这三项色彩调整为零。全源就绪后先把目标裁剪设为左上 (0.08, 0.16)、宽高 (0.74, 0.68)，再开启条带片边。取景会[适配画幅并暂存先前裁剪](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/state/session.ts#L1189-L1211)。固定相机和画面种子 43、211，片号 12，暗角衰减 0.25，雾化 1，漏光 0。
4. 在 2383、+1.25 挡下先导出。重开目标，读回来源及目标原生记录，调用 [comparePrintStyle](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/printStyle.ts) 和 [previewPrintRecipe](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/recipeProjection.ts)。正例仅把投影的三个值交给[桌面测试桥](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/app/testBridge.ts#L986-L997)单张应用。保存、冷开，再在导出页选配方逐项写文件。两组各做一项独立变更、再恢复。每组最后关闭片边，当次均恢复到启用前的原裁剪并清空暂存。关闭后未单独重开复验。
5. 以实际能力、元数据和原生尺寸[解析片边](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/filmEdge.ts#L114-L131)，从保存记录重建完整请求，核[负片与印相](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/params.ts#L987-L1016)、[片边](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/params.ts#L1143-L1164)、白平衡和成片调整。对照当前会话状态与原生记录，正例只有印片和印相曝光改变，后者为 `2^(-0.75)`。再投影无变化。没有截取宿主线上报文或读取显存内容。

| 组 | 负片和片边 | 复用前后有效文字 | 当前画幅锁定 | EDR 生效 |
| --- | --- | --- | --- | --- |
| A | 50D，135 | EASTMAN 5203 | 3:2 | 关 → 关 |
| B | Portra 400，120 6×6 | KODAK PORTRA 400 | 1:1 | 开 → 开 |

主批按 A、B 的顺序操作。A 与 B 中间先试 EDR 关闭风险、135 文字和 120 格式三种只读反例，B 结束后试 EDR 开启风险。每次只读检查前后同进程重读两份文件身份、完整记录与修订。后续为构造另一个条件手动改值单列。手动选取流程和组写入未测。

## 四种情况需要重选

| 目标已保存状态 | 来源负片 | 只做配方投影会发生什么 | 产品实际比较结果 |
| --- | --- | --- | --- |
| Portra 400，关片边，EDR 偏好开 | 50D | 偏好仍开，实际由开变关 | `edrOff` |
| Portra 400，135，EDR 关 | 50D | 解析出的片边文字变成 EASTMAN 5203 | `edgeText` |
| Portra 400，120 6×6，EDR 关 | 50D | 新负片不支持目标画幅 | `edgeFormat` |
| 50D，关片边，EDR 偏好开 | Portra 400 | 偏好仍开，实际由关变开 | `edrOn` |

[EDR 生效条件](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/params.ts#L901-L931)与材料配对有关。[比较顺序](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/shared/printStyle.ts)先看 EDR，再看格式和文字，因此反例要拆开。这里验证了对真实已保存记录的只读判断。拒绝后没有把投影写入目标，也没有把这种情况算作成功复用。

<a id="files"></a>

## 精细打样与交付文件

取[导出页](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/export/ExportPage.tsx)所选配方稳定、可见、无刷新提示时的 sRGB RGBA8 画布。模拟 2100 × 1570、DPR 1 的视口，长边设为 1024。带片边的输出包含画面外区域，短边按打样标注和实际文件核对。每次导出前两次采样间隔至少 550 毫秒，导出后再取一次。三份原始像素、布局、前后会话与编辑状态均一致。核保存修订、空目录起步、队列结束显示 `1 of 1`、目录中仅一个成片、ICC、方向、尺寸、位深和不透明度。

| 批次 | 实际尺寸 | 交付对照 | 打样对文件的不同像素 | 峰值，8 位 |
| --- | --- | --- | ---: | ---: |
| 主批 A | 1024 × 945 | XA16、A16、A8、N16、R16 | 各 0 / 967,680 | 0 |
| 主批 A | 1024 × 945 | AJ95 解码 | 874,366 / 967,680 | 22 |
| 主批 B | 1001 × 1024 | XB16、B16、B8、O16、S16 | 各 0 / 1,025,024 | 0 |
| 主批 B | 1001 × 1024 | BJ95 解码 | 935,215 / 1,025,024 | 23 |
| 独立奇偶对照 | 1024 × 945 | A16、N16、R16 | 各 0 / 967,680 | 0 |

- 主批 A、B 各 6 次，先导出复用前的 TIFF16（X），再导出复用后的 TIFF16、TIFF8、JPEG Q95，然后单改一项及恢复，各导出 TIFF16。独立三次的编号仅在本批内比较。共 15 次交付、45 份原始画布。TIFF8 直接读 RGB，TIFF16 用 `(uint32(v) + 128) // 257` 降位。主批 10 次 TIFF 共 9,963,520 个像素，独立 3 次共 2,903,040 个像素，均未出现打样与文件差异。这只能验到画布显示精度。
- A、B 各自的三份正确打样、降位 TIFF16 与 TIFF8 相同。JPEG 打样在压缩前。解码后每通道平均绝对差分别为 1.8110 和 2.1478。以各自 TIFF8 重编码，沿用 [#518 的 Q95、4:4:4 条件](R05-STYLE-PROOF.md#files)，从量化表到结尾的 677,341 和 840,731 字节分别一致，解码零差。改 Q94 则分别有 657,799 和 863,630 个像素不同。未评价人眼可见程度。

## 目标调整是否真的生效

以下比较同组两个 TIFF16 的 RGB 原码。任一通道不同计一个像素。画心按宽高各去掉两端向下取整的五分之一，余下为外圈。这是固定的坐标分区，不能用于精确分割片边。

| 比较 | 不同像素 | 画心 | 外圈 | 峰值，16 位 |
| --- | ---: | ---: | ---: | ---: |
| A 复用前 XA16 对 A16 | 910,701 | 349,261 | 561,440 | 30,179 |
| B 复用前 XB16 对 B16 | 1,024,756 | 370,171 | 654,585 | 20,198 |
| 主批 A 把片号 12 改为 28 | 0 | 0 | 0 | 0 |
| 主批 B 关闭 EDR | 516,541 | 196,547 | 319,994 | 2,595 |
| 独立片号 12 改为 13 | 14,139 | 15 | 14,124 | 60,427 |
| 三次分别恢复到本组复用结果 | 各 0 | 0 | 0 | 0 |

**最初的 12 → 28 未达到预设的片边响应判据。** 片号保存与请求变化都能复核，成片零差。这一行保留为 `NOT OBSERVED`。查得 [50D 使用 Cine 片边](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/overscan.cpp#L233-L236)，[给定的正片号](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/overscan.cpp#L1443-L1447)参与[半格定位](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/overscan.cpp#L1504-L1509)。[Cine 绘制](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/engine/src/pipeline/overscan.cpp#L1715-L1733)不印逐帧编号，按奇偶性决定在哪组短横旁放文字。12 与 28 同为偶数，不能用这次零差证明片边生效。

据此先改判据再从全新目录做独立 12 → 13 → 12。要求外圈有响应且恢复原码一致。原码差异最小包围框为左上 (0, 704) 到右下 (610, 944)，零起点、含端点。画心 15 个像素峰值仅 1 码，未定位成因。**降至 8 位后画心零差，外圈改变 8,192 个像素。** 此结果符合片边文字位置随奇偶变化，未证明所有位置完全局部，也不补签原反例。B 关闭 EDR 后降位仍有 229,543 个不同像素，其中画心 70,038 个。复用后原有的 EDR 对成片有实际影响。

<a id="review"></a>

## 失败记录、投入和交接

- **重开核对。** 第一次测量要求编辑文件标识不变，第一次带边重开时内容相同、文件标识改变，未导出即停。保留失败记录。产品有[派生参数保存](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src/state/session.ts#L1171-L1187)和[原子替换](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src-tauri/src/files.rs#L255-L265)路径，未追踪到每次替换的调用者。新批要求原图身份与编辑记录路径不变，完整原生记录和编辑文件内容摘要相同，重读稳定，再取[当前进程的修订](https://github.com/Markhhyu/ClearRoll/blob/4f6d289ddb7475e8c2ad298069ee879ba3e2f8db/desktop/src-tauri/src/workspace.rs#L27-L71)。同进程导出前后仍要求身份、修订和内容全同。主批 16 次目标重开有 8 次编辑文件标识改变，独立批 6 次均改变，内容摘要与原生记录均相同。不能据此承诺零重写。
- **证据复核。** 主控回读原始记录。独立复核者在采集前核判据，之后只读脚本和脱敏统计。主批 83 个状态，独立批 28 个状态。初次回放把 JSON 缺省的 `lookLut` 与解码器返回的 `undefined` 判为不同，改用相同 JSON 表示后重验。原片号对照失败后，分项核对所有交付、恢复及独立奇偶响应。原图、文件身份、回执和本地日志不入库。
- **预算。** 一份来源、一张公开目标，主批上限 12 次有效导出。两次测量锁分别 43.49 秒、181.51 秒。原片号对照不可区分，新增独立 3 次验证奇偶性，76.53 秒。三个窗口合计约 **301.53 秒 / 30 分钟**，与 [#518 约 215 秒](R05-STYLE-PROOF.md#evidence)分列。沿用其桌面画质准入，各批入场可用显存最低 5702、5539、5523 MiB，入场 GPU 峰值 23%、37%、13%。运行可用显存最低 1214 MiB，温度最高 57°C。短时 CPU 峰值 55.39% 只记录。三个窗口作业退出后活动进程都为零，锁已释放。未做进程显存归因或性能比较。
- **结论边界。** P-17、P-24 保留先比较再逐张确认，遇到四种联动提示时重新选择，P-44 保留精细打样与 JPEG 提示。P-29 继续只读。待产品承接时回链，避免改动在途确认保护。本条件收尾。出现同修订未解释差异、投影或输出路径改变、需决定真实多目标写入时再评估。仍缺真实多目标、隐藏项与故障恢复、原尺寸、其他版本和视觉偏好证据，批量写入仍依赖 P-26 至 P-28。未改产品默认值，未验证材料物理准确性。
