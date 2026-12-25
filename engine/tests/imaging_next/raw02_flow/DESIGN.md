# RAW-02-D 桌面工作流与保存冲突证据

[工作流记录](../../../../docs/imaging-next/RAW02-FLOW.md) · [RAW-01 路径诊断](../../../../docs/imaging-next/RAW01.md) · [第三版](../../../../docs/imaging-next/REVISION-3.md)

**仅研究、无 V1 资格。** 只用合成状态、合成占位图和本机自建临时副本；不读实拍、私人信息、主控私有目录或日志。当前基线 `research/imaging-next` `ef9a98e`，对照 `main` `824f5f5`；优先评估 PV2 当下全面替代，PV1 只作必要基线反例，不考虑历史矩阵或双轨，不改默认、不删 PV1、不迁移。

生产代码只含 `desktop/src-tauri/src/workspace.rs` 来自 `#374` `00bbdf0` 的候选差异，外加一条重开回归测试；其余均为本目录证据或文档。

## 文件与职责

| 文件 | 作用 | 是否动态/依赖 |
| --- | --- | --- |
| `flow_contract.py`、`test_flow_contract.py` | 纯内存声明模型，复述 `workspace.rs` 的 token 校验与接受规则；覆盖 A-B-A、竞争快照、独立旧 B 跨 A-B-A 拒绝与回读、真实外改、重开、缺 token 保存、畸形 token、缩略图读取不打断当前写者，以及同写者旧内容可提交的文档限制 | 标准库 `unittest`，无 I/O、无子进程、无时钟 |
| `desktop_flow.test.ts` | 桌面 session 层：PV2 新图默认与显式选择、撤销重开；DI/半格 PV2 边界；中性吸管迟到响应与请求版本；原图刷新/缓存键；`_spkRevision.reader` 保留与外改冲突恢复 | Vitest，全部模块 mock；不启动宿主或 GPU |
| `preset_flow.test.ts` | 预设与图库同步：PV1/PV2 LUT 规则、半格 film/print 层 LUT 边界；DI/半格预设与同步缺口 | Vitest，全部模块 mock |
| `export_flow.test.ts` | 预览/导出请求：PV2 冻结配方与 `process_version`、仅 PV1 宿主拒绝、PV1 DI/半格正路径、蒙版 DI 拒绝；PV2 DI/半格派发缺口 | Vitest，全部模块 mock；不写真实文件 |
| `vitest.config.mjs` | 以 `desktop` 为 root、仅收集本目录 `*.test.ts` 的独立配置 | 需 `desktop/node_modules` |
| `ipc_save_flow.mjs` | 真 Tauri IPC 探针：启动本地构建的桌面程序，在全新隔离数据目录与 WebView2 配置下直接调用 `sidecar_load`、`sidecar_save`、`sidecar_path`、`portrait_swap`；保留同写者旧内容限制检查 | 需本机桌面构建与 `desktop/node_modules`；输出目录必须是 `TEMP/cr-raw02-d` 下尚不存在的子目录 |

## 复跑方式

所有动态步骤都经统一实验互斥入口，整批同步执行；输出只写入自建临时目录。

```powershell
$Gate = Join-Path $HOME '.agents/skills/orca-workflow/scripts/experiment_gate.py'
# 纯内存声明模型
python -B $Gate --run RAW02-D-contract --kind test --wait 1800 -- `
  python -B engine/tests/imaging_next/raw02_flow/test_flow_contract.py -v
# 桌面模块证据（在 desktop 目录运行）
Push-Location desktop
python -B $Gate --run RAW02-D-flow --kind test --wait 1800 -- `
  node node_modules/vitest/vitest.mjs run --config ../engine/tests/imaging_next/raw02_flow/vitest.config.mjs
Pop-Location
```

真 Tauri IPC 探针需要先用锁定工具链构建启用内嵌前端的桌面程序（`--features tauri/custom-protocol`），再用合成占位图运行；参数 `--exe` 指向自建构建，`--out` 指向 `$env:TEMP\cr-raw02-d\...` 下尚不存在的全新目录，已有目录直接拒绝且不改写。探针不打开照片、不启动 `clearroll-host`；WebView2 CDP 仅绑定回环地址并限制离线页面网络，子进程标准输出/错误写入本次输出目录的 `logs/`，操作与整批均有超时，启动建连失败、异常、重开和退出路径都会回收进程树。

## 判定与边界

- 保存冲突：A-B-A 回到相同内容后，新读取得到更高 `reader` 与相同 `base`，可继续保存；更旧或竞争快照返回 `EXTERNAL_EDIT_CONFLICT` 且不覆盖磁盘；独立旧 B 在 A-B-A 后若已有介入保存同样被拒绝并可回读；真实外改后旧快照被拒绝、调用方草稿保留、重新读取可保存；关闭重开后旧进程快照被拒绝。最后一个成功写入者作为当前自动保存链可继续保存，读取缩略图不撤销该写入者。
- **已知限制（不扩展协议）**：同一当前写者令牌携带其旧内容时仍可提交并覆盖 A-B-A 后的内容（独立合成特性测试与 IPC 探针均保留记录）。本项数据安全未覆盖，不能把“旧/竞争快照拒绝”表述为所有旧内容都受保护。
- 缺口（以 `it.fails` 标注，另有同名 `reproduces ...` 用例记录当前行为）：中性吸管请求不带 `process_version`，切版后迟到响应仍写入新版本；`refreshOriginal` 与 `original` 显示缓存键不含处理版本；预设/同步/粘贴可把 DI 或半格配方带到 PV2 目标；桌面导出不提前拒绝 PV2 DI/半格，而是派发给宿主后由引擎拒绝。
- 未在本目录验证：原生引擎/宿主的 GPU 像素级 PV2 预览与导出对照、实拍 RAW、真实桌面 UI 端到端操作、`main` `824f5f5` 桌面的动态复跑、性能与跨设备证据。
