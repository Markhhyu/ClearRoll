# RAW-01 · 同帧首差准入与记录单

CR-R4-R3-948F，2026-12-29。按 [M 073a7ad7](https://github.com/Markhhyu/ClearRoll/tree/073a7ad7195c9939ae7f5f52f26ca4d997377149) 和 R `80f4948a` 复核[原路径单](RAW01-R4.md)。**静态准备，全部实测栏待填。** 本轮未接触照片或执行 RAW 实验。只准备定位同一配方从哪一段开始分叉，不评优、不提名。下列步骤须另立项，按[第四版](REVISION-4.md)、[样本与用途](RAW-QUALITY-V3.md)及[独立验收](VALIDATION.md)先冻结再开测。

## 发放前逐项签收

| 编号 | 仅在获准的仓外记录中填入 | 缺项处理 |
| --- | --- | --- |
| G1 | 用途、授权对象和期限、撤销方式、保管人和独立复核人、近期使用或市场依据及日期。首选 Sony A7 IV 原生单帧 Bayer ARW。新增机型须说明哪种格式、尺寸或处理分支无法覆盖 | 未获准、非当前主流微单或代表性不明均不发放。转制 DNG 不能填 ARW 栏 |
| G2 | 人物、来源、拍摄场次的传递分组，核[用途台账](data/README.md)、已见、四路线与封存组。先限一张已获准探索帧和对应历史配方副本，跨图取消另需一张获准干扰帧。标明光源、ISO 档、参考物和有效观察区 | 重合不明即停。已见只供探索或回归。缺旧作、干扰帧、色卡或参考曝光分别记缺测，不以新建侧车补旧作，不报告绝对色准或高光真值 |
| G3 | 固定 M、二进制与资源、桌面和宿主能力、设备与驱动、工具链、观测差异及无探针对照。限定只读副本、隔离用户目录、数据库、材料根、缓存、Storage 和每格独立空输出目录。仅获准者离线保留原件 | 原片目录零写入。路径、逐件标识、散列、EXIF、图像及派生像素均不交代理、Git 或 CI。只共享获准的脱敏汇总 |
| G4 | 逐格预登记设备、用时、次数、内存及显存上限、采样和退出排空。产品优先，整批持有统一门禁和项目双锁，含准入、导出和回收。按[全幅保护线](RAW01D.md)重新核空载上界、最坏增量、余量及连续采样 | 扣除安全余量后剩余必须严格大于零。[原版四格不准入](STAGE1-INPUT.md)，R-HEAP 的历史额度不可借用。未解决排空增加 1064 MiB 超 128、汇总增加 349 MiB 超 256 的保护问题前，不重启原条件全幅批 |

## 用同一输入建立对照

先走真实桌面，可用[测试桥](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/app/testBridge.ts#L395-L481)触发和读回。逐行单独恢复初态，不做全排列。保留初次读取的原文、活动变体、修订与最终实际请求。新 M 的[编辑快照](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/editSnapshot.ts#L6-L22)可有修订回执而无配方。[图库重入](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/session.ts#L1967-L1994)还可能保留原会话。冷开须核新进程、空缓存和真实打开请求。

| 用例 | 操作与预期 | 必须能排除的误判 |
| --- | --- | --- |
| D 新图默认 | 无配方冷开，分别核无偏好和有明确偏好的[片纸选择](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/shared/newPhotoDefaults.ts#L21-L41)。记录目录可用性、回退、有效 PV、曝光、颗粒及种子 | 有回执不等于有旧作。保持实际默认，若[种子为零](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/shared/params.ts#L609-L611)且随机颗粒开启，仅留重复误差，不据此定位确定性首差 |
| H 旧作 | 先只读回放原配方，另用隔离测试副本核缺字段、显式 1、显式 2、数值 99、字符串 `"2"`。按[原值和宿主能力](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/shared/sidecar.ts#L274-L292)核缺省 PV1、支持时 PV2。未知、非法或宿主不支持的版本须拒绝渲染及覆盖保存 | 记录预设应用前后、保存重开、活动变体与排队快照。任何未经请求的旧作迁移、覆盖或不支持版本静默回退即停 |
| N 中性 | 固定 As Shot、零补偿、原生方向、空几何、无镜头校正、无额外配置、响应适配 off、中性调色、无 LUT 和局部处理。切换 `toggleNoFilm` 后核预览与导出均带 `no_film=true` | 不用原图查看或消除工具的[临时旁路](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/sessionRuntime.ts#L60-L63)。线性源与显示图分开存 |
| F 成片与回归 | 沿用 N 的解码与几何，启用胶片。F83 固定 `kodak_vision3_50d` + `kodak_2383`，F93 仅换 `kodak_2393`。固定 `filmSeed=211`，自动曝光、颗粒、光晕、眩光关，扫描锐化量零。核有效片幅、各自材料版本与其余解析参数 | 两种纸各有冷参考，不能互代。片纸联动、自动求解或输出隐式改参须单列，不能把换纸的预期差异报成故障 |

N、F83、F93 各以 PV1、PV2 独立冷开作参考，分别做同版复读。只在支持时于副本执行 PV1 → PV2 → PV1，再重开，对照每步同版冷参考。另核图甲 → 图乙 → 图甲和快速换片取消，旧代次不得覆盖。应用[切版](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/session.ts#L1240-L1256)触发重绘，宿主在 [render_view](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/main.cpp#L575-L598) 内也会[核 Bayer 版本并按需重解码](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/session_handlers.cpp#L1671-L1676)。外层未发 `redecode` 不能证明沿用旧核。

## 每格的三条独立回执

1. **源和解码。** 记录选帧、转正前有效区原点与尺寸、方向映射、CFA、黑白电平、增益、曝光恢复、校正与裁切。跟踪[半幅请求及重试](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/session.ts#L2604-L2644)、[预取直达或待升档](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/session.ts#L2671-L2680)。`bayer_reused=true` 指[提升成功](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/session_handlers.cpp#L1419-L1475)，缺字段还可能原句柄重平衡或重建。核 `compatible16`、[实际 GPU 资格](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/session_handlers.cpp#L578-L606)和[分派完成](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/pipeline/engine.cpp#L1088-L1112)。GPU Bayer 半幅 2×2，全幅 PV1 Malvar，宽高均至少 9 的全幅 PV2 RCD。若转 CPU，另记实际算法或未知。
2. **全质量预览。** 按操作、来源、宿主、会话、代次、trace 和载荷关联[实际绘制](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/session.ts#L589-L598)。首张可见、首张正确、适屏 full、1:1 分列。[等待返回](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/app/testBridge.ts#L935-L940)不保证全幅。须全源解码完成、实际 full 请求、`long_edge=0`、无 [ROI](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/viewportDetail.ts#L17-L31)、转正尺寸及字节数匹配，才记原生整帧。默认只得局部则限报该区。另标 `enableViewportForTest(false)` 的整帧对照，仍要核[纹理上限与实际位深](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/displayRecipe.ts#L23-L51)。
3. **文件。** `exportCurrent` 显式指定独立空目录、`format='tiff'`、`bitDepth=16`、`colorSpace='sRGB'`、`longEdge=0`、`instantFrame=false`、`existing='skip'`。测试桥沿用[配方](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/recipes.ts#L53-L55)且[默认覆盖](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/app/testBridge.ts#L807-L822)。核实际写成、完整解码 RGB16、ICC、方向、尺寸、无残件且排空。分列[交互复用或私有重开](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/export_handlers.cpp#L615-L669)与[池化任务](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/exporter.ts#L439-L455)，按实际宿主、槽位、请求和快照归类。

**#440 后的交付核验。** 从 `05eefb82` 到本基线，[批量测试桥](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/app/testBridge.ts#L1198-L1235)改用预备项目建立目标保护。若另测 `exportBatch`，同样每格只用独立空目录，逐项核对实际分派。按[写出回执](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/exportDelivery.ts#L89-L135)检查空载荷、目标路径、正整数尺寸和可选字节数。只接受 [written](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/exporter.ts#L472-L493) 且文件复读相符的项目。跳过、取消、失败、`unconfirmed` 分列，目标存在也不能补证或重发。[项目登记](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/export/projectExports.ts#L5-L34)单独记录，缺登记回执不从文件推断。

## 如何报首差

预先冻结一组判别用例。正控为同版同参无改动的两次独立回读。负控在获准的合成记录副本上分别换成前一代次、同尺寸有效区原点错位一列、保留 `full` 标签却改成半幅、用 F93 请求冒充 F83、删掉一个中间检查点。前四项须被拒，末项须退回区间结论。另将一处已知整数通道加一码且不溢出，预期不同像素数和最大通道差均为 1，坐标一致。CFA 与重复黑位的原点各自核对，[历史合成 DNG](https://github.com/Markhhyu/ClearRoll/blob/a3f94c5079da751daf2471f69f3913d6f22d7c19/docs/imaging-next/RAW-ORIGIN.md) 不证明原生 ARW 存在同一问题。

每对填写 `用例 / PV / 路径 / 冷暖 / 重复号 / 最后相同点 / 首个不同点 / 缺口 / 有效像素数 / 不同像素数 / 最大通道差 / 首差坐标与通道 / 处置`。先核身份、参数与坐标，再按解包 → 重建与校正 → [负片与印相或中性旁路](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/pipeline/engine.cpp#L2450-L2507) → 调色与目标变换 → 回读或写出定位。同版、同路、同精度先做 A/A 和去探针对照，确定性组逐值相等。相同条件复读仍在同一边界出现同一差异，且此前各段已证相同，才报首差。缺中间值只报区间。[线性印相采集](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/host/main.cpp#L336-L342)仅限单帧 PV2 live，不能补作 full 证据。

跨端先核[输出意图和工作版本](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/engine/src/pipeline/view_process.cpp#L409-L436)。普通预览、同目标软打样、文件三列独立。用 `setSoftProof` 打开 sRGB 打样，核[实际 export_intent 与输出格式](https://github.com/Markhhyu/ClearRoll/blob/073a7ad7195c9939ae7f5f52f26ca4d997377149/desktop/src/state/sessionRuntime.ts#L108-L135)，再关闭并核普通帧恢复。仅当输出变换、重采样、有效区及实际色域一致，才比较合成前 RGB 与文件。8 位对照按 `(u16 + 128) // 257` 量化，另留原始值。不同口径只报分支，不判错。PV1 中性仍有 ProPhoto 编码，PV2 可直接传线性源，跨版本差异不能单归去马赛克。

错帧、旧作漂移、负控失效、非有限值或资源越线立即停批，封存失败与最后通过点。重启须有能改变判断的新条件、独立复核及新预算，不拼批。
