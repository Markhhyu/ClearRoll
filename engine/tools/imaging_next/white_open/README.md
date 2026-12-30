# 同名材料跨图打开与预热

[观察与边界](../../../../docs/imaging-next/WHITE-OPEN.md) · [预热判据](WARM.md) · [#416 来源](../white_route/README.md) · [#404 宿主判据](../../../tests/imaging_next/controls/material_cache/HOST.md)

只用已获准的固定公开资源、匿名合成包与合成图。禁止用户资料目录、产品安装位置、私人图片或替换现有批。默认不启动宿主。工具依赖仓库研究工具链的 Python、NumPy，编译与采集另需 Windows x64、Git、GNU C++20 以及已复核的独立时段。

## 独立验证

在仓库根执行，测试不启动产品、编译器或设备。

```powershell
python -B -m unittest discover -s engine/tests/imaging_next/white_open -p test_white_open.py -v
```

## 输入和隔离

调用者提供以下已核、仓外且互不重叠的本地目录。重新生成的 #416 记录必须连同原安装根保留，摘要由独立复核者提供。带路径的证据文件不可搬移后直接沿用。所有工具拒绝覆盖已有结果。不要把外部回执中的路径当作输入来源。

- `$front` 含 #416 的 `frontend-evidence.json`、`frontend-receipt.json` 与原 `packs-root`。核 active 为 B、两版索引、清单、文件摘要、保存引用和相邻的跨图派发。
- `$back` 含 #416 的 `evidence.json`、`receipt.json`。核另一份原生安装解析、有效白点与键观察。两个摘要都指 evidence 字节，非 receipt。
- `$native` 仅含固定 M 的 `clearroll-host.exe`、`engine`。可执行文件单算 SHA-256。资源目录的 338 项文件按 Windows Path 排序，逐项拼 UTF-8 正斜杠相对路径、NUL 和文件 SHA-256 的 32 个原始字节，对整个字节序列再求 SHA-256。不接受链接。输入路径和输出根以外的用户安装环境不参与。
- `$workspace` 是全新仓外私有目录，磁盘至少 2 GiB 空闲。示例中的 `$frontSha` 等均为已核小写十六进制串。所有会话使用各自独立目录，不并行执行命令。以下变量仅影响本次专用 PowerShell 进程。

```powershell
$tool = "engine/tools/imaging_next/white_open"
$flags = @("--host", $native, "--front", $front, "--back", $back,
           "--front-sha", $frontSha, "--back-sha", $backSha,
           "--exe-sha", $exeSha, "--resources-sha", $resourcesSha)
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:OMP_NUM_THREADS = $env:OPENBLAS_NUM_THREADS = "1"
foreach ($key in "TEMP","TMP","TMPDIR","APPDATA","LOCALAPPDATA","CLEARROLL_TEST_DATA_DIR","WEBVIEW2_USER_DATA_FOLDER","XDG_CACHE_HOME") {
    $dir = Join-Path $workspace $key
    $null = New-Item -ItemType Directory -Path $dir
    [Environment]::SetEnvironmentVariable($key, $dir)
}
python -B "$tool/monitor.py" @flags --out "$workspace/preflight"
```

该检查只校验来源与副本，并生成两个同字节的匿名 128×96 RGB16 PNG、`plan.json` 和准入预算，不调用宿主或设备。

## 仅预热干预

单独安排 CPU 时段，在已核工作树、审批过的相同输入及全新隔离目录下执行。先阅读 [WARM.md](WARM.md)。此命令会再次执行来源校验，编译固定源自 M 的 22 个原生核心翻译单元及 `warm.cpp`，不执行宿主。Windows 私有作业在父进程退出时回收后代。执行时另存外层命令、调用脚本摘要、起止和退出状态。

```powershell
python -B "$tool/warm.py" @flags --out "$workspace/warm"
```

- `plan.json` 保存来源、派发和副本摘要。`runs` 是共用预检对应的备用设备序列，不代表已启动宿主。实际 CPU 顺序由 `warm.py` 的 `CASES` 给出。`delta.json` 是 O 的受控输入。`build.json`、`compiled.json` 固定编译命令、来源、耗时与二进制摘要。
- 各序列目录的 `receipt.json` 核进程、耗时与退出状态。`stdout.jsonl` 每步一条，记录有效根、白点、读回参数、输入开关、累计命中与未中、槽数和相对首步及前一步的对象身份。`i.actual`、`i.target`、`i.sensitivity` 依次为缓存实表、独立无缓存表、感光数组，零基序号、小端 64 位浮点，长度依次 110592、110592、243。按位核同一角色同版的无缓存表和感光，核每步计数、对象身份和目标。`result.json` 为单例判定，`warm.json` 只在八例完整通过所有控制后生成。
- 错表是可观察的结果。采集正常结束不意味着产品正确。异常停止只留现有材料，禁止拼批。仅当独立核准为验证器错误且协调者另行批准，才可在全新目录完整重开至多一次。

## 实宿主复放的后续复核入口

**本轮已停批，不得接着运行。** 本节只记录未来独立验证方法。设备时段、占用、设备和驱动身份、资源恢复、原始判据、外部监护及独立验收均须事先核对。研究锁只互斥同一输出父目录，无法替代整机协调。原始执行在上述预检命令上增加 `--capture` 并另给全新输出目录。

- 串行运行 A、B、AA、BB、ABA、BAB。每例独立宿主，每次 `open` 新会话，每次 `close` 核零会话。目标观察 PV1 的 live，另加 full、TIFF16 两项诊断，分别与同出口冷图逐位比较。只有三步中的第二步允许不同于目标，若恰等于旧图须停查根或帧是否过期。任何出口控制异常立即停。
- 保留批次 `idle.jsonl`、每例 `samples.jsonl`、`receipt.json`、`stdin.bin`、`stdout.bin`、`stderr.log`、`worker.log`、TIFF 和三路 RGB16。请求和响应按两个小端 uint32 长度、JSON 字节、可选载荷读取。只有全部通过才有 `observations.json`。失败可能没有任何宿主目录。
- 沿用原资源门槛，空闲 30 秒至少 120 读数，每例前 5 秒至少 20 读数，CPU/GPU 均须低于 40%，温度低于 85°C，交流电，空闲显存跨度 ≤96 MiB，预算增量 2560 MiB 加 5% 安全余量后仍须低于 78%，间隔 ≤1 秒。宿主 105 秒，外层 119 秒，总计 30 分钟。单流上限 12 MiB，额外限每例合计 10 MiB，预留 4 MiB，全批含输入副本不超过 191 MiB。任何异常按 [HOST.md](../../../tests/imaging_next/controls/material_cache/HOST.md) 停止、封存和独立复核。
