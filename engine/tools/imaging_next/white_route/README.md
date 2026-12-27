# CR396-STAGE2 · #404 WHITE-CACHE 主线可达性工具

[研究记录](../../../../docs/imaging-next/WHITE-ROUTE.md) · 固定主线 `824f5f5e` · 研究基线 `9fb59147`

本目录只回答一个判别问题：固定主线里，同名材料跨版本更换参考光后命中同一引擎整表缓存的条件，能否由受支持路径达到，以及哪些环节只有静态推导或模拟端口证据。它不渲染成片、不测密度、不启动桌面或 GPU、不安装到用户环境、不读取私有材料。独立验收判据由验收者掌握，不在本仓。

| 文件 | 作用 |
| --- | --- |
| `mainline_audit.py` | 对固定主线 `824f5f5e` 的源码锚点、固定 blob SHA-256、M/R 范围一致性、烘焙参考光键和内置片名集合做只读核对 |
| `white_route.py` | 隔离生成自制合规合成 profile 包正反例；原样抽出主线 pack 校验/安装/注册表/`profile_roots` 生成私有 Rust 驱动；编译主线 `load_profile` 与 `tc_lut_key` CPU 探针；在**注册表实际解析的安装根**上核对安装副本、索引、清单、有效根与键，写出 `evidence.json` / `receipt.json` 并保留未证项 |
| `harness.rs` | 生成到私有 Rust 驱动的 `packs::harness`，只暴露真实主线 pack 函数；LUT/model 分支为不在本项范围的桩，profile 流程不会进入 |
| `probe_profile.cpp` | 链接主线 `profile.cpp` 的 CPU 探针：加载实际安装根上的 profile，核对参考光、数据摘要、缺省/未知参考光、根顺序与内置优先 |
| `probe_setup_key.cpp` | 包含主线 `setup_cache.cpp` 的 CPU 探针：只比较 `tc_lut_key` 字符串，不建表；核对仅换参考光时键相同、键内其余输入变化时键不同 |
| `frontend_probe.py` | 可移植串联入口（仅 `verify`，必须全新空输出根）：`git archive` 固定主线所需 `desktop/assets/scripts/schema` 与字体到隔离目录；按导出 `package-lock.json` 公开依赖的 integrity 直接定位 `content-v2`（不遍历 `index-v5`、不复制其他依赖或本机请求头/索引元数据，缓存根与各层目录拒绝链接，校验内容摘要），私有 cache/log/tmp 离线 `npm ci`，运行提交的前端集成测试，并对观察到的派发事件逐事件独立断言（reload 按显式 A/B 版本、根先于参数、固定相纸与会话前后一致）；对 `--out` 原路径在 resolve 前检查，拒绝链接、链接父目录、工作树内、非空目录或旧批且不删除/覆盖既有目标 |
| `frontend_integration.test.ts` | 在隔离主线导出树中运行真实主线前端业务模块（session、filmActions、sessionRuntime、packRefs、sidecar、stocks、hostLifecycle），仅 platform/host/pack 端口为模拟；pack 端口调用编译后的主线 pack 驱动读取真实安装根 |
| `../../../tests/imaging_next/white_route/test_white_route.py` | 静态锚点、合成夹具、源码抽取/生成、可移植性与文档链接的纯 Python 单元测试 |
| `../../../tests/imaging_next/white_route/test_frontend_probe.py` | 前端观察结果独立断言的正反例与变异拒绝测试（纯 Python，不需要 npm） |

## 检出条件

静态审计与测试直接读取固定产品和研究提交的 Git 对象。单提交浅克隆需要在离线验证前预取这两个提交。研究 CI 在检出阶段执行以下命令，测试本身不联网，也不切换工作树。

```sh
git fetch --no-tags --depth=1 origin 824f5f5e1537ef818a9e60650aadca6e0f5cb97d 9fb5914738629f3b8fcb694dab0809423faeda4b
```

## 证据层级

- **直接 CPU 执行（门禁内）**：主线 pack 校验、本地 zip 安装、版本注册表、`profile_roots`、安装根上的 `load_profile` 与 `tc_lut_key`；仅合成输入和隔离根。
- **模拟端口前端观察（门禁内）**：固定主线 `824f5f5e` 真实前端模块与真实安装注册表；platform/host/pack 端口为模拟并在输出中标注，pack 端口调用真实主线 pack 驱动。记录实际派发的根、`film_stock`/`print_stock`、会话与 sidecar 引用，open 与同会话 reload 分列。
- **静态源码推导**：桌面选择/重开/重载、每次一宿主、每进程一引擎、引擎级 `setup_cache` 成员与键遗漏、默认相机设置下感光数组不随参考光变化、等效参考光别名与派生配方规则。均有固定锚点与文件 SHA-256。
- **未证**：真实桌面/Tauri、`clearroll-host`/Vulkan/GPU、同进程整表缓存实际驻留与驱逐、冷开/热切/切回、查看与 TIFF16 导出、用户环境安装、真实发生率、官方仓库签名与分发背书。后端与前端两份证据及回执均把 `supported_path_fully_established` 明确写为 `false`。

## 复跑

静态核对（只读 git 对象）：

```powershell
python -B engine/tools/imaging_next/white_route/white_route.py audit
```

纯 Python 单元测试（建议把临时目录放在仓外输出目录；未设置时使用系统临时目录）：

```powershell
$env:WHITE_ROUTE_TEST_ROOT = '<output-root>/unit'
python -B -m unittest discover -s engine/tests/imaging_next/white_route -p "test_*.py" -v
```

后端安装/探针/边界（输出目录须在仓外且为空）：

```powershell
python -B engine/tools/imaging_next/white_route/white_route.py verify --out <output-root>/backend
```

前端模拟端口串联（`--out` 必须是仓外全新空目录；只复制所需 npm 缓存条目，日志与依赖都在 `<output-root>`；不会复用、删除或覆盖旧批）：

```powershell
python -B engine/tools/imaging_next/white_route/frontend_probe.py verify --out <output-root>/frontend
```

本机 Orca 动态批次须整批经统一门禁，保留锁与准入并让旧任务先行；门禁脚本路径由运行环境提供或使用个人技能目录相对路径，不写死私机绝对路径：

```powershell
$gate = $env:ORCA_WORKFLOW_GATE
if (-not $gate) { $gate = Join-Path $HOME '.agents/skills/orca-workflow/scripts/experiment_gate.py' }
python -B $gate --run <unique-run-label> --kind build --wait 1800 -- `
  python -B engine/tools/imaging_next/white_route/frontend_probe.py verify --out <output-root>/frontend
```

Cargo 使用 `--offline`，目标目录在输出目录内，不下载 crate；C++ 探针与 Rust 驱动只写输出目录；`npm ci` 使用按 lockfile 公开依赖 integrity 直接选取的私有 `content-v2` 缓存，系统缓存只读，日志与 `node_modules` 都在输出目录。非 Windows 环境使用 `g++` 与 `node`/`npm`，探针/驱动按平台省略 `.exe` 后缀；纯 Python 单元测试不依赖 npm 或本机安装布局，可被默认研究测试收集，并含旧批哨兵、仓内/链接输出、移除子命令与选择性缓存/链接缓存层的负控/正控自测。若缺少编译器或 npm，工具返回明确缺证而不是伪造结果。

## 边界

- 不修改任何产品源码、默认值、锁、CI、其他工作树；仅新增本项工具、测试、文档与看板/台账条目。
- 合成包从公开随包 50D profile 改名并只改参考光；不代表真实内置 50D 换参考光，也不涉及真实内容包仓库或签名分发。
- 不重复 #404 已证的受控错表、整表/密度/宿主像素实验；本工具只核对安装/选择/派发条件与键，同进程缓存驻留和成片仍为未证。
