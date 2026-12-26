# C · B1 六份可解析文件的显式关闭对照

这是第 2 个文件身份契约，仅限 [CAMERA-B1](../../../../../docs/imaging-next/CAMERA-B1.md) 所列的同一个合成场景。保留[七例原命令](PLAN.md)及其失败。07 在两种 LibRaw 打开器上均被拒，继续阻断。不得替换成有身份的新文件。[独立线性空提示](../camera_linear/PLAN.md)不进入分母。无自动匹配、别名批准、色准、真实照片、性能或 C1 结论。

## 预登记

原生成器前六件逐字节复用。每件 TIFF ASCII 271 为 `SONY`，272 和 50708 等于表中同一字符串，均有终止 NUL。固定完整 SHA-256 于 `camera_files.py`。仅接受下列有向关系，不能用大小写折叠、子串或别名替代。型号与 50708 在公开回执中分别来自 metadata.model 和 metadata.profile.unique_camera_model。X 未插桩，最后一列只由 T、N 见证。

| 序号 | 272 及 50708 | 文件字节 | 公开 make | 实际 camera_model_hint |
| --- | --- | ---: | --- | --- |
| 01 | ILCE-7M4 | 25040 | Sony | `Sony ILCE-7M4` |
| 02 | ILCE-7M3 | 25040 | Sony | `Sony ILCE-7M3` |
| 03 | ILCE-7RM2 | 25040 | Sony | `Sony ILCE-7RM2` |
| 04 | FX3 | 25020 | Sony | `Sony FX3` |
| 05 | ILCE-7M40 | 25040 | Sony | `Sony ILCE-7M40` |
| 06 | Unknown | 25036 | Sony | `Sony Unknown` |

- 先核 X 的六次独立打开，不渲染，再独立启动 X、T、N。四阶段各 6 个冷进程，预检不计正式结果。每例 128 × 96、PV2、compatible16、全幅、50D 和 2383，手动零曝光，显式 `camera_ssf_profile=off`，照原版请求，不向宿主注入相机提示。T 记录原选择块，N 移除选择和右乘。只接受首个完整彩色成片、未复印、负片未复用和已完成节点。
- 对照原版，旧客户端会暂存未请求的事件或错序回复。新模式逐帧核顺序、长度、ID、无事件和退出排空。沿用原 4 或 9 次 RPC。旧预检只与 X 核部分身份。新批将预检、正式三臂、夹具与各例回执绑定，核实际资源路径与清单、宿主、设备、完整公开元数据、类型化参数、非计时字段及退出回执。未请求的外部 profile、光学校正、双光源矩阵和镜头 opcode 应用均阻断。旧判定仅查 applied 会漏掉没有这一键的 color_calibration。
- RAW 解码 [raw_decoder.cpp](../../../../src/io/raw_decoder.cpp#L940) 中 GPU Bayer 的 `process` 保留初值 0，`fused_pack=false`。记录 `openmp_enabled` 和实际配置的 `workers` 上限并要求同批一致，不能把上限当作实际并发数。T/N 查看会话有效参数及非空 Bayer 版本。50728 三个分数均为 1/1，四路白平衡取自库的 cam_mul，第四路非正时回填绿色，未开启 headroom 时四路同除最小值。要求有限正值、最小值 1、恢复倍率 1，四路完整记录配对，不捏造第四路。3×4 相机矩阵以 FP32 核对末列零和前三列满秩。
- 每份文件分别对齐 X/T/N 的 RGBA8 解码预览、RGBA16 成片，逐字节核全通道、行距、透明度、色彩。T/N 比较两处 RGB32F 输入及全部 trace，分别为 run_film 和实际融合上采样节点的输入。未读取上采样输出。按原隔离环境移除禁用融合的设置，锁节点 2。TC-B 基础与有效 FP64 必须逐位相同，设备 FP32 行主序舍入逐位相同，均须有效且非单位。指定右乘执行次数为零。TC-B 由输入色域和胶片参考光源决定，同批一致。各机型独立配对，解码差异不能归因于适配。仅凭 X 的公开结果不能证明真实提示、GPU 内核命中或不可见的内部参数。
- 任一误认、别名、重复、错臂、错批、设置变化、字节漂移、诊断、超时、缺件或未排空即停。已绊停目录不得续采。没有独立数值真值，无法排除所有记录和结果完全同步的偏差。外层另核二进制、编译、资源、设备、看护与进程回收。本工具的本地摘要仅用于检测意外替换。

## 命令

沿用原 `camera_probe.py build-source`。其余为独立入口，原预检参数顺序不变。输入与批目录为独立的仓外本地新位置。批目录由预检创建，每项命令需按原实验门禁及独立准入执行，禁止重用旧七例输出。

```text
camera_files.py fixtures <new_inputs>
camera_files.py preflight <X-host> <resources> <inputs> <new_batch_dir>
camera_files.py capture X|T|N <host> <resources> <inputs> <batch_dir>
camera_files.py verify <inputs> <batch_dir>
```

各阶段的 `stage` 位于批目录下 `preflight`、`X`、`T`、`N` 各自的目录中，保留原来的 start、running、draining、done、failed 及 complete。主控负责外层 119 秒看护和各阶段排空。原始证据仅供本地检查。离线测试用 `python -B -W error::RuntimeWarning -m unittest discover -s engine/tests/imaging_next/controls/camera_probe -v`，模拟 RPC，无设备或真实打开。
