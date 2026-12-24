# RAW 基础成像质量 · 第三版验收方案

[返回第三版终稿](REVISION-3.md) · [第二版验收标准](VALIDATION.md) · [样本与用途](data/README.md)

**本方案规定实验设计，实测结果按批次另行记录。** 首先用 Sony A7 IV（A7M4）的 Bayer RAW 区分三个问题。默认打开时实际看到了什么？关闭胶片后问题还在吗？同一处理路径上只改一项，能否改善指定场景而不损害其他场景？结论只覆盖所测机型、文件、镜头、光源、显示与输出条件。

## 一、先还原照片实际经过的路径

以 [main 快照](https://github.com/Markhhyu/ClearRoll/tree/824f5f5e1537ef818a9e60650aadca6e0f5cb97d) 为入口。下表为源码预期，须用获准的实际宿主和桌面回读后才能当作运行证据。识别不了路径就记未知，先修测量。不能依据按钮名称推断算法。

| 入口 | 已知分支 | 最小反例与核验 |
| --- | --- | --- |
| 普通新图、旧作与预设 | [新照片](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/desktop/src/shared/newPhotoDefaults.ts#L36-L41)通常不写处理版本，[缺省版本为 PV1](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/desktop/src/shared/sidecar.ts#L21)。允许显式选择 PV2 | 无侧车、显式 1、显式 2、未知版本分别打开、切换和重开。旧作不迁移，未知版本不能悄悄按新模型保存 |
| 全尺寸与快速预览 | [GPU Bayer 路径](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/src/pipeline/engine.cpp#L1088-L1103)对全尺寸且宽高均至少 9 的 PV2 Bayer 使用 RCD。PV1 全尺寸保留 Malvar，半幅快速路径用 2×2 | 固定方向、奇数边界及同一裁剪区。区分适屏首帧、正确全质量帧、1:1、打样与 TIFF16。用错图、过期帧、半幅冒充全幅作负例 |
| 亮部信号 | [桌面解码选项](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/desktop/src/shared/whiteBalance.ts#L123-L163)没有下发 `raw_mode`，当前桌面侧车无相应开关。只有宿主协议可显式选择 `headroom`，[宿主缺省](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/host/session_handlers.cpp#L286-L288)为 `compatible16`。分段限幅见下文 | 分开记录感光点饱和、白平衡后超 1、重建后和输出编码前限幅。局部恢复仍可能有效，不能从代码估算丢失档数 |
| 颜色与镜头 | [宿主条件](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/host/session_handlers.cpp#L572-L607)及 [CPU 条件](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/host/image_io.hpp#L155-L158)会使改变像素的 DCP、DNG 双光源或镜头操作码绕开 GPU Bayer。无效应的配置可能留在原路径 | 用空操作配置、故意错机身、缺配置、校准重复应用作反例。逐条记录实际去马赛克、矩阵、色表和镜头命中，核对缓存与撤销 |
| 相机响应与胶片 | [机型匹配](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/src/core/camera_ssf.cpp#L194-L199)先处理 A7R II，部分宽泛 Sony 名称可能进入 A7M4 的估算响应。该光谱适配默认关闭 | 检查 ILCE-7M4、核准别名、ILCE-7M3、ILCE-7RM2、FX3 及未知型号。非目标不得被误当作 A7M4。关闭时图像与配置不变。不能用此项解释默认肤色 |

**逐段查高光。** [RCD](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/src/shaders/vulkan/spk_bayer_rcd.comp#L204-L207)和[高光恢复](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/src/shaders/vulkan/spk_bayer_highlights.comp#L165)在兼容模式下限制上界为 1。开启余量后这两处不截该上界，RCD 仍有非负约束。[Malvar](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/src/shaders/vulkan/spk_bayer_demosaic.comp#L121-L123)在矩阵变换前同样区分兼容限幅与仅保留下界。[色度降噪](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/src/shaders/vulkan/spk_bayer_chroma_denoise.comp#L28-L35)在兼容模式还按通道余量缩放修正量。若另走 [DCP 有效色表](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/host/camera_profile.cpp#L516-L555)，表内明度仍限于 [0, 1]，不能据此断言最终 RGB 全部在此范围。只核对实际命中的阶段。

每张匿名测试编号关联构建与资源版本、输入格式和有效区、方向、黑白电平、白平衡增益、曝光归一化、处理版本、解码器与实际核、降噪和去紫边状态、校准配置、缓存命中、帧号及输出 ICC。采样点缺失就缩小结论。保留未插桩对照，防止观测改变时序。仅在授权隔离区保存可复核的原始记录。

## 二、十二项问题与分流

编号供定位，非十二项必做开发。P0 先测路径与差距，P1 只选已证实的主要短板，P2 等前置。沿用[第三版的签收边界](REVISION-3.md)，B 阶段可整理已有证据、设计夹具和复现旧路径，候选实验须另获放行。

| 编号 | 要作的决定 | 最小对照与退出 |
| --- | --- | --- |
| RAW-01 · P0 | 当前用户是否实际看到预定路径 | 对照上表并核缓存冷暖、切换、恢复。身份或帧不符先处理正确性，不下画质结论 |
| RAW-02 · P0 | 最大差距来自默认风格、信号处理还是胶片 | 同图做下节三类比较。若仅胶片出口退化，优先在曝光、印相、扫描逐段定位 |
| RAW-03 · P0 | 额外高光余量是否值得保留 | 固定全幅 PV2、同一 GPU 路径、白平衡和输出，关 DCP 及额外处理，通过隔离宿主协议仅切 `decode.raw_mode` 的 `compatible16` 与 `headroom`。如需接入桌面，另审协议、侧车字段、缓存身份与旧作缺省 `compatible16`。沿宿主原定曝光恢复，统一中灰后与未剪切包围曝光参考比亮部误差、肤色色相和白衣纹理。全通道无信息时只评估伪影 |
| RAW-04 · P0 | 校色收益是否独立于解码路径 | 同图固定处理版本，比较 GPU 路径关闭校准、CPU 关闭、CPU 开启。固定条件见下文。前两者量化整条路径差异，后两者只切一项校准。实际开关总效果另报。若无匹配的 CPU 对照，停止因果归因 |
| RAW-05 · P0 | A7 IV 是否匹配正确，校准是否跨光源稳定 | P0 仅指问题优先级。C 范围签收后才能跑 C1，C2、C3 仍受原依赖限制。与 WP-3I 对照，校色前先验黑白电平、中性轴和机型。误配、旁路漂移或重复校正直接阻断 |
| RAW-06 · P1 | 高感彩噪能否降低且不损失纹理 | 固定曝光与重建，对照原色度滤波和一个噪声自适应候选。比较灰区噪声、暗部色斑和皮肤、毛发保留，过度平滑则淘汰 |
| RAW-07 · P1 | 是否需要替换 RCD | 同一 Bayer 输入固定降噪、锐化与色彩处理，以 RCD 对单个边缘自适应方案，按织物、斜线、发丝查伪色、摩尔纹、接缝与整帧成本。不能用 PV1/PV2 的整体差异归功于单一算法 |
| RAW-08 · P1 | 机身镜头组合是否正确校正 | 对照无校正、已知正确组合、错误组合。分别测平场、直线、中心与边角色差、裁切和方向。合成 DNG 不证明原生 ARW 覆盖 |
| RAW-09 · P1 | 锐利感来自真实细节还是锐化 | 相同输入比较关闭与单一捕获锐化，检查边缘响应、光晕、噪声放大和皮肤质感。仅风格偏好留作选项 |
| RAW-10 · P1 | 画质增益能否保留到成片 | 复用下节两个出口，固定片种、相纸、曝光、种子和输出。相机单项按 C3，联合重建需 S4 和另一未见组，分别测旧链、只改相机、只改重建、组合 |
| RAW-11 · P2 | 联合 AI 重建是否必要 | 仅传统方案在独立高感组仍有可复现短板时立项。对同成本简单方案，查虚构细节、权重来源、许可、离线分发、显存和回退。任一环缺失不接入 |
| RAW-12 · P2 | 结论能否扩展 | 新机型、镜头、设备分别留出，复核未知机型拒绝与回退。只在通过的交集内声明支持 |

### RAW-04 的控制条件

在独立宿主进程中用 [SPEKTRAFILM_GPU_DEMOSAIC=0](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/host/session_handlers.cpp#L501-L505) 固定两组 CPU 对照，记录 LibRaw 实际算法。三组锁定相同 `raw_mode`、全尺寸、镜头校正关和 `camera_ssf_profile=off`。确认首组命中 GPU。若 CPU 两组实际算法不同，只报告合并效果。

基础出口绕过[胶片阶段的感光响应适配](https://github.com/Markhhyu/ClearRoll/blob/824f5f5/engine/src/pipeline/pipeline.cpp#L285-L301)。另按 C 路线在适用输入上开启胶片，固定解码路径，分别对单一解码校正（DNG 双光源或有效 DCP）和相机响应做全关、各自单开、同时开启四组，核对实际变换、层间曝光和尾部差异。

### 校色不能混用的三类数据

1. 原生 ARW 的相机到工作空间变换、DNG 双光源矩阵和 DCP 色表分别登记。现有 [DCP 实现](../../engine/host/camera_profile.cpp)主要处理 HueSatMap、LookTable。不能把完整相机矩阵再次直接乘到已转入 ProPhoto 的图像上。
2. [WP-3I](../superpowers/specs/2026-12-12-wp3i-dcp-calibration-design.md) 的 S-1/S-2 是日光和暖光色卡，S-3 验真实 DNG 操作码。双光源对照只对适用 DNG 进行。转制文件须记录转换过程，不能代替同一机型的原生解码验证。
3. 机身光谱响应与片种适配独立记录实测或估算来源。C1 要求目标及核准别名全部命中、近似名误配为零。C2 需按光源报告曝光误差和尾部，均值改善不能抵消最差组退步。

## 三、商业参照与两条输出

以下是公开功能提供的对照问题，不代表已测排名，也不推断闭源实现。只在本机具备合法工具、素材和输出使用权限时比较。不复制商业配置文件或镜头数据库。缺任一参照时保留缺项，内部基线仍可独立验证。

| 参照 | 对照任务 | 避免误判 |
| --- | --- | --- |
| [Capture One ProStandard](https://support.captureone.com/hc/en-us/articles/27884003595421-Understanding-ProStandard-profiles) | 人像从阴影到亮部的色相过渡，曝光调整后的红橙色、肤色和饱和颜色 | 记录机型配置和基础曲线。无对应配置标缺测，不能把默认偏好当成物理正确 |
| [Lightroom Classic](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/enhance-details.html) | Raw Details 检查细边、发丝、伪色，Denoise 检查高 ISO 纹理与噪声 | 默认、细节增强和降噪分开，记录版本、附加计算和输出分辨率 |
| [DxO DeepPRIME](https://userguides.dxo.com/en/pureraw/general-overview) 与[光学模块](https://userguides.dxo.com/en/photolab/the-customize-tab) | 联合去马赛克与降噪、机身镜头校正、中心与角落清晰度 | 记录模块命中、锐化、几何校正和裁切。固定后续渲染器，线性 DNG 不直接和带曲线的成片比 |

**三种观察使用同一原始帧，分开报告。** ① 全新导入的默认渲染，保留各自默认风格。② 尽可能中性的同一机位、同一帧、同白点与中灰输出，关闭额外风格和非必要锐化，统一裁切、尺寸、色域、ICC 与位深。③ 以同一目标亮度调曝光、拉暗部和恢复高光，比匹配结果及耗时。相同滑杆刻度不代表相同物理量。不可关闭的处理注明，不据成片反推单个内核优劣。

**ClearRoll 另留两条输出。** 基础出口关闭胶片并固定中性调色，分存线性阶段值和可比显示图。成片出口固定 Vision3 50D + 2383，另列已有 50D + 2393 回归，禁止互代。用完全相同的候选做开关前后配对。预览与导出只在相同输出条件、尺度及重采样口径下比对，首帧延迟另报。

## 四、什么证据足以提名

- **样本**　覆盖日光、阴影、钨丝灯、LED、混光，低感与高感（优先检查 ISO 3200–12800）、逆光、白衣、深浅肤色、暗部、发丝与织物。色卡、中性参照与包围曝光按场次配套，缺参考不报告绝对准确度。私人素材须按用途另核授权，原片只读，不入仓、不上传、不交 CI。只共享授权合成数据与脱敏汇总。
- **分组**　按人物、来源、场次防重合。既有 A7 IV 的 40 组探索数据及参与开发、调参、标定或选型的 50D 等素材只作探索与回归。验证组不调参，选定单项后由独立人到 V2 才一次解封最终集。按独立组与观察者的重复性、目标效应和检出率定样本量，不能把像素或连续帧当人数。
- **独立 RAW 单项的用途登记**　[现有检查器](../../engine/tests/imaging_next/data/route_policy.py)只接受 S3、C3_single、C3_combo、D3。独立 RAW 单项不借用旧键，也不向原工具写入新键。由数据保管人在仓外另册登记用途、授权与撤销、固定输入、判据和独立复核人，按[原分组规则](data/README.md)与四路线、已见及封存清单联合核对全部关联组。关联不明、用途未批或留出重合时不发放，不得提名。两人独立核对签收后，获准复核人一次访问验证组，留回执并立即记为已见，失败后不得复用。旧工具通过不等于该项获准。未完成用途签收时只留探索结果。
- **主指标**　每轮只预登记一个主要判据。例如 RAW-03 用有可靠未剪切参考的亮部区域归一化线性误差，锁定区域选择、通道权重和曝光对齐。WP-3I 色卡按 24 块中心取样、D50 Lab 测 ΔE00，日光与暖光分别查中位和 P95，原估计值仍需校准。无真值人像不报绝对肤色误差。
- **裁决**　沿用[统计判定](VALIDATION.md)。由 A/A 和实际容许变化事先冻结最小有意义收益 δ、非劣界限、组别、样本量、多重比较与停止规则。越小越好时，按独立组配对的候选减基线差值 95% 区间上界须低于 −δ，越大越好反向。每个关键组须通过非劣保护，缺测、未锁界限或区间跨线均不提名。不套用其他项目的 5%。
- **保护与盲评**　检查肤色与暗部、伪色、细节、ICC、全程峰值显存，首帧到正确全帧、导出、取消与排空的中位及 P95。按 [VALIDATION 第四节](VALIDATION.md)和[样本台账](data/README.md)预登记场景、观察者、显示环境、剔除与停止条件。由未调参人员主持盲评，随机换边，混入 A/A、重复和已知退化，保留相同与无法判断。控制失败只报告可核的客观项。独立复核者重放并分列准确性、偏好和资源代价。
- **退出**　错帧、损坏旧作、错误回退、资源越线立即按[原硬失败规则](VALIDATION.md)停止。隔离目录执行 A→B→A，重开、换片再切回，核旧配方、像素、缓存、打样与 TIFF16。不能恢复就禁止接入。正式提名还需[主规划的专项复核与 V 阶段条件](REVISION-3.md)。
