# 6.5F · 主体推理结果与错误回退

## 旧行为与兼容边界

在 [#362](https://github.com/Markhhyu/ClearRoll/pull/362) 合入点 `ec1158d` 的默认宿主上，用偏心双色合成图分别配置不存在的路径和损坏的临时 ONNX。每种情况连续两次 PV2 `mask_preview` 均返回 256 × 256 字节。两种故障各触发一次颜色回退警告，没有成功 Run 记录。两组蒙版相同且左右不对称，排除了居中椭圆。换回合法 ISNet 后有一次 DirectML 推理，重复请求没有新推理记录。三种情况请求后的 `loaded` 均为假。默认释放和故障均可产生这一读数。

同一基线的 `configure_ai_runtime` 收到 `device_id=65535` 时仍返回成功，配置前、响应中和随后读回的序号均为 0。旧代码只在 -1 至 15 范围内应用设备参数。模型路径配置和后端偏好从未承诺严格推理。`AiRuntime` 允许 GPU 失败转 CPU，[主体蒙版](../../engine/host/subject_mask.cpp)允许 PV2 使用颜色估算，颜色分离失败或概率图退化时可改用椭圆。PV1 的预览没有可用蒙版时保留错误。上述证据无法归因到驻留实验 B。

## 如何读回

[宿主协议](../../desktop/HOST-PROTOCOL.md#subject-inference-and-fallback-optional-v1-extension)定义版本和字段。按请求 ID 同时检查成功标记、错误码、载荷和 `subject_ai`。运行时快照仅用于核对配置与会话是否驻留。按下表区分当前计算和来源。

| 观察结果 | 解释 |
| --- | --- |
| `ok=false` | 使用 `error.code`，取消也不消费结果 |
| `source=ai, inferred=true` | 本次完成模型推理，读取真实 provider 和设备。转 CPU 时保留原因 |
| `cache=prediction` 或 `mask` | 分别复用归一化概率或蒙版。单纯命中不会声明本次执行过推理 |
| `source=colour` 或 `ellipse` | 最终蒙版由启发式生成。推理成功但概率退化也可能采用椭圆 |
| 旧宿主无字段 | 未知。不能用模型已安装或 RPC 成功补出来源 |

桌面保留可用的覆盖图，在选中主体和 O 覆盖层中提示回退。普通蒙版和后续无来源的请求不沿用旧提示。显示缓存按模型包及后端配置区分。修复笔刷的一次重放可以共用概率图，离开该次重放即丢弃临时量。接口没有新增模型或推理开关，GPU 默认用后释放。

## 复核入口

从仓库根运行下列检查。`$out` 为本次独立输出，`$build` 为使用现有锁定依赖构建的测试目录。首两条使用[冻结探针](../../scripts/inference-study/isnet/fallback/oracle/PREREGISTRATION.md)的合成驱动。真实宿主检查需要可用 Vulkan，测试只写临时合成文件。图形环境缺失时单列跳过。

```powershell
$oracle = 'scripts/inference-study/isnet/fallback/oracle'
node --test "$oracle/oracle.test.mjs"
node "$oracle/run_oracle.mjs" --self-check --out "$out/oracle"
node scripts/inference-study/isnet/fallback/core/run_tests.mjs
ctest --test-dir $build -R 'spk_host_(mask_preview_workflow|ai_runtime|retouch|local|optical)' --no-tests=error --output-on-failure -j1
npm --prefix desktop test -- src/host/client.test.ts src/canvas/MaskCoverageOverlay.test.tsx src/state/session-display-cache.test.ts
```

约两分钟桌面复核可使用隔离配置与合成 TIFF。在无分割包的环境打开照片，选择处理版本 2，新增主体层并增加一档曝光，按 O 检查覆盖图及回退提示。切换到径向层，检查提示消失。使用已有有效模型的隔离环境重开相同合成图，检查正常推理与重复请求，核对测试桥 `getState().subjectOutcome` 和宿主记录。对比时固定参数、处理版本和后端。不得通过删除或替换已装模型制造故障。

在 Windows 的隔离 Tauri / WebView2 中，未带处理版本的测试图默认使用 PV1。缺模型时渲染可采用颜色估算，独立覆盖图请求仍按 PV1 契约返回不可用。基线先渲染再请求时曾显示覆盖图，源于渲染阶段缓存了回退蒙版。候选禁止这种跨请求复用。显式 PV2 有可用覆盖图和估算提示，配置有效 ISNet 后读回 DirectML 且提示消失。移除主体层后状态和覆盖图清空。测试通过本地宿主配置模型，没有安装模型包。

### 本次验收

- 重建 Windows 宿主，串行 CTest 107 项通过。合成图经真实 RPC 验证无效配置原子拒绝、不可用后端和无可用适配器时转 CPU、运行中取消、同路径修复、切换与恢复。旧版无来源的预测文件触发重算，新版跨进程命中能读到原后端。独立审查者在候选宿主上跑通 17 组合成探针，之后对未加载时的后端字段和线性预览提示做了定向复审。最终重建后复跑了宿主与桌面测试。
- 真机 WebGPU 使用合成图。关闭覆盖图后拖动曝光，线性预览能提示颜色估算。一次拖动记录到 33 次绘制，移动期间无新宿主渲染请求，提交前全局曝光值不变。该记录用于检查交互路径，不用于估计速度。
- 本地离线单张大 RAW，ISNet，固定主体曝光 +1 EV 与羽化 0.35。CPU、自动 DirectML 各自与合入点默认路径对照，覆盖图与 RGBA16 预览逐字节一致。重复蒙版请求命中缓存，DirectML 按默认策略释放。两项展示修订前完成对照，未重复使用实拍。未测第二种模型、系统缺少 DirectML 动态库、跨设备与完整场景集。缓存后处理退化与导出线程间传递另有合成单测。

实拍对照受 [RAW 单开边界](RAW-REOPEN.md) 和 [#362 停批规则](ISNET-LIFECYCLE.md#采样边界)约束。一次进程只打开一次，测试不评估二次打开、速度收益或其他设备。保留默认策略，C 与 7A 仍暂停。
