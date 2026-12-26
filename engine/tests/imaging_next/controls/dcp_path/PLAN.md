# RAW-04 B1/B2 合成路径对照预注册

依据[第三版 RAW 控制条件](../../../../../docs/imaging-next/RAW-QUALITY-V3.md)和[逐路线要求](../../../../../docs/imaging-next/WORK.md#route-signoff)。基线 `bf752a2a`。只问已知表能否与实际解码路径、元数据和重复应用分开辨认。两阶段均不调整既有算法。合成表是诊断哨兵，不能用于产品、真实机身或画质结论。

## 冻结输入

复用 [WP-3I 构造器](../../../wp3i_fixtures.py)。一个 128 × 96、16 位未压缩 RGGB DNG，271、272、50708 分别为 Synthetic、WP3I Fixture、Synthetic WP3I。单支估算 A7IV_CM1、明示单位 CameraCalibration1、AsShotNeutral 为 (1,1,1)，无嵌入表和操作码。明暗块、彩块与斜线都由整数公式生成。三份外部 DCP 均为 2 × 2 × 1、四项齐全的线性 LookTable，既无 HueSatMap 也无色调曲线。每格 (0,1,1) 为恒等，每格 (0,1,0.5) 为有效，错机表只将 50708 改为 Synthetic OTHER。源标签和宿主实际机身字符串分别记录，不能以文件名代替标签。全程核固定字节，不覆写同一路径。

## 批次

原宿主 X 先行，离树记录版 T 复验。每种七个全新进程。每臂使用同一引擎配套资源、受控环境、同设备与同计算档。两个字节出口都要求 X/T 相等。T 只增加观测，对应算法和着色器不变，主控外核构建、依赖、Vulkan、设备健康、墙钟、排空和退出。每次 RPC 串行，出错停，保留失败。仅集成人可运行设备。

固定 PV2 全尺寸、compatible16、as_shot、镜头关闭、lens_opcodes=ignore、color_calibration=decoder、输入色域 auto、camera_ssf_profile=off，关闭胶片、自动曝光和调色，无局部层、配对、几何或打样。先在 `render_linear_print` 读取 live 的 ProPhoto RGB32F，核尺寸与整幅源一致和原始行距。PV2 no_film 且无缩放时 `print=source`。再用 `render_view` full 取 sRGB RGBA16，alpha 全满。每个请求都明示版本。禁用预取，分开记录会话与源更新。

| 臂 | GPU 去马赛克环境 | 请求 | 应验证的路径 |
| --- | --- | --- | --- |
| G0 | 允许 | 省略 profile | GPU Bayer，实际 RCD |
| C0 | 强制关闭 | 省略 profile | CPU 原算法 |
| Cplus | 强制关闭 | 有效表 | 与 C0 相同 CPU 插值，单次表 |
| Gplus | 允许 | 有效表 | 预判表有效，实际回退 CPU，同 Cplus |
| Gz | 允许 | 恒等表 | 表存在但无作用，同 G0 |
| Gw | 允许 | 错机有效表 | 单列错机行为，原版只解析和回报型号，若执行则记录错配应用，不算正确识别 |
| R | 允许 | 同一会话按下列顺序 | 对照冷进程、清除旧表和失败后原样恢复 |

R 依次为 0 关闭 → 1 有效 → 2 不存在的文件 → 3 恒等 → 4 关闭。步骤 2 要求 `not_found`、无新源，随后双出口与步骤 1 逐位一致。其余每次成功都要换源，依次对照 G0、Gplus、Gz、G0。错机 Gw 预期本版按有效表执行且报告错名，若实际与预判不同先停，禁止改写机身来通过。

## 计量与停止

- 记录真实 GPU Bayer、RCD/Malvar 和 CPU LibRaw 插值分支，记录 WB、矩阵、路径开关、表准备与应用、镜头和双光源命中。不得用环境、解包器名、user_qual、计时或 `applied` 冒充实际执行。无法证明 CPU 对照匹配，停止单项归因。
- T 取 CPU 侧车前后紧密小端 RGB32F，实际 LookTable 的 12 个 FP32 和执行像素数。C0 前后同位，C0、Cplus、Gplus 的上游完全同位。有效表前数据须有限且在 [0,1]。用原 HSV 恒定明度比例的解析值逐通道旁算，绝对误差不超过 1e−6，须有非零信号，能拒绝重复减半和全恒等。原上传与线性出口逐位同一。相同路径的 WB、矩阵、有效配置、机身和源身份都要核对，GPU 与 CPU 间的实际差异另存。
- 线性与显示出口分别计算逐点逐通道的有符号差，整数先转有符号。总差 Gplus−G0，路径差 C0−G0，直接表差 Cplus−C0，残差 Gplus−Cplus 必须逐位为零。逐项报告最坏绝对差、并列位置和值、非零分量与像素分母，保留相消。另核 Gz 与 G0、Gw 与 Gplus 的双出口。
- 反例覆盖错输入、漏重或错序、元数据伪报、表重复或漏应用、假阳性零图、错机误当匹配、偷偷改插值或改 WB/矩阵、上游单分量末位、裁切或缩放、缺回执、预取命中和撤销污染。设备异常、超时、漏项、任一应拒未拒或 X/T 漂移即停。错机有效诊断不能作为 C 路线签收。B3 只登记合成来源，不主张实拍许可；不做 B4 性能、原生 ARW、镜头实效、双光源、胶片或产品化判断。

## 预审补记

双出口后追加真实 `render_source`，同 PV2、full、long_edge=0、sRGB、原图 RGBA8，核 `source=decoded`。三份完整输出都执行同样的对照与分解，显示出口和此原图出口均排除 alpha 后计数。固定 `preview_long_edge=1600`，`SPEKTRAFILM_GPU_DEMOSAIC` 显式 1 或 0。R 第 2 步在 `m_redecode` 的 `decode_options` 中由 `check_profile_file` 先返回 `not_found` 和该缺文件路径，失败不得进入换源。T 在每次成功安装源后连续写 0 起的序号，R 四次依次为 0、1、2、3。CPU WB 为 post_scale_pre_mul，GPU WB 为 wb_norm，仅同路比较。X 不开放内部观测，T 对照相符才允许做这批合成路径的有条件说明。

预审后进一步锁定以下条件。

- `profile_tags` 加显式 50708，无光源标签。独立按 IFD0 重读字段，错机字符串长度差允许改变后续存储偏移。
- Gplus、Gw、R1 在 `decode_frame_staged_impl` 判断表有效后直接绕过 GPU Bayer，Gz 与 R3 在同处判断为恒等。Cplus 在 `apply_decode_sidecars` 懒加载，均须只准备一次。无表时不准备。T 记 `prepared_at` 为 staged、lazy 或空串。
- Gz、R3 的原始 reason 固定为 `camera profile tables leave colors unchanged`。R4 要求回到 G0 的空嵌入表元数据。每步三份输出前追加 `get_params` 读回当前配置。T 在 R2 将实际 source_revision、成功安装数、staged 入口计数的前、后值分别核为 1、2、2，X 只核公开回执与同会话配置和输出。R2 限 `camera profile not found: ` 加请求的同一缺文件绝对路径。
