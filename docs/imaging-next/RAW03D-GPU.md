# RAW-03D · 合成 GPU 验证报告（脱敏）

仅研究、仅合成与脱敏数据；不改产品、PV1、默认、历史或旧 RAW-03B；禁止 D3 或调参；未接触实拍或私图。冻结 A / RAW-03C D2 数学未改动。控制/探针离树构建基于 `5755e0f`，绑定前后一致；必要的驱动/分析器修正独立提交为 `84d6522`（宿主创建期间持续监控与弃批保护）、`b353784`（PV1 预览/导出差异按 PV2 限定并新增 PV1 A 隔离对）、`dac9727`（多 strip 16 位 TIFF 导出解析），均不改变产品、着色器或算法。

## 1. 验证协议与边界

- 合成 fixtures：`lowlight_ramp.dng`（768×512，raw 0..32 密集 + 对数步进至 2048）与 `nearzero_patches.dng`（768×512，中性、单通道 R/G/B、RGB 全零、近零组合与固定低照色块）。
- 配方：`zero`、`restore4`（曝光 +0.18/对比度 +4/亮度 +13/高光 −45/阴影 +1）、`pure15`（对比度 +15）、`film50d2383`（Vision3 50D + 2383，种子 211，自动曝光/颗粒/光晕/眩光/扫描锐化关，零调色）。
- 正式计划 41 项：2 fixtures × 4 recipes × 3 hosts/arms（control 原版、probe A、probe D2）共 24 项；`FIRST_ONLY=0` 多表面 1 项、阶段关闭 1 项、默认操作臂 1 项、PV1 A 隔离 2 项、显式拒绝 12 项。主组同进程序列 `preview -> proof -> preview -> export -> export`，probe 主组 `RAW03D_FIRST_ONLY=1`；control 不回读。
- 运行条件：Vulkan 同步逐次提交（`SPEKTRAFILM_VULKAN_SYNC_DISPATCH=1`、`SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX=1000000`）并在全部运行 stderr 核对 `vulkan dispatch: sync`；CPU 负载按 50 ms 窗口采样；完整质量监控、五点准入、首项 ≥10 s/≥60 点空载、排空与物理/提交余量硬线；设备丢失或 Windows Event 4101 硬停；采样异常整批弃用重跑、不拼接。

## 2. 必要修正与弃批

| 尝试 | 现象 | 处置 |
| --- | --- | --- |
| 第 1 次 | 宿主进程创建耗时超过 1 s，监控出现 stale 采样 | 整批弃用；驱动在宿主创建期间持续 `startup` 采样（`84d6522`） |
| 第 2 次 | PV1 预览与导出为不同编码路径，误触发 PV2 的导出==预览校验 | 整批弃用；校验限定 PV2，新增 PV1 A 隔离 control vs probe A 精确比较（`b353784`） |
| 第 3 次 | 运行全部完成后，零臂比较解析多 strip 16 位 TIFF 失败 | 整批弃用；TIFF 解析按 strip offset/count 数组拼接（`dac9727`） |
| 最终批 | 41 项全部按预期完成 | 采用本报告结果，未拼接弃批 |

## 3. 最终批结果（脱敏）

| 项目 | 结果 |
| --- | ---: |
| 运行总数 | 41（29 `ok` + 12 `expected_error`） |
| 整批中止 | false；`ok=true` |
| 前后绑定一致 | true |
| 质量监控全部通过 | true；flags 为空 |
| stderr `vulkan dispatch: sync` | 41/41 true |
| 首请求全幅（tier=full, long_edge=0, 尺寸=打开尺寸） | 全部 `ok` 项 true |
| 内存审计/待处理字节 | 全部 `ok` 项 `audit_faults=0`、`pending_bytes=0` |
| 逐像素一致性（重复 preview、PV2 export、proof/export） | 全部 `ok` 项 true |
| 堆日志缺失 | 0 |
| 最大温度 / 最大显存 | 57.05 °C / 2451 MiB |
| 最小物理 / 提交余量 | 44530 MiB / 41561 MiB |
| Windows Event 4101（批次窗口） | 0 |
| 阶段分析 run | 18；最大 446.27 ms、中位 230 ms（768×512） |

### 3.1 独立零臂与表面精确比较

6 对全部精确相等（差异像素 0、差异通道 0）：

| 比较 | 文件数 | 差异像素 / 通道 |
| --- | ---: | ---: |
| `zero` lowlight：control vs probe A | 6 | 0 / 0 |
| `zero` lowlight：control vs probe D2 | 6 | 0 / 0 |
| `zero` nearzero：control vs probe A | 6 | 0 / 0 |
| `zero` nearzero：control vs probe D2 | 6 | 0 / 0 |
| 阶段回读开 vs 关（probe A `zero`） | 6 | 0 / 0 |
| PV1 A 隔离：control vs probe A | 3 | 0 / 0 |

12 项显式拒绝全部 `expected_error`：空/`C`/`D`/`D3`/小写 `d2` 操作臂、PV1 D2、D2 `k<0`、未知/空阶段、零块行、PV1 转储目录、非法 `RAW03D_FIRST_ONLY`。

### 3.2 A / D2 阶段追踪（768×512；每项 3 通道共 1,179,648 样本）

`zero` 下 lowlight 与 nearzero 的 A 与 D2 完全一致；`film50d2383` 零调色下 A 与 D2 完全一致。下表列主要差异项（`neg_lin` 线性负裁剪、`neg_grd` grade 负裁剪、`neg_cvt` convert 负裁剪、`quant` 量化归零、`true0` 真零、`rev` 符号反转）：

| fixture / recipe / arm | out16 全零 / 单通道零 / 非零像素 | 最小非零码 | 零来源计数 | 反转 | 最小线性输入→非零 | 最小 convert→非零 | convert 零侧上界 / 非零侧下界 |
| --- | --- | ---: | --- | --- | ---: | ---: | ---: |
| lowlight / zero / A、D2 | 8192 / 0 / 385024 | 13 | 非零 1155072、neg_lin 1026、neg_cvt 1024、quant 1793、true0 20733 | 无 | 1.508569e-5 | 1.506073e-5 | 2.616388e-7 / 1.506073e-5 |
| lowlight / restore4 / A | 360448 / 0 / 32768 | 3139 | 非零 98304、neg_lin 1026、neg_grd 1080318 | linear_in→grade 1058561 | 0.00781260 | 0.00374940 | 无 / 0.00374940 |
| lowlight / restore4 / D2 | 0 / 0 / 393216 | 2116 | 非零 1179648 | linear_in→grade 1026 | 1.776714e-11 | 0.00249914 | 无 / 0.00249914 |
| lowlight / pure15 / A | 385024 / 0 / 8192 | 3654 | 非零 24576、neg_lin 1026、neg_grd 1154046 | linear_in→grade 1132289 | 0.03125038 | 0.00447376 | 无 / 0.00447376 |
| lowlight / pure15 / D2 | 311296 / 0 / 81920 | 1 | 非零 245760、neg_lin 1026、neg_cvt 1024、quant 911105、true0 20733 | 无 | 0.00146486 | 7.286053e-7 | 4.219068e-7 / 7.286053e-7 |
| lowlight / film50d2383 / A、D2 | 0 / 0 / 393216 | 174 | 非零 1179648 | 无 | 2.537122e-4 | 2.049410e-4 | 无 / 2.049410e-4 |
| nearzero / zero / A、D2 | 9835 / 27417 / 383381 | 1 | 非零 1012802、neg_lin 15701、neg_cvt 116319、quant 9523、true0 25303 | grade→convert 82980 | 1.818989e-16 | 5.910356e-7 | 5.888544e-7 / 5.910356e-7 |
| nearzero / restore4 / A | 307790 / 0 / 85426 | 1 | 非零 255955、neg_lin 31300、neg_grd 883934、neg_cvt 8459 | linear_in→grade 800430、grade→convert 46491 | 1.136868e-14 | 5.971947e-7 | 5.258626e-7 / 5.971947e-7 |
| nearzero / restore4 / D2 | 0 / 0 / 393216 | 188 | 非零 1179648 | linear_in→grade 33753 | 2.615713e-19 | 2.224902e-4 | 无 / 2.224902e-4 |
| nearzero / pure15 / A | 337491 / 0 / 55725 | 1 | 非零 167071、neg_lin 32596、neg_grd 978260、neg_cvt 1707、quant 14 | linear_in→grade 886022、grade→convert 29615 | 2.328306e-14 | 6.065294e-7 | 5.641479e-7 / 6.065294e-7 |
| nearzero / pure15 / D2 | 265213 / 22157 / 128003 | 1 | 非零 336854、neg_lin 31316、neg_cvt 236163、quant 551326、true0 23989 | grade→convert 147742 | 1.136868e-14 | 5.905430e-7 | 5.901891e-7 / 5.905430e-7 |
| nearzero / film50d2383 / A、D2 | 0 / 0 / 393216 | 67 | 非零 1179648 | film_in→film_negative 3254、film_negative→linear_in 392、grade→convert 392 | 1.566217e-4 | 7.855487e-5 | 无 / 7.855487e-5 |

- 解析 sRGB 量化门限为 `5.905194e-7`；GPU `convert` 实测零侧上界/非零侧下界跨门限：zero nearzero `5.888544e-7 / 5.910356e-7`、pure15 D2 nearzero `5.901891e-7 / 5.905430e-7`、restore4 A nearzero `5.258626e-7 / 5.971947e-7`、lowlight pure15 D2 `4.219068e-7 / 7.286053e-7`，与 CPU 解析门限一致。
- `restore4` / `pure15` 的 A 在暗端产生大量 grade 负裁剪与符号反转；D2 在正支保护非负并显著减少负裁剪，但 `pure15` D2 的窄动态区使大量低值进入量化归零（lowlight 911105、nearzero 551326 个通道样本）；D2 `eps` 平台/阴影抬升使极小正输入（lowlight 1.78e-11、nearzero 2.62e-19 线性输入）仍可产生非零码，与 CPU 探针结论一致。
- 16 位 Bayer DNG 最小正原始码 `1/65535 ≈ 1.526e-5` 高于零调色 sRGB 门限（约 25.8×）；零调色低于该值的直探由 CPU 线性 FP32 探针覆盖；`raw 0..32` 与对数步进至 2048 完整覆盖 `restore4`（D2 约 raw 42、A 约 raw 543）与 `pure15`（D2 约 raw 90、A 约 raw 1806）的负截断/纯量化塌缩跃迁区。
- 默认操作臂与 `FIRST_ONLY=0` 的 `zero` A 结果与上表 `zero` A 完全一致；每 run 的逐通道、全零、首次归零阶段、反转、阈值左右与阶段元数据均写入对应 `stage_analysis.json`，脱敏汇总见同批汇总文件。

## 4. 接口与复用变化

- `RAW03D_FIRST_ONLY=1`：每个宿主进程仅首个普通 PV2 preview 回读完整阶段，且必须 `tier=full`、`long_edge=0`、源尺寸等于全幅源，否则显式报错；后续 proof/preview/export/export 共 5 次请求均保留完整兼容收据，`stage_readback=false`、`first_preview=false`；8 位 proof 跳过 `out16` 不报错、不改像素。
- 阶段文件按 `RAW03D_RUN` 前缀与自身元数据路径校验；`out16` 奇宽 RGB16 块行数不超过高度；`RAW03D_STAGES`/`RAW03D_CHUNK_ROWS` 即使阶段回读关闭也注入宿主；驱动固定 Vulkan 同步提交与 1M 批预算并核对 stderr；首请求与各表面尺寸分别核验；PV1 隔离以 control/probe 对应输出精确比较。
- 阶段分析 `trace_run()` 按 64 行 NumPy 向量化并在宿主关闭与监控结束后运行；多 strip 16 位 TIFF 导出可按 strip 表解析；零臂比较覆盖 `view.u16`、proof 与 export。

## 5. 限制与待办

- 仅 768×512 合成 DNG；未运行全幅、未接触实拍或私图；不构成全幅性能或实拍画质结论。
- `film50d2383` 仅零调色（与计划一致），未加入恢复 +4 的胶片组合。
- 实拍 GPU 复用仍须在独立放行后由实拍侧按第 4 节接口执行；本轮未推送。
