# Windows 研究构建与同版本对照

[研发台账](../../../docs/imaging-next/WORK.md) · [画质判据](../../../docs/imaging-next/VALIDATION.md) · [B1 分阶段取样](../../tests/imaging_next/baseline/README.md) · [B2 失败复现](../../tests/imaging_next/controls/README.md) · [B3 样本规则](../../../docs/imaging-next/data/README.md)

从研究工作树根目录执行。以下仅适用于本轮完整 Windows Ninja + MinGW 原生宿主配置。先确认测试机器可独占，准备 Python 3.11+ 及验证依赖，确保 CMake、CTest、Ninja、GCC 和 MinGW 运行库同源。使用获准的本地依赖，详见[验证清单](../../../docs/VERIFY-CHECKLIST.md)。运行时不要把个人素材或密钥放入测试目录。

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
