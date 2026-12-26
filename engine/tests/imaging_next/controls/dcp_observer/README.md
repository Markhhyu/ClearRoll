# RAW-04 只读观测与离线核对

围绕[固定合成输入](../dcp_path/PLAN.md)验证路径，结果见[研究记录](../../../../../docs/imaging-next/RAW04-B1.md)。仅限单进程单图的专用测试宿主。枚举表、精度、探针位置及 Windows 的标准错误格式都与本次构建绑定。没有生产接线。

## 约两分钟内可复核的部分

从仓库根使用[锁定环境](../../../../tools/imaging_next/toolchain/pyproject.toml)，不依赖 GPU。命令中的目录须为本次独立本地工作目录，禁止与工作树、产品存储或素材目录混用。

```powershell
$study = 'engine/tests/imaging_next/controls'
python -B -W error::RuntimeWarning -m unittest discover -s "$study/dcp_path"
python -B -W error::RuntimeWarning -m unittest discover -s "$study/dcp_observer"
```

两套分别为 10 和 9 组。仅测合成与反例。若保有本次成功批的完整资料，执行下列只读回放。用新目录重新采集时按新的构建身份登记。仅从仓库无法重建特定历史设备记录。

```powershell
python -B -W error::RuntimeWarning "$study/dcp_observer/observer_audit.py" $inputs $cases
```

先运行原 [verify](../dcp_path/dcp_path.py)。按名称和绑定数检查冷进程创建的 Bayer 管线序列，检查全部 10 份源安装记录的位型、6 次成功分派或实际 AHD 分块、CPU 前后值及明确失败的恢复。比较的是声明的 32 位参数和提交实参，不能证明显存中每个参数缓冲的读回值。最终打印完整差值表，预期 `same_50708.Gw` 为假，其余三个记录为真。原始输入、输出和机器日志均不提交。

## 构建独立 T

1. 冻结研究基线与同一套 Release、C++20、静态依赖、OpenMP、无 LTO 和配套资源。先构建 X。用 Git 原始字节导出源码，避免换行变化。LibRaw 取 X 实际用到的 0.22.3 源码及仓库现有覆盖层。
2. 运行 `python -B <本目录>/shadow.py <只读仓库归档> <只读LibRaw> <新输出目录>`。7 份源的摘要在 [shadow.py](shadow.py)。先锁定原文件，按行插入观察点。去掉标记后必须逐字节恢复。生成的 LibRaw 和项目源码只放本机离树目录。禁止把 T 打包成用户宿主。
3. 仅替换所列对象。每份用原目标相同编译器、宏、包含目录、CPU 和浮点选项，带原源目录的引号包含路径。trace.cpp 按 session_handlers 的配置编译。以 X 原宿主的对象、库和顺序重链独立 T。image_io、camera_profile、session_handlers 替换原主机对象，engine、raw_decoder、dcraw_process、ahd_demosaic 和 trace 直接放在库前。检查链接映射，拒绝遗漏或原库同名对象二次拉入。核实 X 与 T 是两个文件，配套资源路径及内容一致。
4. 从[采集说明](../dcp_path/README.md)的入口执行。只有 T 能得到环境变量 `CR_RAW04_TRACE` 和空的 `T` 目录。两个版本都开启 `SPEKTRAFILM_TRANSFER_TIMINGS=1`，设置 `SPEKTRAFILM_VULKAN_PIPELINE_CACHE=off`，保留批量分派。清理子进程继承的实验覆盖，隔离配置、日志、缓存、资源和临时目录。不要启动真实桌面或输入照片。计时记录只用来核实管线创建。
5. 每臂用独立进程和新目录。一个设备上串行跑 X、T 的全部臂，按[监护条件](#设备监护)分别停止、排空和复核。查看原始 stdout 协议、stderr、退出状态、设备与构建身份，仅接受明示的 R 第 12 号缺项。设备管理和系统事件由运行者另验，离线脚本不替代此步骤。任一失败即封存该批，不续样。纠正并经独立复核通过才可用新目录重开。

## 设备监护

持有独占锁和进程树退出回收保障，空载至少 60 点、10 秒，GPU 使用率低于 40%，显存低于 78%，预留总量 5%，每臂相对空载至多增 2,560 MiB，温度低于 85 °C。物理与提交余量空载均大于 16 GiB，运行均大于 6 GiB。输出盘剩余大于 12 GiB。CPU 取样窗 50 ms，连续采样间距不超过 1 秒。客户端全程上限 119 秒，宿主通信上限 90 秒。退出后 5 秒内两次连续采样回落到空载加 128 MiB 内，确认进程树清空。查驱动复位与设备故障。缺监测不能作为通过。此项只限无性能主张的合成实验。

外层管线名册使用单键对象 `{"pipelines":[...]}`，保留全部顺序与重复项，由外层单独复读。公开回放从 stderr 重新提取两版的管线名并按顺序比较，不读取外层名册。实际线程数和跨路径矩阵差项由集成人核对。仅有该记录不能代替真实分派。实验机原生 CRLF 日志由 [dc_sentinel.py](dc_sentinel.py) 精确匹配指定失败行，警告、错路径、额外错误、截断或非该格式的日志均拒绝。其他操作系统需单独登记，不直接放宽。
