# 机型选择的独立检查

<a id="white"></a>

## R-49 第十一轮 · 固定原生曝光，单独替换白参照

[判据与来源](../../../../docs/imaging-next/R49-WHITE.md#freeze) · [诊断](light/white.py) · [原始量和逐通道差](light/white.json)

在仓库根用 Python 3.11+ 和 NumPy 回放 `python -B engine/tests/imaging_next/camera/light/white.py replay`。应见两光原生均为 on，替代后 D55 为 on、A 为 off，`not replicated protected: False 4 mutations rejected`。归档完整性通过与替代分母未过保护是两项独立结果。两轮回放也登记在下方 CTest 命令中。多解释器机器配置 CMake 时用 `"-DPython3_EXECUTABLE=$((Get-Command python).Source)"` 选含 NumPy 的解释器。

现批已停。以下为留档采集入口，需另行准入和全新目录。沿用[第十轮](#light)构建、互斥和参数，`$tenth` 指向原五个文本。新 `$selected` 含相同波长和带宽表及 [NEW](light/white.py) 对应三个原始文本。示例要求保持相同引擎设置与指纹。

~~~powershell
$s = 'engine/tests/imaging_next/camera/light'
python -B "$s/white.py" capture "$lab/build" "$lab/run" "$selected" "$eighth" "$ninth" "$tenth"
python -B "$s/white.py" analyze "$lab/run" "$selected" "$eighth" "$ninth" "$tenth"
~~~

<a id="light"></a>

## R-49 第十轮 · 同一反射谱的参考光、重建和适配窗

[判据和归因](../../../../docs/imaging-next/R49-LIGHT.md#freeze) · [原生投影](light/probe.cpp) · [准备](light/prepare.py) · [采样](light/capture.py) · [回放](light/study.py) · [归档](light/evidence.json)

仓库根用 Python 3.11+ 和 NumPy 执行 `python -B engine/tests/imaging_next/camera/light/study.py replay`。回放只读归档，核两组权重与 81 波段投影的闭合、三臂和撤回、白分母、带符号分解、同色异谱保护和四例篡改。输出 R 优先，I 和 W 较大，关闭未过双光源门槛。外部反射谱、现场采集和发布许可必须另核，详见[来源与署名](../../../../docs/imaging-next/R49-LIGHT.md#source)。

只有新证据获准后才重采。以下命令在独立目录持本机互斥锁执行，沿用 Windows MinGW、Ninja 和既有构建输入。仅构建 CPU 目标。`$selected` 放原包中[固定的五个文本](light/capture.py)，按原名保留字节和换行。`$eighth` 为第八轮 CIE 原件目录，`$ninth` 为第九轮 CIE 原件及其 `run/templates.f64` 和 `run/pair.f64` 的上级目录。后两份二进制须匹配已核实的 #606 原始回执。采集只用未创建的输出目录，不自动联网。

~~~powershell
$s = 'engine/tests/imaging_next/camera/light'
cmake -G Ninja -S $s -B "$lab/build" -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target r49x -j 5
ctest --test-dir "$lab/build" -R '^light_' --no-tests=error --output-on-failure
python -B "$s/capture.py" "$lab/build" "$lab/run" "$selected" "$eighth" "$ninth"
python -B "$s/study.py" analyze "$lab/run" "$selected" "$eighth" "$ninth"
~~~

输出为小端双精度，先 D55 的纸板、旧路面沥青、氢氧化钙、18% 灰、白，再 A 光同序五行及 #606 两条反例。保留采样、预登记、链接图和独立复核原件。源码漂移、缺带、投影不闭合时停止，不跨批修补。

<a id="split"></a>

## R-49 第九轮 · 机身输入与理想输入的误差分离

[预登记与结果](../../../../docs/imaging-next/R49-SPLIT.md#freeze) · [原生入口](split/probe.cpp) · [光谱与场景](split/inputs.py) · [采集](split/capture.py) · [判定](split/study.py) · [归档](split/evidence.json)

仓库根用 Python 3.11+ 和 NumPy 执行 `python -B engine/tests/imaging_next/camera/split/study.py replay`。只读归档核原生基准、两路输入回执、曝光、显影平面和交互项，拒绝四种篡改。预期 2 个光源各 99 色样，410 个输入 × 3，优先检查理想输入路径，合成反例成立。回放无法重验外部光谱、模板来源或仪器精度。[署名与 CC BY-SA 4.0 适用范围](../../../../docs/imaging-next/R49-SPLIT.md#source)同归档交接。

重建使用 Windows MinGW、Ninja 和可用的 Vulkan 构建头及 glslang，独立目录内只构建 CPU 目标。前两条命令用 build 锁，第三条用 test 锁。最后两条分别用 measure 和 test 锁，仅有新证据且通过重新准入时才采集。采集先读 `$previous` 中的[上轮上游原件](../../../../docs/imaging-next/R49-SPECTRUM.md#source)，以旧反射谱查重，Weta 表合成相机响应。新数据放 `$external`，不联机。输出须用全新目录。

~~~powershell
$s = 'engine/tests/imaging_next/camera/split'
cmake -G Ninja -S $s -B "$lab/build" -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target r49w -j 5
ctest --test-dir "$lab/build" -R '^split_' --no-tests=error --output-on-failure
python -B "$s/capture.py" "$lab/build" "$external" "$previous" "$lab/run"
python -B "$s/study.py" analyze "$lab/run" "$external" "$previous"
~~~

保留程序指纹、链接图、源片段、模型、标准流、平面及失败现场。来源、编译链或 #604 原生基准改变须另审，不自动更新归档指纹。

<a id="spectrum"></a>

## R-49 第八轮 · ILCE-7M4 相对响应与 50D 留出色样

[预登记与数据来源](../../../../docs/imaging-next/R49-SPECTRUM.md#freeze) · [CPU 探针](spectrum/probe.cpp) · [数据约束](spectrum/spectra.py) · [读回](spectrum/capture.py) · [分析](spectrum/study.py) · [归档](spectrum/evidence.json)

在仓库根用 Python 3.11+ 和 NumPy 执行 `python -B engine/tests/imaging_next/camera/spectrum/study.py replay`。仅核归档摘要、#604 基线、矩阵、平面、七种回执篡改及留出判定，预期 12 行、继续评估为 false。回放不访问网络、读取外部原表或重新标定。归档中的 CIE 衍生数据按 [CC BY-SA 4.0 和署名](../../../../docs/imaging-next/R49-SPECTRUM.md#source)使用。

仅在有新判别依据、获准新批时重采。下列命令在 Windows MinGW 和 Ninja 下分别经本机 build、test、measure、test 互斥入口执行。`$lab` 是专用目录，`$external` 含[原始文件](../../../../docs/imaging-next/R49-SPECTRUM.md#source)。Vulkan 头文件和 glslang 仅供核心库配置。采集与分析都不覆盖结果。保留失败目录，不拼批。

~~~powershell
$s = 'engine/tests/imaging_next/camera/spectrum'
cmake -G Ninja -S $s -B "$lab/build" -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target r49v -j 5
ctest --test-dir "$lab/build" -R '^spectrum_' --no-tests=error --output-on-failure
python -B "$s/capture.py" "$lab/build" "$external" "$lab/run"
python -B "$s/study.py" analyze "$lab/run" "$external"
~~~

分析重新比对外部源、实际光谱、输入和曝光。跨平台或换编译器若无法逐位复现 #604，停止并单列基线差异，不放宽判据。

<a id="resource"></a>

## R-49 第七轮 · 从隔离资源加载到线性曝光与显影

[冻结判据与结果](../../../../docs/imaging-next/R49-RESOURCE.md#freeze) · [原生入口](resource/resource.cpp) · [夹具](resource/fixtures.py) · [判读](resource/study.py) · [归档](resource/evidence.json)

在仓库根目录用 Python 3.11+ 和 NumPy 回放。它核对固定资源、矩阵、68 点输入及各对曝光与密度的归档数值，拒绝八种篡改。原生文件、完整 LUT 和缓存命中须在实测时另核。仅归档检查可由 CTest 启动。

~~~powershell
python -B engine/tests/imaging_next/camera/resource/study.py replay
~~~

重建使用独立目录、Windows MinGW GCC 和 Ninja，复用已配置的 Vulkan 头文件路径和 glslang，实际目标只链接核心库。前两条在 build 互斥执行，第三条用 test 锁。预期 resource_replay 通过。

~~~powershell
$s = 'engine/tests/imaging_next/camera/resource'
cmake -G Ninja -S $s -B "$lab/build" -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target r49u -j 5
ctest --test-dir "$lab/build" -R '^resource_' --no-tests=error --output-on-failure
~~~

仅有新依据并获准新批时，持 measure 锁执行 `python -B "$s/study.py" capture "$lab/build" "$lab/run"`。只接受新输出目录，保留源片段、链接图、隔离输入、标准流、原始矩阵及各平面。26 行、八项负对照齐全才生成 evidence.json。任何未预期失败保留现场并停批，不拼接重跑。勿用该入口代替真实设备、宿主或照片验收。

<a id="r49t"></a>

## R-49 第五轮 · 合成身份传递

[研究范围与判据](../../../../docs/imaging-next/R49-TRANSFER.md#freeze) · [事件表](transfer/plan.py) · [原型](transfer/transfer.cpp) · [复算](transfer/study.py) · [存档](transfer/evidence.json)。仓库根目录、Python 3.11 以上及 NumPy。以下两条在 test 互斥内运行，只读取冻结证据。首条核 12 项负例，第二条核 94 个事件、24 对版本差、晚到反例与 22 次回执篡改。预期 68 次响应读回，其中 11 次关闭、2 次短表恒等。仅离线回放，无设备要求。

~~~powershell
python -B engine/tests/imaging_next/camera/transfer/study.py controls
python -B engine/tests/imaging_next/camera/transfer/study.py replay
~~~

新的单项准入后才采新批。Windows、MinGW GCC、Ninja、全新专属目录。前两条各在 build 锁内，CTest 在 test 锁内。传入已安装的 LibRaw 0.22.3 根目录（内含 libraw/libraw.h），Vulkan 头文件及 glslang 路径供引擎配置。程序只链接核心库。源文件指纹不合时须重新评议原片段，不自动更新。

~~~powershell
cmake -G Ninja -S engine/tests/imaging_next/camera/transfer -B "$lab/build" -DCMAKE_BUILD_TYPE=Release "-DHEADERS_RAW=$raw" "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target r49t -j 5
ctest --test-dir "$lab/build" -R '^transfer_' --no-tests=error --output-on-failure
~~~

使用 measure 锁执行 `python -B engine/tests/imaging_next/camera/transfer/study.py capture "$lab/build" "$lab/run"`。保存输入、输出、错误流、摘要、链接映射与生成的 original.inc。存档 rows 依事件顺序，delta 和 readback 通过摘要索引 bank 中的完整参数；还原每一行后再核矩阵。晚到反例只替换离线判读中的交付位置，未在原型中执行并发。

<a id="r49"></a>

## R-49 · 独立字段与核心矩阵对照

[本轮范围与复算](../../../../docs/imaging-next/R49-IDENTITY.md#result) · [程序](r49/identity.cpp) · [判读](r49/study.py) · [冻结结果](r49/evidence.json)。原有 C1 停批保持。Python 3.11 以上及 NumPy，在仓库根目录、测试互斥内运行下列两条。第一条跑两组故意错误，第二条核新表和响应。旧臂、拼串、字段臂在第 22–25 行分别误放 4、4、0。回放不会执行原生程序。

~~~powershell
python -B engine/tests/imaging_next/camera/r49/controls.py
python -B engine/tests/imaging_next/camera/r49/study.py engine/tests/imaging_next/camera/r49/evidence.json
~~~

需要重建时使用专属空目录、Windows MinGW GCC、Ninja。前两条各持 build 锁，CTest 持 test 锁，仅注册两项离线检查。两条构建输入为本机已配置 Vulkan 头文件目录和 glslang 可执行文件，目标只链接核心库。

~~~powershell
cmake -G Ninja -S engine/tests/imaging_next/camera/r49 -B "$lab/build" -DCMAKE_BUILD_TYPE=Release "-DSPEKTRALAB_VULKAN_HEADERS=$headers" "-DSPEKTRALAB_GLSLANG=$glslang"
cmake --build "$lab/build" --target r49 -j 5
ctest --test-dir "$lab/build" -R '^r49_' --no-tests=error --output-on-failure
~~~

仅在新判据、预算和准入齐备时采新批。用 measure 入口调用 `python -B engine/tests/imaging_next/camera/r49/study.py "$lab/build" "$lab/run"`，保留该构建的 r49.map、原始输入、输出、错误流和摘要。旧主机与 GPU 采集不在此入口。

## 原有 C1 证据

- [C1 采集登记](PLAN.md)及[本次结果](../../../../docs/imaging-next/CAMERA-C1.md)。旧批已经停止，工具可用于检查已有记录。重新采集须有新的条件和独立许可。
- [CPU 函数级单测](CPU-PLAN.md)。不读取照片，不创建引擎、GPU 上下文或相机配置，不恢复 C1。即使这项通过，也不能给 C2 放行。

## 重放 CPU 单测

原版 `bf752a2a`、Windows Release、C++20、同构建静态库与头文件。先核归档源、构建命令、对象成员和编译器。以下变量指向该基线的隔离源、独立构建和空输出目录，`$case` 指本目录。所有调用须有外部互斥、退出检查、隔离临时目录、标准错误和超时。举例使用原构建的 MinGW G++。

```powershell
& $cxx -O3 -DNDEBUG -std=gnu++20 -msse4.2 -ffp-contract=off -fopenmp -I "$src/engine/src/core" -I "$src/engine/src" -I "$src/engine/include" -c "$case/cpu_match.cpp" -o "$out/driver.o"
& $cxx -fopenmp -static "$out/driver.o" "-Wl,--start-group" "$build/engine/libspektralab_core.a" "-Wl,--end-group" -lws2_32 "-Wl,-Map,$out/cpu.map" -o "$out/cpu.exe"
```

两次命令分别检查成功及无诊断，链接映射须显示驱动引用来自该库的 `camera_ssf.cpp.obj`。核验驱动调用的 `spk::match_camera_ssf_from_exif`，不得夹带其他实现。执行 `python -B "$case/cpu_match.py" "$out/cpu.exe" "$out/new"`，新目录此前必须不存在。检查原始收发字节、退出码、错误流、行数和逐项比对。脚本返回零只表示成功复现已登记行为。看结果中的 `wrong_colour_rows` 和准入标志。脚本的文本校验不能替代构建与调用身份核实。

## 复核旧 GPU 工具

1. 从[相机探针](../controls/camera_probe/b1_source.py)的三份输入文件构造 X 原版、T 记录和 N 移除块的独立归档。T、N 使用 `_instrument(arm, header, pipe, host)`。保持 B1 的 T 头文件和其余对象。仅对 T 已插桩的 pipeline.cpp 调用 [c1_source.probe](c1_source.py)，替换单个目标文件。逐一比对归档其他成员。对[线性入口](../controls/camera_linear/linear_driver.cpp)调用 `c1_source.driver(text, verify_linear.PARAMS)` 生成共用驱动。核对编译、链接和资源摘要。禁止向原工作树覆盖生成文件。
2. 一次仅传登记的阶段、资源目录、两位例号和新输出目录。驱动参数依次为 `stage resources code directory`。同批配置开启 `SPEKTRAFILM_NODE_TIMINGS=1`。T、N 独有 `CR_B1_TRACE` 指向对应例目录内的 trace.bin。只有 Tshort 的 02 设置 `CR_C1_SHORT=02`。保持全新独立进程和缓存，遵守[原限制](PLAN.md)。阶段目录按 `stage/cases/code/` 存储。
3. 运行 `python -B "$case/verify_c1.py" "$batch"` 可重放合成载荷。缺件、错例、矩阵漂移、输出和设备异常应拒绝。不完整批不能补件或拼接。重放不代办原件签封、守护数据、进程回收与系统事件校验。不得用预期值生成缺失的实测记录。
4. 离线单元测试用 `python -B -m unittest discover -s "$case" -v`。使用研究线锁定的解释器和依赖。从仓库根目录执行。不需要编译器、GPU 或照片。
