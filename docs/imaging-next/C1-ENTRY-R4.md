# C1 · 从机型标签到交付帧的准入用例

**CR-R4-R3-948F · 2026-12-29 · 仅静态。** 产品 [M 073a7ad7](https://github.com/Markhhyu/ClearRoll/tree/073a7ad7195c9939ae7f5f52f26ca4d997377149)，研究 R `80f4948a`。本轮没有打开照片、生成夹具、运行匹配器或测量像素。C1 仍未通过，C2 暂停。下列用例补充 [RAW01-R4](RAW01-R4.md)，供重新签收时逐项填写。

## 先分开三种依据

1. [旧函数原件与停批记录](CAMERA-C1.md)中的 12/13 只描述 `bf752a2a` 上刻意选择的应拒提示。原函数单测收尾失败，GPU 自动段未开始，旧批作废。[M 的匹配函数](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/core/camera_ssf.cpp#L194-L215)所在文件与该研究版本的 Git 对象相同（`7b3ac82a`）。它优先识别 A7R II，随后任一 `sony`、`ilce-`、`a7`、`fx3` 子串即可返回 A7 IV。这只支持旧行为预测，不能推算 M 实际误配率、默认肤色、桌面可达性或有效适配。
2. [原提示表](../../engine/tests/imaging_next/camera/c1_cases.py)给出身份目标 `WANTED` 和旧行为 `LEGACY`。逐行分别判分。旧链如实重现错误仍阻止 C1 通过。函数输入为厂商实参空、型号实参完整提示，按 ASCII 原字节核大小写、重复厂商和尾空格。拒绝指自动选择结果为空，不能换成另一配置。
3. [文件用例](../../engine/tests/imaging_next/controls/camera_probe/FILES.md)的 F01–F06 是同一合成坡度的派生项。TIFF 标签 271 为 `SONY`，272 和 50708 为同一型号。历史 [LibRaw 回读](CAMERA-FILES.md)的厂商为 `Sony`。后续须重新核对[解码元数据](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/image_io.cpp#L742-L746)和[实际拼接](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/session_handlers.cpp#L1268-L1283)。记录三项标签、公开 make/model、独立的 `unique_camera_model`、送入引擎的 `camera_model_hint` 是否存在及其字节。两字段均空时宿主不补提示。缺标签的 F07 历史上打不开，不能替代空串。

| 提示编号 | 提示或可核的后缀 | 文件对应 | 自动选择目标 |
| --- | --- | --- | --- |
| 01、02 | `SONY ILCE-7M4`、`Sony ILCE-7M4` | 仅 02 对应 F01 | `sony_a7m4` |
| 03、04 | `SONY ILCE-7RM2`、`Sony ILCE-7RM2` | 仅 04 对应 F03 | `sony_a7r2`，防止两款混同 |
| 05–07 | `Sony A7 IV`、`Sony A7M4`、`Sony Sony Alpha 7 IV` | 无 | [仅合成核准](../../engine/tests/imaging_next/controls/camera/reviewed.json)的三条均为 `sony_a7m4` |
| 08–11 | `Sony` 后分别为 ILCE-7M3、FX3、ILCE-7M40、Unknown | 依次 F02、F04、F05、F06 | 均拒绝 |
| 12–17 | `Sony` 加一个空格，再接空串、ILCE-7M4X、ILCE-7M4 extra、A7 IVa、A7M40、Alpha 7 IV other | 无 | 均拒绝 |
| 18–20 | 空串、`Other ILCE-7M4`、`Other A7M4` | 无 | 均拒绝，缺提示另记 |
| 21 | 重复 02，改用 HP5 Plus 400 与 Multigrade IV RC | 单独的黑白控制 | 自动应选中 A7 IV，禁止求解或相乘。函数本身不接收片种 |

目标为前 20 项中正例 7/7、应拒项误命中 0/13。21 不增加独立身份数。文件、函数和成片各列分母。不得把 F01 误配给 01，也不能用照片文件名、手填提示、相同像素或厂商归一化猜测补缺。

## 后续每次操作都要串到同一帧

先固定获准输入、宿主与资源版本、曝光、种子、色域、尺寸及处理版本。彩色控制使用 50D 与 2383，关闭自动曝光、固定 0 EV。R1 至 E2 分别保留 auto、对应显式配置和 off 三组。记录每步的输入代号与来源修订、活动版本、配方及解码快照、进程和宿主角色、请求编号、外部 session、内部句柄代次、提示、选择依据、矩阵、实际读回与退出状态。预览另记 trace、generation、提交图像，导出另记 progress_id、任务及 TIFF 主图。内部不可见项标缺测，禁止从 `auto`、元数据或成功回执反推。

| 用例 | 真实入口和对照 | 可证伪条件 |
| --- | --- | --- |
| S1 选择与切回 | [负片面板 camera-ssf-profile](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/panels/rail/negative/NegativeTab.tsx#L213-L221)依次选 off、显式 A7 IV、显式 A7R II、auto、off。每步等对应输出。另取均保存为 auto 的 F01 → F03 → F01，及应拒文件组 | [桥读回](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/app/testBridge.ts#L648-L655)是配方值。核 [shoot 层字段](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/shared/params.generated.ts#L47-L52)及真实生效值。强制选择应覆盖提示。切回须恢复同图同路冷开。自动误选即失败，不能用无像素差抵销 |
| S2 旧作 | 在隔离副本分别保留 `params.cameraSsfProfile` 缺失、off、auto、显式两款和非法字符串。分别核 [Sidecar 读入](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/shared/sidecar.ts#L369-L396)、活动变体、预设应用、排队和保存后冷开。缺 PV 按 PV1，显式 PV1、PV2 分列，[宿主不支持的版本](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/shared/sidecar.ts#L274-L292)须拒绝渲染与覆盖保存 | [桌面归一化](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/shared/params.ts#L828-L830)会把非法配置回落为 off，[引擎校验](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/core/params.cpp#L740-L745)直接拒绝未知显式值。两层分记。缺失按 off，旧 auto 按原语义回放，不能暗改旧作。留存原文及重编码差异，非法项仅查读取，不覆盖 |
| R1 原句柄 | [普通打开](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/session.ts#L2614-L2645)分别核预取全幅和半幅。无编辑、关闭镜头及额外校正，核[原 Bayer 升档](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/session_handlers.cpp#L1421-L1465)。全幅后将白平衡由原片改自定义再恢复，核[同尺寸重平衡](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/session_handlers.cpp#L1467-L1518) | 升档成功写 `bayer_reused=true`。重平衡也可沿用句柄，缺该字段不足以认定重开。记录实际分支、提示、色温与四通道系数。各自比同设置全幅冷开，不比较半幅与全幅原码 |
| R2 句柄替换 | 在具备条件的同一 DNG 通过[双光源校正控件](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/panels/rail/negative/CalibrationRows.tsx#L44-L71)开启再关闭，核[实际派发](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/session.ts#L1381-L1415)和[替换句柄](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/session_handlers.cpp#L1588-L1605)。另以换片种再切回作[提示保留对照](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/pipeline/engine.cpp#L3301-L3312) | [打开时取出提示](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/pipeline/engine.cpp#L1210-L1245)，[读回仅遍历通信字段](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/core/params.cpp#L804-L815)。同 session 可能已换句柄。若回报型号不变但新句柄丢提示、选型或有效矩阵偏离同设置冷开，分别记录首差。缺合规双光源文件则待验。[输入色域覆盖](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/shared/whiteBalance.ts#L123-L162)只由非 RAW 分支发送，不能拿它强造 RAW 重开 |
| E1 交互导出 | 全幅稳定后 [exportCurrent](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/app/testBridge.ts#L1109-L1147) 保留活动会话。另用单工人批次导出非当前已保存帧，核来源路径、版本、配方与[私有重开](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/export_handlers.cpp#L617-L669) | 请求带 session 仍可能因解码或版本不符改走私有 `m_open`。核真实句柄、编辑会话未被改写、同配方身份一致，分别与相应冷开 TIFF 比 |
| E2 池化导出 | [exportBatch](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/app/testBridge.ts#L1185-L1234) 选至少两项，申请 2 路。[实际准入](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/batchRunner.ts#L61-L90)须大于 1，核 [transport 去掉 session](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/exporter.ts#L441-L493)、[路由](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/rpc_router.cpp#L116-L126)和实际后台 PID | [多个逻辑通道共用后台宿主](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src-tauri/src/pool.rs#L64-L80)。[池中开图](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/export_handlers.cpp#L1019-L1048)先传请求参数，之后才把元数据放入宿主会话。逐任务核实提示、目标选择、矩阵与 TIFF，不能以 EXIF 仍在证明已生效。退回 1 路记 E2 未测 |

**交付回执。** 从初核 M `05eefb82` 到 [#440](https://github.com/Markhhyu/ClearRoll/pull/440) 合入，测试桥批量入口改用已准备的任务保护输入路径，交互和池化的分路条件未变。E1、E2 均用独立空输出目录，逐任务关联[派发目标与回执](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/exportDelivery.ts#L89-L135)。须同时取得 `written`、对应路径、有效尺寸和可独立读回的 TIFF 主图。将路径不符或回执缺失但文件存在列为反例，`unconfirmed`、跳过、取消与失败均不计为已交付，不重发补证。

### 交接时每项一行

| 用例与步骤 | 来源、快照和路由原件 | 提示 → 选择 → 求解 → 乘次 | 全帧或 TIFF 及独立对照 | 首差、失败或缺测原因 |
| --- | --- | --- | --- | --- |
| 待填 | 待填 | 待填 | 待填 | 未执行 |

验收者先交换 F01 与 F03 的任务回执、删去重开时的提示、以同 session 不同句柄的旧帧顶替新帧，并把退回交互的输出标成池化。四种反例均须被拒。只在验证记录副本上改动，原件保持不变。S1 的文件拒绝例用 F02、F04–F06，函数专有提示不计入桌面分母。

## 通过与停止条件

- **有效性。** [管线](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/pipeline/pipeline.cpp#L281-L304)先选择，再判断黑白。按[原矩阵判据](../../engine/tests/imaging_next/camera/PLAN.md)核适用彩色正例。响应须有限满秩且非单位，行和偏离 1 不超过 `1e-12`，基础 TC-B 右乘一次的 FP64 逐项误差不超过 `2e-14`，上传 FP32 行主序逐位核对。固定线性输入上的两种显式配置须互异且均能与 off 区分。自动正例须与对应强制结果相符。全拒、全部单位阵、左右乘颠倒或重复相乘都应被检出。
- **旁路与降级。** 显式 off、无匹配、黑白均不右乘。分别与自身关闭及独立移除适配的基准核像素、白平衡、相机矩阵、解码配置与有效 TC-B，防止两臂同漂。[降级](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/core/camera_ssf.cpp#L225-L309)用[受控反例](../../engine/tests/imaging_next/controls/camera/FAILURES.md)单列短表 242 项、拟合失败、近奇异和行和退化，返回成功且右乘一次单位阵仍无有效适配。硬错误不得交付旧图。适用时另列同 DNG 的 DCP 关/开 × SSF 关/开，记录[实际解码分支](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/session_handlers.cpp#L581-L600)、配置是否改变像素及两级矩阵。若有[合规色卡参照](RAW-QUALITY-V3.md)，分光源核 24 块中心 D50 Lab 的 ΔE₀₀ 中位数和 P95。缺参照时保留缺测，不预判重复校正。
- **帧与交付。** 同图、同路、同设置分别核完整预览与 TIFF16 主图全部有效分量，要求逐位相同，报告差异数、首差坐标和最大差。两路不直接互比编码值。[小图可只改徽标](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/sessionRuntime.ts#L388-L408)。128 × 96 旧夹具不能据此签全质量桌面预览。须另获准足够尺寸的输入，核实际全幅、[full 且无局部区域](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/sessionRuntime.ts#L111-L127)、源与读回网格、帧提交和排空。缺项留空并说明原因。
- **放行边界。** 先有能改变判断的新身份契约、旧作隔离方案、资源恢复证据、独立冻结的批次预算及[逐路线重审](WORK.md#route-signoff)，再申请对应实验。错帧、误选、身份断链、旁路漂移、旧作变化或资源超限即停，保留首错、最后通过点、失败批及未执行项。禁止续拼旧批。缺件不补推，单项通过不能启动 C2 或更改产品。
