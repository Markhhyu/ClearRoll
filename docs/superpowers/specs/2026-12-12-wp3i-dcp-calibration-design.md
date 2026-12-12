# WP-3I 契约冻结：DNG 双光源 / Adobe `.dcp` / 镜头 Opcode / 手动选镜

> **文档状态**：契约冻结稿（round 1），2026-12-12。
> **基线**：隔离工作树 `<checkout>`，分支 `feat/wp-3i-dcp-calibration`，从 `main@c78c7b2` 创建（本文件实测构建/CTest 均在该树内完成）。
> **上游文档**：`docs/superpowers/specs/2026-12-10-clearroll-evolution-roadmap.md` §0.4、§1.2、§1.4、§4 `WP-3I` 行；`AGENTS.md` §1.1（Sources first）、§1.3（Agent-First Testability）、§5（Do not）、§6（验证汇报规范）。
> **范围**：本文件只冻结契约与标准依据，不改产品代码、不改 roadmap 台账。实现按本文件的字段名与公式落地。
> **数据缺口**：见 §8。仓库内**没有** A7 IV 日光/暖光色卡样张，`ΔE00` 真机收敛属人工验收；本轮自动验收全部走合成夹具与公开矩阵（§9）。

---

## 0. 一句话结论

WP-3I 的四件事都是**解码期（host）**能力，全部以「显式 opt-in 字段」暴露，缺省（字段不存在）时与 `HEAD` 的渲染**逐字节一致**；`engine/` 的成像链路（PV1 / PV2）一行不改，`.dcp` 与 Opcode 也**不进入** Vulkan 管线、不进导出编码器、不按帧重算。双光源矩阵、`.dcp` 查表、Opcode 几何/暗角各有明确的 Adobe 出处（§11），估算项与「本仓自己拍板」的项分别标注 `estimated` 与 `decision`。

---

## 1. 现状基线（HEAD `c78c7b2`，本工作树实读）

### 1.1 解码链路

| 环节 | 代码 | 事实 |
| --- | --- | --- |
| 解码入口 | `engine/host/image_io.hpp:99-114`（`DecodeOptions` / `decode_linear_prophoto`） | RAW→LibRaw→线性 **ProPhoto**；非 RAW 走 ICC |
| 解码选项解析 | `engine/host/session_handlers.cpp:177-215` | 只认 `raw_mode`、`half_size`、`white_balance`、`lens_correction`、`input_color_space_override`；**其余键一律 `unsupported`** |
| 元数据 | `engine/src/io/raw_decoder.hpp:54-88` | `camera_whitebalance`、`post_scale_pre_mul`（`scale_colors()` 之后真正应用的乘数）、`rgb_cam`、`camera_from_xyz`（XYZ→camera，LibRaw 的 D65 单矩阵）、`camera_to_output`（camera→ProPhoto，3×4） |
| 输出空间 | `engine/src/io/raw_decoder.cpp:861-876` | 解码帧是 LibRaw `output_color=4` 的线性 ProPhoto。**round 4 更正**：它是 **D50 参考**的 ProPhoto（`prophoto_rgb = M_50⁻¹·B(D65→D50)·M_sRGB2XYZ`，9 元残差 2.89e-05，见 §4.8 / §15-Errata-4）；LibRaw 源码里的名字 `"ProPhoto D65"`（`postprocessing_utils_dcrdefs.cpp:31`）只是"由 D65 输入适应到 D50"的命名，不代表帧域白点是 D65 |
| 白平衡 | `engine/host/white_balance.hpp:3-15`、`white_balance.cpp:45-54,161-198` | **单矩阵近似**：始终用 `imgdata.color.cam_xyz`（= DNG/Adobe ColorMatrix 的 D65 一支），头注释已明写「不是 DNG SDK 的两光源插值」 |
| 镜头 | `engine/host/lens_correction.cpp:41-53,58-91,97-113,154-212` | 相机 + 镜头 + 焦段唯一匹配 Lensfun XML；一个 `lensCorrection` 布尔统开 畸变/TCA/暗角；暗角在**重采样前的畸变采样点**上乘 |
| 镜头库 | `engine/host/lens_db.hpp:44-63,139-219`、`cmake/LensCorrection.cmake:1-13` | 端口自 Lensfun（`poly3/poly5/ptlens/acm`、`linear/poly3/acm`、`pa/acm`），DB 由 `SPEKTRALAB_LENS_PREFIX` 在构建期拷进 `build/windows/resources/lensfun/version_2` |
| TIFF 读取先例 | `engine/host/tiff_ifd.cpp:11-130` | 已有 IFD 读取器，支持 `type=11`(FLOAT)/`12`(DOUBLE)/`5`(RATIONAL)，即 DNG profile 表所需的全部类型 |

### 1.2 协议与界面

| 环节 | 代码 | 事实 |
| --- | --- | --- |
| sidecar | `desktop/src/shared/sidecar.ts:39-56`、`:243-268` | `decode: {whiteBalance, temperature, tint, lensCorrection, inputColorSpaceOverride?}`，`DECODE_DEFAULT.lensCorrection === false` |
| wire | `desktop/src/shared/whiteBalance.ts:93-111`（`decodeWire`） | 只发 `white_balance` / `lens_correction` / `input_color_space_override` |
| 宿主回应 | `desktop/src/shared/protocol.ts:238-254` | `FileMetadata.lens_correction{available,applied,profile,reason,distortion,tca,vignetting,scale}` |
| 面板 | `desktop/src/panels/rail/negative/NegativeTab.tsx:116-118,216,243` | 单个 `ToggleRow testId="lens-correction"` + 一行 profile 文案；无独立畸变/TCA/暗角开关，无手动选镜 |
| 协议文档 | `desktop/HOST-PROTOCOL.md:155-161,168` | 已声明「`open` 的 `decode` 里任何其他键都是 `unsupported`」；`lens_correction: true` 用 pinned Lensfun profile |

### 1.3 仓库内**完全没有**的东西

`OpcodeList1/2/3`、`WarpRectilinear`、`FixVignetteRadial`、`HueSatMap`、`LookTable`、`.dcp`、`ColorMatrix2`、`CalibrationIlluminant2` 在本仓库第一方代码里**零命中**（全仓 `*.cpp/*.hpp/*.ts/*.tsx/*.rs/*.py/*.md` 检索，仅命中 `engine/third_party/libraw-arw6/files/src/metadata/*.cpp` 的 LibRaw 上游解析代码与 roadmap 本身）。即：WP-3I 是**纯新增**能力，没有任何既有实现会被"修正"。

---

## 2. 不可违背的像素契约（① opt-in 清单）

### 2.1 三层开关，缺省即 HEAD

**原则**：所有会改变像素的新能力都必须由**照片级（sidecar）显式字段**打开；字段不存在 ⟹ 走 `HEAD` 的原函数原分支。**不允许**用环境变量、默认值翻转、或「检测到 DNG 就自动启用」这类隐式行为。

| # | sidecar 字段（camelCase） | wire 字段（snake_case） | 类型 / 取值 | 缺省 | 开后会改哪些像素 | 影响的表面 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `decode.colorCalibration` | `decode.color_calibration` | `'decoder' \| 'dng-dual'` | 字段缺失 ≡ `'decoder'`（HEAD：LibRaw 单矩阵） | 全部像素（camera→ProPhoto 矩阵 + WB 乘数来源改变） | 画布/打样/导出/`render_source`/直方图（下游全部） |
| 2 | `decode.cameraProfile` | `decode.camera_profile` | `{ source:'embedded' } \| { source:'file', path:string }` | 缺失 ≡ 不施加 | 全部像素（HSV 查表） | 同上 |
| 3 | `decode.lensOpcodes` | `decode.lens_opcodes` | `'ignore' \| 'apply'` | 缺失 ≡ `'ignore'` | 几何（WarpRectilinear）+ 亮度增益（FixVignetteRadial） | 同上 |
| 4 | `decode.lensCorrection`（既有） | `decode.lens_correction`（既有） | `boolean` | `false`（既有） | 既有 Lensfun 畸变/TCA/暗角 | 同上 |
| 5 | `decode.lensEffects` | `decode.lens_effects` | `{distortion?:bool, tca?:bool, vignetting?:bool}` | 每个子字段缺失 ≡ `true`（= HEAD 的"profile 有就开"） | 关掉某子项会改变像素；**全 `true`/缺失与 HEAD 逐字节相同** | 同上 |
| 6 | `decode.lensSelection` | `decode.lens_selection` | `{camera?:string, lens:string, focalMm?:number, aperture?:number}` | 缺失 ≡ 自动匹配（既有） | 手动项优先于 EXIF/自动匹配；因此只在「自动路径没校正（`unsupported`）或匹配到别的 profile」时才会改变像素 | 同上 |

**不是新 opt-in、但必须显式声明为「不改变像素」的字段**：`decode.lensOpcodes`/`cameraProfile` 被打开但文件里没有对应数据（无 profile 标签、无 opcode 列表）时，主机必须**报告**能力与结果（§4.9、§5.6、§7.1），像素不变——不报错、不静默。

### 2.2 PV1 与既有 PV2 都不得静默改变

- 上表 6 个字段都是**解码期**选项（decode 在 `processVersion` 之前），因此「缺省逐字节一致」必须在 **PV1 与 PV2 两条成像路径上都成立**，而不是只对 PV2 承诺。
- 冻结的验收口径（可复跑，见 §9.1）：
  1. `HEAD` 与分支各建一次，跑同一组夹具（含 PV1 与 PV2），把**解码帧**（`render_source` 的 RGBA8 + `open` 返回的 `metadata`）与**成片**（`render` `tiff16`）的 SHA-256 都记下来；两组哈希必须完全相同。
  2. 结构性守卫：`decode_options()` 对未识别键仍然 `unsupported`（`session_handlers.cpp:210-212`），新增键必须在该函数里显式白名单，防止"字段拼错被当成默认"。
  3. 每个新分支必须带「字段缺失时该分支不可达」的用例（Trap 16：守卫必须真的拦在分支上）。

### 2.3 组合规则（必须冻结，否则会出现双重校正）

1. `lensCorrection === true` 与 `lensOpcodes === 'apply'` **互斥**：同时请求 → `bad_request`，文案指出两者不能叠加（否则畸变/暗角会被校正两次）。面板上打开一个时另一个置灰并给原因。
2. `cameraProfile` **可以独立于** `colorCalibration` 开启；它只贡献 HueSatMap/LookTable，**不**改变 camera→ProPhoto 矩阵（`.dcp` 里的 `ColorMatrix1/2` 不采用，见 §4.2）。要连矩阵一起换，用 `colorCalibration='dng-dual'`（矩阵来自文件内 DNG 的 `ColorMatrix1/2`）+ 同一个文件/`.dcp` 的 profile 表。
3. `lensEffects` 只对 `lensCorrection === true` 生效；对 `lensOpcodes` 不生效（opcode 是文件自带的物理校正，不提供子开关，见 §5.6）。

---

## 3. DNG 双光源 `ColorMatrix1/2`（② 插值公式与使用位置）

### 3.1 数据来源（LibRaw 字段，已实读）

`libraw_types.h`（deps `LibRaw-0.22.3/libraw/libraw_types.h`）：

```
typedef struct { unsigned parsedfields; ushort illuminant;
                 float calibration[4][4]; float colormatrix[4][3]; float forwardmatrix[3][4]; } libraw_dng_color_t;
libraw_colordata_t: ... libraw_dng_color_t dng_color[2]; libraw_dng_levels_t dng_levels; ...
libraw_dng_levels_t: ... libraw_dng_rawopcode_t rawopcodes[3];   // {unsigned len; void *data;}
```

- `dng_color[0]` ← `ColorMatrix1`(50721) + `CameraCalibration1`(50723) + `ForwardMatrix1`(50964) + `CalibrationIlluminant1`(50778)
- `dng_color[1]` ← `ColorMatrix2`(50722) + `CameraCalibration2`(50724) + `ForwardMatrix2`(50965) + `CalibrationIlluminant2`(50779)
- `parsedfields` 位：`LIBRAW_DNGFM_COLORMATRIX`(1<<2)、`ILLUMINANT`(1<<1)、`CALIBRATION`(1<<3)、`FORWARDMATRIX`(1)、`ANALOGBALANCE`(1<<4)（`libraw_const.h:112-129`）
- 关键事实：**LibRaw 不插值**。它按 `identify.cpp:1360-1425` 的做法只挑一支（优先 `illuminant == LIBRAW_WBI_D65`，否则 Daylight/D55/D75/D50/Flash），用 `cam_xyz = cc · cm` 后 `cam_xyz_coeff()` 归一化成 `cam_xyz`/`rgb_cam`。这与 `white_balance.hpp:9-13` 的注释完全一致。
- 因此 `RawMetadata` 必须**新增**（实现时）：`dng_color_matrix[2][3][3]`（XYZ→camera，即 `colormatrix` 前三行）、`dng_forward_matrix[2][3][3]`（可缺）、`dng_illuminant[2]`（`uint16`）、`dng_has_color_matrix2`、`dng_analog_balance[4]`、`dng_camera_calibration[2][3][3]`（可缺）。字段全部只读；解析来源只有 LibRaw（`§11` 的 LibRaw 一行），不另开 TIFF 解析（`.dcp` 的 TIFF 解析在 §4，只服务 profile 表）。

### 3.2 光源 → 色温（`CalibrationTemperature`）

Adobe DNG SDK 1.4 `dng_camera_profile.cpp::IlluminantToTemperature()`（原文表）：

| CalibrationIlluminant | 色温 (K) |
| --- | --- |
| `lsStandardLightA` / `lsTungsten` | 2850 |
| `lsISOStudioTungsten` | 3200 |
| `lsD50` | 5000 |
| `lsD55` / `lsDaylight` / `lsFineWeather` / `lsFlash` / `lsStandardLightB` | 5500 |
| `lsD65` / `lsStandardLightC` / `lsCloudyWeather` | 6500 |
| `lsD75` / `lsShade` | 7500 |
| `lsDaylightFluorescent` | 6400 = (5700+7100)/2 |
| `lsDayWhiteFluorescent` | 5050 = (4600+5500)/2 |
| `lsCoolWhiteFluorescent` / `lsFluorescent` | 4150 = (3800+4500)/2 |
| `lsWhiteFluorescent` | 3525 = (3250+3800)/2 |
| `lsWarmWhiteFluorescent` | 2925 = (2600+3250)/2 |
| 其它（含 0 = 未知） | 0（= 不可插值） |

> 实现要求：按 **枚举名**（而不是数字）移植，数字以 `dng_tag_values.h` 为准（本文件不冻结枚举数值，只冻结"必须用 SDK 这张表、不得自拟色温"）。`lsUnknown`（=0，DNG 的"未指定光源"）必须落到 0，即不可插值。

### 3.3 插值权重 `g`（冻结公式）

来源：Adobe DNG SDK 1.4 `dng_color_spec.cpp::dng_color_spec::FindXYZtoCamera()`。

设两支标定色温 `T1 = CalibrationTemperature(illuminant1)`、`T2 = CalibrationTemperature(illuminant2)`，拍摄/设置白点的相关色温 `T = dng_temperature(white_xy).Temperature()`（Robertson 法；本仓已有同一套表 `engine/host/white_balance.cpp:12-31`、`xy_to_temperature_tint()`）：

```
若 T1 或 T2 不可得, 或 T1 == T2:  g = 1（退化：只用 ColorMatrix1，ColorMatrix2 视为 ColorMatrix1）
若 T2 < T1:                     交换 (T1,T2) 与 (CM1,CM2)（含 ForwardMatrix / ReductionMatrix / Calibration）
若 T <= T1:                     g = 1
否则若 T >= T2:                 g = 0
否则:  invT = 1/T
       g = (invT - 1/T2) / (1/T1 - 1/T2)        // 倒数色温（mired）上的线性插值
```

注意 `g = 1` 表示**完全用 ColorMatrix1**，`g = 0` 表示**完全用 ColorMatrix2**（SDK 原样，容易写反）。

### 3.4 矩阵插值（冻结公式）

```
CM(g)  = g · CM1 + (1 - g) · CM2          // 逐元素；CM = XYZ(D50) → camera，即 ColorMatrix
FM(g)  = g · FM1 + (1 - g) · FM2          // 仅当两支都有 ForwardMatrix；只有一支就用那支
Cal(g) = g · Cal1 + (1 - g) · Cal2        // CameraCalibration，同理
```
来源：`FindXYZtoCamera()`（colorMatrix / forwardMatrix / reductionMatrix / cameraCalibration 四组同权重插值）。

### 3.5 使用位置 A：白平衡乘数（必做）

现状 `multipliers_for_matrix()`（`white_balance.cpp:161-186`）用固定 `camera_from_xyz`：`n = M · XYZ(illuminant)`, `mul = {n_g/n_r, 1, n_g/n_b, 1}`。

冻结：`colorCalibration='dng-dual'` 时，`M` 换成 `CM(g_illuminant)`，其中 `g` 用**用户请求的色温**（`white_balance` 的 `temperature_k`；`As Shot` 时用 As-Shot 白点的 CCT）代入 §3.3。其余（`tint` 的 Robertson 等温线偏移、`neutral_temperature_tint` 的反解）逻辑不变——`multipliers_for_matrix` 本来就只吃一个 3×3，改动面最小。

- `tint` 语义不变：仍是 Adobe 定义的 `-3000 ×` 沿等温线的有符号距离。
- 只有当 `dng_has_color_matrix2 && T1、T2 都可得 && T1 != T2` 时才允许 `'dng-dual'`；否则 `unsupported: decode.color_calibration=dng-dual requires a DNG with two calibration illuminants`。**不得**在缺 CM2 时静默退回单矩阵。

### 3.6 使用位置 B：camera → ProPhoto 矩阵重推导（必做，契约级）

现状解码帧 `D = M_old · diag(wb) · C`：`wb = post_scale_pre_mul`、`C` = 相机原生线性值（`raw_decoder.hpp:60-63,87`）。**`M_old` 必须就是产生这些像素的那个 3×3**：取 `RawMetadata::camera_to_output` 的前三列（LibRaw 真正用过的矩阵），或等价地用 `dng_prophoto_from_camera(LibRaw 实际选中的那一支, **那一支的标定白**)` 重建；**不得**用 `frame_white`（见下面「白点 decision」与 §15-Errata-4）。

冻结契约：`colorCalibration='dng-dual'` 时，输出改成 `D' = G · D`，其中

```
n                    = (1,1,1)                                  // 本仓解码帧的相机中性（见下）
PCSfromCamera(white) = inverse( normalize1( CM(g) · MapWhiteMatrix(PCStoXY=D50, white) ) )  // 或 §3.6.1 的 FM 分支
normalize1(P)        = P / max_entry(P · PCStoXYZ)              // SDK SetWhiteXY 的归一化
camera_white         = normalizeMax1( CM(g) · XYZ(white) )      // SDK fCameraWhite，逐通道 Pin(0.001, ·, 1)
M_unnorm             = Q · PCSfromCamera(white) · diag(camera_white)   // 未做绿行归一化；Q = ProPhotoD50fromXYZ = inverse(dng_space_ProPhoto 的 RGB→XYZ)
s                    = [M_old·n]_g / [M_unnorm·n]_g            // 只差一个标量；分子必须是 M_old
M_new                = s · M_unnorm
G                    = M_new · M_old⁻¹
M_old                = camera_to_output 的 3×3（= 产生像素的实际矩阵）            // 或等价的 dng_prophoto_from_camera(选中那一支, 该支标定白)
```

`n = (1,1,1)` 的定义：本仓解码帧的相机坐标中性。LibRaw 把 `rgb_cam` 按 D65 相机响应行归一化、`scale_colors()` 又除以 As-Shot 中性，所以中性相机像素落在 `(1,1,1)`（`engine/src/io/dng_color_calibration.hpp:198-214` 有同一段说明）；因此 `M_unnorm · n` 就是"中性映射到 ProPhoto 之后"的向量。

> 式中的 `M_unnorm = Q · PCSfromCamera`（不含 `s`，`Q = ProPhotoD50fromXYZ`）就是本契约的核心量；`· diag(camera_white)` 只是把"本仓 `(1,1,1)` 中性"接回"SDK 带相机白色度的中性"的那一步。若某个消费方的帧本身已是 DNG 约定（中性带相机白色度），把 `diag(camera_white)` 取单位阵即可，`s` 的公式不变。**注意**：`Q` 是 **D50** 的 ProPhoto 矩阵，不是 LibRaw 的 `prophoto_rgb`（后者是 sRGB→ProPhoto-D50，含白适应，见 §4.8）。

推导两行（`s` 为什么取 `M_old` 作分子）：
1. 中性不变式要求 `[G · M_old · n]_g = [M_old · n]_g`（灰像素的 G 与 HEAD 完全一致）。
2. `G · M_old = M_new = s · M_unnorm`，故左边 `= s · [M_unnorm·n]_g`；令其等于 `[M_old·n]_g` 即 `s = [M_old·n]_g / [M_unnorm·n]_g`。

**勘误（原式自引用）**：本文件 round 1 曾写作 `s = [M_new·n]_g / [M_old·n]_g`。记 `u = [M_unnorm·n]_g`、`o = [M_old·n]_g`，因 `M_new = s·M_unnorm`，原式即 `s = s·u/o`：当成方程解只有 `s=0`（整帧变黑）或 `u=o`（此时根本不需要缩放）两个退化解；当成赋值则会再乘一次 `u/o`，中性电平变成 `s·u²/o`。两种读法都锁不住中性，因此 round 1 写得"中性 G 与 HEAD 一致"在那条公式下**不成立**。正确方向是 `M_old` 作分子（§15-Errata-1 记录了来源与实测）。

- `MapWhiteMatrix` 用 SDK 的**线性化 Bradford**：`Mb = {0.8951,0.2664,-0.1614; -0.7502,1.7135,0.0367; 0.0389,-0.0685,1.0296}`，`Md = diag(Pin(0.1, w2_i/w1_i, 10))`，`B = Mb⁻¹ · Md · Mb`（`dng_color_spec.cpp::MapWhiteMatrix`）。本仓已有 3×3 求逆（`white_balance.cpp:34-43`、`lens_correction.cpp:33-39`）。
- `white` = 该帧实际使用的白点：`As Shot` 用 As-Shot neutral 反解（§3.7），自定义 WB 用用户白点。它只用于 `M_unnorm`（新矩阵），**不用于 `M_old`**。
- **`decision`（白点，round 4 改写）**：`M_old` 是"产生像素的实际矩阵"，因此它由 LibRaw 选中那一支在**该支的标定白**上确定；`M_unnorm` 由**帧白点** `white` 确定。把 `M_old` 也按 `frame_white` 重建，会让"白点差异"混进 `G`，把一次纯粹的白点修正伪装成矩阵差异——这正是 round 2 把 `diag(0.38, 1.00, 0.72)` 误判成"LibRaw 归一化 vs SDK PCS 归一化"的原因（**该归因错误，已撤销**）。在**同一个白点**（例如 D65）上比较两种构造，A7 IV 矩阵上只剩约 **1.5e-4** 的差（§15-Errata-4），即构造/舍入差，不是归一化差。
  - `diag(camera_white)` 是 `M_unnorm` 侧唯一非 SDK 步骤：SDK 的 `CameraToPCS` 期望输入是"白平衡后但仍带相机白点色度"的相机值（`CameraToPCS · camera_white = PCStoXYZ`）；本仓解码帧的中性已经是 `(1,1,1)`，所以先乘 `diag(camera_white)` 把色度补回去。
  - `dng_prophoto_from_camera()` 会再按绿行归一化（`dng_color_calibration.cpp:568-572`），使 `[M·n]_g = 1`；这条只影响 `s` 的取值（`s` 会吸收它），不影响 `G`。
- **不变量（自动验收，round 4 限定）**：`CM1 == CM2` **且** `frame_white == 该支的标定白` 时 `G` 才必须是单位阵（在 §15-Errata-4 的 ~1.5e-4 构造差内；engine `spk_dual_illuminant` 在 `M_old` 与 `M_new` 同构造时断言 `|G − I| ≤ 1e-12`，float32 编组 `≤ 1e-6`）。**白点不同则 `G` 本来就不该是单位阵**——那是双光源要做的白点修正；把"`CM1 == CM2` ⇒ `G = I`"当成无条件不变量，等于要求双光源永不生效。
- **不支持的情形（显式报错，不猜）**：`CameraCalibration1/2` 或 `AnalogBalance` 非恒等 → `unsupported: decode.color_calibration=dng-dual with camera calibration or analog balance is not supported`；`ForwardMatrix` 分支（§3.6.1）单独处理。

#### 3.6.1 有 `ForwardMatrix` 时（SDK 原式，优先）

SDK `SetWhiteXY()` 在 `forwardMatrix.NotEmpty()` 时改走：

```
refCameraWhite      = invert(AnalogBalance · Cal(g)) · fCameraWhite
CameraToPCS         = FM(g) · invert(diag(refCameraWhite)) · invert(AnalogBalance · Cal(g))
fCameraWhite        = normalizeMax1( CM(g) · XYZ(white) )      // 逐通道 Pin(0.001, ·, 1)
```
`NormalizeForwardMatrix()` 定义：`FM ← diag(PCStoXYZ) · invert(diag(FM·1)) · FM`（`dng_camera_profile.cpp`），保证 `FM · (1,1,1) = PCStoXYZ`。

冻结：本仓**支持** `FM1/FM2` 双支插值（§3.4）与上面的 `CameraToPCS`，并仍然按 §3.6 的通式得到 `M_unnorm`/`s`/`M_new`（`diag(camera_white)` 与同构造的 `M_old` 一条不少）。`AnalogBalance`/`CameraCalibration` 非恒等时同上报 `unsupported`。

### 3.7 白点如何来（`As Shot` 的 `white`）

SDK `NeutralToXY(neutral)`：从 `D50` 起迭代，最多 **30** 轮，收敛判据 `|Δx| + |Δy| < 1e-7`；若第 30 轮仍未收敛，取最后两次的算术平均（`dng_color_spec.cpp:NeutralToXY`）。

冻结：`As Shot` 时 `neutral = 1 / cam_mul`（R,G,B 归一化），迭代体用**当前 `g` 对应的 `CM(g)`** 反解 xy（即 `FindXYZtoCamera` 与 `NeutralToXY` 的互相嵌套，SDK 原样）。与现状的差别要写进变更说明：现状 `neutral_temperature_tint()`（`white_balance.cpp:111-145`）是**单次**反解、且用固定矩阵；`dng-dual` 打开后才走迭代。

### 3.8 与既有路径的关系

- `'decoder'`（缺省）= 现有全部行为，一位不改。
- `RawMetadata.camera_from_xyz` 仍保留（既有字段、既有消费者：`neutral_temperature_tint`、`pick_neutral`）。`dng-dual` 下由主机**另外**从 `dng_color[2]` 求 `CM(g)`，不回写 `camera_from_xyz`（避免"看一眼元数据就以为改了全局"）。

---

## 4. Adobe `.dcp` 支持子集（③）

### 4.1 容器与解析归属：**host**

- `.dcp` 是**TIFF 容器**，profile 标签放 IFD0（DNG 规范 "Camera Profiles" 章：camera profile 是 DNG 的一个 TIFF IFD 子集）。DNG 文件自带的 profile 就是同一个 IFD0 的同一批标签。
- 归属 **host**（`engine/host/`，与 `image_io` / `tiff_ifd` / `session_handlers` 同层），理由：
  1. `engine/` 的入口契约是"场景线性 ProPhoto"（Trap 12），不做文件解析；
  2. host 已有 TIFF IFD 读取器（`engine/host/tiff_ifd.cpp`）与 ICC 解析，重复实现最省；
  3. profile 的 `profile`/`dims`/`encoding`/`ignored` 必须出现在 `probe`/`open` 的 `metadata` 里供面板与 Agent 自省（AGENTS §1.3）；
  4. 非 RAW/非 DNG 输入必须能一眼拒绝，而"输入种类"的判断本来在 host。
- **不**引入 LittleCMS/外部 `.dcp` 库；只用本仓 `tiff_ifd.cpp` 扩展读 IFD0 的 profile 标签。

### 4.2 支持标签（冻结子集）

标签号以 Adobe DNG SDK `dng_tag_codes.h` 为准（本文件已核对）：

| Tag | 名 | 类型 | 本文档处置 |
| --- | --- | --- | --- |
| 50936 | `ProfileName` | ASCII | 读，仅用于 `metadata` 展示与「当前 profile」标签 |
| 50932 | `ProfileCalibrationSignature` | ASCII | 读；与相机 `CameraCalibrationSignature`(50931) 不一致时，`CameraCalibration` 不生效（SDK `dng_color_spec.cpp` 的 `negative.CameraCalibrationSignature() == profile->...` 判断），本仓一律视为恒等（§3.6 已要求非恒等报 unsupported） |
| 50778 / 50779 | `CalibrationIlluminant1/2` | SHORT | 读，用于 §3.3 的 `g` 与 §4.5 的表插值 |
| 50721 / 50722 | `ColorMatrix1/2` | SRATIONAL×9 | **不采用**（矩阵只认文件内 DNG 的，见 §2.3-2）；仅读出用于 `metadata` 展示与一致性提示 |
| 50937 | `ProfileHueSatMapDims` | LONG×3 | **支持**：`HueDivisions ≥ 1`、`SaturationDivisions ≥ 2`、`ValueDivisions ≥ 1` |
| 50938 / 50939 | `ProfileHueSatMapData1/2` | FLOAT×`H*S*V*3` | **支持**（本文档核心） |
| 51107 | `ProfileHueSatMapEncoding` | LONG | **支持** `0 = linear`、`1 = sRGB`；其它值 → 显式忽略该表并报告 |
| 50981 / 50982 | `ProfileLookTableDims/Data` | LONG×3 / FLOAT×`H*S*V*3` | **支持**（与 HueSatMap 同一套数学，应用位置在 HueSatMap 之后） |
| 51108 | `ProfileLookTableEncoding` | LONG | 同上 |
| 50940 | `ProfileToneCurve` | FLOAT×2n | **不支持**（本期不应用，`metadata.profile.ignored` 明确列出） |
| 51109 | `BaselineExposureOffset` | SRATIONAL | **不支持**（同上；DNG 的 BaselineExposure 语义与 ClearRoll 的 `exposure_compensation_ev` 不同，混用会串味，见 Trap 30） |
| 51110 | `DefaultBlackRender` | LONG | **不支持**（同上） |
| 50941 / 50942 | `ProfileEmbedPolicy` / `ProfileCopyright` | LONG / ASCII | 读，仅展示 |
| 50708 | `UniqueCameraModel` | ASCII | 读；与 `Model` 不符时允许用（仅 `metadata` 提示），不阻断 |

维度上限（防御）：`H ≥ 1`、`S ≥ 2`、`V ≥ 1`、`H*S*V ≤ 1 048 576`、单个表字节数 `≤ 48 MiB`。越界 → `unsupported`（不 `bad_request`：是文件的问题不是请求的问题）。

### 4.3 存储顺序（冻结）

SDK `dng_hue_sat_map.cpp::SetDivisions`：`fHueStep = S`、`fValStep = H*S`，读取偏移 `offset = val*valStep + hue*hueStep + sat`。

⟹ **文件里的嵌套顺序是 值在外、色相在中、饱和在内**（DNG 1.7 §ProfileHueSatMapData1 原文 "value divisions in the outer loop, the hue divisions in the middle loop, and the saturation divisions in the inner loop"）。每项 3 个 float：`hueShift`（度）、`satScale`、`valScale`。

### 4.4 `skipSat0` 特例（冻结）

SDK `dng_camera_profile.cpp::ReadHueSatMap(skipSat0)`：当 `Count == H*(S-1)*V*3` 时，文件里**省略了 sat=0 那一行**，必须由 `sat=1` 行合成：`valScale := 1.0`、`hueShift/satScale := sat=1 行的值`。另外 SDK `SetDeltaKnownWriteable` 保证 `sat=0` 的 `fValScale` 恒为 `1.0`（"Value scale for zero saturation entries must be 1.0"）。

⟹ 实现必须按 `Count` 判断是否跳过，**不能**只看 `H*S*V*3` 断言。

### 4.5 双表插值（表级）

SDK `dng_camera_profile.cpp::HueSatMapForWhite(white)`：只有 `Data1` → 恒用 Data1；两支都有 → 用 §3.3 的**同一个 `g`**（含 `reverseOrder` 处理：若 `T1 > T2` 则 `g = 1 - g`），再做 `dng_hue_sat_map::Interpolate(map1, map2, w1=g)`：**逐元素** `v = g·v1 + (1-g)·v2`（三个通道各自插值，不做 HSV 域插值）。两支维度不同 → `ThrowProgramError`（本仓：`unsupported`）。

### 4.6 逐像素应用数学（冻结公式）

来源：Adobe DNG SDK 1.4 `dng_reference.cpp::RefBaselineHueSatMap`（逐行核对）+ DNG 1.7 "Applying the Hue/Saturation/Value Mapping Table"。

输入是 **linear ProPhoto（D50）** 的 `(r,g,b)`（本仓解码帧就是；§4.8 已定案桥接为恒等）。

1. `(h,s,v) = DNG_RGBtoHSV(r,g,b)`，其中 `h ∈ [0,6)`（红 = 0）、`s,v ∈ [0,1]`（`dng_utils.h`）。
2. 尺度：`hScale = (H < 2) ? 0 : H/6`；`sScale = S-1`；`vScale = V-1`；
   `maxHueIndex0 = H-1`；`maxSatIndex0 = S-2`；`maxValIndex0 = V-2`。
3. `H` 轴：`hScaled = h·hScale`；`hIndex0 = floor(hScaled)`；`hFract1 = hScaled - hIndex0`；`hFract0 = 1-hFract1`；`hIndex1 = hIndex0+1`，若 `hIndex0 >= maxHueIndex0` 则 `hIndex0 = maxHueIndex0, hIndex1 = 0`（**色相环绕**）。
4. `S` 轴：`sScaled = s·sScale`；`sIndex0 = min(floor(sScaled), maxSatIndex0)`；`sFract1 = sScaled - sIndex0`；`sFract0 = 1-sFract1`（**上端钳位，不环绕**）。
5. `V` 轴（仅当 `V ≥ 2`）：若 `encoding == sRGB`，先把 `v` 过 sRGB 编码曲线得 `vEncoded`（`vEncoded = v` 否则）；`vScaled = vEncoded·vScale`；`vIndex0 = min(floor(vScaled), maxValIndex0)`；`vFract1 = vScaled - vIndex0`；`vFract0 = 1-vFract1`。
   - `V < 2` 时走 SDK 的 **"2.5D" 快路径**：只在 (hue, sat) 上做双线性，`v` 不参与索引。
   - **`decision`（与 SDK 的一处刻意不同）**：SDK 在 `V < 2` 且 `encoding == sRGB` 时，`v` 只经过**解码**曲线而没有先编码（`vEncoded = v` → 末尾 `decodeTable(v·valScale)`），等于对从未编码的值做了一次 gamma 解码，会整体压暗。本仓 **`V < 2` 时按线性处理**（忽略 encoding）：`v = Pin(v · valScale, 0, 1)`；`metadata.profile.encoding_ignored_for_2_5d = true` 如实上报。理由：DNG 1.7 的 sRGB 编码六步是写给 3D 表的；`V = 1` 时 V 轴不参与索引，非对称编解码只会引入色偏。实现时**不得**照抄 SDK 的不对称行为，也不得"顺手修复" `V ≥ 2` 的路径。
6. 取值：`V < 2` 时对 `(hueIndex0/1, satIndex0/1)` 四个表项做双线性；`V ≥ 2` 时对 8 个表项做三线性。
7. 结果：`hueShift *= 6/360`（度 → SDK 内部色相单位）；`h += hueShift`；`s = min(s·satScale, 1)`；
   - `V ≥ 2`：`vEncoded = Pin(vEncoded·valScale, 0, 1)`，`v = (encoding == sRGB) ? sRGB_decode(vEncoded) : vEncoded`（编码 → 索引 → 缩放 → 解码，四步都在编码域，与 DNG 1.7 六步一致）；
   - `V < 2`：`v = Pin(v·valScale, 0, 1)`（线性，见第 5 步的 `decision`）。
8. `(r,g,b) = DNG_HSVtoRGB(h,s,v)`。**注意**：SDK 只 Pin 了 `v`，`s` 只 `min` 到 1（下界未钳）；`h` 加上 shift 后不显式环绕——`DNG_HSVtoRGB` 内部按 `h/6` 取模。实现必须照抄这个"不钳"的细节，否则与参考实现不一致。

### 4.7 应用位置与顺序（冻结）

```
(解码已完成, 线性 ProPhoto **D50**)  →  [可选] 色相/饱和表(HueSatMap, 已按 g 插值)
                                →  [可选] LookTable
                                →  [可选] 后续既有 lens/opcode 步骤(§5.5)
                                →  上传引擎
```

- 位置依据：DNG 1.7 原文 "After the camera colors have been converted to XYZ (D50) values, the Hue/Saturation/Value mapping table, if any, is applied"；SDK 的 `dng_render.cpp` 在同一处先做 `ABCtoRGB`（camera→线性 ProPhoto）再调 `HueSatMap`，`LookTable` 在其后。
- 本仓**没有** DNG 的 `BaselineExposure` 步骤，因此「HueSatMap 在 BaselineExposure 之前、LookTable 在其后」这条相对顺序在我们这里退化为 **HueSatMap 先、LookTable 后**，中间无别的步骤。这属于 `decision`（因为我们的管线缺该阶段），必须写进错误/状态报告。
- 全部为 float32、逐像素、无邻域；可并行（按行）。总成本 O(像素 × 3 次查表)。

### 4.8 白点/基准：桥接 = **恒等**（round 4 定案，撤销 round 3 的 A）

- **帧域事实（R-1）**：LibRaw 的 `prophoto_rgb` 本身就含 D65→D50 白适应——

  ```
  prophoto_rgb ≈ M_50⁻¹ · B(D65→D50) · M_sRGB2XYZ
    M_50      = dng_space_ProPhoto 的 RGB→XYZ（ROMM/ProPhoto **D50**）
    B         = MapWhiteMatrix(D65, D50)（线性化 Bradford，绝对 XYZ）
    M_sRGB2XYZ= IEC 61966-2-1 sRGB RGB→XYZ（D65）
  ```
  9 元最大残差 **2.89e-05**、行和 **1.000000**（复核命令与逐元数字见 §15-Errata-4）。
  因此解码帧 `D = prophoto_rgb · rgb_cam · diag(wb) · C` 是**已按 D50 参考的 ProPhoto**——正好就是 DNG profile 表所定义的那个域（Adobe PCS 的 ProPhoto 就是 ROMM/D50）。
- **冻结**：§4.6 的 HueSatMap / LookTable **直接作用在解码帧上**，中间**不插任何 3×3 桥接**（桥接 = 恒等：`V_d50 = V`、`V = V_d50`）。`apply_camera_profile()` 不得再做 D65↔D50 变换；`profile_bridge_matrices()` 若保留，只允许返回单位阵（见 §15-Errata-4 的实现待改清单）。
- **撤销** round 3（t10）的 `A = M_50⁻¹ · B · diag(XYZ_D65) · M_libraw_norm` decision：它建立在"解码帧是 ProPhoto **D65**"这个**错误前提**上。帧真在 D50 时，`A` 会把白适应做**第二遍**——中性仍映回中性（所以三条灰轴不变量照样过），但所有偏离灰轴的色彩都被多推一格白适应。
  - 那三条不变量（`A·1=1`、`A⁻¹A=I`、中性 `s=0`）**只是必要条件，不是 `A` 正确的充分证据**：它们只钉灰轴。反过来说，`A` 错得再离谱，只要它是"保中性的白适应"，这三条都过。
  - 若将来接入一个真输出 ProPhoto-D65 的解码器，桥接才需要回来；那时同样要先证明帧域，再冻结矩阵——顺序不能反。
- **该测什么（替代判据）**：
  1. **帧域**：`M_50⁻¹ · B(D65→D50) · M_sRGB2XYZ` 与 LibRaw `prophoto_rgb` 的 9 元最大差 ≤ `3e-5`、行和 `1 ± 1e-5`（§9.1 `spk_host_dcp` 第 ⑥ 条）。
  2. **中性之外（关键）**：取一个饱和像素（例如 ProPhoto-D50 的 `(0.6, 0.2, 0.1)`），`apply_camera_profile()` 的结果必须等于"直接按 §4.6 在 ProPhoto-D50 上算同一张表"的参考值（≤`1e-6`）。任何多一次白适应的实现都会在这条上失败——这正是 round 3 三条不变量漏掉的那一格。
  3. **恒等 ⇒ 不改像素**：全零表结构性跳过；有表时中性像素保持 `s = 0`（由帧域 + §4.6 保证，不再依赖桥接）。
- 表是**全零**（`hueShift == 0 && satScale == 1 && valScale == 1` 全部项）时**结构性跳过**整个块，保证"开了但没数据"不引入浮点差异。
- `ProfileToneCurve` / `BaselineExposureOffset` / `DefaultBlackRender` 不实现（§4.2），必须在 `metadata.profile.ignored` 里逐项列出，面板给一行说明。

### 4.9 错误与退化（冻结行为）

| 情形 | 行为 | 宿主错误码/字段 |
| --- | --- | --- |
| `camera_profile.source='file'` 且路径不存在/不可读 | 失败 | `not_found` |
| 文件不是 TIFF（无 `II*\0`/`MM\0*`） | 失败 | `unsupported: camera profile is not a TIFF` |
| IFD0 无 `ProfileHueSatMapDims` 且无 `ProfileLookTableDims` | **成功但不施加**（合法 .dcp 可能只有矩阵/tone curve） | `metadata.profile = {applied:false, reason:"no hue/sat or look table"}`，像素不变 |
| 维度越界 / `Count != H*S*V*3`（且不满足 §4.4 的 `skipSat0`） | 失败 | `unsupported: ...` |
| 表内出现 NaN/Inf | 失败（Trap 2 的教训：不静默丢弃） | `unsupported: camera profile table contains NaN` |
| `encoding` 不是 0/1 | 跳过该表并在 `ignored` 里报告；不失败 | `applied:false` |
| `source='embedded'` 但输入不是 DNG（无 `DNGVersion`） | 失败 | `unsupported: decode.camera_profile=embedded requires a DNG` |
| `source='embedded'` 且 DNG 无 profile 标签 | 成功但不施加 | `applied:false, reason:"DNG has no profile tables"` |
| `ColorMatrix` 只有一支（无 CM2）且请求 `'dng-dual'` | 失败 | `unsupported`（§3.5） |
| 三光源 DNG（`CalibrationIlluminant3`，DNG 1.7） | 失败并说明 | `unsupported: three-calibration DNG is not supported` |

---

## 5. DNG Opcode 子集（④）

### 5.1 三个列表的阶段语义（DNG 1.7 原文）

| Tag | 名 | 规范原文（阶段） |
| --- | --- | --- |
| 51008 | `OpcodeList1` | "opcodes that should be applied to the raw image, **as read directly from the file**" |
| 51009 | `OpcodeList2` | "…just after it has been **mapped to linear reference values**" |
| 51022 | `OpcodeList3` | "…just after it has been **demosaiced**" |

本仓只有「解码后、上传前」这一个可插入点（没有独立的去马赛克前/线性化前像素缓冲）。因此：

- **冻结**：只消费 **`OpcodeList3`**（去马赛克之后 = 与我们的 float RGB 帧同阶段）。`OpcodeList1/2` 一律**不应用**，但在 `metadata.lens_opcodes` 里报告条数与名称，并给出 `reason: "OpcodeList1/2 apply before demosaic; not supported by this decode stage"`。
- 若某文件只在 `OpcodeList1/2` 里带几何/暗角 opcode（很常见），必须让用户看到"有但没用"，不能装作校正过。
- **`decision`**：规范对 `OpcodeList3` 的原话只到"去马赛克之后"，没有再细分颜色变换之前/之后。本仓固定取「颜色变换**之后**、上传引擎之前」这一侧，理由：① 我们唯一可插入的浮点 RGB 缓冲就在那里；② 本 WP 支持的两种 opcode（Warp/Vignette）的坐标与增益都在**传感器像素坐标**上定义，与所在颜色空间无关，因此阶段选择不影响数学，只影响"什么时候能算"。实现注释必须写明这一点，避免后人误以为可以挪到 demosaic 前。

### 5.2 opcode 编号表（冻结，来源 DNG 1.7 第 7 章 / `dng_opcodes.h` / ExifTool 对照）

| ID | 名称 | 本文档 |
| --- | --- | --- |
| 1 | `WarpRectilinear` | **支持**（§5.3） |
| 2 | `WarpFisheye` | 不支持（报告） |
| 3 | `FixVignetteRadial` | **支持**（§5.4） |
| 4 | `FixBadPixelsConstant` | 不支持（报告） |
| 5 | `FixBadPixelsList` | 不支持（报告） |
| 6 | `TrimBounds` | 不支持（报告） |
| 7 | `MapTable` | 不支持（报告） |
| 8 | `MapPolynomial` | 不支持（报告） |
| 9 | `GainMap` | 不支持（报告） |
| 10 | `DeltaPerRow` | 不支持（报告） |
| 11 | `DeltaPerColumn` | 不支持（报告） |
| 12 | `ScalePerRow` | 不支持（报告） |
| 13 | `ScalePerColumn` | 不支持（报告） |
| 14 | `WarpRectilinear2`（DNG 1.6） | 不支持（报告；`decision`：它的 8+ 项径向模型与轨道裁剪语义要另立契约，不在本 WP） |

### 5.3 `WarpRectilinear`（ID 1，DNG 1.3.0.0）

**Payload（SDK `dng_lens_correction.cpp` 逐字段核对）**

```
uint32 DataSize  = 4 + 48*N + 16
uint32 N         (planes, 1..kMaxColorPlanes)
per plane p in [0,N): real64 radial[4]  (K0,K1,K2,K3)
                      real64 tangential[2] (kt0,kt1)
real64 center_h, center_v   (归一化到 [0,1]，相对整幅边界)
```
`DataSize` 必须精确等于上式，否则 `ThrowBadFormat`（本仓：`unsupported: opcode 1 (WarpRectilinear) has a malformed payload`）。

**数学（源函数原文）**

```
x = 归一化半径（0..1）
Evaluate(x)      = x·(K0 + x²·(K1 + x²·(K2 + x²·K3)))
EvaluateRatio(r²)= K0 + r²·(K1 + r²·(K2 + r²·K3))
EvaluateTangential(kt0,kt1, dh,dv, r²) = ( v: kt0·(r² + 2·dvdv) + 2·kt1·dh·dv ,
                                          h: kt1·(r² + 2·dhdh) + 2·kt0·dh·dv )
```
其中 `(dh,dv)` 是**归一化**的像素差（`diff·1/fNormRadius`），`dhdh/dvdv` 是它的平方。

**坐标系与归一化半径（必须照抄，别自己定义）**

- 输出（目标）坐标 → 源（未校正）坐标：`dSrc = fCenter + fNormRadius · (diffNorm·ratio + tan·pixelAspectFix)`；纯径向时退化为 `dSrc = center + diff·ratio`。
- `fCenter` = 由 `center_h/v` 在**整幅传感器边界**上 `Lerp` 出来（`bounds.l + center_h·(bounds.r-bounds.l)`）。
- `fNormRadius` = 从中心到**正方形化后的边框**（`b' = t + round(pixelScaleV·H)`，`pixelScaleV = 1/PixelAspectRatio`）四角的最大距离；`rr = min(diffNorm.v² + diffNorm.h², 1)`。
- 采样核：双三次（`dng_resample_bicubic`）+ 越界钳位（`Pin`）。

⟹ 本仓冻结：**语义照 SDK**（输出坐标求源坐标、正方形化归一化、双三次重采样、钳位），但**实现位置**是我们自己的 float 重采样器（`engine/host/lens_correction.cpp:114-141` 已有 `displayed()` + `cubic()` + `sample()` 三件套，正是同一套坐标/插值语义）。允许复用该实现，但**必须**补齐 SDK 的 `pixelAspect` 归一化细节，并加 §9.1 的对照用例。

### 5.4 `FixVignetteRadial`（ID 3，DNG 1.3.0.0）

**Payload**
```
uint32 DataSize = 5*8 + 2*8 = 56
real64 k0,k1,k2,k3,k4
real64 center_h, center_v
```

**增益函数（SDK `dng_vignette_radial_function::Evaluate`，原文）**

```
x = r²  （r = 归一化到「中心 → 最远角」的欧氏距离，含 pixelAspect 修正）
gain(x) = 1 + k0·x + k1·x² + k2·x³ + k3·x⁴ + k4·x⁵
像素 = min(像素 · gain, 1.0)     // RefVignette32: s = Min_real32(s*scale, 1.0f)
```
- `k_i` 全 0 ⟹ 恒等（`IsNOP()`），结构性跳过。
- `maxRadius` 的算法（`Prepare()`）：`hypot( max(|cv-t|,|cv-b|)·pixelScaleV , max(|ch-l|,|ch-r|) )`；`fSrcOrigin/fSrcStep` 把像素坐标换算成 `[-1,1]` 的归一化半径；SDK 用 16-bit 输入/15-bit 输出的查找表，本仓**直接用 float 求值**（不复制它的量化，量化只会引入误差；但 `min(·,1)` 的钳位要保留）。
- **应用阶段冻结**：`FixVignetteRadial` 的增益必须在**畸变重采样之前**、且在**未校正的（源）坐标**上求值——与既有 Lensfun 路径的注释同一条理由（`lens_correction.cpp:167-170`："Vignetting belongs at the distorted sample position, before the geometric resampling"）。若同一列表里既有 Warp 又有 Vignette，顺序为 **先 Vignette（源坐标）后 Warp（重采样）**，与 DNG 的"opcode 顺序由列表顺序决定"相比是刻意固定的：两者都作用于同一像素时，先增益再几何才不会把增益中心搬走。`decision`，写进实现注释。

### 5.5 应用阶段与管线位置（冻结）

```
LibRaw unpack → demosaic → scale_colors(WB) → camera→output → [本 WP: matrix(re-mix) → .dcp → opcodes] → upload
```
- 全部在 `decode_linear_prophoto()` 内、`FloatImage` 上交引擎之前完成（`engine/host/image_io.cpp`）。
- 引擎侧（Vulkan/Slang）、导出编码器、打样路径**零改动**：它们只看到"一张 scene-linear ProPhoto float 图像"。
- Opcode 只在**全分辨率**路径执行；`half_size: true`（首帧快看）**不执行**几何/warp opcode（避免半分辨率下归一化半径不一致），并且必须报告 `metadata.lens_opcodes.deferred_full_size: true`；全分辨率 `redecode` 后自动生效。`decision`。
- 与 Lensfun 的关系见 §2.3-1（互斥）。

### 5.6 不支持的 opcode 的显式行为（冻结）

opcode 条目头（DNG 1.7 第 7 章）：`uint32 opcodeID; uint32 dngVersion(4×uint8); uint32 flags; uint32 dataSize;`

| 情形 | 行为 |
| --- | --- |
| 未知 ID 且 `flags & 1`（optional）**置位** | 跳过，记入 `metadata.lens_opcodes.skipped_optional`（含 ID） |
| 未知 ID 且 optional **未置位** | 整个解码失败：`unsupported: opcode <id> is required but not supported`（**绝不静默跳过**——这正是 Trap 16 要防的"看起来校正过"） |
| 已知但本文档不支持（§5.2 的"报告"项） | 同"未知 ID"规则（仍看 optional 位），并记入 `skipped_unsupported` |
| `dataSize` 与实际不符 | 失败：`unsupported: opcode <id> has a malformed payload` |
| `N > 3`（planes）或 center 超出 `[0,1]` | 失败（`IsValidForNegative`/`IsValid` 的等价判断） |
| 列表本身被截断/长度不符 | 失败：`unsupported: opcode list is truncated` |
| `OpcodeList1/2` 非空 | 不应用，报告条数与名称（§5.1） |

这几个字段（`present` / `applied` / `skipped_optional[]` / `skipped_unsupported[]` / `deferred_full_size` / `reason`）必须原样出现在 `probe` 与 `open` 的 `metadata.lens_opcodes` 里，面板与 Agent 都能读到。

---

## 6. 手动选镜与镜头面板（⑤ sidecar/wire 名称与独立开关）

### 6.1 现有自动匹配与失败原因

`lens_correction.cpp:41-53`：`model` 唯一匹配相机、`lens` 唯一匹配镜头（或分数严格高于次名），否则 `reason = "camera profile was not matched uniquely"` / `"lens profile was not matched uniquely"` / `"camera, lens or focal-length metadata is missing"`。

### 6.2 手动选镜（新增）

**wire**
```json
"lens_selection": {"camera": "ILCE-7M4", "lens": "FE 50mm f/2.5 G", "focal_mm": 50, "aperture": 2.5}
```
**sidecar**
```json
"lensSelection": {"camera": "ILCE-7M4", "lens": "FE 50mm f/2.5 G", "focalMm": 50, "aperture": 2.5}
```

语义冻结：

1. `lens` 必填；`camera` 缺省 = 用 EXIF `Model` 自动匹配（仍要求唯一）；`focalMm` 缺省 = EXIF `FocalLength`；`aperture` 缺省 = EXIF `FNumber`。
2. 手动项**优先于** EXIF/自动匹配；匹配仍走 `Database::find_cameras/find_lenses`（同一套 `lf_strcmp` 规则，不做模糊匹配）。
3. 匹配失败 → 与现在一样**显式不可用**：`metadata.lens_correction.reason` 给"手动指定的镜头不在数据库内"之类可翻译的 key，并且 `applied=false`、像素不变。
4. 手动选镜**只影响 `lensCorrection` 路径**（Lensfun DB），不影响 `lensOpcodes`。
5. `metadata.lens_correction` 增补 `selection: "auto" | "manual"` 与 `requested: {camera, lens, focal_mm, aperture}`，供面板回显与 Agent 自省。

### 6.3 独立开关（新增）

- `decode.lensEffects{distortion,tca,vignetting}` → 主机 `prepare()` 里按开关调 `enable_distortion()/enable_tca()/enable_vignetting()`。
- **缺省语义**：子字段缺失 ≡ `true`。理由：HEAD 的行为就是"profile 有就全开"（`lens_correction.cpp:66-81`），缺省 `true` 才能保证老 sidecar 逐字节不变。
- `lens_correction: true` 但 profile 在该焦段/光圈下**没有**某项标定 → 该项仍然 `false`（既有行为），开关只做"减法"不做"加法"。
- 三项全 `false` ⟹ 等价于 `lensCorrection: false`（像素不变），主机必须正常返回 `applied:false`、`available:true`，不要报错。

### 6.4 面板（冻结：字段、testId、状态自省）

| 控件 | `data-testid` | 绑定 |
| --- | --- | --- |
| 镜头校正总开关（既有） | `lens-correction` | `decode.lensCorrection` |
| 畸变 | `lens-effect-distortion` | `decode.lensEffects.distortion` |
| 色差 TCA | `lens-effect-tca` | `decode.lensEffects.tca` |
| 暗角 | `lens-effect-vignetting` | `decode.lensEffects.vignetting` |
| 手动镜头（PillMenu/输入） | `lens-manual-profile` | `decode.lensSelection.lens` |
| 手动相机 | `lens-manual-camera` | `decode.lensSelection.camera` |
| 内嵌 opcode 开关 | `lens-opcodes` | `decode.lensOpcodes` |
| 当前 profile 文案（既有 `lens-profile`） | `lens-profile` | 追加 `· 手动` 标记与 opcode 摘要 |

约束：
- 三个子开关在 `lensCorrection !== true` 时置灰并给 `reason`（沿用现有 `ToggleRow` 的 `disabled/reason` 模式，见 `NegativeTab.tsx:216`）。
- `lens-correction` 与 `lens-opcodes` 互斥置灰（§2.3-1）。
- 每次改动只改 `decode` 一笔撤销（沿用 `setDecode()`），**不**重渲染整棵右栏（高频热路径规则）。
- 状态自省：`window.__CLEARROLL_TEST__.getState()` 必须能读到 `decode.lensEffects/lensSelection/lensOpcodes`（AGENTS §1.3 第 1 条）。
- 文案：`assets/i18n/` 双侧 key（中/英），不得内联字符串。

---

## 7. 协议与文档同步清单（实现时必须同一次改动完成）

1. `desktop/HOST-PROTOCOL.md`：`open`/`redecode` 的 `decode` 表（§168 那一行的键列表）+ 新增一小节写清 §3/§4/§5 的语义与错误码；`probe`/`open` 的 `metadata` 增补 `lens_opcodes`、`profile`、`color_calibration`。
2. `desktop/src/shared/protocol.ts`：`FileMetadata` 增补同名字段（snake_case）。
3. `desktop/src/shared/sidecar.ts`：`DecodeSettings` 增补 §2.1 的 camelCase 字段 + `DECODE_DEFAULT` 不新增默认值（用 `undefined`）；`decodePhotoRecipe()` 解析时逐字段白名单校验（防止旧版本写坏）。
4. `desktop/src/shared/whiteBalance.ts::decodeWire()` 发出新键；`WireDecode` 接口同步。
5. `desktop/agent/schema.ts` + `native-contract.json`：`decode` 文档化字段（Agent 可写）。
6. `engine/host/session_handlers.cpp::decode_options()`：白名单 + 取值校验 + 错误文案。
7. `engine/host/CMakeLists.txt`：新增 CTest（模板见 `:142-152` 的 `spk_host_lens`）。
8. 版本号：**不动**（禁止改 6 处版本号）。

### 7.1 宿主回报的 `metadata` 形状（冻结，`probe` 与 `open` 同构）

```jsonc
// FileMetadata 新增三段；字段缺失（旧宿主）时客户端必须按"未启用"处理
"color_calibration": {
  "requested": "decoder" | "dng-dual",          // 回显请求值（缺省 "decoder"）
  "available": true,                             // 文件是否带两支可插值标定
  "illuminant1_k": 2856, "illuminant2_k": 6504,   // 0 = 未知/不可插值
  "weight_g": 0.4213,                            // 实际使用的 g
  "white_point": {"temperature_k": 4980.0, "tint": 3.5},
  "reason": "…"                                  // 不可用时的可翻译原因
},
"profile": {
  "requested": true, "applied": true,
  "source": "embedded" | "file",
  "name": "Adobe Standard", "copyright": "…", "calibration_signature": "com.adobe",
  "hue_sat_map": {"hue": 90, "sat": 30, "val": 1, "encoding": "linear", "interpolated": true},
  "look_table": {"hue": 32, "sat": 16, "val": 1, "encoding": "sRGB"},
  "encoding_ignored_for_2_5d": false,
  "ignored": ["ProfileToneCurve", "BaselineExposureOffset", "DefaultBlackRender"],
  "reason": "…"
},
"lens_opcodes": {
  "requested": "ignore" | "apply",
  "present": true,                                // 文件里有任一 OpcodeList
  "applied": true,
  "lists": {"1": 0, "2": 0, "3": 2},              // 每个列表的条目数
  "applied_ids": [3, 1],                          // 按执行顺序；先 Vignette(3) 后 Warp(1)，见 §5.4
  "skipped_optional": [5], "skipped_unsupported": [8],
  "deferred_full_size": false,
  "reason": "…"
}
```

`metadata.lens_correction`（既有结构）增补 `selection: "auto" | "manual"` 与 `requested: {camera,lens,focal_mm,aperture}`（§6.2）。

---

## 8. 数据盘点（⑥）

### 8.1 仓库内有什么 / 没有什么（本工作树实测）

| 检索 | 结果 |
| --- | --- |
| `*.ARW/*.DNG/*.CR3/*.NEF/*.RAF/*.ORF/*.CR2/*.rw2` 全仓 | **0 个文件** |
| `ΔE00` / CIE Lab 实现（可执行代码） | **无**：全仓没有 Lab 转换或 `ΔE00` 计算模块；`ΔE00` 只出现在 roadmap / f2.1-spec / refactor-audit 的文字里 |
| ColorChecker 24 色参考值 | **有（仅 sRGB 8-bit, D65）**：`engine/tests/parity_metal_vulkan.py:95-103` 的 `CHECKER`（X-Rite published values, D65-adapted），已经用于合成色卡输入图（`make_input()` 拼 6×4 块 + 灰阶楔 + 色相扫）。**没有** Lab/分光参考，也**没有**实拍 |
| 镜头数据库里的 A7 IV | **有**：`mil-sony.xml` 的 `<camera><maker>Sony</maker><model>ILCE-7M4</model><model lang="en">Alpha 7 IV</model><mount>Sony E</mount><cropfactor>1</cropfactor>` |
| A7 IV 常用镜头在库里的状态 | 以 roadmap 用的 `FE 50mm f/2.5 G` 为例：`<distortion model="ptlens" focal="50" a="0" b="0.00001" c="0"/>` + `<tca model="poly3" focal="50" vr="1.0000128" vb="1.0000018"/>`，**没有 vignetting 标定** |
| A7 IV 日光/暖光色卡样张 | **没有**（这就是缺口） |

### 8.2 两个必须写清楚的技术边界

1. **Sony ARW 不是 DNG，因此没有 `OpcodeList1/2/3`。** DNG 的 opcode 只存在于 DNG 容器里（`DNGVersion` 50706 + 相关标签）。所以「解析无反 RAW 内嵌畸变/暗角 Opcode」这条 roadmap 措辞，对 A7 IV 的 `.ARW` **字面不可达**：ARW 的镜头信息在 Sony MakerNote（`0x9050` 等）里，是厂商私有格式，不属于 DNG 规范，也不在本 WP 的契约内。可执行的两条路：① 用 Adobe DNG Converter 把 ARW 转成 DNG（并保留/写入 opcode，若转换器写了）；② 用原生 DNG 机型（Leica/Pentax/Ricoh/Apple ProRAW 等）的文件。**本 WP 只实现 DNG opcode，ARW 的私有镜头标签明确 out of scope**，并且在 `metadata.lens_opcodes.present=false` 时给出可翻译的原因（"this file is not a DNG; no embedded opcode lists"）。
2. **A7 IV 的 DNG（经 DNG Converter）能验到哪一层，取决于转换器写了什么**：DNG Converter 生成的 DNG 一般会把 `ColorMatrix1/2`（+ 常带 `ForwardMatrix1/2`）写进 IFD0，因此「双光源」这一项**不需要额外设备**就能在转换后的 DNG 上真机验证；是否同时写入 `ProfileHueSatMapData1/2` 取决于转换器版本/设置（Lightroom 导出的 DNG 见过带完整 profile 表的），拍 S-1/S-2 时请两个都留：ARW + 转换 DNG，交付时用 `exiftool -ColorMatrix2 -ProfileHueSatMapDims <file.dng>` 把结果贴出来，就知道该样本能覆盖哪一档。只有「原生 opcode」这一项必须靠 DNG 机型或写入了 opcode 的样本（S-3）。

### 8.3 需要维护者补拍的样张（逐条，含拍摄条件）

> 目的：把 §9 的代理验收升级成真机 `ΔE00` 收敛验收。全部**只存隔离目录**（`CLEARROLL_TEST_DATA_DIR`），绝不进仓库、不进图库（Trap 24/35）。

**S-1 日光色卡（必需）**
- 机身/镜头：Sony A7 IV（`ILCE-7M4`）+ 有 Lensfun 标定的 E 卡口镜头（建议 `FE 50mm f/2.5 G`，与 roadmap 现有 33 MP 样张同款）。
- 色卡：X-Rite ColorChecker Classic 24 色（或同等、带公开光谱/ Lab 参考的 24 色卡），卡面占画面 **≥ 60%**，四角留 5% 余量。
- 光源：正午前后 2 小时的自然日光直射或开阔阴影（记录：时间、地点、天气、色温估值）；色卡与传感器平面平行，无镜面反射、无遮挡阴影。
- 曝光：ISO 100、f/5.6、光圈优先 + 手动确认；**白卡块（第 19 块）不触顶**（任一通道 < 60000/65535），黑块 > 500；以 1/3 EV 步长拍 **5 张**（-2/3 … +2/3）。
- 相机设置：RAW（ARW，未压缩或无损压缩）、**机内镜头校正全关**、白平衡固定（Daylight 预设，不用 Auto）、DRO/创意风格关闭、电子前帘关（避免机械快门差异）。
- 另加 1 张「灰卡/白墙平场」：同镜头同光圈，均匀照明白墙或灰卡充满画面，用于暗角对照。
- 格式：`.ARW`；**另存一份** 同名 `.DNG`（Adobe DNG Converter，勾选 "Embed Original Raw File" 关闭、保留 profile），用于 §3/§4 的真机验证。

**S-2 暖光色卡（必需）**
- 同上机身/镜头/色卡，光源：标准 A 光源（2856 K）或高质量卤钨灯 + 稳定电源（记录灯型、色温、显色指数 CRI）；也可用 DNG 规范里的 "Standard Light A" 语义。
- 曝光与张数同 S-1；另外录一张「灯 + 白卡」用于确认色温。
- 必须有 `.DNG` 版本（双光源矩阵/`.dcp` 只在 DNG 上可验）。

**S-3 内嵌 opcode 的真实 DNG（可选，用于 opcode 真机验收）**
- 任一带 `OpcodeList3` 且含 `WarpRectilinear`(1) 和/或 `FixVignetteRadial`(3) 的 DNG（可用原生 DNG 机型拍，或用工具写入）；另附一份"关掉校正"的同场景对照（若机型可关）。
- 交付时用 `exiftool -OpcodeList3 -b file.dng | xxd | head` 附上 opcode 头十六进制，便于核对 ID/flags。

**S-4（可选，非必需）其它原生 DNG 机型**（Leica/Pentax/Ricoh/Apple ProRAW）任一张带 profile 表的照片，用于交叉验证 §4。

**命名与交付**：`<camera>_<lens>_<illuminant>_<iso>_<f>_<ev>.<ext>`（如 `ILCE-7M4_FE50F25G_daylight_iso100_f56_0.ARW`），附一个 `manifest.json` 记录上述参数与拍摄时间；放在隔离目录，**不要** commit。

### 8.4 代理验收（没有样张时用，见 §9.1）

| 代理 | 能证明 | **不能**证明 |
| --- | --- | --- |
| 合成 DNG（Python 写 IFD，扩展 `engine/tests/host_smoke.py:134-170` 的 `write_dng_without_preview` 加 `ColorMatrix2/CalibrationIlluminant2/ForwardMatrix1/2`） | 解析、插值权重、退化路径、错误码 | 真实相机的矩阵数值是否正确、真实 ΔE00 |
| 公开矩阵（Sony A7 IV 的 `ColorMatrix1/2` 从 DNG Converter 生成的文件或公开数据库取，**标 `estimated` 若来源非厂商**） | 数值量级、"日光/暖光两支是否真的不同"、中性不变式 | 缺样张时无法给 ΔE00 |
| 合成 `.dcp`（测试自己写 TIFF：`ProfileHueSatMapDims/Data`、`LookTable`） | 表格式、插值、sRGB 编码、跳过/报错 | Adobe 官方 profile 的真实观感 |
| 合成 opcode 夹具（`DataSize`/payload 由测试构造） | payload 布局、公式、钳位、optional 语义、错误退化 | 真实机型写出来的 opcode 是否合法 |
| 仓库既有 lens DB（`ILCE-7M4` + `FE 50mm f/2.5 G`） | 手动选镜、子开关、`unsupported` 退化 | 暗角（该镜头在库里无 vignetting 标定） |
| 仓库既有 24 色 sRGB 参考（`parity_metal_vulkan.py:95-103` 的 `CHECKER`） | 合成色卡图的管线一致性、`noFilm` 链路不变性、"开启后 24 个块朝参考方向移动"的方向性检查（用 sRGB→Lab 的近似参考） | 真机 `ΔE00`（缺 Lab/分光参考、缺实拍）、相机矩阵正确性 |

---

## 9. 验收分界（⑦）

### 9.1 自动验收（可复跑，必须全绿）

**A. 引擎/宿主（CTest + Python 夹具）**

| 用例 | 断言 |
| --- | --- |
| `spk_host_dng_calibration`（新，C++，模式照 `spk_host_lens` 的 owned fixture dir） | ① `g` 公式：`T=2856`→`g==1`（用 CM1 恒等）、`T=6504`→`g==0`、`T=5000` 与手算值差 `<1e-12`；`T1>T2` 交换后结果对称；`T1==T2` 与缺 CM2 都走退化且**报 unsupported/正确 fallback**；② `CM1==CM2` **且 `frame_white == 该支标定白`** 时 `\|G−I\|≤1e-12`（float64）/ `≤1e-6`（float32 编组）；白点不同时必须**明显不为**单位阵（round 4 限定，见 §3.6）；③ 单支白点 Pin 到 `[0.001,1]`；④ `MapWhiteMatrix(D,D)==I`、`MapWhiteMatrix(D50,D65)` 手算逐元素 ≤1e-12；⑤ 中性绿不变式 `[G·M_old·n]_g == [M_old·n]_g` ≤1e-12；⑥ `M_old` 取 `camera_to_output` 3×3 与取 `dng_prophoto(branch, 该支标定白)` 的差 ≤ `2e-4`（R-2 的 1.5e-4 构造差，round 4） |
| `spk_host_dcp`（新，C++；t3 已落地为 `spk_host_dng_opcodes` 的 profile 段） | ① 全零表→结构性跳过→`applied=false` 且输出与"无 profile"**逐字节**相同；② 已知单格表（如某格 `hueShift=+30`）与 §4.6 的 Python 参考实现（同公式独立实现）差 `<1e-6`；③ `sRGB` 编码路径与 `linear` 路径在"仅 v 编码"上的往返 `<1e-6`；④ `skipSat0` 的两种 `Count` 都能读出同一张表；⑤ NaN/越界/坏 TIFF 的错误码；⑥ **帧域（round 4 替代桥接不变量）**：`M_50⁻¹·B(D65→D50)·M_sRGB2XYZ` 与 LibRaw `prophoto_rgb` 的 9 元最大差 ≤ `3e-5`、行和 `1 ± 1e-5`；⑦ **中性之外的饱和色块**：`apply_camera_profile()` 对 `(0.6,0.2,0.1)` 等饱和像素必须等于"直接在 ProPhoto-D50 上按 §4.6 算表"的参考（≤`1e-6`）——这是能抓住"多一次白适应"的那一格 |
| `spk_host_lens_opcodes`（新，C++） | ① `WarpRectilinear`：`K0=1,其它=0, tan=0` → 恒等（逐像素 `<1e-6`）；`K0=1,K1=-0.05` 在归一化半径 0.5 处的采样位移 == 手算 `0.5·(1-0.05·0.25)`；② `FixVignetteRadial`：`k0=0.5` → 中心 `gain=1`、角 `gain=1.5`（`r²=1`）；`k_i` 全 0 → 跳过；③ optional 位语义（未知 ID：optional→跳过并记录，非 optional→整个解码失败）；④ `DataSize` 不匹配 → 失败且**不改像素** |
| `spk_host_lens`（既有，扩展） | 手动选镜：与自动匹配结果相同的请求 → **逐字节相同**；不存在的镜头 → `available=false` 且像素不变；三子开关全关 → 与 `lensCorrection=false` 逐字节相同；单关 TCA → 只在有 TCA 的图上变化 |
| `spk_host_inputs` / `spk_host_smoke` 系（既有） | 新键进入 `decode` 后仍走 `unsupported` 白名单：拼错的键必须报错（结构性守卫） |
| `host_dng_calibration.py`（新，Python，走真 host IPC） | 合成 DNG 端到端：两支矩阵不同时 `color_calibration='dng-dual'` 必须改像素、`'decoder'`/缺省必须**不改**；`metadata` 三段（`color_calibration`/`profile`/`lens_opcodes`）字段齐全且值正确 |
| `host_pv2.py` / `host_process_version.py`（既有） | PV1/PV2 在缺省下与 `HEAD` 的 digest 表**逐字节相同**（§2.2） |

**B. 桌面（`npm run check` + Vitest）**

- `sidecar.test.ts`：新字段的解析/回写/未知字段保留；缺省不写字段。
- `whiteBalance.test.ts`：`decodeWire()` 只在显式开启时发新键（缺省 wire 与今天**完全相同**）。
- `RightRail.lens.test.tsx`：三子开关 + 互斥置灰 + 手动选镜回显 + `data-testid`。
- `testBridge`/`schema.ts`：Agent 可写字段与 `native-contract.json` 一致。

**C. 逐字节一致性（PM 级，必做，一次性）**

```
# 两棵树各建一次（本仓实测 95/95，见 §10）
# 同一夹具、同一 decode 参数（默认）、PV1 与 PV2 各渲一次 → 记 SHA-256
# 要求：两组哈希 100% 相同
```

**门槛数值（`estimated`，需维护者在样张到位后确认）**：浮点对照 `1e-6`（与仓库 `FLOAT_TOLERANCE=3e-5` 同量级，取更严）；16-bit 输出对照 `≤2 码`（换算 `3.05e-5`）；逐字节项为 `0`。

### 9.2 人工验收（缺样张，必须单列在完成记录里）

| 项 | 判据 | 谁来判 |
| --- | --- | --- |
| S-1/S-2 色卡 `ΔE00` | 在同一渲染配方（`noFilm=true`、固定输出色域）下，从渲染图取 24 块中心 9×9 均值 → XYZ(D50) → Lab → 与参考 Lab 比 `ΔE00`。**相对判据**：开启 `dng-dual` 相对缺省的 median 与 P95 都要下降（`estimated` 目标：median ↓≥20%、P95 ↓≥20%）；**绝对判据**（`estimated`，待维护者确认）：日光 median ≤2.0 / P95 ≤4.0，暖光 median ≤2.5 / P95 ≤5.0 | 维护者（或维护者跑脚本） |
| 暖光/日光视觉一致性 | 对比图（缺省 vs 开启）给维护者目视：暖光下肤色/红衣不应发灰或偏品 | 维护者 |
| 真实 DNG opcode（S-3） | 几何对齐（直线不变弯）、暗角平场残差下降；与"机内关校正"对照 | 维护者 |
| 面板手感 | 三个子开关/手动选镜连续切换，无双次重解码卡顿、无撤销丢失 | 维护者 2 分钟烟雾 |

参考 Lab 数据来源：ColorChecker Classic 的公开分光/ Lab 参考（如 BabelColor 的平均值表，D50/2°）。**这份 Lab 数据目前不在仓库里**（仓库里只有 §8.1 列的 sRGB/D65 八位参考值，不含 Lab 与分光），实现时必须作为测试数据文件入库并标注来源与许可（CC BY-SA 或公开引用），否则 §9.2 无法自动算 `ΔE00`。

---

## 10. 构建 / CTest / npm 命令（本工作树实测）

工作树：`<checkout>`（分支 `feat/wp-3i-dcp-calibration`，`HEAD = c78c7b2`）。依赖复用 **`..\main\build\deps`**（不写入、不修改该目录）。

### 10.1 引擎 + 宿主 + 全量 CTest（一条命令，**实测通过**）

```powershell
Set-Location (git rev-parse --show-toplevel)
$d = '..\main\build\deps'
$extra = @("-DSPEKTRALAB_CODECS_DIR=$d/export-codecs", "-DSPEKTRALAB_NASM=$d/export-codecs/nasm-2.16.03/nasm.exe")
& .\engine\build-windows.ps1 -HostBuild -Desktop:$false -Jobs 8 `
  -VulkanIncludeDirectory "$d\Vulkan-Headers\include" `
  -GlslangExecutable "$d\glslang-16.7.0\bin\glslang.exe" `
  -LibRawSourceDirectory "$d\LibRaw-0.22.3" `
  -InputCodecPrefix "$d\input-codecs\install" `
  -LensPrefix "$d\lens-codecs\install" `
  -ExtraConfigureArguments $extra
```

- **证明什么**：MinGW + Vulkan 头/glslang + pinned LibRaw + 输入/镜头/导出编解码器在**本工作树**能完整配置 → 编译 → 注册并跑完全部 CTest；末尾打印 `100% tests passed out of N` 与 manifest 路径。
- **本次实测（2026-12-12）**：`100% tests passed out of 95`，`Total Test time (real) = 171.44 sec`，manifest `build\windows\toolchain.json`，退出码 `0`。
- `-Desktop:$false`：只建引擎 + `clearroll-host` + 测试二进制，不建 `engine/SpektraLab.exe`（避免额外的桌面目标依赖）。要建它就去掉该参数。
- 注意：`AGENTS.md` 要求"不能只看退出码"，必须核对通过总数。基线是 **95**（本树）；新增用例后数字只增不减，`ctest` 输出里的 `out of N` 就是判据。

### 10.2 只跑 CTest（构建已存在时）

```powershell
Set-Location (git rev-parse --show-toplevel)
ctest --test-dir build\windows --output-on-failure
ctest --test-dir build\windows -N          # 只列用例（本树实测：Total Tests: 95）
ctest --test-dir build\windows -R spk_host_lens -V   # 单个用例
```
- 证明什么：改完代码后的最小回归；`-R` 用于本 WP 新增用例的定点验证（`spk_host_dng_calibration|spk_host_dcp|spk_host_lens_opcodes`）。

### 10.3 桌面（npm）

```powershell
Set-Location (Join-Path (git rev-parse --show-toplevel) 'desktop')
npm ci --offline --no-audit --no-fund     # 本机 npm 缓存可用时；本树实测：added 296 packages
npm run check                             # typecheck + eslint + arch(--strict) + knip + vitest
```
- 证明什么：`npm run check` 是本仓对前端的唯一总门禁（`AGENTS.md` §7.3），新字段会同时被 `tsc` 与 `arch-check --strict` 覆盖。
- **本次实测（2026-12-12）**：`npm ci --offline` → `added 296 packages in 1m`；`npm run check` → `Test Files 154 passed | 1 skipped (155)`、`Tests 1016 passed | 2 skipped (1018)`、`Duration 7.25s`、退出码 `0`（`tsc`/`eslint`/`arch-check --strict`/`knip` 全部在链上通过才会走到 vitest）。
- **已知坑**：本机 `npm ci` 会把 `esbuild` 的 postinstall 拦在 `allowScripts` 之外（`npm warn install-scripts ... esbuild@0.28.2`），本次未影响 vitest；若某次因 esbuild 二进制缺失失败，先 `npm install-scripts approve esbuild`（或 `npm rebuild esbuild`）再跑——这不是代码问题。
- `desktop/node_modules/` 是 gitignored 的构建产物，本次已装好，后续在本树内跑前端门禁不必重装。
- Rust 侧（本 WP 不改 `src-tauri`，仍建议跑）：`cd desktop/src-tauri; cargo test --locked`。

### 10.4 维护者侧命令（交付时给维护者核对用）

```powershell
# 打开真实 RAW，开/关新能力对比（需要维护者样张）
# 本树实测：宿主确实落在 build\windows\engine\host\clearroll-host.exe
$env:CLEARROLL_HOST_DIR = Join-Path (git rev-parse --show-toplevel) 'build/windows/engine/host'
Set-Location (Join-Path (git rev-parse --show-toplevel) 'desktop'); npm run dev
```
- 证明什么：真机 Vulkan 下的实际效果与面板手感。**禁止**用 `CLEARROLL_MOCK_HOST=1` 宣称渲染正常（`AGENTS.md` §3.5）。

---

## 11. 出处对照表（每条公式一行）

| 内容 | 出处（本文件已核对的原文/字段） |
| --- | --- |
| 两支/三支标定要按用户白平衡插值 | DNG 1.7.0.0 §Camera Profiles："If two or three sets of color calibration tags are included, then the raw converter should interpolate between the calibrations based on the white balance selected by the user." |
| 光源 → 色温表 | Adobe DNG SDK 1.4 `dng_camera_profile.cpp::IlluminantToTemperature()` |
| 插值权重 `g`（倒数色温） | SDK 1.4 `dng_color_spec.cpp::FindXYZtoCamera()` |
| 矩阵/ForwardMatrix/Calibration 插值 | 同上（`colorMatrix`/`*forwardMatrix`/`*cameraCalibration` 三组） |
| 相机白点、`PCStoCamera` 归一化、`ForwardMatrix` 分支 | SDK 1.4 `dng_color_spec.cpp::SetWhiteXY()` |
| `NeutralToXY` 迭代（30 轮 / 1e-7 / 平均） | SDK 1.4 `dng_color_spec.cpp::NeutralToXY()` |
| 线性化 Bradford 白适应 `MapWhiteMatrix`（含 0.1–10 限制） | SDK 1.4 `dng_color_spec.cpp::MapWhiteMatrix()` |
| `NormalizeForwardMatrix` / `NormalizeColorMatrix` | SDK 1.4 `dng_camera_profile.cpp` |
| HueSatMap 表级插值（同一 `g`）与 `reverseOrder` | SDK 1.4 `dng_camera_profile.cpp::HueSatMapForWhite()` |
| 表存储顺序 / `skipSat0` / `sat=0` 的 `valScale=1` | SDK 1.4 `dng_hue_sat_map.cpp::SetDivisions/SetDeltaKnownWriteable`、`dng_camera_profile.cpp::ReadHueSatMap`、DNG 1.7 §ProfileHueSatMapData1 |
| HueSatMap 逐像素数学（HSV、divisions、wrap/clamp、2.5D、sRGB 编码） | SDK 1.4 `dng_reference.cpp::RefBaselineHueSatMap()` + DNG 1.7 §"Applying the Hue/Saturation/Value Mapping Table"（"After the camera colors have been converted to XYZ (D50) values…"）与 §sRGB encoding 六步 |
| profile 标签号与语义 | SDK 1.4 `dng_tag_codes.h`（50936/50932/50778/50779/50721/50722/50937/50938/50939/51107/50981/50982/51108/50940/51109/51110/50941/50942/50708） |
| `.dcp` = TIFF IFD 里的 profile 标签 | DNG 1.7 §Camera Profiles（"camera profile IFD"）+ 上述 tag usage "IFD 0 or Camera Profile IFD" |
| `OpcodeList1/2/3` 阶段 | DNG 1.7 tag 51008/51009/51022 的 Description 原文（"as read directly from the file" / "just after it has been mapped to linear reference values" / "just after it has been demosaiced"） |
| opcode ID 表（1..14） | DNG 1.7 第 7 章；SDK 1.4 `dng_opcodes.h` 枚举；ExifTool `EXIF.html` 的 OpcodeList 解码表（三方一致） |
| `WarpRectilinear` payload/数学/归一化 | SDK 1.4 `dng_lens_correction.cpp`（`ParamBytes`、`Evaluate`、`EvaluateRatio`、`EvaluateTangential`、`dng_filter_warp::GetSrcPixelPosition`、`fNormRadius`） |
| `FixVignetteRadial` payload/增益/归一化半径 | SDK 1.4 `dng_lens_correction.cpp`（`ParamBytes`、`dng_vignette_radial_function::Evaluate`、`Prepare`）+ `dng_reference.cpp::RefVignette32`（乘 + `min(·,1)`） |
| 单矩阵近似的现状声明 | 本仓 `engine/host/white_balance.hpp:9-15`（自述"不是 DNG SDK 的两光源插值"） |
| LibRaw 的 DNG 字段 | LibRaw 0.22.3 `libraw_types.h`（`libraw_dng_color_t`、`dng_color[2]`、`rawopcodes[3]`）、`libraw_const.h`（`LIBRAW_DNGFM_*`）、`metadata/identify.cpp:1360-1425`（挑 D65 单支）、`metadata/tiff.cpp:1704-1725`（填 opcode 原始字节） |
| 解码帧已在 D50 参考 ProPhoto（R-1 的仲裁证据） | `prophoto_rgb ≈ M_50⁻¹ · MapWhiteMatrix(D65→D50) · M_sRGB2XYZ`：LibRaw `colorconst.cpp:38-39`（`prophoto_rgb`）、`dng_space_ProPhoto`（`M_50`）、SDK `MapWhiteMatrix`、IEC 61966-2-1（`M_sRGB2XYZ`）；本仓 `raw_decoder.cpp:861-866`（同一矩阵）；逐元数字与复核命令见 §15-Errata-4 |
| LibRaw 源码里的 "ProPhoto D65" 字样 | `postprocessing_utils_dcrdefs.cpp:31` —— 是"由 D65 输入适应到 D50 输出"的命名，**不是**帧域白点（§4.8 已更正） |
| 既有 lens DB / 匹配 / 开关语义 | 本仓 `engine/host/lens_db.hpp`、`lens_correction.cpp`；Lensfun 端口说明见 `lens_db.hpp:1-12` |
| 解码键白名单（未知键 = unsupported） | 本仓 `engine/host/session_handlers.cpp:210-212`、`desktop/HOST-PROTOCOL.md:168` |

**标注约定**：`decision` = 本仓自己拍板（DNG SDK 无对应定义，需在实现注释里写 why）；`estimated` = 估算/待维护者确认（阈值、公开矩阵来源非厂商时）；其余均为上表出处直引。

---

## 12. 本期不做（明确 out of scope）

1. `WarpFisheye`(2)、`WarpRectilinear2`(14) 与所有"报告"类 opcode（§5.2）。
2. `OpcodeList1/2` 的应用（本仓没有去马赛克前/线性化前的像素缓冲）。
3. `.dcp` 的 `ProfileToneCurve` / `BaselineExposureOffset` / `DefaultBlackRender`（§4.2）。
4. 三光源（DNG 1.7 `CalibrationIlluminant3`）与 `ProfileHueSatMapData3`。
5. Sony ARW 私有 MakerNote 的镜头校正标签（§8.2-1）。
6. 引擎/Slang 侧任何改动；PV1/PV2 的成像算法不动。
7. 改 `processVersion`：本 WP 的开关都在 decode 层，不需要新 PV；缺省行为不变，因此**不新增** `processVersion: 3`（若维护者要求把这套写进配方版本，另立 WP）。
8. 版本号、roadmap 台账、`RELEASES.md`。

---

## 13. 实施顺序建议（每个 PR 一个契约面）

1. **PR-1（数据层）**：`RawMetadata` 增补 DNG 双矩阵/illuminant/forward/opcode 原始字节；`RawMetadata` 单测（内存构造，不需要样张）。
2. **PR-2（数学）**：`§3` 的 `g`、矩阵插值、`MapWhiteMatrix`、`NeutralToXY`、`G` 合成 + `spk_host_dng_calibration`。
3. **PR-3（decode 选项 + WB 接线）**：`decode_options()` 白名单、`multipliers_for_*` 走插值矩阵、`metadata` 报告、`host_dng_calibration.py`。
4. **PR-4（`.dcp`）**：IFD0 profile 读取 + HueSatMap/LookTable + 错误退化 + `spk_host_dcp`。
5. **PR-5（opcode）**：`OpcodeList3` 解析 + `WarpRectilinear`/`FixVignetteRadial` + `spk_host_lens_opcodes`。
6. **PR-6（面板/协议）**：`sidecar`/`wire`/`protocol.ts`/`HOST-PROTOCOL.md`/面板/testId/Agent schema + Vitest。
7. **PR-7（验收）**：PV1/PV2 逐字节 A/B 报告 + 维护者样张的 ΔE00 脚本与（若样张到位）人工验收。

每个 PR 的净改动按 `AGENTS.md` §7.2 控制在 500–800 行内；先红后绿（先用例失败，再实现）。

---

## 14. 完成记录与未完成项（本轮）

- **已完成**：本契约文档（唯一改动，`git status` 只多这一份未跟踪文件）。契约 ①–⑦ 全部冻结；公式逐条给出处；`decision` / `estimated` 分别标注；数据盘点实测（无样张、无 Lab/ΔE00 实现、24 色只有 sRGB/D65 八位参考、A7 IV 在镜头库但 `FE 50mm f/2.5 G` 缺暗角标定、ARW 无 DNG opcode）；构建/CTest/npm 命令在本工作树实测：**CTest 95/95**（171.44 s）、**前端 1016 passed / 2 skipped**（`npm run check` 退出码 0）。产物：`build/windows/engine/host/clearroll-host.exe`、`build/windows/toolchain.json`、`desktop/node_modules/`（均 gitignored，未改产品代码）。
- **未完成（受缺样张阻塞，必须单列）**：
  1. S-1/S-2 色卡实拍的 `ΔE00` 真机收敛（§9.2）——需维护者按 §8.3 补拍。
  2. 真实带 `OpcodeList3` 的 DNG 验证（§9.2 第 3 行）——需 S-3。
  3. `ΔE00` 参考 Lab 数据入库（含来源/许可）。
  4. 本轮**没有**实现代码：按任务范围只冻契约。

> **round 2/3/4 勘误**：`s` 方向（round 2，Errata-1）、`M_old` 的取法（round 2 起，**round 4 重新定案**，Errata-2/4）、§4.8 桥接（round 3 的 A → **round 4 撤销，改为恒等**，Errata-3/4）。§14 以上四行仍是 round 1 的完成记录，不改写。

---

## 15. Errata（round 2–4，契约勘误）

> 触发：① engine 侧 PR-1/PR-2 落地（t2）时，按 §3.6 round-1 的字面实现**过不了它自己的不变量**（Errata-1/2）；② host 侧 `.dcp` 链路落地（t3）时，按 §4.8 round-1/2 的字面桥接会让中性偏色、`sat=0` 不再为 0（Errata-3）；③ reviewer t6 的 R-1/R-2 裁决（Captain 与 reviewer 各自独立复算）推翻了 round 2/3 的两个前提：**解码帧其实已在 D50 参考 ProPhoto**、**`M_old` 必须是产生像素的实际矩阵且不能用 frame white**（Errata-4，撤销 round 3 的 A）。所有修正都已就地写进 §3.6 / §4.8 正文，本节记录来源、实测与"不影响默认路径"的证明口径。

### Errata-1：标量 `s` 的方向（原式自引用）

> **round 4 备注**：本节的 `s` 方向仍然有效；但文中出现的 `kProphotoD65` 应按 §3.6/Errata-4 读作 `Q = ProPhotoD50fromXYZ`（LibRaw 的 `prophoto_rgb` 是 sRGB→ProPhoto-D50，不是 XYZ→ProPhoto）。

- **round 1（错）**：`s = [M_new·n]_g / [M_old·n]_g`，`M_new = s · kProphotoD65 · PCSfromCamera`。
- **round 2（冻结）**：`s = [M_old·n]_g / [M_unnorm·n]_g`，`M_unnorm = kProphotoD65 · PCSfromCamera · diag(camera_white)`（不含 `s`），`M_new = s·M_unnorm`；`n = (1,1,1)`。
- **为什么原式必错**：`M_new` 含 `s`，原式右端随 `s` 变——`s = s·u/o`（`u=[M_unnorm·n]_g`、`o=[M_old·n]_g`）只有 `s=0` 或 `u=o` 两个退化解；当赋值用会再乘一次 `u/o`，中性电平落到 `s·u²/o`。无论哪种读法，"中性 G 与 HEAD 一致"都不成立。
- **推导**：要求 `[G·M_old·n]_g = [M_old·n]_g`，而 `G·M_old = M_new = s·M_unnorm`，故 `s·u = o` → `s = o/u`。
- **落地与验收**：`engine/src/io/dng_color_calibration.cpp::prophoto_gain()` 先按 `scale = m_old_neutral[1] / m_new_neutral[1]` 求 `s`，再 `G = (s·M_unnorm)·M_old⁻¹`；`engine/tests/gpu_dual_illuminant.cpp::test_prophoto_gain()` 断言 `|G − I| ≤ 1e-12`（`CM1==CM2`）与中性绿 `≤1e-12`，float32 编组 `≤1e-6`。
- **对应的设计口径变更**：§3.6 的 `M_new` 行、`s` 行、不变量行都已改写；§9.1 的自动验收第 ② 行同步改成 `≤1e-12`（float64）/ `≤1e-6`（float32）。

### Errata-2：`M_old` 的取法（round 2 定案，**round 4 重新定案**——见 Errata-4）

> **round 4 说明**：本节 round 2 的结论"`M_old` 必须用与 `M_unnorm` 同一构造、不能直接拿 `camera_to_output`"以及归因"LibRaw 归一化 vs SDK PCS 归一化差 `diag(0.38,1.00,0.72)`"**已被 R-2 推翻**：真正的差别是**白点选择**（`frame_white` vs 该支的标定白），在同一个白点上两种构造只差 ~1.5e-4。以 §3.6 正文与 Errata-4 为准；本节保留 round 2 的原始推理作为历史记录。

- **round 1（错）**：§3.6 写 `M_old = camera_to_output[:,0:3]`（LibRaw 归一化），同时把 `M_new` 建在 SDK 的 PCS 归一化上，然后声称 `CM1==CM2 ⇒ G=I`。
- **round 2（冻结 `decision`）**：`M_old` 必须用**与 `M_unnorm` 同一个构造**算：`M_old = dng_prophoto_from_camera(LibRaw 实际选中的那一支标定, white)`。函数定义（`engine/src/io/dng_color_calibration.hpp:198-214`、`.cpp:555-574`）：

  ```
  dng_prophoto_from_camera(cal, white) = row_normalize_green( Q · CameraToPCS(white) · diag(camera_white) )
  Q                                    = ROMM ProPhoto RGB ← XYZ(D50)   // 与 LibRaw prophoto_rgb 同一组原语
  row_normalize_green(M)               = M · (1 / (M[1][0]+M[1][1]+M[1][2]))   // 使 [M·(1,1,1)]_g = 1
  ```
- **与 SDK `SetWhiteXY()` 的对应关系**：`CameraToPCS(white)` 就是 SDK 的输出（无 ForwardMatrix 时 `Invert(normalize1(CM·MapWhiteMatrix(D50,white)))`，有 FM 时走 §3.6.1 的 `FM·Invert(diag(refCameraWhite))·Invert(AnalogBalance·Cal)`，两条分支 engine 都实现了）；`camera_white` 就是 SDK 的 `fCameraWhite`（`normalizeMax1` 后再逐通道 `Pin(0.001, ·, 1)`）。差别只在最后两步：`diag(camera_white)` 与 `row_normalize_green`——它们把"DNG 的白平衡相机域（中性带相机白色度）"接到"本仓 LibRaw 相机域（中性 = (1,1,1)）"上，是这份契约里唯一不属于 SDK 的环节，因此逐条写在这里而不是散在实现注释里。
- **实测差距（来源）**：A7 IV 的 DNG 色彩矩阵，`LibRaw` 归一化与 SDK PCS 归一化在 ProPhoto 三通道上相差约 `diag(0.38, 1.00, 0.72)`。原因是 LibRaw 按 D65 相机响应行归一化 `rgb_cam`，而 SDK 按 `1/max(PCStoCamera·PCStoXYZ)` 归一化。直接混用时 `G` 会带固定色偏，`|G−I| ≤ 1e-12` 永远不成立（`engine/src/io/dng_color_calibration.hpp:224-249` 记录了同一条结论，t2 报告也把它列为契约偏差 ②）。
- **落地与验收**：`engine/tests/gpu_dual_illuminant.cpp::test_prophoto_gain()` 用 `dng_prophoto_from_camera()` 构造 `M_old` 才拿到 `1e-12` 的恒等；同一测试还断言 `CameraToPCS · camera_white == PCStoXYZ`（`≤1e-12`，无 FM 与 FM 两条分支各一次），即归一化桥接的正确性本身也被钉住。

### 不影响默认路径（round 2 两处勘误的证明口径；round 3/4 另见各自小节）

1. **结构性**：这两处只改 `colorCalibration='dng-dual'` 分支的内部数学；`'decoder'`/字段缺失时 `prophoto_gain()`、`dng_prophoto_from_camera()`、`colorSpec` 一次都不被调用（§2.1、§2.2 第 3 条）。改的是"开启后算得对不对"，不是"缺省走不走"。
2. **像素 A/B**：t2 已用合成单光源/双光源 DNG 做默认解码 A/B——HEAD 编译单元与本树的 `sha256` 全等 `683b5853…`，双光源样本仅多出 `dng_has_dual_calibration=1` 这一条元数据（t2 完成记录）。`color_calibration` 开启后的像素 A/B 由 t3 接线、t5 复验（本轮不在本文件范围内）。
3. **CTest 数字**：本树 `ctest` 从 HEAD 基线 **95** 变为 **98**（新增 3 项，其中 `spk_dual_illuminant` 由 t2 引入、`spk_host_dng_opcodes` 由宿主侧引入；勘误后 `ctest -N` 实测 `Total Tests: 98`），既有 95 项零回归；`spk_dual_illuminant` 只断言纯 setup 数学，不渲染像素（t2 完成记录）。
4. **不变量的意义**：Errata-1/2 修好后，`CM1==CM2` 时 `G` 严格为单位阵——这正好是"开了但文件里没有双光源信息 ⇒ 不许动像素"的可执行证明，也是 §2.2「不得静默改变」在 opt-in 分支内的同构要求。

### Errata-3：§4.8 桥接缺 `diag(XYZ_D65)`（round 3）——**已被 Errata-4 撤销**

> **round 4 裁决**：本节整条 `A` decision **撤销**。它解决的是"在 ProPhoto-D65 帧上怎么算白适应"，但 R-1 证明解码帧**本来就在 D50 参考 ProPhoto**（§4.8 / Errata-4），因此 §4.8 现在的定案是**桥接 = 恒等**；`A`、`A⁻¹` 与三条灰轴不变量都不再是契约的一部分，`profile_bridge_matrices()` 只允许返回单位阵。下面保留 round 3 的原始记录（含数字），供复核"为什么当时会被骗过"。

- **round 1/2（错）**：§4.8 写 `A = ProPhotoD50fromXYZ ∘ MapWhiteMatrix(D65, D50) ∘ XYZfromProPhotoD65`，把 `XYZfromProPhotoD65` 当成"LibRaw 矩阵的逆/直接用"就漏掉了白点归一化这一步。
- **round 3（冻结，已就地写入 §4.8）**：`A = M_50⁻¹ · MapWhiteMatrix(D65→D50) · diag(XYZ_D65) · M_libraw_norm`，其中 `M_libraw_norm` 是 LibRaw `prophoto_rgb` **按行和归一化**后的矩阵（中性→(1,1,1)），`XYZ_D65 = (0.95047, 1, 1.08883)`。
- **来源（host t3 实测）**：`engine/host/camera_profile.cpp:563-647::build_bridge()` 落地的就是上式；测试缝 `profile_bridge_matrices()`（`camera_profile.hpp:65-66`、`.cpp:758-761`）；用例 `engine/tests/host_dng_opcodes.cpp:884-903` 断言"行和 = 1（`1e-6`）"与"`to_d65 · to_d50 = I`（`1e-9`）"，同文件的 HueSatMap 分析用例（`:616-645`）也是"过同一对桥接矩阵"比较的。
- **实测数字（本文件用 §4.8 的常数独立复算，与 t3 实现一致）**：`w2/w1 = (1.058269, 0.980786, 0.751372)`（未触 `Pin(0.1,·,10)`）；`B·1 = (1.020571, 1.002978, 0.757941)`；字面式 `A_lit·1 = (1.07852, 0.97242, 0.91848)`，中性 `s = 0.1484`、`h ≈ 20°`（暖橙）；归一化式 `A·1 = (1.000000, 1.000000, 1.000000)`（偏差 `2.2e-16`）、`A⁻¹A − I` 最大元 `1.1e-16`、中性 `s = 0`。**7.9% 的行和偏差**就是"字面式看着像白适应、实际把灰染成暖橙"的来源。
- **为什么必须写进契约而不是留给实现**：这条桥接是 `.dcp` 整条链路的**公共前置**（HueSatMap 与 LookTable 都在 D50 域里查表），一旦偏了，`sat=0` 的中性行永远不被选中，任何 ΔE00/灰轴验收都会先被这个固定色偏吃掉；而它又完全可以被"看起来合理"的矩阵连乘骗过（`A` 不是单位阵也照样跑）。
- **不影响默认路径**：`bridge()` 是**首次使用时才构造的静态常量**（`camera_profile.cpp:649-652`），只有 `apply_camera_profile()` 被调用（即 `decode.cameraProfile` 显式给值）才会碰到它；`'decoder'`/字段缺失时整条 profile 块不执行，§2.2 的默认解码 A/B（`sha256` 全等 `683b5853…`）与 `ctest` 95→98 零回归不受影响。桥接本身是**数据无关的固定 3×3**，所以即使某天常量写错，最坏情形也只是一个固定色偏，不会随机化——这正是它必须被三条不变量钉住的原因。

### Errata-4：帧域 = D50 参考 ProPhoto（桥接恒等）+ `M_old` = 实际像素矩阵（round 4，t19）

- **触发**：reviewer t6 的 R-1/R-2；裁决依据是 **Captain 的数值复算 + reviewer t6 的独立复算**，本条把两条裁决写回契约。round 2/3 的两个前提（"帧是 ProPhoto D65"、"`M_old` 应与 `M_new` 同构造"）都**撤销**。

#### R-1 帧域：解码帧已在 D50 参考 ProPhoto ⇒ 桥接 = 恒等

```
prophoto_rgb ≈ M_50⁻¹ · B(D65→D50) · M_sRGB2XYZ
  M_50       = dng_space_ProPhoto 的 RGB→XYZ（ROMM/ProPhoto D50）
  B          = MapWhiteMatrix(D65, D50)（线性化 Bradford）
  M_sRGB2XYZ = IEC 61966-2-1 sRGB RGB→XYZ（D65，7 位有效数字）
```

- **实测**：9 元最大残差 **2.887e-05**（≈2.89e-05），两侧行和 **1.000000**（LibRaw 侧 0.999997/1.000002/0.999999）。
- **可复现命令**（无第三方依赖，Windows/Linux 均可；把下面存成 `frame_domain.py` 后 `py -3 frame_domain.py`）：

  ```python
  def mul(a,b): return [[sum(a[i][k]*b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
  def inv(m):
      d=(m[0][0]*(m[1][1]*m[2][2]-m[1][2]*m[2][1])-m[0][1]*(m[1][0]*m[2][2]-m[1][2]*m[2][0])
         +m[0][2]*(m[1][0]*m[2][1]-m[1][1]*m[2][0]))
      return [[(m[(j+1)%3][(i+1)%3]*m[(j+2)%3][(i+2)%3]-m[(j+1)%3][(i+2)%3]*m[(j+2)%3][(i+1)%3])/d
               for j in range(3)] for i in range(3)]
  def mv(a,v): return [sum(a[i][k]*v[k] for k in range(3)) for i in range(3)]
  pp50=[[0.7976749,0.1351917,0.0313534],[0.2880402,0.7118741,0.0000857],[0.0,0.0,0.8252100]]
  Mb=[[0.8951,0.2664,-0.1614],[-0.7502,1.7135,0.0367],[0.0389,-0.0685,1.0296]]
  D65=[0.95047,1.0,1.08883]; D50=[0.96422,1.0,0.82521]
  w1=mv(Mb,D65); w2=mv(Mb,D50)
  dig=[[min(max(w2[i]/w1[i],0.1),10.0) if i==j else 0 for j in range(3)] for i in range(3)]
  B=mul(mul(inv(Mb),dig),Mb)
  S=[[0.4124564,0.3575761,0.1804375],[0.2126729,0.7151522,0.0721750],[0.0193339,0.1191920,0.9503041]]
  libraw=[[0.529317,0.330092,0.140588],[0.098368,0.873465,0.028169],[0.016879,0.117663,0.865457]]
  M=mul(mul(inv(pp50),B),S)
  print("M =", [[round(v,6) for v in r] for r in M])
  print("max |M - prophoto_rgb| =", max(abs(M[i][j]-libraw[i][j]) for i in range(3) for j in range(3)))
  print("row sums M =", [sum(r) for r in M], " libraw =", [sum(r) for r in libraw])
  ```

  预期输出：`max |M - prophoto_rgb| ≈ 2.887e-05`、行和 ≈ 1.000000（用 6 位 `sRGB` 表会得到 8.29e-05，用 4 位 IEC 表 1.66e-04——**残差量级取决于 sRGB 表的位数**，结论不变：`prophoto_rgb` 已含白适应）。
- **结论**：解码帧 `D = prophoto_rgb · rgb_cam · diag(wb) · C` **已经在 D50 参考 ProPhoto**（= DNG PCS 的 ProPhoto）。§4.8 因此定为 **桥接 = 恒等**（t10 的 `A` 与 `A⁻¹` 全部删除）。
- **为什么 t10 的三条不变量没发现**：`A` 是"保中性的白适应"，作用在已 D50 的帧上等于**多做一次白适应**——中性仍然不动，故 `A·1=1`、`A⁻¹A=I`、中性 `s=0` 全都过。用饱和色块才看得见（同一条 `A`）：

  | 输入（ProPhoto-D50） | `A·v` | 单通道最大偏移 | 饱和度 | 色相偏移 |
  | --- | --- | --- | --- | --- |
  | `(0.6, 0.2, 0.1)` | `(0.4643, 0.1538, 0.1194)` | **0.1357** | 0.8333 → 0.7429 | **−6.02°** |
  | `(0.2, 0.5, 0.15)` | `(0.2654, 0.5400, 0.1959)` | 0.0654 | 0.7000 → 0.6373 | −3.56° |
  | `(0.1, 0.2, 0.6)` | `(0.1660, 0.2069, 0.5419)` | 0.0660 | 0.8333 → 0.6937 | +5.48° |

  所以"三条灰轴不变量"只能算**回归护栏**，不能当 `A` 正确的证据；替代判据见 §4.8「该测什么」与 §9.1 `spk_host_dcp` ⑥⑦。

#### R-2 `M_old` = 产生像素的实际矩阵

- **冻结**：`M_old` 取 `RawMetadata::camera_to_output` 的 3×3（LibRaw 真正用过的矩阵），或等价地 `dng_prophoto(branch, **该支的标定白**)`；**不得**用 `frame_white`（帧白点只属于 `M_new` 那一侧）。
- **不变量改写**：`CM1 == CM2` **且** `frame_white == 该支标定白` 时 `G = I`；白点不同时 `G` **本来就该**偏离单位阵（那正是双光源要做的白点修正）。round 2 的"`CM1==CM2 ⇒ G=I` 无条件成立"作废。
- **归因改写**：round 2 把 `diag(0.38, 1.00, 0.72)` 归因为"LibRaw 归一化 vs SDK PCS 归一化"是**误诊**。真正的差别是**白点选择**：在同一个白点（例如 D65）上，`camera_to_output` 与 `dng_prophoto(branch, D65)` 只差约 **1.5e-4**（Captain / reviewer t6 各自复算），即构造与舍入差。§3.6「白点 decision」与 §9.1 ⑥ 已按此改写。
- **实现待改（不在本任务范围，交 t17/t20）**：
  1. `engine/host/camera_profile.cpp:563-647::build_bridge()` 与 `apply_camera_profile()`：去掉 3×3 变换，`profile_bridge_matrices()` 返回单位阵（或删除该测试缝）；
  2. `engine/tests/host_dng_opcodes.cpp:884-903`：三条桥接不变量 → 换成"帧域恒等式 ≤3e-5"+"饱和色块 vs §4.6 直接参考 ≤1e-6"；
  3. `engine/src/io/dng_color_calibration.hpp:239-243`：`diag(0.38, 1.00, 0.72)` 的"归一化"归因按本条改为"白点选择"；
  4. `engine/host/color_calibration.cpp:79,198`：`frame_white(...)` 用于 `M_old` 的地方改为 `camera_to_output` / 该支标定白（R-2）。

#### 不影响默认路径（与前几条同一口径）

- R-1 只删桥接、R-2 只改 opt-in 分支内部的矩阵取法；`colorCalibration` / `cameraProfile` 字段缺失时这两条路径都不执行（§2.1、§2.2）。
- 默认解码 A/B（`sha256` 全等 `683b5853…`）与 `ctest` 计数不受影响；t5 已记录默认 RGBA8/TIFF16 A/B 相等，t20 复验时按 §9.1 的 ⑥⑦ 补帧域与饱和色块两条。
