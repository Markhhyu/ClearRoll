# C 线 B1 关闭旁路预登记

## 范围和判据

只检查七份合成 Bayer DNG 的旧链关闭状态。冻结 [RAW01-C1.json](../../../../../docs/imaging-next/RAW01-C1.json) 的七组厂商和型号，顺序编号 01 至 07，沿用 RAW-03A 的写入器，显式写 271、272 和 50708。固定同一 128 × 96 RGGB 线性坡度、16 位、方向 1、无嵌入预览。每次重新生成并核对完整字节。镜头、DCP、自动曝光、颗粒、眩光、光晕关闭。解码锁定全尺寸 PV2、默认 compatible16、拍摄白平衡、decoder，50D 和 2383 彩色冲印，显式 `camera_ssf_profile=off`。禁止自动匹配、手选响应、校准评价或 C1 放行。

X 是原版宿主。T 在同源离树副本记录实际状态。N 仅在 T 基础上去掉 `pipeline.cpp` 中从 `std::string ssf_id` 至右乘结束的选择和适配块，保留 TC-B 计算与 GPU 上传。T 和 N 在选择前拒绝非 off。三版共用同一串行客户端。每臂七个全新进程，各自隔离缓存，单进程墙钟上限 120 秒，退出等候上限 15 秒。先以 X 预检七组真实打开回执，任一标签归一化、回填、漏读或打开失败均阻断正式批。双空预期元数据省略两键，内部提示为空。未插桩的 X 只提供公共可见证据。

1. 主控核清源版本、工具链、构建命令、二进制和运行库，核实同一 Vulkan 设备、驱动和资源激活。采集端绑定输入字节、宿主、全资源清单、设备回执和构建信息。分臂记录，不把测试 DLL 当作宿主使用的静态引擎。每次 `hello` 核对实际资源目录，前后复查文件身份。缺构建见证时不能凭摘要认定同源。
2. 每个进程依次 `hello → open → get_params → render_source → render → progress → get_params → close → shutdown`。主指标为强制完整成片 `render(full, rgba16, reprint=false)` 的逐点逐通道零差。省略 display 保留引擎打包结果。另验相同版本的解码预览 RGBA8、尺寸、类型、全分辨率、无预取、无缓存复印、彩色非平坦输出、实际拍摄及印相节点、进度结束、退出码零。记录启动、运行、排空和退出状态。X/T 证明插桩对公共观测无扰动，T/N 对照关闭与适配块移除，X/N 直接复核。
3. 三臂按原标签核 `open` 及渲染前后参数、元数据和输入色域。T/N 还读出会话实际解码配置、Bayer 版本、白平衡与恢复倍率、头部余量、相机矩阵，以及实际胶片管线接收的提示。逐位比较 `run_film` 的输入 RGB32F 和实际命中的分离或融合上采样节点的输入 RGB32F。未采集上采样输出。两个节点均设探针，每例只允许一次实际命中。保留 TC-B 基础矩阵、适配块后矩阵、设备实际绑定矩阵和应用次数。基础矩阵须非单位阵，前后双精度逐位相等，设备值与行主序 float32 转换逐位相等，应用次数严格为零。检查同一例 T/N，不能用不同机型之间的数值差异推断选择行为。
4. 预登记反例覆盖少例、重复或错位、错机身提示、错臂、假设备与材料、超时或未排空、参数或类型漂移、缺节点、空帧、末位变化、隐藏应用、两侧同错、单位阵替代、陈旧或错误着色器清单。出错保留失败行和最后完成点，停止批次，不替换样本。独立复核后有新条件才整批重开。

## 命令

在锁定 Python 下执行本目录的 `camera_probe.py`。目录均使用本批新建的离树位置。主控负责设备互斥与环境监测。

```text
build-source T|N <fresh_export_root>
fixtures <new_dir>
preflight <X-host> <resources> <fixtures_dir> <new_dir>
capture X|T|N <host> <resources> <fixtures_dir> <new_dir>
verify <fixtures_dir> <X-dir> <T-dir> <N-dir>
```

采集和复验默认读取夹具目录同级的 `preflight`，可用 `--preflight <dir>` 指定。阶段文件 `stage` 用 ASCII 写 `start01`、`running01`、`draining01`、`done01` 至 `complete`，失败写 `failedNN`。每进程逐行检查 stderr、stdout 协议头与退出尾部，记录 VK_ERROR、device lost、VkResult -4、out of memory 的命中行数和两侧 EOF。缺记录、错误非零、未消费的回复或额外 stdout 字节均阻断。仅在本地保留最后 32 行诊断和原始回执。

此处验证覆盖旧链显式关闭和指定合成路径，未覆盖设备迁移、校准真值、未设置参数、黑白胶片、桌面视图或实拍。离线测试可在仓库根目录执行 `python -B -W error::RuntimeWarning -m unittest discover -s engine/tests/imaging_next/controls/camera_probe -v`，使用模拟客户端，不启动设备。
