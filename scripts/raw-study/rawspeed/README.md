# CR-65C-80D7 · 原生 RawSpeed 解包与 LibRaw 对照探针

**范围**：仅 `scripts/raw-study/rawspeed/`。独立原生 CLI、适配/校验/回退、正负例与构建说明；不修改产品代码、不引入产品依赖、不读取实拍或私有文件。所有临时上游源码、构建、依赖安装、缓存、日志、夹具与输出都放在显式指定的全新外部 `OutDir`（不得位于仓库/工作树内；`build.ps1` 无默认共享目录，拒绝已有路径、含 `.rawspeed-out-sentinel` 的目录以及链接/联接点，不删除或覆盖旧数据）。

**结论边界**：只在本机合成数据上验证。未运行真机、GPU、实拍、其他工作树或旧批次；无性能结论外推。

## 1. 上游来源、SHA 与许可

机器可读记录见 [upstream.json](upstream.json)。固定提交均从官方开源仓库克隆到 `<OutDir>/deps/`，`build.ps1` 每次强制检出并校验 `HEAD` 等于下表 SHA、工作区干净且关键源码文件完整；LibRaw 对照副本只从全新检出源码复制，不复用已有 `libraw-ref`。

| 组件 | 来源与固定 SHA | 许可（已查文件） | 与 GPL-3.0-or-later 兼容性 | 角色与依赖处理 |
| --- | --- | --- | --- | --- |
| RawSpeed | `https://github.com/darktable-org/rawspeed.git` `fbddb2f4ffdcd55096a70040924372dd3d0483a0`（develop，2026-12-17，见 `<OutDir>/logs/build-manifest.json`） | `LICENSE` 为 LGPL-2.1 文本；多数源码头为 LGPL v2 or later | 兼容（LGPL-2.1 / LGPL-2.0-or-later；分发二进制时须履行 LGPL 源码/可重链接义务） | 原生解包臂；`data/cameras.xml` 按同提交加载（格式无跨版本兼容承诺） |
| LibRaw | `https://github.com/LibRaw/LibRaw.git` `cf02d66eb5c19d4e46df7aee0582e47a4918509a`（tag `0.22.3`） | `COPYRIGHT`：LGPL-2.1 或 CDDL-1.0 双许可；本探针选 LGPL-2.1 | 兼容（LGPL-2.1） | 对照臂；本仓已跟踪的 `engine/third_party/libraw-arw6/files` 第三方 ARW6 补丁叠加到 `<OutDir>/deps/libraw-ref` 新副本，使对照与产品固定 LibRaw 0.22.3 一致；未改上游 clone 或产品源码。补丁文件 SHA 见 `<OutDir>/logs/build-manifest.json` |
| pugixml | `https://github.com/zeux/pugixml.git` `c8033ce9d039e7f9d134877c363397b3cfe20816`（tag `v1.16`） | `LICENSE.md`：MIT | 兼容 | RawSpeed `WITH_PUGIXML=ON`、`USE_BUNDLED_PUGIXML=ON`、`PUGIXML_PATH=<OutDir>/deps/pugixml`，必需 |
| zlib | `https://github.com/madler/zlib.git` `51b7f2abdade71cd9bb0e7a373ef2610ec6f9daf`（tag `v1.3.1`） | `LICENSE`：zlib | 兼容 | 可选，本构建启用：独立构建静态 `libzlibstatic.a`，RawSpeed `WITH_ZLIB=ON`、`USE_BUNDLED_ZLIB=OFF`（RawSpeed bundled zlib 在 MinGW 下缺少生成头路径，未改上游） |
| libjpeg-turbo | `https://github.com/libjpeg-turbo/libjpeg-turbo.git` `7b4993786d856cbccabfc0ed2f923ba000e326cc`（tag `3.2.1`） | `LICENSE.md` / `README.ijg`：IJG License 与 Modified BSD-3-Clause，SIMD/zlib 部分为 zlib License | 兼容 | RawSpeed 可选 `WITH_JPEG`（DNG lossy JPEG，compression 7 / 0x884c）。已在独立 out 目录浅克隆仅核对许可，**未构建**；本窗口 `WITH_JPEG=OFF`；lossy DNG 由 DNG 守卫显式识别并保留 LibRaw，测试覆盖 |
| OpenMP | MinGW GCC 16.2.0 自带 libgomp 5.2 | GCC Runtime Library Exception / GPL 系兼容 | 兼容 | RawSpeed 并行；探针钩子把每进程线程上限钳到 4（`RAWPROBE_THREADS` / `OMP_NUM_THREADS`，最高 4） |

已查兼容性要点：

- RawSpeed 需要 C++20、CMake ≥ 3.22、pugixml ≥ 1.8；`cameras.xml` 只保证与同提交 RawSpeed 配套，因此严格同提交使用。
- RawSpeed 的 `DngDecoder` 仅解析 D65（illuminant 21）ColorMatrix；不提供 Orientation、ForwardMatrix、CameraCalibration、AnalogBalance、双光源插值、非 DNG 适配确认。凡此均作为“无法确认”进入显式 LibRaw 回退或拒绝。
- LibRaw 0.22.3 默认无 Sony ARW6 解码；本仓跟踪补丁叠加后的副本仅作为对照臂源码。ARW6 输入在进入 RawSpeed 前被守卫拒绝并显式保留 LibRaw。
- 许可义务：本探针是研究工具，不进入产品构建/打包/发布。若以后分发含 RawSpeed/LibRaw 的二进制，须随附对应源码或可重链接对象及许可文本。

## 2. 构建与复跑命令

已验证工具链：Windows x64，MinGW-w64 UCRT POSIX SEH `g++ 16.2.0`，CMake `4.4.4`，Ninja，Python `3.15.3`，CPU 并发上限 4。

一条命令（首次会从官方仓库拉取固定提交到显式指定的全新外部 `OutDir`，校验 SHA 与完整检出，构建 zlib/RawSpeed/LibRaw 对照/探针，写 manifest，跑原生自检、全量测试与输出目录保护反例）：

```powershell
pwsh -NoProfile -File scripts/raw-study/rawspeed/build.ps1 -OutDir <fresh-external-out> -Jobs 4
```

`-OutDir` 为必填且必须是仓库/工作树外尚不存在的目录（不得是链接或联接点；已有目录即使带哨兵也会被拒绝）；脚本不调用删除命令、不覆盖已有输出目录，成功后写入 `.rawspeed-out-sentinel`。跳过测试：

```powershell
pwsh -NoProfile -File scripts/raw-study/rawspeed/build.ps1 -OutDir <fresh-external-out> -SkipTests
```

`<OutDir>` 布局（全部在工作树外）：`<OutDir>/deps/{rawspeed,libraw,libraw-ref,pugixml,zlib}`、`<OutDir>/prefix/zlib/`、`<OutDir>/build/{zlib,rawspeed,probe}/`、`<OutDir>/logs/`（`build-manifest.json`、`run_tests.log`、`test_guards.log`、各阶段构建日志与 `selftest.json`）、`<OutDir>/tests/fixtures/` 与 `<OutDir>/tests/guards/`。本任务证据保存在由主控/执行者显式指定的全新外部目录的 `logs/` 下，不写入仓库。

脚本内部等价步骤（便于复核与排障）：

```powershell
# OutDir = 显式指定的全新外部目录
git clone --no-checkout --filter=blob:none <url> <OutDir>/deps/<name>
git -C <OutDir>/deps/<name> fetch --depth 1 origin <commit>   # 仅当对象缺失时
git -C <OutDir>/deps/<name> checkout -q --force --detach <commit>
git -C <OutDir>/deps/<name> status --porcelain              # 必须为空
git -C <OutDir>/deps/<name> ls-files                        # 必须非空并核对关键源码文件

# zlib 1.3.1 静态库（先恢复 zconf.h 以抵消 zlib CMake 的源树改名）
cmake -G Ninja -S <OutDir>/deps/zlib -B <OutDir>/build/zlib -DCMAKE_BUILD_TYPE=Release ^
  -DCMAKE_C_COMPILER=gcc -DCMAKE_INSTALL_PREFIX=<OutDir>/prefix/zlib -DZLIB_BUILD_EXAMPLES=OFF
cmake --build <OutDir>/build/zlib -j 4
cmake --install <OutDir>/build/zlib

# RawSpeed 静态库（OpenMP、pugixml in-tree、系统 zlib；MinGW CheckZLIB 探测结果预置）
cmake -G Ninja -S <OutDir>/deps/rawspeed -B <OutDir>/build/rawspeed -DCMAKE_BUILD_TYPE=Release ^
  -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ ^
  -DCMAKE_CXX_FLAGS_RELEASE="-O2 -DNDEBUG" ^
  -DCMAKE_CXX_FLAGS="-isystem <OutDir>/prefix/zlib/include" ^
  -DBUILD_TESTING=OFF -DBUILD_TOOLS=OFF -DBUILD_BENCHMARKING=OFF -DBUILD_FUZZERS=OFF -DBUILD_DOCS=OFF ^
  -DWITH_OPENMP=ON -DWITH_PUGIXML=ON -DUSE_BUNDLED_PUGIXML=ON -DPUGIXML_PATH=<OutDir>/deps/pugixml ^
  -DWITH_ZLIB=ON -DUSE_BUNDLED_ZLIB=OFF -DZLIB_INCLUDE_DIR=<OutDir>/prefix/zlib/include ^
  -DZLIB_LIBRARY=<OutDir>/prefix/zlib/lib/libzlibstatic.a ^
  -DHAVE_ZLIB_UNCOMPRESS=1 -DHAVE_ZLIB_ZERROR=1 ^
  -DWITH_JPEG=OFF -DUSE_XMLLINT=OFF -DRAWSPEED_ENABLE_WERROR=OFF -DRAWSPEED_ENABLE_DEBUG_INFO=OFF
cmake --build <OutDir>/build/rawspeed --target rawspeed -j 4

# 原生探针（CMake 同时编译全新 <OutDir>/deps/libraw-ref 的 LibRaw 源码为静态库）
cmake -G Ninja -S scripts/raw-study/rawspeed -B <OutDir>/build/probe -DCMAKE_BUILD_TYPE=Release ^
  -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ -DCMAKE_CXX_FLAGS_RELEASE="-O2 -DNDEBUG" ^
  -DRAWSPEED_SOURCE_DIR=<OutDir>/deps/rawspeed -DRAWSPEED_BUILD_DIR=<OutDir>/build/rawspeed ^
  -DRAWSPEED_LIBRARY=<OutDir>/build/rawspeed/librawspeed.a ^
  -DPUGIXML_LIBRARY=<OutDir>/build/rawspeed/src/external/pugixml/build/libpugixml.a ^
  -DZLIB_LIBRARY=<OutDir>/prefix/zlib/lib/libzlibstatic.a ^
  -DLIBRAW_SOURCE_DIR=<OutDir>/deps/libraw-ref ^
  -DRAWSPEED_CAMERAS_XML=<OutDir>/deps/rawspeed/data/cameras.xml
cmake --build <OutDir>/build/probe --target rawspeed_probe -j 4

# 复跑验证
<OutDir>/build/probe/rawspeed_probe.exe selftest
python -B scripts/raw-study/rawspeed/tests/run_tests.py ^
  --bin <OutDir>/build/probe/rawspeed_probe.exe ^
  --workdir <OutDir>/tests/fixtures ^
  --cameras <OutDir>/deps/rawspeed/data/cameras.xml
python -B scripts/raw-study/rawspeed/tests/test_guards.py ^
  --bin <OutDir>/build/probe/rawspeed_probe.exe ^
  --script-dir scripts/raw-study/rawspeed ^
  --root <OutDir>/tests/guards
```

构建说明与已遇并绕开的工具链差异（均未修改上游源码）：

- RawSpeed 自带 `Pugixml.cmake` 外部工程可用；`Zlib.cmake` 生成的 bundled 包含路径在 MinGW 下缺 `zconf.h`，因此单独构建固定 zlib 并传 `USE_BUNDLED_ZLIB=OFF` + `ZLIB_*`；同时预置 `HAVE_ZLIB_UNCOMPRESS=1` / `HAVE_ZLIB_ZERROR=1` 跳过其 `CheckZLIB` 链接探测（已单独 `g++` 验证 `uncompress`/`zError` 链接与运行通过）。
- LibRaw 0.22.3 在严格 C++20（无 GNU 扩展）下 `M_PI`/`M_SQRT1_2` 未声明，探针给 LibRaw 目标加 `_USE_MATH_DEFINES` 并保留 GNU 扩展；不改 LibRaw 源码。
- 运行前可设 `OMP_NUM_THREADS=4`、`RAWPROBE_THREADS=4`；`rawspeed_get_number_of_processor_cores()` 实际返回 ≤4。
- `RAWPROBE_CAMERAS_XML` 与 `--cameras <path>` 可覆盖编译期默认 `cameras.xml` 路径；输出不打印该路径。

## 3. 原生 CLI 接口

可执行文件：`<OutDir>/build/probe/rawspeed_probe.exe`（默认相机表指向 `<OutDir>/deps/rawspeed/data/cameras.xml`，也可用 `--cameras`）。

```text
rawspeed_probe selftest
rawspeed_probe rawspeed <file> [--cameras <cameras.xml>] [--threads 1..4]
rawspeed_probe libraw   <file> [--cameras <cameras.xml>] [--threads 1..4]
rawspeed_probe compare  <file> [--cameras <cameras.xml>] [--threads 1..4]
```

- 每进程只处理传入的单个图像；文件**只读取一次**到进程内不可变缓冲（守卫扫描与两臂解包共用，生命周期覆盖两臂与库对象），单臂模式只运行该库（用于独立进程计时），`compare` 在同一进程内先后运行 RawSpeed 与 LibRaw 对同一输入做正确性对照。所有非 DNG RAW 在调用任何库前跳过 RawSpeed（见 §4）。
- 标准输出恰好一行 JSON（`schema: 1`）；stderr 为空；退出码：`0` = 成功/匹配/显式回退/自检通过，`2` = 拒绝或失败/自检失败，`1` = 用法或读文件错误。
- **不输出**输入路径、文件名、EXIF、相机名/型号、预览或任何像素数组；错误文本只映射为固定代码（例如 `rawspeed_no_decoder`、`libraw_open_unsupported`），LibRaw 的数据错误回调被静默。像素只以 SHA-256 摘要与失配计数出现。

顶层 JSON 字段：

| 字段 | 含义 |
| --- | --- |
| `schema`, `arm`, `status`, `decision`, `reason`, `fallback`, `adopt` | 契约与决策。`status`: `ok`/`match`/`fallback`/`rejected`/`failed`/`self-test-pass`/`error`；`decision`: `adopt_rawspeed`/`fallback_libraw`/`reject`/`none` |
| `width`, `height`, `pixels` | 有效 Bayer 裁切尺寸（未施加方向旋转前的传感器顺序）与 `width*height` |
| `orientation`, `flip`, `oriented_width`, `oriented_height` | DNG Orientation（1..8）、LibRaw/dcraw flip（0..7，bit2 表示转置）；输出方向尺寸 |
| `metadata` | 摘要字符串：`w= h= raw= crop= cfa= black= white= wb= orient= flip= cal= bayer_sha256=`；标定矩阵存在时还包含 `cm=<9 个 %.9g 数值>` 与 `cm_sha256=<9 个 float32 小端字节的 SHA-256>`（单臂即可区分不同 ColorMatrix1），无路径/EXIF/相机名/照片 |
| `rawspeed_version`, `libraw_version` | 固定上游身份（RawSpeed 提交 SHA、LibRaw 版本字符串，无相机名） |
| `rawspeed`, `libraw` | 每臂 `{ok, skipped, error, read_ms, scan_ms, table_ms, parse_ms, unpack_ms, adapt_ms, total_ms}` |
| `compare` | `{performed, pixels_equal, pixels_compared, pixel_mismatches, max_abs_diff, first_mismatch, rawspeed_sha256, libraw_sha256, metadata_match, metadata_mismatches[], unconfirmed[], blockers[]}` |
| `guard` | `{kind, is_tiff, is_dng, arw6, wrong_image, codes[]}`，输入分类与保护代码 |

阶段计时语义（单位 ms，`steady_clock` 墙钟，单次样本）：

| 字段 | RawSpeed 臂 | LibRaw 臂 |
| --- | --- | --- |
| `read_ms` | 每进程唯一一次读文件入内存（共享不可变输入；跳过臂为 0） | 同左（不重读） |
| `scan_ms` | 独立 TIFF/DNG 守卫扫描与分类（共享，供守卫和两臂复用；跳过臂为 0） | 同左（不重扫） |
| `table_ms` | `CameraMetaData(cameras.xml)` 解析相机表 | `LibRaw` 对象构造与参数设置；其相机表为编译期静态数据，**不是等价工作量**，不可直接对比 `table_ms` |
| `parse_ms` | `RawParser::getDecoder` + `checkSupport`（含 TIFF 根解析） | `open_buffer`（打开/识别/解析元数据） |
| `unpack_ms` | `decodeRaw`（解压/裁切/Stage1 opcode/黑白元数据） | `unpack`（解包到 `raw_image`） |
| `adapt_ms` | `decodeMetaData` + 元数据捕获 + 有效 Bayer 复制与摘要 | 元数据捕获 + 有效 Bayer 裁切复制与摘要 |
| `total_ms` | 从进程读文件前到本臂适配结束的墙钟，包含 `read_ms + scan_ms` 与上述本臂阶段（共享读/扫描只发生一次，但计入每个实际运行臂的 total 与阶段分解） | 同左 |

`read_ms`/`scan_ms` 在 `compare` 两臂中为同一共享测量值（不计为两次读取/扫描；两臂 `total_ms` 各自包含该共享输入阶段，故两臂 total 不可相加当作进程总时延）；被守卫直接跳过或未运行的臂所有计时字段（含 `scan_ms`）为 0。`compare` 的校验/决策开销不计入两臂 `total_ms`；各阶段之和 ≤ `total_ms`。

Python 校验与运行封装见 [probe.py](probe.py)：`validate(row, arm=None)` 在 schema/字段/状态/计时/摘要约束错误时抛 `ValueError`；`run_probe(...)` 强制单行 JSON、schema、无 stderr、输出不含输入路径/文件名。

`validate` 按 C++ 真实状态机收紧语义（不再只查表面字段）：

- 可接受的真实状态：常规匹配；已执行比较的回退（`blockers` 非空且 `reason == blockers[0]`）；未执行比较的回退（`reason` 为 guard 代码如 `non_dng_unconfirmed`，或为 RawSpeed 臂错误如 `camera_table_unavailable` 且该臂确实运行并失败、LibRaw 成功）；非 DNG 单臂 `libraw` 回退与 `rawspeed`/`compare` 拒绝；两臂尺寸不同时 `compare.performed=true`、`pixels_compared=0`、`pixels_equal=false`、`blockers` 含 `pixel_mismatch` 与尺寸差、`reason=pixel_mismatch` 的回退；`libraw_reference_failed` 拒绝并保留 RawSpeed 图像；错图/空文件、硬不支持、ARW6、损坏 DNG、`io_error` 拒绝与 `usage` 错误。
- 明确拒绝伪造：`match` 必须 `pixels_compared == width*height > 0`、两臂摘要相等且为非全零 64 位小写十六进制并与 `metadata` 的 `bayer_sha256` 一致、`metadata_match=true`、`metadata_mismatches`/`unconfirmed`/`blockers` 全空、guard 为干净 `dng_bayer` 且无 ARW6/错图/硬代码、`cal=cm_present`；`fallback` 必须 LibRaw 成功并提供 blocker 或 guard/arm 错误证据；`blockers` 必须恰好等于 `pixel_mismatch`（若像素不等）+ `metadata_mismatches` + `unconfirmed`；错图只能 `rejected/reject` 且不调用库；ARW6 只能 `rejected/fallback_libraw` 且跳过 RawSpeed；非 DNG guard 代码必须强制 RawSpeed `skipped=true`、`ok=false`、`error=""`（守卫在调用前跳过，含 Compression=32767）；硬不支持代码只能不调用库直接 `rejected/reject`；两臂不同尺寸允许 `pixels_compared=0` 但禁止伪造 `pixels_equal=true`；`metadata` 的 `cal`/`cm`/`cm_sha256` 必须自洽（`cm_present` 时 9 个 float 的 `cm_sha256` 必须等于其小端 float32 SHA-256，`cm_absent` 时不得带 `cm` 字段）；计时必须包含并验证 `scan_ms`，两臂都运行时 `read_ms`/`scan_ms` 必须相等，跳过臂所有计时字段为 0，`total_ms` 覆盖各阶段与共享读取/扫描；尺寸/方向/元数据摘要和零宽默认值须自洽。

## 4. 守卫、适配、校验与回退

独立 TIFF/DNG 扫描器（`src/dng_scan.cpp`，全部边界检查）在调用任何库前完成分类：

1. **错图/非 RAW**：PNG/JPEG/空文件/非 TIFF/损坏 TIFF/普通 RGB TIFF（无 CFA IFD）→ `status=rejected`, `decision=reject`，不调用任何库。
2. **ARW6 保护**：非 DNG TIFF 含 Sony Make（大小写不敏感）或 CFA 32803 且 Compression=32766 → `guard.arw6=true`，跳过 RawSpeed（`rawspeed.skipped=true`），`status=rejected`, `decision=fallback_libraw`, `reason=arw6_unsupported`，退出码 2；LibRaw 仍是对应所有权方，但探针不采纳 RawSpeed。即使提供真实 ARW6，也不会把 RawSpeed 失败误判为可比较成功。
3. **非 DNG 全部保护**：任何非 DNG RAW（`!info.is_dng`，包括 Compression=32767、普通 ARW/NEF 等）在调用任何库前跳过 RawSpeed（`rawspeed.skipped=true`、`ok=false`、`error=""`、计时全 0），不进入 RawSpeed 解析/解包；`libraw`/`compare` 仍运行 LibRaw 作为明确所有权方：LibRaw 成功 → `fallback_libraw`（`non_dng_unconfirmed`），LibRaw 失败 → `rejected/reject`；`rawspeed` 单臂两库均跳过并 `rejected/reject`（`non_dng_unconfirmed`）。ARW6 走上述专用保护（保留 LibRaw 但决策为 `rejected/fallback_libraw`）。
4. **DNG 基础验证**：DNGVersion=1.x、Photometric=32803、SamplesPerPixel=1、CFARepeatPatternDim=2×2、CFAPlaneColor 默认/全 RGB、CFALayout=1；否则记录硬拒绝代码（`unsupported_*`、`non_bayer_cfa`）。硬拒绝代码在调用任何库前直接 `rejected/reject`（避免未支持格式在库内部产生未定义行为）；经典 TIFF 小端/大端均可解析。
5. **适配保留字段**（两臂均归一化并逐项校验）：
   - 几何：`raw_width/raw_height`、ActiveArea、DefaultCropOrigin/DefaultCropSize（必须为整数，按 RawSpeed DNG 规则计算有效裁切原点与尺寸）、`width/height`、`oriented_width/height`；
   - 方向：DNG tag 274 → LibRaw flip 映射 `1→0,2→1,3→3,4→2,5→4,6→6,7→7,8→5`；须与 LibRaw `sizes.flip` 一致，否则 `orientation` 失配；RawSpeed 不解析 Orientation，适配器在采用时把扫描器确认的方向写入归一化结果；
   - CFA：有效裁切原点处的 2×2 模式，同时核对 RawSpeed 归一化 CFA、LibRaw `COLOR()` 有效 CFA 与扫描器 CFAPattern 按裁切原点位移后的期望值，并只接受常规三色 Bayer（4 种相位、两绿对角、R/B 各一）；
   - 黑白电平：RawSpeed `blackLevelSeparate`/`whitePoint` vs LibRaw `black+cblack[]`/最大白电平；扫描器核对 BlackLevelRepeatDim 1×1 或 2×2、WhiteLevel、整数/分数；`black_scanner`/`white_scanner` 交叉校验。2×2 黑电平遇上奇数有效裁切原点时 RawSpeed 黑电平未随 CFA 位移，适配器显式加 `rawspeed_black_pattern_unaligned` 不采纳；
   - WB：AsShotNeutral 的倒数（RawSpeed `wbCoeffs` vs LibRaw `cam_mul` vs 扫描器期望值），容差 1e-4 相对误差；缺失/非正/AsShotWhiteXY 未确认均回退；
   - DNG 标定：ColorMatrix1 + CalibrationIlluminant1=21（D65）三方（RawSpeed `metadata.colorMatrix`、LibRaw `dng_color[0].colormatrix`、扫描器标签值）比对，容差 1e-4；双光源（ColorMatrix2/Illuminant2）、ForwardMatrix、CameraCalibration、ReductionMatrix、非单位 AnalogBalance、LinearizationTable、OpcodeList1/2/3、MaskedAreas、BlackLevelDeltaH/V、逐通道 WhiteLevel、非整数裁切/黑电平、非 16-bit 位深、非 DNG RAW 等列为未确认，**显式回退 LibRaw**；lossy JPEG DNG（未构建 JPEG）、非常规 CFA、非法裁切/黑白标签等硬不支持代码直接拒绝。
6. **像素比对**：在有效 Bayer 裁切上逐像素精确比较（同宽高、逐值相等，容差 0），统计 `pixels_compared`、`pixel_mismatches`、`max_abs_diff`、首失配坐标；SHA-256 按小端 uint16 原始码值计算（两臂同一规范）。
7. **决策矩阵**：
   - `match` / `decision=adopt_rawspeed`：DNG 常规 Bayer、两臂成功、像素完全一致、全部必需元数据与扫描器交叉一致、无未确认代码；
   - `fallback` / `decision=fallback_libraw`：像素/元数据失配（`blockers` 非空）或仅存在未确认特征，或 RawSpeed 失败但 LibRaw 成功（`reason=<rawspeed_code>`），或非 DNG RAW 由 LibRaw 成功解码（`non_dng_unconfirmed`）；
   - `rejected` / `decision=reject`：错图、硬不支持代码（包括 lossy JPEG DNG、非常规 CFA、非法裁切/黑白标签、不支持的 DNG 布局/压缩）在调用任何库前直接拒绝；
   - `failed` / `decision=reject`：双方解码均失败（例如损坏 DNG）；
   - `rejected` / `decision=fallback_libraw`：ARW6 保护、或 RawSpeed 成功但 LibRaw 参考失败（`libraw_reference_failed`，不可确认故不采纳）。
   - 单臂模式：只有 DNG 常规输入在所选库成功后返回 `ok`；非 DNG RAW 的 `libraw` 单臂返回 `fallback_libraw`（`non_dng_unconfirmed`），`rawspeed` 单臂或 `compare` 两臂均失败时返回 `rejected/reject`（`non_dng_unconfirmed`）。
   - 非 DNG 单臂/对照：RawSpeed 永不运行；LibRaw 成功保留为 `fallback_libraw`，LibRaw 失败或仅请求 `rawspeed` 时 `rejected/reject`。
8. **原生自检**（`selftest`）：覆盖方向映射、常规/非常规 CFA 判定、CFA 位移、基线一致、像素失配、尺寸/CFA/黑电平/白电平/WB/标定矩阵/方向失配检测、双光源回退、错图拒绝、ARW6 保护与 JSON 契约。

## 5. 合成测试与实测结果

夹具生成器 [tests/make_fixtures.py](tests/make_fixtures.py)：

- `base_a.dng` / `base_b.dng`：直接调用 `engine/tests/host_smoke.py:write_dng_without_preview`（即 `scripts/vulkan-study/reopen_smoke.py` 的同一生成器、同一 1200×192 尺寸与两组采样：默认 `8000+32x+16y` 与 `45000-28x-12y`）。
- 其余为本目录本地构造的合成 DNG/TIFF/PNG：Orientation 6；BGGR + BlackLevel 512 + WhiteLevel 4000 + AsShotNeutral(1/2,1,1/4)；ActiveArea(2,2,94,126) + 奇数 DefaultCropOrigin(3,5) + DefaultCropSize(100,72)；2×2 BlackLevel [100,200,300,400] 及其奇数裁切原点变体；双光源 ColorMatrix2；`matrix.dng`（与 `a.dng` 同像素/布局，仅 ColorMatrix1 改为 diag(1,1,0.9) 以验证单臂标定摘要区分）；Compression=7 lossy DNG；CFA 非常规布局（0,0,1,2）；PNG；16-bit RGB TIFF；StripOffset 越界损坏 DNG；空文件（`empty.bin`）；非 DNG 合成 Bayer TIFF（`non_dng.tiff`，带 Make/Model 供 LibRaw 解码以覆盖非 DNG 单臂/对照回退与拒绝）；非 DNG Compression=32767 合成 TIFF（`non_dng_32767.tiff`，`Make=SONY`, `Model=ILCE-7M5`, BitsPerSample=14，验证守卫在调用 RawSpeed 前跳过）；Sony ARW6 标记（`Make=SONY`, `Model=ILCE-7M5`, Compression=32766, BitsPerSample=14）非 DNG TIFF。

复跑：

```powershell
python -B scripts/raw-study/rawspeed/tests/run_tests.py ^
  --bin <OutDir>/build/probe/rawspeed_probe.exe ^
  --workdir <OutDir>/tests/fixtures ^
  --cameras <OutDir>/deps/rawspeed/data/cameras.xml
python -B scripts/raw-study/rawspeed/tests/test_guards.py ^
  --bin <OutDir>/build/probe/rawspeed_probe.exe ^
  --script-dir scripts/raw-study/rawspeed ^
  --root <OutDir>/tests/guards
```

输出目录保护与反例（[tests/test_guards.py](tests/test_guards.py)）：`make_fixtures`/`run_tests` 只接受全新或空的工作目录，文件一律独占创建，拒绝非空目录与链接/联接点且不删除旧数据；`build.ps1` 拒绝缺失/位于仓库内/已存在/含 `.rawspeed-out-sentinel`/链接或联接点的 `OutDir`，无默认共享目录，不含 `Remove-Item`，并静态检查 README 无本地绝对路径、Python 脚本无删除调用；同时验证被拒绝目录中的旧文件与哨兵字节保持不变。`build.ps1` 端到端会自动在 `<OutDir>/tests/guards` 运行该套件。

本机实测（2026-12-17 北京时间：约 21:11–21:15 在全新外部 `<OutDir>` 从零构建 v2；本轮约 21:27–21:37 修改 C++/Python/测试/文档后，在新外部 `<OutDir>` 仅重编译 4 个探针 C++ 源文件并复用既有 RawSpeed/pugixml/zlib/LibRaw 静态库增量链接，旧 v2 二进制与旧证据未覆盖；未推送）：

- 本轮增量构建：MinGW g++ 16.2.0（`-O2 -DNDEBUG -std=c++20 -Wall -Wextra -Wpedantic -fopenmp`）编译 `probe_main.cpp`/`arms.cpp`/`adapter.cpp`/`dng_scan.cpp`，复用既有 `librawspeed.a`（SHA-256 `4b7c5eee…`）、`libpugixml.a`（`1c761a22…`）、`libzlibstatic.a`（`a13c1933…`）、`librawprobe_libraw.a`（`a8b06318…`）与 `-lws2_32`；链接产物在全新外部 `<OutDir>`，SHA-256 `86fb5b9952d883d54ccdca981ab0700375ff5ebf86fa5ed139f59ee2d3cdef2a`，`selftest` 通过；旧 v2 二进制 SHA-256 仍为 `3ccfd43008d5416e1dfd95688b4b591d1f655857486f9e5ef1ef75af949c6549`。`cameras.xml` SHA-256 `1c5a6bb79f53160f53d042b8ec6de12b4411e087b3b21fbeaabdc54ca21f88f6`；完整源文件/静态库/命令 SHA 记录见外部输出 `logs/build-manifest-rs8041.json`。
- 测试：当前 `run_tests.py`（保留旧 RS-1/RS-2 反例并补 RS-2 全非 DNG 跳过、RS-3 标定摘要、RS-4 单读/扫描计时正反例）在新建外部输出目录 221 项 `ok`、0 项 `FAIL`（`PASS synthetic rawspeed probe suite`）；`test_guards.py` 27 项 `ok`、0 项 `FAIL`（`PASS build/test guard suite`）。
- 1200×192 基线 DNG：RawSpeed 与 LibRaw 有效 Bayer 230,400 像素逐像素零失配、SHA-256 一致、元数据全项一致；`decision=adopt_rawspeed`。`base_a` 摘要 `f2f0056ca6f2691c3fa3c0f30925f8879461f02dab4cbaf8f83e76a557ce02a3`，`base_b` 摘要 `9142570eaad817aaeb80dd256533183efa52a49d20f3b0770b057f3d79e6eda5`。
- 单次计时样本（新二进制，单次烟测不作统计结论）：单臂 `rawspeed a.dng`：read 0.267 / scan 0.016 / table 5.625 / parse 0.030 / unpack 0.141 / adapt 1.606 / total 7.701 ms；单臂 `libraw a.dng`：read 0.255 / scan 0.016 / table 0.086 / parse 0.153 / unpack 0.450 / adapt 1.533 / total 2.510 ms；`compare a.dng` 两臂共享 read 0.235 / scan 0.015 ms，RawSpeed total 7.588 ms、LibRaw total 2.481 ms。每进程只读一次/扫一次，共享值计入每个运行臂的阶段与 total。
- 适配正例：Orientation 6（128×96→输出 96×128）；黑电平 512/白电平 4000/WB(2,1,4)/BGGR/Orientation 6；ActiveArea+奇数 DefaultCropOrigin 得 `crop=5,7`、100×72、CFA 同步位移；2×2 黑电平 [100,200,300,400] 均 `match/adopt_rawspeed`。
- RS-3 标定矩阵正反例：`a.dng` 单臂 metadata 含 `cal=cm_present cm=1,0,0,0,1,0,0,0,1 cm_sha256=64eec129c8d3f58ee6b7ca145b25e312fa82d3d276db5adaedb59aaebb824885`；仅改 ColorMatrix1 的 `matrix.dng` 像素 `bayer_sha256` 与 `a.dng` 相同，但单臂 metadata 变为 `cm=1,0,0,0,1,0,0,0,0.899999976 cm_sha256=170effed9988690e78637243e62862df0f5284c525334af48b224a4e2d032641`，RawSpeed/LibRaw 单臂均可区分且两臂一致，`compare matrix.dng` 仍 `match/adopt_rawspeed`；`validate` 拒绝缺失 `cm`/`cm_sha256`、篡改 `cm` 数值而保留旧摘要、全零 `cm_sha256`、`cm_absent` 残留 `cm` 字段。
- 显式回退：奇数裁切原点配 2×2 黑电平 → `fallback_libraw`（`blockers=['black_levels','black_scanner','rawspeed_black_pattern_unaligned']`）。
- 回退/拒绝正负例：双光源 → `fallback_libraw`（像素一致但 `dng_dual_illuminant_unconfirmed`）；lossy JPEG DNG 与非常规 CFA → 未调用任何库即 `rejected/reject`（`dng_lossy_jpeg_unsupported` / `non_bayer_cfa`）；PNG/RGB TIFF → 未调用任何库即 `rejected/reject`；损坏 DNG → `failed/reject`（两臂错误均代码化）；ARW6 标记 → 跳过 RawSpeed、`rejected/fallback_libraw`、`arw6_unsupported`；非 DNG `non_dng.tiff` 的 `libraw`/`compare` → RawSpeed `skipped=true` 且计时全 0、LibRaw 成功 → `fallback_libraw`（`non_dng_unconfirmed`），`rawspeed` 单臂两库跳过 → `rejected/reject`；非 DNG 32767 `non_dng_32767.tiff` 的 `rawspeed`/`libraw`/`compare` 均在任何库调用前跳过 RawSpeed（RawSpeed 计时全 0），LibRaw 解码失败时 `rejected/reject`（`libraw_unpack_data_error`），不误入 RawSpeed。
- 语义校验对齐与反例：保留旧 RS-1/RS-2 反例（缺相机表 `camera_table_unavailable` 未比较回退、非 DNG 单臂/对照契约及两臂不同尺寸形状等全部通过）；新增拒绝非 DNG guard 下 RawSpeed 运行、跳过臂非零 `scan_ms`、缺失 `scan_ms` 字段、两臂 `read_ms`/`scan_ms` 不共享等伪造；真实 `match` 行改写 `pixels_compared`/摘要/`unconfirmed`/`guard` 等旧反例继续全部被 `ValueError` 拒绝。
- 输出脱敏：全部运行 stdout/stderr 均不含夹具路径、文件名、`SONY`、`ILCE-7M5`、`SpektraLab test Bayer`、`EXIF` 或像素负载。
- 输出目录反例：`build.ps1` 拒绝缺失/仓库内/已有哨兵/已有空目录/链接（junction）的 `OutDir` 且旧数据与哨兵字节不变；`make_fixtures.py`/`run_tests.py` 拒绝非空目录与链接/联接点、旧文件保持不变、无删除调用；静态检查 `build.ps1` 无 `Remove-Item` 且无默认 `OutDir`、README 无本地绝对路径。

## 6. 局限与后续

- **仅合成验证**：所有夹具均为本机生成；未接触实拍、私人文件、其他工作树或旧批次；不构成产品验收或真机验收。
- **仅 DNG 常规 Bayer 可采纳**：非 DNG RAW（包括 ARW6、Compression=32767 与普通 ARW/NEF 等）在调用任何库前跳过 RawSpeed，一律显式 `fallback_libraw`/拒绝，不做 RawSpeed 采纳或解码；如需扩展到其他格式，须另行按相机校验 CFA/黑电平/裁切/方向并补实拍/官方样本证据。
- **未构建 JPEG 可选依赖**：本窗口 `WITH_JPEG=OFF`，lossy JPEG DNG 只能显式回退/拒绝；`libjpeg-turbo` 许可已查兼容，后续可在独立 out 构建后补正例。
- **DNG 压缩/标定覆盖有限**：整数 Deflate（compression 8）未纳入采纳；双光源/ForwardMatrix/CameraCalibration 等仅标记未确认并保留 LibRaw，未实现插值适配。
- **测量限制**：每进程单图、单次墙钟样本；文件每进程只读一次且守卫扫描只做一次，`read_ms`/`scan_ms` 为共享测量但计入每个运行臂的阶段与 total（`compare` 两臂不可相加）；RawSpeed 每次加载 `cameras.xml` 计入 `table_ms`，与 LibRaw 编译期静态相机表不是等价工作量；`compare` 校验开销不计入臂总耗时；未测多线程扩展、峰值内存、实拍图像或 GPU。
- **参考臂 ARW6 补丁**：`<OutDir>/deps/libraw-ref` 从全新检出的 LibRaw 源码复制并叠加本仓已跟踪第三方补丁以匹配产品 LibRaw；补丁文件 SHA 见 manifest。`<OutDir>/deps/libraw` 保持 0.22.3 原始提交。探针对 ARW6 的拒绝不依赖该补丁是否成功解码。
- **未提交临时产物**：`<OutDir>` 不进入仓库；仓库只提交 `scripts/raw-study/rawspeed/` 文件。未推送、未合并、未打包、未改产品。
