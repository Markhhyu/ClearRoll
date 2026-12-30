# R-05 B · 50D 换印片和第一笔分别会改变什么

**换 2383 / 2393 可能同时换了材料、滤色校准、印相算法和扫描后的色相处理。** 在 2383 原本查表时，第一笔有效的局部曝光还可能使整张改走光学印相。2393 在本次目录没有这张表，仍要排查融合、网格与笔画本身。只看最终两张图分不开这些因素。

2026-12-30。按[事前反例](https://github.com/Markhhyu/ClearRoll/blob/a800d3b6d6f1c7c270c6e4116703bc7ba60446bb/docs/imaging-next/R05-REVIEW.md)核对[产品 1340567b](https://github.com/Markhhyu/ClearRoll/tree/1340567bb2bf1bd35ad4178f71be42344105ffc3)和[研究 5d2a3da0](https://github.com/Markhhyu/ClearRoll/tree/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8)。本轮只核源码与资源，另用自造数值检验对照设计。B 预算上限 90 分钟含复验，未开图、未构建、未占用 GPU。[第五版交接](REVISION-5.md#intake)维持 P-17、P-24 可只读试片，暂不据此确定 P-29 跟随字段、自动配光或修改默认胶片数据。

## 从材料到实际印相

两线的下列六件资源逐件相同，`engine.cpp` 和 `mask_handlers.cpp` 有差异。以下执行分支均按产品提交核对。`print_stock` 在此指电影印片。[50D](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/resources/profiles/kodak_vision3_50d.json#L10-L23) 的 `target_print=kodak_2383` 用于[另载中间片密度参考](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/params.cpp#L1731-L1744)，不能证明用户选的是 2383。

| 静态核查 | [2383](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/resources/profiles/kodak_2383.json#L10-L23) | [2393](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/resources/profiles/kodak_2393.json#L10-L23) |
| --- | --- | --- |
| 材料 | 彩色、printing、film，参考光 TH-KG3，观察光 K75P | 同角色及光源，材料内容不同 |
| [配对目录](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/resources/minilab/index.json#L222-L245) | 50D 的 sRGB、ProPhoto RGB 两槽共用一张 65³ 半精度表，标定空间 ProPhoto RGB，FNV-1a 为 `aca8242f6bd7a6a8` | 没有 50D 表项，印片配置存在 |
| 50D、TH-KG3 的中性 C/M/Y，单位 CC | [0 / 50.570 / 57.619](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/resources/neutral_print_filters.json#L758-L762) | [0 / 60.153 / 70.856](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/resources/neutral_print_filters.json#L877-L881) |
| EDR 标定负片 | [Portra 400](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/resources/profiles/kodak_2383.json#L7039-L7042) | [Portra 400](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/resources/profiles/kodak_2393.json#L7039-L7042) |

- **换了哪些材料数据。** 两份 JSON 的波长轴和对数曝光轴相同。按整行直接比较，感光度对数不同 81/81 行，密度曲线不同 256/256 行，染料通道密度不同 75/81 行，片基密度不同 81/81 行。差异可能进入[光学曝光](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/printing.cpp#L91-L121)、[特性曲线和扫描](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L594-L644)。即使光学路径完全一样也要分开看印相 CMY 和扫描结果。行数不代表影响大小。50D 不匹配上述 EDR 标定，[桌面](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/desktop/src/shared/params.ts#L903-L929)禁用有效 EDR，[引擎](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L759-L774)对强开且确实印相的错配拒绝构建。
- **哪些校准真正参与运算。** [引擎读取](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L783-L791)中性表，默认按材料和光源[重新填入](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/params.cpp#L1149-L1166)。光学路径把中性值与滤色调整合成，再算[中灰归一和曝光补偿](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/printing.cpp#L188-L214)。同为零偏移时，两组有效滤色仍可不同。[查表节点](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L4198-L4261)在印相曝光 1、M/Y 偏移 0、预闪不大于 0 时提前返回，输入增益保持 1、偏置保持 0。非静置时才相对静置计算修正。表自身的烘焙标定、[每次刷新常量和黑白参考](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L2705-L2759)与这个步骤分开核实。仅凭中性表不能断言当前成片变了多少或完全不受影响。
- **资源是否被用上。** [构建时可能覆盖配置](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/CMakeLists.txt#L302-L318)，[运行时按目录查找](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/profile.cpp#L336-L366)。本次三份材料没有同名产品覆盖。实际查表时，[未列配对返回空表，已列配对的配置或二进制失配则报错](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/minilab.cpp#L89-L180)。[配置允许统一换行转换](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/minilab.cpp#L23-L46)，二进制严格核验。必须另核运行目录、实际加载的材料及绑定的表。[旧 CPU 读回](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/docs/imaging-next/PRINT-READBACK.md#L9-L19)不能替代当前帧 GPU 分派。

## 影响分派的四个判断

1. **是否具备查表条件。** [桌面会话](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L1253-L1286)用 ProPhoto RGB，且[视图入口](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L2399-L2429)要求相应输出配置。目标 TIFF 选 sRGB 不能据此推定查了 sRGB 槽。普通彩负印相排除直接扫描、中间片和参考开关后，[有效反差蒙版](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/contrast_mask.cpp#L181-L187)或放大机模糊大于零仍会阻止[查表初始化](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L549-L580)。先核表存在并上传成功，再看当前帧是否调用。
2. **色相处理何时决定。** [构建时](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L697-L737)查表开启会跳过负片色相修正。2393 走光学时，满足彩色负片和印片等条件且常量生成及上传成功，才会在扫描后执行。常量生成失败可继续无修正的光学印相，上传失败会中止。色相常量还取决于[印片曲线和扫描数据](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/negative_hue.cpp#L530-L558)。`SPK_NEGATIVE_HUE=0` 关此节点，`force` 还能撤下已载的表。`SPK_V2_REFERENCE_OPTICAL` 只要 `getenv` 返回非空指针，哪怕值是 `0` 或空串，都会禁止查表和色相修正。[第四层](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/fuji_fourth_layer.cpp#L11-L32)对此开关的值有另一套判断，50D 自动档原本即关。不能用整套参考开关做单变量对照，也不能仅凭[回退处注释](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L4025-L4032)认定两条光学路径一定因色相不同或逐码相同。
3. **这一帧有无局部曝光。** [宿主](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/host/mask_handlers.cpp#L289-L305)跳过 PV1 和无胶片，活动笔画拒绝半格拼接及 Cineon。普通全零图在[宿主](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/host/optical_dodge_burn.cpp#L68-L127)或[引擎](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L4282-L4343)会清空，不能代表仍被采样的零图。新网格使该档印相失效，尺寸及哈希相同可复用。[活动或上传回执](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/host/mask_handlers.cpp#L333-L394)不能证明采样。[本帧有活动图](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L4016-L4088)时绕开表和融合核，在全局曝光后、印片曲线前采样，不回头重建色相节点。2383 的这条回退仍缺构建时跳过的色相修正。2393 若原本已做色相修正，首笔不会靠绕表自动关闭它。
4. **这一帧是否重新印相。** [仅改印片](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/params_schema_generated.hpp#L9-L16)会[重载配置并重建管线](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L3272-L3354)，[清除印相缓存但可保留负片](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L3360-L3387)。[缓存判断](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L2455-L2465)涉及档位、处理版本和活动图几何。普通胶片请求命中直接[取旧印相](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L2483-L2546)，未命中也可[复用负片](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L1718-L1734)。`print_cached=false` 单独不能证明走了哪种印相，尤其无胶片本来就绕过它。

## 既有证据的边界

- [半幅实拍 #503](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/docs/imaging-next/R05-HALF.md#L7-L31)用 `be9c7f3f`，至产品截点 `engine/` 未变。[采集脚本](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/scripts/v5-quality/cell.py#L109-L175)清除了继承的 `SPK_` 等开关，核对参数、代次和文件，记录缓存状态。三格仅 PV1。两格胶片首次普通预览未复用印相，之后打样、导出和第二轮均命中。打样与文件量化一致只覆盖各自出口，[普通预览与交付另有变换](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L2702-L2719)。没有实际内核、绑定、负片、中间图和 PV2 笔画证据。[既有换片实测](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/docs/imaging-next/DECISION-STUDY.md#L47-L71)也只能说明端点变化，曝光基准和旧补偿总和相同仍可出不同的图。
- [P1-N 已签的窄结论](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/docs/imaging-next/PRINT-NARROW.md#L7-L47)只覆盖一张 PV2 合成图的 50D + 2383。TIFF16 中，活动零图减无笔查表，远场 20,706 像素改变。两笔各减活动零图，远场均零差，笔心绿通道均值均下降。零图与同路径无图全幅相同，分离与融合全幅 407 像素有差，峰值 1 码。首个共同可比差在印相 CMY。该例已能分离切换底色与局部作用。本轮新增的是换片时材料、滤色头和色相节点的拆分，未复跑旧例，未给 2393 或实拍补填结果。

## 最小可推翻对照

若后续有新准入，先核同一批、构建、资源、同一帧与档位、相同处理版本和输出变换。分别固定曝光基准、旧补偿、印相曝光、中灰归一、滤色、光源和扫描设置。关闭随机、跨区、黑白校正、第四层、EDR 等额外影响。每项需独立新印相、冷算重复稳定、切回恢复。核实际负片逐位一致、实际内核和绑定，依次比印相 CMY、扫描、色相节点前后、线性底图与同一输出码。查表直接输出印相 CMY，不虚构中间光学曝光值。若差异开始于负片或仅在出口出现，转相应阶段，停下印片归因。

| 要回答的问题 | 只改变这一项 | 不能省的反证 |
| --- | --- | --- |
| A → F，2383 同材料换算法 | A 无笔查表。F 保留同一初始化，只在印相分派跳过表，走融合光学，关闭色相修正 | 全局参考开关会联动其他节点。差异覆盖整段印相，不能全归给插值 |
| F → D，固定滤色换材料 | D 用 2393，融合光学、关闭色相修正，在最后一次 `digest` 后独立固定为 F 的中性滤色，复核有效光源 | D 是实验干预。保留材料引起的感光、归一、曲线和扫描差异，不能把端点差全算给特性曲线 |
| D → E → H，分离滤色与色相 | E 只恢复 2393 自己的中性滤色。若实际有色相修正，H 再单独启用它 | F 与 E 同走光学也同时改了材料和滤色。缺 D 只能报合计，缺真实色相分派不推断 H |
| F → S → B，分离融合与激活 | S 仅在本段取消融合，无图。B 保留有效笔画请求，过清空判断后才换成活动全正零网格 | [全局禁融合](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L72-L75)还会影响[其他阶段](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/pipeline.cpp#L3878-L3885)。须核网格新上传、完整回读、绑定且确实采样。B 与 S 不同先单列激活差 |
| B → C，固定底色加笔 | C 只换回实际有效图。按独立几何核笔心、羽化带、零权重和两笔共同远场，再做镜像 | 笔心须有预定方向的响应。本轮合成反例要求远点逐码一致，笔心无响应也不得通过。清空、撤销、重开和导出还要各回相应基准 |

只做能改变判断的相邻对照。2393 原已走光学可略过查表项，做笔画时固定原有色相状态。已知同为分离光学可略过融合项。按像素逐通道核有符号差，`C−A = (F−A) + (S−F) + (B−S) + (C−B)`。这只分解指定顺序下的变化，不能相加峰值、P95 或推定没有交互。身份、执行、重复性或保护条件缺一项，即停在相应未知区间。

## 离线复验与决定

在研究树根目录用 Python 3.11 及以上运行。仅标准库和[仓库已有材料核对函数](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/engine/tests/imaging_next/controls/pins/audit_material_catalog.py)，不接收照片或实拍记录。

~~~powershell
python -B scripts/v5-quality/print_study.py
python -B scripts/v5-quality/test_print_study.py -v
~~~

[诊断脚本](../../scripts/v5-quality/print_study.py)以 SHA-256 冻结三份配置、目录、查找表与中性表原始字节，再核目录绑定。`source_catalog` 是本轮读取结果。`synthetic_only` 是 14 组自造对照，仅用两个远点和一个笔心的 RGB16 示例，固定 PV2、sRGB TIFF16，预设 +1.5 EV 后笔心绿码下降。A-H、A-C 判为混杂，F-E 判为材料加滤色，B-C 只在远点逐码相同且笔心有响应时判为局部作用。把清空当零图、跳过零图、命中缓存或无响应时均无法得到此结论。[独立预期单测](../../scripts/v5-quality/test_print_study.py)9 项通过，含同名换内容、两端反向核对和故意错配。脚本只检验给定假设之间能否比较，不解析真实执行记录，三点也不能证明整幅局部性。

**保留现行行为，先避免错误归因。** 理想方案在第一笔前确定整张作品的印相方式，切换可预览、可撤销，重开和交付沿用同一已确认底色。局部补齐执行证据可复用现有分段，无须先迁移作品或更换材料。固定光学可能减少首笔意外，但要承担速度与底色变化。保留查表底色再建局部曝光模型还要验证肩趾、羽化和反向响应。现有证据无法估计实际可见收益或整组等待成本，不据此重写引擎、修表或启动 P2/P3。

[半幅两批](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/docs/imaging-next/R05-HALF.md#L25-L31)和[印相扩批](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/docs/imaging-next/PRINT-INPUTS.md#L22-L33)保持停止，不拼样本。只有新证据能改变上述决定，且独立复核资源稳定性、素材许可和新增预算后才另行立项。届时由研究线回填实际执行、首差与不可比项，产品 P-44 复核同一修订的单张效果和文件。[原验收](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/docs/imaging-next/VALIDATION.md#L75-L84)的输出空间、输入、笔画和恢复要求不变。物理还原另需独立参考，肤色与质感另需获准样张盲评。
