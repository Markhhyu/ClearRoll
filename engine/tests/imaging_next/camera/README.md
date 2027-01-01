# 机型选择的独立检查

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
