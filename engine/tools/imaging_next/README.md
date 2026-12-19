# Windows 研究构建与同版本对照

[研发台账](../../../docs/imaging-next/WORK.md) · [画质判据](../../../docs/imaging-next/VALIDATION.md) · [B1 分阶段取样](../../tests/imaging_next/baseline/README.md) · [B2 失败复现](../../tests/imaging_next/controls/README.md) · [B3 样本规则](../../../docs/imaging-next/data/README.md)

从研究工作树根目录执行。以下仅适用于本轮完整 Windows Ninja + MinGW 原生宿主配置。先确认测试机器可独占，准备 Python 3.11+ 及验证依赖，确保 CMake、CTest、Ninja、GCC 和 MinGW 运行库同源。使用获准的本地依赖，详见[验证清单](../../../docs/VERIFY-CHECKLIST.md)。合成测试与实拍副本分目录保管，任何测试都不应写入私人密钥。

## B0 · 构建和核验

`$out` 是独立、全新的实验目录，位于工作树和原片目录之外。`$deps` 是已经准备好的依赖根目录，`$py` 是 Python 可执行文件的绝对路径。以下命令在一次性 PowerShell 进程内执行。首次冻结前先确认源提交和新构建日志。清单只能检测相对已审核基准的变化，不能单凭文件摘要证明二进制由哪个编译过程生成。

```powershell
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Path $out -ErrorAction Stop | Out-Null
$b = Join-Path $out 'build'
$lock = Join-Path $out 'manifest.json'
$gate = 'engine/tools/imaging_next/freeze.py'
$env:CMAKE_BUILD_PARALLEL_LEVEL = '2'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONIOENCODING = 'utf-8'
foreach ($key in 'APPDATA','LOCALAPPDATA','TEMP','TMP','CLEARROLL_TEST_DATA_DIR','WEBVIEW2_USER_DATA_FOLDER','NUMBA_CACHE_DIR','MPLCONFIGDIR') {
    $dir = Join-Path $out "runtime/$key"
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    [Environment]::SetEnvironmentVariable($key, $dir, 'Process')
}
$flags = @(
    '-G','Ninja','-DCMAKE_BUILD_TYPE=Release','-DBUILD_TESTING=ON',
    '-DSPEKTRALAB_BUILD_HOST=ON','-DSPEKTRALAB_BUILD_DESKTOP=ON',
    '-DSPEKTRALAB_BUILD_NATIVE_RAW=ON','-DSPEKTRALAB_BUILD_TEST_DLL=ON',
    '-DSPEKTRALAB_STATIC_RUNTIME=ON','-DSPEKTRALAB_REQUIRE_VULKAN=ON','-DSPEKTRALAB_ENABLE_LTO=OFF',
    "-DSPEKTRALAB_DEPS_DIR=$deps","-DSPEKTRALAB_LIBRAW_SOURCE=$deps/LibRaw-0.22.3",
    "-DSPEKTRALAB_VULKAN_HEADERS=$deps/Vulkan-Headers/include",
    "-DSPEKTRALAB_GLSLANG=$deps/glslang-16.7.0/bin/glslang.exe",
    "-DSPEKTRALAB_LENS_PREFIX=$deps/lens-codecs/install",
    "-DSPEKTRALAB_INPUT_CODEC_PREFIX=$deps/input-codecs/install",
    "-DSPEKTRALAB_CODECS_DIR=$deps/export-codecs",
    "-DSPEKTRALAB_NASM=$deps/export-codecs/nasm-2.16.03/nasm.exe","-DPython3_EXECUTABLE=$py"
)
cmake -S . -B $b @flags
if ($LASTEXITCODE) { throw 'configure' }
cmake --build $b --parallel 7
if ($LASTEXITCODE) { throw 'build' }
$bin = Split-Path (Get-Command g++.exe).Source
foreach ($name in 'libgcc_s_seh-1.dll','libstdc++-6.dll','libwinpthread-1.dll','libgomp-1.dll','libdl.dll') {
    $source = Join-Path $bin $name
    if (Test-Path -LiteralPath $source) { Copy-Item -LiteralPath $source -Destination "$b/engine/$name" }
}
& $py -B $gate --build $b --freeze $lock
if ($LASTEXITCODE) { throw 'freeze' }
& $py -B $gate --build $b --check $lock --run-ctest "$out/controlled"
if ($LASTEXITCODE) { throw 'CTest or identity failure' }
```

- `--freeze` 仅创建新清单。当前 108 项用例名的有序摘要锁定完整宿主测试配置。变更测试集时先审查新增、删除、重命名与平台差异，再单独更新摘要。禁止因用例消失自动重新批准。`--check` 比较源树、工具链、二进制、资源、各项命令、工作目录和环境等。清单记录提交，研究工具增量由 Git 单独审查。
- `--run-ctest` 必须搭配 `--check`，创建新目录并串行运行。成功后 `verified.json` 绑定清单、JUnit 和日志摘要。失败时先看日志及缺失、失败和跳过项。`--junit` 只能核对外部报告清单与状态，不能证明本次运行。受控入口禁止沿用已有报告目录。
- 刻意传入另一棵工作树的构建应拒绝。切换编译器、着色器、Vulkan 档或候选版本须各建独立记录。对照两种实现时保存两套清单，不把不同二进制标为同一版本复跑。
- 再运行 [B1](../../tests/imaging_next/baseline/README.md)、[B2](../../tests/imaging_next/controls/README.md) 或上游参考时显式传入当前构建路径，执行前后核对清单摘要和实际执行份数。参考开关只给相应子进程。上游参考的预期差异用例另保留产品回归样本。

## B4 · 同一宿主的计时噪声

```powershell
& $py -B engine/tools/imaging_next/test_freeze.py -v
if ($LASTEXITCODE) { throw 'freeze self-test' }
& $py -B engine/tools/imaging_next/timing/test_replay.py -v
if ($LASTEXITCODE) { throw 'timing self-test' }
foreach ($i in 1..3) {
    & $py -B engine/tools/imaging_next/timing/replay.py --build $b --manifest $lock --out "$out/aa-$i" --pairs 24 --api 1.2
    if ($LASTEXITCODE) { throw 'A/A failed' }
}
```

每批新建一个真实宿主进程。输入是合成的 960×640 PNG，在 PV2 中固定 2383，交替切换 50D 和 250D。A、B 都使用同一实现。每个标签内按相同顺序各切一次，偶数对先 A 后 B，奇数对相反。第 −1 对预热不参加统计。每个片种每批 24 对，合计 96 次有效切换，另有 4 次预热切换。计时从发送参数到完整 RGBA16 帧返回，另量立即重取同帧。逐次验证有效片种、参数、帧摘要和印相缓存。

`report.json` 保留样本、进程峰值工作集和引擎缓冲池帧高水位。高水位不能代表整机显存峰值。`setup_before/after` 的命中与未命中合计了 CAM16 和曝光表。现有实现没有独立坐标缓存，不能推导其命中率。热表测量也不能替代冷建表、完整画布提交、全尺寸 RAW、取消、导出和不同显卡的结果。只有三批时保留分批报告，用于判断测量噪声和设计后续样本量，不能据此宣称候选提速。

[第二轮复跑](timing/README.md)补测整表淘汰、同白点坐标和六场景逐帧统计。另见 [B2 镜头逐段回放](../../tests/imaging_next/controls/LENS-STAGES.md) 和 [B2 完整材料夹具](../../tests/imaging_next/controls/pins/README.md)。

## B5 · 逐路线证据缺口预检

送审前可用[逐路线预检工具](B5-PREFLIGHT.md)检查 A1、P1、S1、C1、G1、L1、D1 和 D2 的记录。它只检查申报的路线，逐项列出缺口，不打开证据文件。记录齐全后仍需按[研发台账](../../../docs/imaging-next/WORK.md#route-signoff)独立复核。

## B5 · 跨构建复核

先在两个独立工作树各自执行一次 B0 和 [B1](../../tests/imaging_next/baseline/README.md)。核对两份编译日志，确保没有复制构建目录。分别在所属工作树用 `freeze.py --check` 对照当前产物。两边复核时使用相同版本的工具。以下 `$a`、`$b2` 表示各自的实验目录，假设 B1 的 `$work` 在各自的 `replay` 下，使用独立取样目录而非同构建比较报告。

```powershell
$left  = @("$a/build","$a/manifest.json","$a/controlled","$a/replay/stages.exe","$a/replay/base-1.2","$a/replay/base-1.0")
$right = @("$b2/build","$b2/manifest.json","$b2/controlled","$b2/replay/stages.exe","$b2/replay/base-1.2","$b2/replay/base-1.0")
& $py -B engine/tools/imaging_next/cross_build.py --left @left --right @right
if ($LASTEXITCODE) { throw 'cross-build mismatch' }
```

要求两份回执分别绑定自己的清单、原始日志与 JUnit，生产树、工具链、资源、用例名、实际调用及二进制清单一致。逐个二进制按各自清单验证。逐模式重读实际数组、探针打包值及报告，核对设备、API、配方、阶段与文件摘要。预期两档各 44 份。互换右侧两个 API 的路径、或给两边传入同一回执目录应当失败。独立编译的事实仍需结合构建记录复核。B1 同构建重复试验继续严格要求相同 DLL 和探针摘要。

## B5 · 同一构建的跨设备诊断

[离线工具](cross_device.py)复核 B1 的原始目录。只有一台设备时就能检查取样能否复用。拿到第二套独立取样后，按相同 Vulkan 档和印相路径定位数值差异。它只读文件、输出 JSON，不加载 DLL，不启动渲染。

1. 在本地按 B0 核对构建、工具链、资源和 CTest 回执。两台设备必须使用同一套已核对的 DLL、探针及 B1 资源。不同编译产物另走[跨构建复核](#b5--跨构建复核)。沿用 [B1 采集命令](../../tests/imaging_next/baseline/README.md#固定和复验)的 `$common`（`--library`、`--resources`、`--probe`）。在每台设备上分别执行基准采集和同机复跑，保存完整目录。任一档失败或缺失都要保留原始记录，不能换档补齐。
2. 在受控本地目录记录设备、驱动、操作系统、提交、构建清单摘要、负载、采集次序、进程退出码和原始报告摘要。两套取样分别用 `$work` 和 `$other` 表示。以下命令在仓库根目录执行，使用 Python 3.11+ 和 NumPy。

```powershell
$t = 'engine/tools/imaging_next'
& $py -B "$t/test_cross_device.py" -v
if ($LASTEXITCODE) { throw 'audit self-test failed' }
$left = @("$work/base-1.2","$work/repeat-1.2","$work/base-1.0","$work/repeat-1.0")
& $py -B "$t/cross_device.py" @common --left @left
if ($LASTEXITCODE) { throw 'incomplete single-device evidence' }

# 取得另一设备的完整取样后再执行
$right = @("$other/base-1.2","$other/repeat-1.2","$other/base-1.0","$other/repeat-1.0")
& $py -B "$t/cross_device.py" @common --left @left --right @right
if ($LASTEXITCODE) { throw 'incomparable evidence' }
```

**先查同机。** 每侧每档需要独立的 `captured` 和 `matched`，后者须带空的 `differences`。两条路径每档共 44 份数组。逐份复算摘要、尺寸、有限性和取样值，对照固定场景、`dll.json`、`params.json`、实际节点、探针打包值和有效配方。同机复跑须逐位相同。可将两个 API 的目录对调或重复使用左侧目录作负例，预期非零退出且不输出比较结果。仅提供左侧时返回 `scope=single_device` 和四份报告摘要。

**再看差异。** 两侧 GPU 名称须不同，且每侧两档须使用同一名称。双侧返回 `scope=cross_device_diagnostic`。在 `comparisons` 中按 API、模式查 `first_changed`（按 B1 文件顺序，含灰探针和成片）与 `first_changed_stage`（仅 50D + 2383 的 12 个阶段）。无差异时对应值为 `null`。各文件单列位模式变化的元素数、绝对差的最大值、均值和线性插值 P95。非零位差保留最大差位置、左右值，图像另附该点周围最多 3×3 的右减左差值，边界裁短。坐标为零起点的 [行, 列, 通道]，灰探针只有通道。RGBA16 先验证 alpha 全为 65535，仅统计 RGB，并列出绝对差大于 1 码的通道数。浮点正负零记为位差。

**证据边界。** 退出 0 只说明完成复核，`equivalence` 始终为 `unassessed`。同名设备无法靠 B1 区分，异名也不能证明独立实跑。需独立核对原始运行记录和 B0 身份。没有预登记的跨设备容差，不套用上游对照阈值。缺第二台设备、旧作品或许可等证据时，按[逐路线签收规则](../../../docs/imaging-next/WORK.md#route-signoff)保留阻断。

## B1 · 本地实拍回放

先完成上述无私人素材的检查。只用获准的本地 RAW 副本，按同一顺序把副本绝对路径放到 PowerShell 数组 `$copies`。让 `$private` 位于仓库、原片、输入副本和构建目录之外，禁止同步或上传。脚本为每份输入创建一次性副本及独立宿主，验证后清理临时照片与 TIFF，留下含样本摘要、时间和尺寸的本地报告。报告也须按私人资料管理。不要在共享日志打印命令行参数。

```powershell
& $py -B engine/tools/imaging_next/test_raw_replay.py -v
if ($LASTEXITCODE) { throw 'RAW checks failed' }
# 在第一棵工作树，沿用 B0 的隔离环境。
& $py -B engine/tools/imaging_next/raw_replay.py --build "$a/build" --manifest "$a/manifest.json" --out "$private/first" --copies @copies
if ($LASTEXITCODE) { throw 'first RAW run failed' }
# 在第二棵工作树，切换到对应的隔离环境。
& $py -B engine/tools/imaging_next/raw_replay.py --build "$b2/build" --manifest "$b2/manifest.json" --out "$private/second" --compare "$private/first/report.json" --copies @copies
if ($LASTEXITCODE) { throw 'second RAW run failed' }
```

手工核对两份报告的 `manifest_sha256` 与各自 B0 文件一致，第二份 `compared_sha256` 指向第一份报告。这里只比较同脚本、同显式配方、同顺序输入的输出，允许跨构建。每次核实 PV2 全尺寸解码、长边 1200 的 full 层 RGBA16 预览、重复取帧命中、换片失效、恢复、关闭重开和导出后预览。全尺寸 sRGB TIFF 单独核对位深、方向、布局、条带、ICC 与 RGB 数据。报告的实际尺寸用于判断覆盖，脚本不要求所有输入都达到 33 MP。关闭自动曝光、颗粒、光晕和眩光，禁止用本项替代默认效果、老项目迁移或盲评。

### 桌面复核

按[桌面验证说明](../../../docs/VERIFY-CHECKLIST.md)准备本地外壳副本和测试桥，在上述私有环境另设临时档案。将 `CLEARROLL_HOST_DIR` 指向只含本轮锁定宿主和 `engine/` 资源的暂存目录，先核对文件摘要，运行时核实子进程路径。使用装好依赖的配套验证脚本，分别为每次运行创建新输出目录。脚本会将截图、导出文件或路径留在本地输出，不能入库。

```powershell
node desktop/scripts/live-verify.mjs --suite perf-scenes --exe $shellCopy --photo $rawCopy --out "$private/perf"
if ($LASTEXITCODE) { throw 'desktop scenarios failed' }
node desktop/scripts/live-verify.mjs --suite pv2 --exe $shellCopy --photo $rawCopy --out "$private/pv2"
if ($LASTEXITCODE) { throw 'PV2 desktop check failed' }
```

只在新测试进程内执行。核对两个报告中实际运行项、`render_scenarios` 的画布提交次数、丢弃帧及有效样本数。外壳与宿主分开记录，不能将测试桥结果当成安装包验收。
