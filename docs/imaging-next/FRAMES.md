# 6.5E · 一帧在桌面端复制了几次

研究基线为 [#340](https://github.com/Markhhyu/ClearRoll/pull/340) 的 `18ea65d`。范围限 [独立工具](../../scripts/frame-study/)、仓外覆盖和合成 CI。产品默认、成像、UI、协议和宿主生命周期保持原样。[6.5B 的同宿主二开](RAW-REOPEN.md)继续停批。7A 暂停，B4、B5 不签收。

## 默认请求与容量

[设置](../../desktop/src/state/settings.ts)的预览长边初值为 2560。[适屏](../../desktop/src/state/displayRecipe.ts)取预览和画布长边的较大值，受纹理上限约束，原生尺寸够小时以 0 表示原尺寸。full 适屏且宿主声明支持时选 RGBA16。live、软打样和放大到高于预览档的细节视图可选 RGBA8。[调度](../../desktop/src/state/sessionRuntime.ts)仅在 full 有显示键时请求保留。有些操作另走线性视口，不把此表外推到所有表面。

| 帧预算 | 字节 | Windows 单槽 | Linux 单槽 | 按大小可写显示缓存 |
| --- | ---: | --- | --- | --- |
| 2560 × 1707 RGBA16 | 34,959,360 | 可 | 可 | 可 |
| 3840 × 2560 RGBA16 | 78,643,200 | 可 | 超限 | 超限 |
| 3840 × 2560 RGBA8 | 39,321,600 | 可 | 可 | 可 |

1. [前台宿主](../../desktop/src-tauri/src/host.rs)尝试创建[三槽环](../../desktop/src-tauri/src/shm_ring.rs)，映射为 64 B 头加 3 × 144 MiB（Windows）或 3 × 40 MiB（Linux）。quiet、模拟或创建失败不能假定有环。映射容量不等于驻留内存。
2. [宿主](../../engine/host/main.cpp)在没有本地层或走 GPU 本地层时可提供写入目标。[GPU 读回](../../engine/src/pipeline/view_process.cpp)申请四字节对齐的空间。直接预留要求载荷至少 64 KiB、容量足够且有空槽。未预写时，[RPC](../../engine/host/rpc_transport.cpp)还会尝试复制到共享槽，失败才随 stdout 发像素。单看 Rust 的 SHM 标志无法区分直接写与二次尝试。
3. [桌面桥](../../desktop/src-tauri/src/lib.rs)对成功的至少 256 KiB 载荷发帧号，WebView 通过 [spkframe](../../desktop/src/host/frameReply.ts)取一次。小帧随 IPC 返回。[原版](../../desktop/src-tauri/src/frame_transport.rs)把共享槽复制为 WebView 需要的 Vec，再为符合保留条件的帧克隆一份。管道收到的 Owned 可直接移动，若保留也要克隆。pending 限 24 帧、512 MiB、30 秒，已服务缓存引用限两份、15 秒。live、proof、preview_image、mask_preview、明确关闭保留以及超过 64 MiB 的帧不享受此引用。不能把 WebView、GPU 与系统内部复制算作已消除。
4. [显示缓存](../../desktop/src/state/displayCache.ts)默认 RAM 128 MiB，单图 64 MiB。大图写盘延后 120 ms，排队只留最新项。先试帧号写入，未命中可重发。清空时换代，旧读不能回填。[原生键](../../desktop/src-tauri/src/frame_cache.rs)含 schema、规范路径和文件修订、类别、配置、引擎及资源指纹。配置还区分解码、几何、色域、格式、档位、长边、材料和编辑。嵌入相机预览用固定标识。引擎指纹进程内记忆，不能推断运行中替换资源会即时失效。落盘校验长度、图像元数据与 SHA-256。显示图不能代替解码、取样或导出。
5. [胶片条](../../desktop/src/state/thumbs.ts)已按需请求长边 320 的二进制 RGBA，再经 [Blob URL](../../desktop/src/image/thumbnail.ts)显示。320 × 213 RGBA8 有 272,640 B，刚过 256 KiB，宽幅裁切则可能低于阈值。应分别评估小图请求数、转码和废弃率。大帧已有按 ID 获取机制，进一步按需取图需处理过期、释放和交互时序。本轮未改缩略图、请求调度或默认精度。

## 验收边界

冻结前用独立合成夹具验证正常结果与十个错误变体。候选必须在真实槽上验证 WebView 字节独立、保留时仍租用、缓存读取直接借用、释放后可立即复用。覆盖错尺寸、同长度不同格式、异色域、旧帧号、槽再用、超时、切换、清空和压力。WebView 取帧和缓存引用均只消费一次。不能因缩短取帧而允许串图、阻塞写入者或改变像素。

[计时边界](ROUND-05.md)沿用调度至画布提交。要求同一 trace、同一选图、唯一 full、presented、尺寸格式和像素一致。客户端含宿主与等待，不能用客户端减引擎指认复制耗时。整体取每帧 schedule_ms + requestMs + present_ms，requestMs 已取整。Rust take 单独计时，磁盘写入与读回不相加。仅做描述统计，不据此宣称 L2 达标或真实屏幕显示延迟下降。
