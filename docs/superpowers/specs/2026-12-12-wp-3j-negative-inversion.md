# WP-3J 负片翻拍反转实验

2026-12-12 · 基线 `8479672` · [实验代码](../../../engine/tests/negative_inversion/) · [路线图 §4](2026-12-10-clearroll-evolution-roadmap.md)

## 结论与边界

给定匹配的胶片型号、翻拍光源与传感器光谱响应，在合成色块上可以从三通道读数反推已显影负片的 CMY 密度，再直接交给 ClearRoll 的 Vulkan 放大机。更换光源标定后，反算仍能收敛，印相却出现明显数值偏差。单靠读数拟合残差不能判断标定正确。

**同卷实片灰轴和肤色尚未验收。** 仓库没有配对的负片翻拍、专业扫描与翻拍标定数据。保留 WP-3J 进行中。离线实验接受预采样数据，或从指定的 Bayer RAW 与扫描 PNG 提取色块。不读图库、不改作品，无桌面入口。合成数据已覆盖乘性背光不均、色卡曝光包围、翻拍量化和选区内随机波动。尚未验证整幅照片的速度、实际灯箱的空间与光谱变化、杂散光、颗粒、冲洗漂移和具体机身的表现。

## 数据和路径

- 物理依据见 [ARCHITECTURE §1(c)](../../../ARCHITECTURE.md#1-the-physical-model)。直接读取仓库中 Andrea Volpato 的 [spektrafilm profiles](../../../engine/resources/profiles/)（CC BY-SA 4.0），不改光谱或密度曲线。波长为 380–780 nm，间隔 5 nm。缺测行由 `prepare_spectral_constants` 置零。
- 设 W 为背光光谱乘以镜头透过率和传感器响应，B 为片基光谱密度，D 为三层染料光谱，d 为待求的三个系数。对通道 c 积分得到 `F_c(d) = Σ W_c(λ) · 10^(-B(λ) - D(λ)·d)`。用同卷未曝光已冲洗片边作参照，求解 `F_c(d) / F_c(0) = raw_c / base_c`。片基留在积分内，避免把橙罩简化成三个固定偏移。
- `inverse.hpp` 在负对数域内做有界牛顿迭代，雅可比为各通道透射光加权的染料密度均值。系数限制在零与 profile 的 `density_max` 之间。最多 24 轮，收敛目标 1e-10，末轮容许最大残差小于 1e-6。拒绝退化响应、越界后无法拟合和非有限输入。该严格门槛用于研究，噪声较大的实片可能被拒绝。
- `print.hpp` 复用 `init_params`、中灰探针、`print_constants` 和相纸曲线，以 Kodak Portra Endura 及库存中性滤镜包印放。将反算密度直接交给 `spk_print_expose_develop`，再用 `spk_spectral_epilogue` 扫描相纸得到 XYZ。省略场景重建、二次模拟拍摄、随机效果、扫描黑白点校正及后期调色。未改宿主协议或生产渲染路径。

## 实测

Windows、RTX 4070 Laptop GPU、MinGW Debug，Vulkan 1.0 与 1.2 两个用例均通过，下面各列在输出精度内一致。每种胶片使用 5³ 组密度，各通道取本片最大值的 0%、20%、40%、60%、80%。以 D65 和 CIE 1931 2° 标准观察者模拟三通道采集，GPU 生成读数，CPU 反算三个系数。参考值为已知密度直接送同一 GPU 印放的结果。

| 负片 | 直接取三通道负对数的 XYZ 误差 | 反算 CMY 误差 | 反算印相 XYZ 误差 | 整数取整后 XYZ 误差 | 错用 D50 后 XYZ 误差 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Kodak Portra 400 | 0.286753 | 1.28e-6 | 3.58e-7 | 0.000674 | 0.04136 |
| Kodak Gold 200 | 0.300346 | 2.10e-6 | 2.98e-7 | 0.000417 | 0.03398 |
| Fujifilm C200 | 0.308455 | 1.12e-6 | 4.77e-7 | 0.000808 | 0.06283 |

误差均为逐色块、逐分量最大绝对值。XYZ 按扫描光源白点 Y=1 归一化。前两种反算误差的测试上限均为 1e-4。最后两列各用 64 个三通道密度均非零的色块，分别将片边归一到测试码值 (13000, 11000, 9000) 后取整，或用 D50 代替 D65 反算未取整读数。测试检查取整误差小于 0.002 且光源错配误差超过其 10 倍。这些阈值只用于固定夹具回归。

## 复跑

从仓库根目录运行。Windows 下使用 PowerShell 7 与带 CMake 的 MinGW 工具链，调整两个依赖路径。Linux 可用系统 Vulkan Headers、glslang 和默认生成器，去掉 `-G "MinGW Makefiles"` 与两个依赖参数。

```powershell
cmake -S engine/tests/negative_inversion -B build/negative -G "MinGW Makefiles" `
  -DCMAKE_BUILD_TYPE=Debug -DSPEKTRALAB_VULKAN_HEADERS="<deps>/Vulkan-Headers/include" `
  -DSPEKTRALAB_GLSLANG="<deps>/glslang-16.7.0/bin/glslang.exe"
cmake --build build/negative --target negative_probe --parallel 3
ctest --test-dir build/negative --no-tests=error -V
```

独立 CTest 强制两档 Vulkan，设备缺少 1.2 时可以用 `-R '1[.]0$'` 单独复核 1.0。测试还验证注入灰轴 7 码、肤色 13 码偏差可检出，并拒绝剪切、缺通道信息、光谱维数错误、不可拟合读数和缺少肤色对照。

## 同卷扫描对照

```powershell
$env:SPEKTRAFILM_VULKAN_PIPELINE_CACHE = 'off'
$probe = './build/negative/negative_probe.exe'
$res = 'build/negative/engine/resources'
& $probe $res --example > build/negative/example.json
& $probe $res build/negative/example.json
# 填好独立采样文件后运行
& $probe $res build/negative/pairs.json
```

示例只验证 JSON 和指标计算，三个峰值均应低于 0.01 码。示例的 gray 和 skin 仅用于测试分组。实测时按示例结构另存 UTF-8 JSON，替换全部标定和样本数据。

| 字段 | 采集要求 |
| --- | --- |
| `source`、`film` | 实片填 `paired`，示例为 `synthetic`。胶片填 `kodak_portra_400`、`kodak_gold_200` 或 `fujifilm_c200`。来源由采集者声明。 |
| `response` | 81 行 × 3 列，按波长递增的实测 W。与翻拍读数保持相同通道顺序。不要将示例的标准观察者当作机身响应。 |
| `base`、`patches[].raw` | 同一曝光、同一背光下的片边与各色块线性通道均值，扣黑电平并按可用范围归一到 (0,1)。采样前排除剪切、灰尘和片边文字。不要经过白平衡矩阵、色彩变换或伽马编码。 |
| `patches[].kind`、`patches[].scan_srgb` | 分组 `gray` 和 `skin` 都要有，合计最多 4096 块。用同卷同帧专业扫描，按嵌入 ICC 转为 sRGB 后采对应区域的编码均值，范围 [0,1]。建议覆盖多档中性灰和不同亮度的肤色。 |

输出保留各块反算密度、印相 sRGB 与有符号差值 `255 × (印相 − 扫描)`。灰轴峰值取 R−G 和 B−G 相对扫描的最大偏移。灰阶峰值取各灰块三通道有符号差值的均值，再求最大绝对值，用于检出整体明暗偏移。肤色峰值取最大单通道差异。三个指标均以 0–255 的编码值计，不能解释为感知色差。指标包含扫描风格、亮度和 sRGB 裁切的影响，程序不会按扫描结果反向调参。实测时还需记录背光、机身、冲洗及扫描设置，结合逐块差值和原图目视复核。成功退出只表示计算完成。

## 从 Bayer 翻拍和扫描图直接采样

在前述独立构建目录启用仓库固定版本的 LibRaw（含 ClearRoll 补丁），另需 Python 3.9+ 运行测试。只做前述色块实验时可省略本段，或将 `SPEKTRALAB_BUILD_NATIVE_RAW` 设为 `OFF`。

```powershell
cmake -S engine/tests/negative_inversion -B build/negative `
  -DSPEKTRALAB_BUILD_NATIVE_RAW=ON -DSPEKTRALAB_BUILD_DESKTOP=OFF `
  -DSPEKTRALAB_LIBRAW_SOURCE="<deps>/LibRaw-0.22.3"
cmake --build build/negative --target negative_probe --parallel 3
ctest --test-dir build/negative --no-tests=error -V
```

开启后有 10 个测试，两档 Vulkan 各跑光谱往返、配对图像、平场校正、色卡曝光包围和选区采样五项。仅验证合成数据时运行到这里即可。

实片需先按上表准备 `source`、`film` 与 `response`。保留这三个字段，将原来的 `base` 和 `patches` 换成如下选区字段。坐标示例仅用于说明格式。

```json
{
  "base_rect": [12, 100, 20, 18],
  "patches": [
    {"kind": "gray", "raw_rect": [7, 5, 22, 18], "scan_rect": [2, 1, 15, 20]},
    {"kind": "skin", "raw_rect": [7, 69, 22, 18], "scan_rect": [42, 1, 15, 20]}
  ]
}
```

- 每个矩形为 `[左, 上, 宽, 高]`，从图像左上角 (0,0) 起算，单位为整数像素。两幅图可有不同尺寸、裁切与方向，需要分别指定对应位置，工具不会自动配准。
- RAW 坐标使用有效成像区按文件方向旋转、翻转后的全尺寸图。片边和每块的宽高必须为正偶数，保证每种 CFA 槽位等量采样。调用 `unpack_bayer_raw` 后按各槽位黑白电平归一，两个绿色槽位合并求均值。跳过白平衡、去马赛克和输出矩阵。单个感光点达到黑电平或饱和即拒绝该块，不接受已去马赛克 DNG 或 X-Trans。
- 扫描图请先转到 sRGB 并将方向应用到像素，保存成无透明通道的 RGB PNG（8 或 16 位，最大 120 MP、文件不超过 512 MiB）。直接按文件行列读取编码值，不执行 ICC 转换或 EXIF 旋转。
- 输入按只读方式打开。标准输出为 JSON，包含两图尺寸、扫描位深、片边和每块坐标、采样均值及反算对照。诊断信息写到标准错误流。

```powershell
& $probe $res --images build/negative/regions.json "翻拍.dng" "扫描.png" > build/negative/report.json
```

### 2026-12-12 合成图验证

[image_pairs.py](../../../engine/tests/negative_inversion/image_pairs.py) 在临时目录创建 Bayer DNG 和扫描 PNG。以 Portra 400 的合成读数为源，两个绿色槽位施加相反的 115 码扰动，黑电平为 512。窗口内含单个剪切点、片边触黑、奇数 RAW 宽度、非整数或越界选区、损坏 PNG 均须被拒绝。

Windows 上两档 Vulkan 结果一致。白电平 16383 时，每档通过 8 种 EXIF 方向 × 4 种 Bayer 排列共 32 组。使用非对称遮挡检查左右镜像，所有原始采样与已知值的三通道欧氏距离均小于 1/15871。中文文件名读取成功，每次调用前后核对 DNG、PNG 和 JSON 的 SHA-256，内容保持不变。

| 合成扫描对照（白电平 65535） | 灰轴峰值（码） | 肤色组通道峰值（码） |
| --- | ---: | ---: |
| PNG8 | 0.233087 | 0.319120 |
| PNG16 | 0.008158 | 0.032707 |

另对 PNG16 的一个灰块三通道同时加 11 码，测得灰阶偏差 10.999257 码，灰轴偏差仍低于 0.08 码。在另一灰块红通道和肤色组蓝通道分别加 7 与 13 码，检出 7.000888 与 12.991089 码。色块分组仅检查采样和指标，不能证明真实人像肤色还原准确。

## 空载背光参考与第二处片边检查

同一机位、镜头、光圈、焦点与背光条件下取下胶片，另拍一张未剪切的空载 RAW 作为平场。选区坐标仍由翻拍图确定。原命令不加参数时保持单片边算法。只执行平场专项可用以下第一条命令。第二条适用于准备好实片后。

```powershell
ctest --test-dir build/negative -R negative_flat_field --no-tests=error -V
& $probe $res --images build/negative/regions.json "翻拍.dng" "扫描.png" `
  --flat-field "空载平场.dng" > build/negative/flat-report.json
```

- 两幅 RAW 分别按各自的黑白电平归一。在传感器同一位置、同一 Bayer 槽位做除法，再按通道在选区内求平均。以 `S` 表示翻拍读数、`L` 表示空载读数，送给反算器的相对透射率为 `mean_patch(S/L) / mean_base(S/L)`。在固定的乘性背光模型下，空载拍摄的全局曝光因子会约掉。报告的 `flat_field` 为真，每块的 `relative_transmission` 是校正结果，原始 `raw` 与 `base` 仍供核对。
- 可在选区 JSON 顶层增加 `check_base_rect`，格式与 `base_rect` 相同。选同卷未曝光的另一段干净片边，两者不能重叠。无论是否提供平场，`check_base_relative` 都报告检查片边相对基准片边的三通道比值。它不参与拟合。理想均匀片基应接近 `[1,1,1]`，偏离时需排查片边污染、背光变化、几何错位等原因，尚无实片通过阈值。
- 校验相机厂牌和型号、传感器与有效区尺寸、裁切原点、方向及 Bayer 排列。拒绝同一文件、布局不符及采样位置触黑或饱和。几何与元数据相同仍可能错配。工具不能从元数据判定背光分布、光谱或光路是否一致。使用平场时两幅 RAW 同驻内存，释放后才加载 PNG。

### 合成验证结果

[flat_field.py](../../../engine/tests/negative_inversion/flat_field.py) 用侧转的 128×96 Bayer DNG，组合空间亮度衰减和各通道不同的渐变。在曝光区域铺满 120 个互不重叠的 8×8 选区，分别以左上和右下未曝光区域为基准。所有渐变与扰动都是测试输入，不代表某款相机或灯箱。表中前两列为相对合成 PNG16 的灰轴、灰阶、肤色组三项峰值中的最大值。最后一列为仅更换片边后各块印相 RGB 的最大通道差。均按 0–255 编码值计算。

| 方式 | 左上片边 | 右下片边 | 更换片边造成的最大差异 |
| --- | ---: | ---: | ---: |
| 只用片边 | 55.70968 | 89.00686 | 99.34675 |
| 逐像素平场校正 | 0.03299 | 0.03440 | 0.00147 |

空载参考曝光减半时最大误差为 0.02861 码。将空载亮暗分布反向、保持元数据不变时误差升至 81.39284 码。以左上为基准，第二处片边的最大通道相对偏差在未校正、正确校正及反向参考三种情况下分别为 29.72%、0.000304% 和 56.55%。另用明暗条纹与透射率相关的夹具检查操作顺序，先取均值再相除会高估首块红通道透射率 10.00%，逐像素相除的印相误差峰值为 0.06020 码。

## 色卡曝光包围与翻拍量化

[chart.py](../../../engine/tests/negative_inversion/chart.py) 使用仓库 [CHECKER](../../../engine/tests/parity_metal_vulkan.py) 中 ColorChecker Classic 的两块肤色和六级灰阶。输入是 D65 下的 sRGB 近似值，未使用色块的实测反射光谱。将色值解码到线性域，乘以 `2^EV`，从 −2 到 +2 EV 每档间隔 1 EV。这里改变的是拍摄负片时的场景曝光，翻拍的片边读数固定为 [0.8, 0.7, 0.6]，量化前以满量程为 1。

用引擎的 `film_host_develop` 生成每款胶片的 40 组密度。直接印相得到参考 PNG16。另一条路径用相同密度模拟 D65 与标准观察者下的透射读数，按 N 位量化后写入 16 位容器的 RGGB DNG，白电平为 `2^N - 1`。经 `--images` 采样并反算印相，与参考 PNG16 比较。这样能检查翻拍及反转链路，无法独立验证胶片或印相模型本身。

```powershell
# 按上文启用 RAW 构建。单款导出未量化的 40 组样本，随后运行三款胶片的量化测试。
& $probe $res --chart kodak_portra_400 > build/negative/chart.json
ctest --test-dir build/negative -R negative_chart --no-tests=error -V
```

每档位深汇总 Portra 400、Gold 200 和 C200 共 120 组色块。下表为各指标跨胶片和曝光的最大误差，按 0–255 编码值计算。Vulkan 1.0 和 1.2 的输出在所列精度内一致。

| 翻拍有效位深 | 灰轴峰值 | 灰阶峰值 | 肤色通道峰值 |
| ---: | ---: | ---: | ---: |
| 10 | 4.001993 | 0.618190 | 1.792845 |
| 12 | 0.998084 | 0.173687 | 0.318016 |
| 14 | 0.257489 | 0.038823 | 0.077788 |
| 16 | 0.046852 | 0.008711 | 0.022731 |

测试按曝光档独立复算三项指标，再与工具报告的全组峰值核对。日志中 `peak EV` 按表头顺序给出这三个峰值所在的曝光档。例如 14 位时，灰轴最大偏差出现在 Gold 200 的 0 EV，灰阶和肤色最大偏差都出现在 C200 的 0 EV。回归上限仅适用于本组固定合成条件，未加入读出噪声、光子噪声或光谱失配，不能据此推断相机最低位深或实片肤色精度。

## 选区大小与翻拍噪声

`--images` 的 JSON 报告提供三处采样统计。基准片边用 `base_sampling`，可选的第二处片边用 `check_base_sampling`，各色块用 `patches[].sampling`。每处均按 RGB 顺序返回两个数组。

- `sites` 是各通道实际采样点数。单个 2×2 Bayer 单元为 `[1, 2, 1]`。
- `relative_sem` 是均值的相对标准误估计值，按样本标准差除以 `sqrt(n) × 均值` 计算，0.001 代表 0.1%。不足两个样本时对应通道返回 `null`。未启用平场时统计归一化翻拍值，启用时统计各采样点除以对应平场值后的比值。两种情况都在除以片边均值之前计算。

此估计假设同一通道在均匀选区内的采样点相互独立、分布相同。颗粒相关性、图像纹理、背光梯度及两个绿色槽位的响应差异都会影响解释。每块和片边分别统计，未传播共同片边引入的相关性，也未推算最终印相的置信区间。低波动仍需配合第二处片边与扫描参考核对。

### 固定噪声种子的合成对照

```powershell
ctest --test-dir build/negative -R negative_sampling --no-tests=error -V
```

[sampling.py](../../../engine/tests/negative_inversion/sampling.py) 在每款胶片的 40 个色块上各生成 8 次独立扰动。对归一化透射读数 x 叠加两项独立零均值高斯噪声，标准差分别为 `sqrt(x) / 256` 和 `3 / 65535`，量化到 16 位。固定 64×16 片边，对同一批色块分别采中心 4×4 和完整 16×16。偏差对照沿用同一噪声序列，在量化前仅将色块区域红通道乘以 0.98，片边保持不变。另用变化的平场逐通道核对统计计算。参数仅用于回归测试，未标定到具体机身。

下面每格依次列出灰阶组和肤色组的 RGB 均方根误差，按各组全部样本和通道汇总，单位为 0–255 编码值。参考仍为直接印相的 PNG16。Vulkan 1.0 与 1.2 在所列精度内一致。

| 胶片 | 4×4 | 16×16 | 16×16 加红通道偏差 |
| --- | ---: | ---: | ---: |
| Portra 400 | 1.258 / 1.053 | 0.313 / 0.289 | 4.530 / 4.148 |
| Gold 200 | 1.184 / 0.995 | 0.292 / 0.272 | 4.210 / 3.861 |
| C200 | 1.325 / 1.079 | 0.320 / 0.299 | 4.230 / 4.038 |

扩大均匀选区后，三款胶片的色块通道相对标准误中位数从 0.402%–0.427% 降至 0.113%–0.121%。加入红通道偏差后，这个中位数几乎不变，肤色误差却升到 3.86–4.15 码。扩大取样面积能减小这里的随机误差，无法消除区域间的系统偏差。
