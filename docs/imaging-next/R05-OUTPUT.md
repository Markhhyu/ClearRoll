# R-05 A · 打样一致时，普通预览为什么还会不同

**给 P-44 的结论。** [#503 半幅记录](R05-HALF.md)里，PV1 已完成三格的软打样都吻合量化后的 TIFF16。即使将普通预览和 TIFF16 也按同一规则降到 8 位，三格仍各有至少 18 万、217 万、226 万像素相差 2 码或更多。**单靠降位不能解释两组比较的差别。** 后续[第四批交叉](R05-CROSS.md#quiet)已在 PV1 半幅 50D + 2383 的同一帧验证输出端 CAM16-UCS 色域压缩解释。保留精细打样确认。没有依据调整默认曝光、给两种印片排名或把差异归给胶片。

2026-12-30。按[产品 1340567b](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/docs/product/PHOTO-WORKFLOW-5.md#single)读实现，按[研究 5d2a3da0](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/docs/imaging-next/REVISION-5.md#quality)读实验。产品从 #503 所用的 `be9c7f3f` 到此截点 `engine/` 没有差异。研究树的引擎与产品不同，未用研究树替代产品。这里只核源码、已发布的单格汇总和合成反例，不证明二进制、资源和运行路径一致。

## 能从原记录推出什么

[采集脚本](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/scripts/v5-quality/cell.py#L136-L164)在半幅会话取得普通 RGBA16、指定 TIFF16 目标的打样 RGBA8、实际 TIFF16 文件。第一组比较普通预览与文件的 RGB16。第二组比较打样与文件降位后的 RGB8。每格重复一次，允许复用印相缓存。没采到变换前的线性值，也没在同一个出口只切换变换。

对一个已编码的 16 位整数 `x`，[着色器](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/shaders/vulkan/spk_view_pack.comp#L15-L35)的降位等于 `q(x) = floor((x + 128) / 257)`。[原采集](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/scripts/v5-quality/cell.py#L50-L68)升到 32 位后再计算。下表只对已记录的普通预览和文件两者作数学推导，不模拟打样、重采样或显示器。

| PV1 单格，各 8,236,816 像素 | 原最大通道差，16 位 | 两边都降位后，最大通道差下界 | 两边都降位后，至少一通道差 ≥2 的像素数下界 |
| --- | ---: | ---: | ---: |
| 无胶片 | 45,136 | 175 | 184,690 |
| 50D + 2383 | 17,688 | 68 | 2,173,309 |
| 50D + 2393 | 18,779 | 73 | 2,268,678 |

- 穷举 65,536 个码，65,535 对相邻码中有 65,280 对降位后相同。例如 25,572 和 25,828 都变成 100，掩盖的最大差为 256。跨区间时，128 和 129 只差 1，却分别得到 0 和 1。
- 任意两码相距 `d`，降位后相差至少 `floor(d / 257)`。原差达到 514，降位后就至少差 2，因此原表中达到 514 码的像素数可直接作下界。该下界不能反推出精确数量、可见比例或哪张更好。仅有打样相等，也推不出打样量化前与文件逐值相等。

## 先分清三种出口

| 出口 | 产品实际选择条件 | 对照时容易混入的差别 |
| --- | --- | --- |
| 普通 `render_view` | [宿主](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/host/main.cpp#L573-L584)在没有打样时接受 RGBA16。PV1 用[显示矩阵](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L2644-L2656)，关闭色域压缩。PV2 使用交付变换 | 半幅会话的 full 保留 3514 × 2344。[半幅 Bayer](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L1105-L1129)排除了 RCD，不能当原生全幅 |
| 打样 | [`render_proof`](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/host/export_handlers.cpp#L286-L311)按目标文件位深准备。TIFF16 目标先量化到 16 位，按需缩图，再走目标到显示的转换，最后[返回 8 位](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/view_process.cpp#L409-L441)。同为 sRGB 时，第二次转换的同色域分支跳过矩阵 | [画布打样](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/desktop/src/state/sessionRuntime.ts#L108-L128)是另一种请求。[只给 `render_view` 加 `export_intent=true`](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/host/view_request.cpp#L33-L50)会启用打样并强制 RGBA8，无法保持 16 位只切变换 |
| `export_frame` 写 TIFF16 | 同一导出准备逻辑，三通道、16 位、无打样。[输出选择](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L2702-L2721)使用 CAM16-UCS，PV1 在输出端关闭亮度压缩，PV2 保留[默认亮度压缩](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/core/params.hpp#L596-L601) | 比解码后的 RGB，核尺寸、坐标和 ICC。去掉预览不透明 alpha，[RGB 与 RGBA 打包不同](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/shaders/vulkan/spk_view_pack.comp#L38-L61) |

**下次在目标矩阵后、CAM16 前核对。** [无胶片 PV1](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/engine.cpp#L2469-L2483)先编码 ProPhoto，PV2 直用线性源。两版局部调整相对目标变换的顺序也不同。逐版逐配方独立设参考，先排除局部调整、缩放、裁切和额外处理。到[线性目标 RGB](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/view_process.cpp#L277-L325)时要知道实际输入、目标和矩阵，随后核对是否真正分派 CAM16。打样还用带统计的另一入口。只改变换描述仍不够，[调用点](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/pipeline/view_process.cpp#L409-L411)还控制是否允许压缩。分派成功也不保证每个像素都触发[色度膝点](https://github.com/Markhhyu/ClearRoll/blob/1340567bb2bf1bd35ad4178f71be42344105ffc3/engine/src/shaders/vulkan/spk_cam16ucs_body.glsl#L88-L125)。

## 离线复核

在研究树根目录运行[两像素对照](../../scripts/v5-quality/output_study.py)与[独立预期](../../scripts/v5-quality/test_output_study.py)。只用 Python 标准库，在内存里构造两组 RGB 和压缩前的浮点字节，不读取照片、历史批次或宿主。例子使用预先指定的码值，没有计算胶片或 CAM16。

~~~powershell
python -B scripts/v5-quality/output_study.py
python -B scripts/v5-quality/test_output_study.py -v
~~~

实跑 8 项通过。第一像素的三通道降位后都是 100，第二像素红通道仍从 0 变到 2。对照还单独构造了两个像素降位后全相等、16 位仍有差的例子。故意对换错误、重复不稳、单码残差、缺上游、降位、错帧和恢复失败均不能归为变换所致。**这是判读规则的验证。** 每个样本里的帧、分派和阶段都是合成标签，脚本不能验收真实回执，也不能补齐 #503。

## 重启时的最小对照与停止条件

1. [原两批](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/docs/imaging-next/R05-HALF.md#L27-L31)在空载 CPU 50.77% 和 45.21% 时分别停批，PV2 未开图。保留两次拒收和[全幅限制](STAGE1-INPUT.md)。本轮只用两个合成像素、零实拍、零构建、零 GPU 时段，A 含复核上限 70 分钟。没有稳定的独占时段或独立设备、获准输入、新增预算和独立准入，不重开。不能续接旧批。
2. 另获准后，先在新批的一张同源半幅、PV1、50D + 2383 里验证能否区分原因。沿用 [RAW01D](RAW01D.md) 的胶片交叉对照，不沿用其 R-HEAP 或放行条件。无胶片须另按 [RAW01C](RAW01C.md) 核对，[胶片探针](https://github.com/Markhhyu/ClearRoll/blob/5d2a3da0a048a48d1ad7d9df69cc3ad7588008b8/engine/tests/imaging_next/raw01d_probe/film_probe.py#L38-L47)明确排除无胶片。2393 也须独立参考。保留原六格完整验收，单格不得代替六格。
3. 固定输入、同一修订、解码、实际印相、随机种子、几何、输出色域和位深。先核未插桩原版与观测版原始像素相同，每个条件均重复读回。观测版逐次验证帧归属、目标矩阵后整幅 RGB32F 值有限且字节一致、真实分派和刷新成功。只在隔离研究副本同步控制变换选择和压缩开关，保留两个出口各自的请求意图、通道和写出。PV1 固定矩阵和编码方式，只切换后续 CAM16 的执行，始终关闭输出亮度压缩。
4. PV1 原始两端记作 `V / F`。同关应为 `V / V`，同开为 `F / F`，反转为 `F / V`，撤回为 `V / F`。每侧逐值核对，不能只看总差。PV2 原始两端都走交付且亮度压缩开启，先要求同版零差，不套 PV1 的开关。原始零差不报消除率。
5. 缺证、错配、不稳、撤回失败或资源超线就停。线性输入不同则向前定位，不归给输出。统一变换仍有残差或反转不跟随，保留从线性目标到文件的未决区间。全部符合才支持该条件下的输出变换解释，到此结束。不把整个差额归给膝点，也不据此承诺物理色准、屏幕显示或肤色偏好。
