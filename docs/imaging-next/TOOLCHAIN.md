# 下一代成像研究的技术栈现代化

2026-12-16 · [研究计划](README.md) · [执行看板](BOARD.md) · [逐路线签收](WORK.md#route-signoff)

## 目标与边界

以 [7c93b26](https://github.com/Markhhyu/ClearRoll/commit/7c93b26a2ba3a29715628aa6022a7441174cecae) 为升级前的研究对照。保留 [B0 构建与 CTest 回执](../../engine/tools/imaging_next/README.md)、[B1 同机逐位重放](../../engine/tests/imaging_next/baseline/README.md)、B2 四项历史失败、B3 数据限制、B4 计时边界及 B5 逐路线签收。原始构建、历史回执、基准数组和原判据均不重写。技术栈试验与成像候选分开评审。

每个阶段从当时的研究线另开分支。记录直接父提交、依赖锁、工具版本、输入和有效路径。一次改变一个因素，以原环境和候选环境复跑同一批用例。出现缺测或无法解释的差异就停在该范围，保留问题样本，切回原环境复核。产品移植、架构变更、推理方案及发布仍遵循[项目规则](../../AGENTS.md)。

## 路线

| 阶段 | 研究问题 | 验证和停止条件 |
| --- | --- | --- |
| 1 · 独立研发环境 | Python 3.15 研究环境、3.13 对照和 3.14 兼容环境能否从同一份 uv 锁文件重建，执行同一批研究测试？ | 运行下述离线套件、环境记录及 B0/B1 历史复核。漏测、错版、跳过和摘要漂移均需调查。保留 Python 3.13 的公开参考工作流 |
| 2 · 基础依赖 | 复核 Rust 最低版本声明与锁定插件的要求，分别验证 Tauri 补丁、Vulkan Headers 与常规依赖 | Windows、Linux 编译和原生测试，核对窗口、命令、旧库读写和驱动兼容。数据库依赖单独验迁移和恢复。禁止用头文件版本推定设备能力 |
| 3 · 编译与诊断 | 对比 TypeScript 6 与 7、C++20 与 C++23、GCC 与 Clang。评估 CPU/GPU 追踪与构建预设 | 旧编译器 API、架构检查和 ESLint 能继续运行。固定优化选项，验证像素、编译耗时及测点开销。不能用插桩运行推断未插桩性能 |
| 4 · GPU | 保留 Vulkan 1.0/1.2，对比 1.3/1.4 的同步、时间戳、内存及调度能力。混合精度单独立项 | 独显与共享显存分别核对实际功能、驱动、逐阶段差异、设备丢失和回退。保留 float32 主链与节点同步，未实测不提高最低设备要求 |
| 5 · 推理 | 分开验证 Windows ML、原生 DirectML/CPU 回退、WebGPU/WASM 与新版人像库 | 核实离线加载、模型和执行器，验证单人、多人、小主体、逆光、峰值内存、时延与失败恢复。需要授权的实拍和模型包另行核准 |

仅阶段 1 进入实施。后四项是拟评估方向，具体版本在启动时重新核对。下一代成像的 29 个工作包继续按原编号管理。

## 阶段 1 复跑

[工具目录](../../engine/tools/imaging_next/toolchain/)只供研究使用。Windows AMD64、Linux x86_64 默认使用[标准 CPython 3.15.3](../../engine/tools/imaging_next/toolchain/.python-version)，另测 3.13.14 和 3.14.11。未验证自由线程构建。NumPy、SciPy、Numba 和测试工具的版本及包摘要见 [uv.lock](../../engine/tools/imaging_next/toolchain/uv.lock)。这里不安装公开上游整图参考包，不切换系统 Python，不向桌面程序添加 Python 依赖。

[整图参考工作流](../../.github/workflows/parity.yml)保留 Python 3.13。2026-12-16 用 uv 按该工作流的版本范围逐项解析，在上述两种平台上，`lensfunpy~=1.18.0`、`pyfftw~=0.15.0` 和 `scikit-image~=0.26` 均缺少匹配 CPython 3.15 的稳定版 wheel。复核时对各包分别运行 `uv pip install --dry-run --no-build --no-deps --prerelease disallow --python-version 3.15.3 --python-platform x86_64-manylinux_2_39 "lensfunpy~=1.18.0"`，Windows 使用 `x86_64-pc-windows-msvc`。即使后续具备安装条件，切换前仍须使用同一份上游参考和原判据复核整图结果。

从仓库根目录执行。使用独立终端，准备好三个 Python 解释器和 uv 0.13.16。需要安装 uv 时可在一次性引导环境运行 `python -m pip install --only-binary=:all: --require-hashes -r engine/tools/imaging_next/toolchain/uv-requirements.txt`。下例把环境、下载缓存和回执隔离到新的临时目录。首次同步需要访问 PyPI，之后的检查启用离线模式。

```powershell
$t = 'engine/tools/imaging_next/toolchain'
$out = Join-Path ([IO.Path]::GetTempPath()) ("imaging-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $out -ErrorAction Stop | Out-Null
$env:UV_CACHE_DIR = "$out/uv"
$env:UV_PYTHON_DOWNLOADS = 'never'
$env:RUFF_CACHE_DIR = "$out/ruff"
foreach ($v in '3.15.3', '3.13.14', '3.14.11') {
    $env:UV_PROJECT_ENVIRONMENT = "$out/$v"
    uv sync --locked --no-build --project $t --python $v
    if ($LASTEXITCODE) { throw "sync $v" }
    $opts = @('run','--offline','--locked','--no-build','--project',$t,'--python',$v)
    uv @opts ruff check $t
    if ($LASTEXITCODE) { throw "lint $v" }
    uv @opts ruff format --check $t
    if ($LASTEXITCODE) { throw "format $v" }
    uv @opts python -B "$t/verify.py" > "$out/tests-$v.json"
    if ($LASTEXITCODE) { throw "tests $v" }
    (Get-Content "$out/tests-$v.json" -Raw | ConvertFrom-Json).tests
}
```

本机解释器未注册时，可将两条 uv 命令的 `--python` 参数同时换为对应解释器绝对路径。各版本不要共用同一个 `UV_PROJECT_ENVIRONMENT`，避免同步时替换其他工作所需的包。Linux 与 Windows 的自动复跑命令见[研究检查](../../.github/workflows/imaging-next.yml)，触发范围仅为面向研究分支且涉及指定文件的 PR。现有产品构建、参考对照和发布工作流保持原样。

## 读回与负例

- [统一入口](../../engine/tools/imaging_next/toolchain/verify.py)在两个研究目录收集 `test_*.py`。对照[固定的 161 个方法名](../../engine/tools/imaging_next/toolchain/baseline-7c93b26.txt)，允许增加测试。原有 unittest 子测试不重复计数。要求 `tests.complete=true`、`baseline_passed=161`、`passed=collected`，且漏测、失败、跳过、未完成列表均空。退出 1 时查标准错误及 JSON，包含收集阶段跳过或仅收集的情形。环境或回执检查失败时保留错误并停止，禁止把没有 JSON 当作通过。
- 收据记录检出提交、清单和锁文件摘要、解释器、平台与实际包版本。提交号仅标识 HEAD，另用 Git 记录本地未提交差异。锁文件和原用例清单不会随验证自动更新。Ruff 仅检查新工具目录。
- 可在上述 `verify.py` 后追加 `--b0 MANIFEST CTEST_DIR`，传入已有 B0 v2 清单和受控回执目录。沿用原检查器核对用例清单、JUnit、日志和回执绑定，另记 `historical_b0`。未提供时为 `null`。该字段只关联历史证据，不验证当前二进制或重跑 CTest。故意混用两套历史清单与回执应被拒绝。
- 保留 [B5 跨设备预检](../../engine/tools/imaging_next/README.md#b5--同一构建的跨设备诊断)的同一套输入，分别在原环境和三套锁定环境运行。比较标准输出、原目录摘要和退出状态。不得用单机复算替代独立设备取样。
