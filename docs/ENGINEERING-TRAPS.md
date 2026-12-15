# ClearRoll 技术注意事项（Traps）

对应 [AGENTS.md 第四节](../AGENTS.md)。沿用源码、测试和历史文档中的编号。机型、参数和实测值对应当时的条件，复测时记录当前环境。

## 光谱和颗粒

- **Trap 1（默认非确定性）**：`glare` 每次运行使用无种子随机场，两次相同配置渲染可差达 `0.042`。做逐像素对比或回归验证时，必须开启 `debug.deactivate_stochastic_effects = true`（或同时关掉 `glare` 和 `grain`）。怀疑引入 bug 前先跑两遍确认可复现。

- **Trap 2（实测 profile 含 NaN）**：如 Portra 400 的 `channel_density` / `base_density` 在 UV/IR 波段含 NaN（表示无实测数据），不可随意报错丢弃或改值，必须在构建光谱常量阶段将其透射率置零（见 `engine/src/core/spectral.cpp`、`json.cpp`）。

- **Trap 6（`float16` 不是免费的）**：IEEE 754 `fp16` 最小次正规数约 `5.96e-8`，会导致 `log10(max(raw, 0) + 1e-10)` 的 `1e-10` 下溢成 `0` 进而产生 `-inf`；实测光谱核用 fp16 存储相对误差达 `2.7e-3`。胶片主链保持 `float32`，不要为了省显存直接降精度。

- **Trap 8（颗粒分布必须检偏度）**：近似噪声模型哪怕 RMS（二阶矩）误差在 0.14% 内，若把偏度（skewness，三阶矩 `1/sqrt(mu)`）压扁成 0，暗部与高光颗粒质感会完全失真。验证颗粒等价性必须同时检查三阶矩。

- **Trap 9（分块边缘）**：独立的逐像素颗粒采样不需要邻域。`grain_blur`、微结构等空间滤波的分块边缘要覆盖实际核的有效半径。历史约 `4 px` 只适用于对应配置，改变尺度或核后要对照整图验证接缝。

- **Trap 13（光谱上采样紫色盲区）**：`RGB → 光谱 → XYZ → RGB` 往返在紫色/蓝紫波段有结构性误差（均值约 3.07 dE，向蓝偏移约 6°），源于三通道重建双峰光谱的欠定性，非代码缺陷，勿强行修改曲线去“修”紫色。

## 色彩和冲印

- **Trap 11（色彩 bug 静默且易被同质测试漏掉）**：色彩链路出错通常不崩溃、甚至能出“看起来像照片”的错图。不要只喂线性输入测参考图，必须测**表示不变性**（同一场景的不同编码/位深输入应渲染一致）。

- **Trap 12（入口即场景线性契约）**：`preprocess` 之后整条管线假定输入为**场景线性 ProPhoto RGB**（见 `desktop/HOST-PROTOCOL.md`、`engine/host/image_io.hpp`）。绝不可把传递函数解码推迟到 `upsample` 内部；外部修图软件带影调曲线导出的 TIFF 不可逆，不要尝试做适配层。

- **Trap 21（放相灰平衡刻意使用 sRGB）**：`core/printing.hpp::kMidgrayProbeColourSpace` 刻意沿用 `"sRGB"` 评估中灰，而非 `io.input_color_space`。擅自“修复”会使 93% 以上像素偏移 2 个码值并打破上游 parity。

- **Trap 22（两个 wire 参数与直觉不符）**：① `camera.lens_blur_um` 在上游 Python 引擎中恒被裁剪（C++ 生效，属于已知并锁定的 parity 差异）；② `dir_couplers_amount` 超过约 `1.736`（Portra 400）会导致逆曲线非单调，前端滑块上限需受此约束（见 `desktop/src/shared/params.ts`）。

- **Trap 30（`exposure_compensation_ev` 移底片不移相纸亮度）**：放大机自动按曝光补偿重定印相时间，因此 `exposure_compensation_ev` 改变的是场景落在特性曲线上的位置（反差、趾部/肩部），而非成品亮度；调整成品亮度用 `enlarger.print_exposure`。做对照实验时不要拿 Exp. Comp. 当增益。

- **Trap 31（彩色宽容度远窄于影调宽容度）**：Portra 400 + Endura 影调宽容度约 5.66 档，但彩色有效范围仅约 4.2–4.4 档；低于约 `-3.5 EV` 乳剂已未记录色彩，强拉暗部只会得到发灰的亮部。

## Vulkan 和性能

- **Trap 17（开发机不是干净基准）**：GPU 负载波动会让同一份代码耗时相差甚远。测性能必须**同一次会话内交错测量（A/B/A/B）**，注明显卡型号与后台负载；速度与正确性分开汇报。常用计时开关：`SPEKTRAFILM_NODE_TIMINGS=1`、`SPEKTRAFILM_DECODE_TIMINGS`、`SPEKTRAFILM_TRANSFER_TIMINGS`、`SPEKTRAFILM_RAW_LEGACY_PACK=1`。

- **Trap 18（渲染慢不是退回 CPU 胶片引擎）**：胶片无 CPU 路径。若渲染异常慢，优先核对：① `hello` 的 `backend.api == "vulkan"` 且 `render_core == "native-vulkan"`；② 中间显存缓冲是否正常复用（`gpu::BufferRef` + 节点边界 flush，反复渲染池子是否持续增长）；③ `core/setup_cache.hpp` 缓存是否命中；④ RAW 是否走了融合装箱且未重复上传。

- **Trap 19（释放 ≠ 空闲，禁止删节点边界 `flush`）**：缓冲引用计数归零不代表已录制的 GPU 指令已读完它；立刻复用会导致无报错静默画错。**严禁**为了提速删除 `pipeline.cpp` 中 `SPK_NODE` 宏及 `blur.cpp` 中 `Blur::mixture` 的 `gpu_->flush()`。当前 `vulkan_gpu.cpp` 默认走带自适应线程预算的批处理提交（`sync_dispatch_ = false`，详见 Trap 36），仅当显式设置 `SPEKTRAFILM_VULKAN_SYNC_DISPATCH=1|true` 诊断开关时退回单 dispatch 提交。

- **Trap 20（Shader 矩阵转置约定不同）**：`spk_tc_b`、`spk_cam16ucs_compress` 要求行主序 `M`；`spk_matmul3`、`spk_cctf_encode_matrix` 要求转置 `M^T`。务必使用 `pipeline.cpp` 中的 `row_major()` 与 `transposed()`，写反会造成类似调色偏差的静默色偏。

- **Trap 36（GPU 提交预算与设备丢失）**：保留 `vulkan_gpu.cpp::adapt_batch_budget` 按实测提交耗时调整预算，以及 `dispatch()` 对长任务的切分。慢卡（设备本地堆小于 6 GiB 或非独显）从 8 M 线程起步。2026-12 的 Quadro K620 全尺寸测试中，固定 96 M 会触发设备丢失。不要把该机结果当成所有驱动的固定超时阈值。发生 `VK_ERROR_DEVICE_LOST` 后，宿主退出并由桌面端监督重启。

## 协议和验证

- **Trap 15（纯重构也可能破坏 wire 契约）**：代码搬移可能悄悄漏掉 `hello` / `capabilities` 字段。凡改动 `engine/host` 返回结构，必须 diff 实际输出并同步检查 `desktop/src/shared/protocol.ts` 与双方测试。

- **Trap 16（无效守卫反模式）**：警惕“只在绕过或关闭该功能的配置下才通过的测试”（例如在关闭颗粒的 LUT 模式下测试颗粒开关）。每次看绿灯都要反问：测试输入是否真正触发了被测分支？

- **Trap 23（`ctest` / parity 全绿 ≠ 画面正确）**：底层单元测试不走真实 RAW 解码、方向翻转与桌面窗口绘制（曾出现整图上下颠倒而 27/27 parity 全绿）。涉及显示与解码的改动必须过 `desktop/src/shared/surfaces.test.ts` 并在真机应用里看图确认。

- **Trap 24（测试必须隔离持久化设置）**：依赖应用设置的测试不得读写本机共享存储，必须注入临时 `Storage`（见 `desktop/src/state/settings.ts`），防止用例之间串味或受开发者本机状态污染。

- **Trap 26（核对实际执行）**：常规纯 Markdown PR 的 Desktop 工作流通常只运行 `Select jobs`，仓库规范与 CodeQL 仍可执行。缺样张、CTest 零用例或启用模拟宿主也可能正常退出。核对实际执行范围和通过、失败、跳过数。

## 桌面与文件

- **Trap 27（画布内绘制的 UI 颜色须匹配纹理色彩空间）**：任何直接画进画布纹理的纯色（背景留边、蒙版叠加色等）必须先编码到该纹理当前色彩空间（sRGB / Display P3 等），不要照搬旧 macOS ProPhoto/ROMM 硬编码数值。

- **Trap 28（客户端与测试不得硬编码引擎输出色域）**：必须读取 `open` 返回的 `output_color_space` / `params.io`，禁止假设固定为 sRGB 或 ProPhoto（见 `desktop/HOST-PROTOCOL.md`）。

- **Trap 32（单键快捷键不得抢占聚焦输入框）**：`←/→`、`C/V/H` 等无修饰单键快捷键**禁止**注册为原生菜单 accelerator，必须经 `desktop/src/windows/keys.ts` 的 `isTypingKey` 在输入框聚焦时放行（见 `keys.test.ts` 与 `desktop/tests/e2e/editor.spec.ts`）。

- **Trap 33（单元测试全绿 ≠ 所有界面表面一致）**：规则——**每一个展示照片的表面（画布、导航器、直方图、导出、胶片条裁切框）都必须与画布当前裁切和旋转一致**。新增展示表面或读数必须在 `desktop/src/shared/surfaces.test.ts` 中加裁切 + 90° 旋转对照用例。

- **Trap 34（批量导出期间锁定当前帧切换）**：任何会替用户切换或修改当前打开帧的新入口，必须检查 store 中的 `batchExporting` 锁（见 `desktop/src/state/session.ts`、`filmActions.ts`、`geometry.ts`、`history.ts`、`clipboard.ts`）；但批次内部 `select` 本身不能被锁。

- **Trap 35（编辑记录与原片隔离）**：`desktop/src-tauri/src/files.rs` 将编辑记录保存在 `%APPDATA%\app.clearroll.desktop\Sidecars\<name>-<sha256[:16]>.spektra.json`，用文件指纹辅助重命名后的匹配。`legacy_migration.rs` 负责旧应用目录迁移，首次读取时兼容原图旁的旧 `.spektra.json`。自动保存、缓存和测试不得写入原片目录。用户主动发起的重命名、照片导出或 XMP 导出按各自的路径及冲突规则处理。

## 归档编号

保留历史引用。旧流程已停用，编号 7 中的色彩兼容要求仍有效。

- `3 / 4 / 5 / 10`：旧 Python / Numba / MLX / skimage 历史；`14`：旧 macOS bundle 资源回退（见[验证清单](VERIFY-CHECKLIST.md)中的宿主查找顺序）；`25`：Swift `@Observable didSet` 递归；`29`：macOS `kCGImageDestinationEmbedThumbnail`。
- `7`：旧 `colour-science` 隐式 float64 历史；**保留 1 点注意**：`engine/src/core/colour.hpp` 引用了它——不要把同色域 CCTF 中的近似单位 CAT02 矩阵优化掉（会偏移 `3.8e-4`）。
