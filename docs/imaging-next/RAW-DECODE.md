# 6.5C · 单图 RAW 探测、解包与预读

CR-65C-80D7 从 [#338](https://github.com/Markhhyu/ClearRoll/pull/338) 的 `d03b3b2` 开始。[同宿主第二次打开异常](RAW-REOPEN.md)仍未定位，原实拍批次关闭。本轮不启动该宿主，不创建会话，不导出，也不判断连续切图稳定性。只在[独立研究目录](../../scripts/raw-study/)构建。7A 暂停，B4/B5 状态不变。

## 一次前台未命中做了哪些事

1. [外部 probe](../../engine/host/session_handlers.cpp) 调用 [probe_file](../../engine/host/image_io.cpp)。已识别 RAW 扩展名直接分类。LibRaw 打开文件，装入回调并解析元数据。还会处理方向、镜头、DNG 操作码、嵌入配置等。不能简单拿尺寸替代这些工作。
2. `begin_open` 按路径、文件修订、解码模式、色温色调、镜头、输入色彩覆盖和侧车查找。上限两项、220 MiB。正在预取同一键时可能等待，完成后再取。命中时的 `decode_ms=0` 没有计入此前的工作和等待。未命中时另起预热线程执行 `spk_warm_up`，和前台解码重叠，随后等待线程结束。[6.5B 合成计时](RAW-REOPEN.md)已见等待，不能把预热用时全算成节约。
3. 分阶段 Bayer 路径内再次 probe。指定色温时再开一次取白平衡。本轮使用默认相机白平衡。[unpack_bayer_raw](../../engine/src/io/raw_decoder.cpp) 配置、打开、解包、校验，提取元数据和裁切后的紧密 Bayer 平面。这里的 convert 只覆盖末段复制和装箱。后续 GPU 的去马赛克、会话、首帧不在本实验中。三个 LibRaw 解析入口不等于从物理盘完整读取三遍。
4. 研究比较只保留 probe 中的 LibRaw 打开和几何、机型、CFA 标识核对。未迁移 EXIF 回调、配置文件和镜头处理，不直接给出删去宿主探测的收益。跨请求持有解码器还需解决文件替换、参数变化、取消及所有权，本实验均不做。

## 预登记与窗口隔离

| 臂 | 每进程只读一张，解包一次 | 计时边界 |
| --- | --- | --- |
| A | 外部和内层各新建对象探测，第三次打开后按原版解包 | probe 含两次探测，open 为第三次 |
| B | 外部同 A，内层在已配置的对象上探测，直接沿用该对象解包 | probe 只含外部，open 含内层 |
| C | 外部同 B，预读完整文件，内层改用 open_buffer | 另计 read，含分配与读取，缓冲留到解包结束 |

[原型](../../scripts/raw-study/flow.cpp)按 LF 摘要锁定原解码器，在构建目录只替换 Bayer 打开点。沿用仓库校验的 LibRaw 0.22.3、相机适配和 Sony ARW6 覆盖。主量为首个 probe 至结束装箱并释放解码器和预读缓冲的单调墙钟。C 有一份文件大小的额外存储，上限 512 MiB。只比较逐次总量，不加各段分位数。预读并非异步，不能用预读结束后的等待替代总成本。摘要在计时外，同构建按全有效区原生 16 位字节和逐字段 SHA-256 对照。元数据包括裁切边界、方向、输出尺寸、CFA、黑白电平、WB、变换、DNG 双光源矩阵及操作码、裁切高亮掩码。拒绝无效输入，不允许探针切换解码器后仍报候选成功。

[采集与统计](../../scripts/raw-study/flow.py)只接收调用方提供的隔离副本。主控对获准目录顶层 ARW 排序，等分八段各取中间一张，在仓外复制、核对摘要。每次启动前顺读副本校验，统一暖文件缓存、新进程冷启动，不清空系统缓存。首轮按图循环 ABC、BCA、CAB，第二轮倒转图序和臂序。各臂 16 次，首轮首位 3/3/2，核对首位与同图同臂末位差。P50 取中位数，最近秩 P95 在这里就是最大值。配对百分比按同图同轮候选相对对照计算，按图保留两轮整组重抽 10000 次，种子 6503，给中位数 95% 百分位区间。8 图同场，区间仅描述本窗口的波动，不做方案签收或多重优胜判定。

新窗口只允许通过合成回归、独立复核的对应探针进入。每臂进程独立临时环境，限制四线程，作业对象随父进程关闭。CPU 采样低于 30%、可用内存至少 4 GiB、磁盘余量超过 5 GiB，等候至多 60 秒，单次 30 秒，批次预算 20 分钟。首次超时、退出异常、诊断输出、输入漂移、非法计时、错图或元数据差异立即停批，保留脱敏失败信息，不补跑。持续首位冷盘尖峰或干扰使测量失效时不作收益判断。结束后复核原目录项及选中原片摘要。禁止传递或保留实拍、原路径、EXIF、转储和逐图身份记录。

## 合成复核

在仓库根目录用 PowerShell 设置全新仓外构建根目录 `$root`，使用 GCC、Ninja 和 Python 3.11 以上。Linux 对应 [研究 CI](../../.github/workflows/imaging-raw.yml)，使用 OpenSSL，Windows 用系统 BCrypt。

```powershell
./engine/setup-libraw.ps1 -DependencyDirectory "$root/deps"
cmake -S scripts/raw-study -B "$root/build" -G Ninja -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_DEPS_DIR=$root/deps"
cmake --build "$root/build" --parallel 4
ctest --test-dir "$root/build" -V --no-tests=error --timeout 180
python -B scripts/raw-study/test_flow.py "$root/build/raw_flow.exe" -v
```

构建后约两分钟内可用最后一条复核。合成 DNG 检查已知有效像素、单像素换图、方向、黑白电平、CFA、相机白平衡、标定矩阵、截断，以及漏计、错序、缺项和错误回退。原版 CPU 契约另在 CTest 运行。
