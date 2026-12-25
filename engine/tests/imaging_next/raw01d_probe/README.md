# RAW-01D 离树全幅胶片探针

[诊断记录](../../../../docs/imaging-next/RAW01D.md) · [合成核验](../raw01d/DESIGN.md) · [基线仪表](../raw01c_probe/README.md)

只在离线测试机的三个独立源码副本中构建，禁写产品树、禁打包。无参数时不改变产品的变换选择。堆策略一旦编入即生效，不能靠取消环境变量恢复，回退要退出整个进程并换回未改构建。以下为接入说明，仓库不包含本地素材、驱动脚本或任何准入许可。

## 构建矩阵

从 2c060f2 导出三份干净源文件，保持资源、编译选项、依赖和驱动一致。使用 UTF-8 和 LF，所有插入点必须唯一。以 `engine/src` 为根，读取 `gpu/vulkan_gpu.cpp`、`pipeline/engine.cpp`、`pipeline/view_process.cpp` 和 `shaders/vulkan/spk_cam16ucs_body.glsl` 为 gpu、engine、view、shader。在本目录的 Python 搜索路径下依次生成字符串。只把替换结果写回各自的离树副本。

```python
from heap_probe import bounded, ledger
from film_probe import instrument

plain_gpu = bounded(gpu)
observed_gpu, observed_engine = ledger(plain_gpu, engine)
observed_engine, observed_view = instrument(observed_engine, view, shader)
```

1. 原版保留全部原文，仅用于允许的合成等价性检查。
2. R-HEAP 不带观测的对照只换 gpu 为 plain_gpu。
3. R-HEAP 观测版换 gpu、engine、view 为三个 observed 结果。shader 仅做锚点检查。两版均在同一 Vulkan GPU 上执行原着色器，保持节点屏障和 flush。每份独立 Release 构建 `clearroll-host`，开启原生 RAW、宿主和 Vulkan，关闭 LTO。固定 `SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX=8000000` 限制单次提交压力，不保证驱动不会超时。

必须事先确认独显、一个本地堆和一个非本地堆，不能用统一内存机器外推。代码检查堆拓扑，调用者另核设备。VMA 分别限 1536 / 7168 MiB，含分配块空隙。非 staging 存储请求 ≥64 MiB 且为常驻或当前设备堆块字节数加请求超过 768 MiB 时，限定在非本地堆且无 DEVICE_LOCAL 标志的 HOST_VISIBLE、HOST_COHERENT 类型，排除可映射显存。计数器统计所有非 staging 的非本地分配，不能用它反推单个缓冲的生存期。外部桌面、显示、驱动等不受此 VMA 限制。

## 观测与拒收

- 从干净环境起步，每进程独占配置、缓存、测试存储及空输出。开启 `SPEKTRAFILM_MEMORY_ESTIMATE=1`，将 `RAW01D_HEAPS`、`RAW01D_STAGES`、`RAW01_OBS`、`RAW01D_RECEIPT` 分别绑定到新的私有本地文件。前两项给出两堆块高水位、非本地分配次数及池阶段统计。要求所有 end 成功、峰值存在、audit_faults 为零、无设备丢失、有效溢出对照的非本地计算计数大于零。Bayer 记录沿用前轮格式，只接受同一图同一版全幅核、方向、黑白位与增益等字段一致的回执。
- 外层在统一设备锁内用 [guard](../raw01_monitor/guard.py) 的 Job 和超时，Watch 用 `memory_guard.with_memory(Watch)` 包装。桌面用独立的 85% 档，宿主保持 78%，均留 5 个百分点。admit → follow → finish 和退出排空均须通过。RAM 和可提交量分别要求空载大于 16 GiB，运行大于 6 GiB。采样缺失、超限或证据不一致立即停批，隔离失败输出。CPU 单测不启动宿主，不授予设备准入。
- 宿主用 [协议](../../../../desktop/HOST-PROTOCOL.md) 打开全尺寸 Bayer，关闭镜头、自动曝光和随机项，按 `recipe.film_delta` 同步参数，打开后按转正尺寸检查片幅，必要时先 set_params。检查完整解析参数和导出提交值，`matched` 只比较调用者提供的键集合及固定项，需另核完整字段数。render_view 用 full、long_edge=0、rgba16，export_frame 用 tiff16，同一 sRGB 输出。核生成号、实际宽高、RGB 通道、方向、ICC、完整写入及原片保护。多次读回逐像素比对，禁止把一次读取当作多次执行。
- 每图每版单独创建 `RAW01D_REFERENCE`，须先验证文件不存在。仅首次普通预览进程设 `RAW01D_SEED=1`，后续只读同一份参考。比较目标矩阵后、压缩前的线性 RGB32 全缓冲，字节数须为宽 × 高 × 12。参考只在胶片宿主 16 位路径启用，禁止跨图、跨版、桌面或打样复用。首次写入是建参照，独立读取才验证相同。
- `RAW01D_ARM` 缺省取原分派。off 使 PV1 走显示变换，PV2 保留 CAM16 并将色度阈值 k[12] 提高到最大有限 float。on 使用输出变换。neutral 用于 PV1 保留 CAM16 往返但禁用色度膝点。仅对合法有限输入解释。亮度压缩随版本固定。逐侧独立进程，原始、同关、同开、关开、开关、PV1 中性和恢复。恢复必须清掉覆盖项。
- 每次成功 flush 后检查 13 列，依次为导出意图、线性处理版、无胶片、打样、到达变换、参考检查、CAM16 分派、亮度压缩、宽、高、色度膝点启用、16 位、目标 sRGB。启用不表示每个像素触发膝点。打样有多次转换，不能按单次分派归因。对照构建没有这些列，仅核输出。比较方法见 [film_cross](../raw01d/film_cross.py)。

仓库根目录在隔离 CPU 测试锁内用锁定工具链执行 `python -B -m pytest --disable-plugin-autoload -q engine/tests/imaging_next/raw01d engine/tests/imaging_next/raw01d_probe`。只验合成声明、参数、内存门槛及源码锚点。复核实机须重新执行独立预算评审、合成等价性、合成全幅准入及实拍授权流程。
