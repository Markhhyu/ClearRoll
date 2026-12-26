# 在隔离快照上复核印相缓存和首帧网格

本目录的脚本仅复核[该次定点研究](../../docs/imaging-next/M-COMPOSITION.md)。不替换产品目录。下列为研究环境内的子命令，须在仓库根目录、完整 Git 历史和既有计算互斥门禁下执行。Python 只需标准库。不要启用 `-O`。

## 不运行设备的复查

```text
python -B scripts/print-study/test_comp.py -v
python -B scripts/print-study/report.py <existing-external-batch>
```

第一行只测校验逻辑。第二行要求已保存的八项完整合成输出，重新计算像素数、分量数、峰值、笔画外框和旧断言次序。不恢复缺失项，也不能证明编译身份或设备已排空。只有通过独立的设备与来源检查后才采信输出。

批目录下各有 `Morig Corig Mpix Cpix Mhost Chost Ghost CGhost`。每项用独占的 `env01/stdout` 存子命令原始标准输出，`cases/01` 为该子命令新建的输出目录。日志、应用目录、缓存、事件和退出回执按次另存，全部留在仓外。不要将路径、设备身份或原始日志提交到仓库。

## 准备快照

```text
python -B scripts/print-study/snapshot.py <new-external-root>
```

工具导出指定 M 的三个根路径，逐块应用 C、G，核对反向恢复和两种应用次序。分别由 `<root>/<arm>/src` 生成 Ninja 的独立 Release 构建。目标为 `clearroll-host`，设置 CMake 静态运行时、启用原生 RAW、Host 与必需的 Vulkan，禁用 LTO、PCH、BUILD_TESTING 和桌面。固定项目依赖与着色器编译器。归档源文件、目标库、程序、资源和配置的摘要。要求四臂资源完全相同，构建前后 `sources.json` 与实际源码一致。

用 Python 在一个空的外部 include 目录内将以下 Git 对象按原字节写成 `cache_original.inc`。Git 对象须同时等于当前研究基线和两个修复提交的 `engine/tests/gpu_vulkan_dodge_burn.cpp`。不得从 M 中寻找同名断言。

```python
from pathlib import Path
import subprocess
raw = subprocess.check_output(["git", "cat-file", "blob", "98d89c404221bdd09529201525fdd977a641bb5f"])
with (Path(include_dir) / "cache_original.inc").open("xb") as target:
    target.write(raw)
```

分别用 M、C 的链接库编译 `cache_driver.cpp`。本批使用 MinGW C++20 Release，`-O3 -DNDEBUG -msse4.2 -ffp-contract=off -fopenmp -static -DSPK_VULKAN_BACKEND=1`。包含各自 `engine/include`、`engine/src`、`engine/src/core`、构建的 `engine/generated` 和独立 include 目录。链接同臂 `libspektralab_engine.a`、`libspektralab_core.a`、`libspk_volk.a`（同一个链接器分组）及 ws2_32。原测试的 `render` 包装仅转发并记录返回值，不接管引擎实现。见证模式另构造一个可读回像素的冷参考会话。

## 必要时完整重建

实际运行前另行复核取用权限、版本与设备条件。每个子试验开新进程及独立的应用、临时、输出和管线缓存目录。清除其他引擎开关。用 `SPEKTRAFILM_VULKAN_SYNC_DISPATCH=1` 与 `SPEKTRAFILM_VULKAN_PIPELINE_CACHE=off`，禁止热重载。按下列顺序串行执行，不把示意占位符直接传给 shell。

```text
<driver> <M|C> original <resources> <new-case>
<driver> <M|C> pixels   <resources> <new-case>
python -B scripts/print-study/canvas.py <M|C|G|CG> <host> <resources> <new-case> <device-name>
```

每项 stdout 单存。C++ 每进程恰两条、宿主每进程恰一条 `vulkan dispatch: sync`。首个试验从旧断言中只允许指定的失败位置，控制组或预期故障不一致即停，不能只看退出码。每臂执行 `readback.original`、`readback.check_images` 或 `canvas.check_frames` 中适用者。第二个像素对照完成后还要执行 `readback.paired`。宿主协议校验包括版本、全尺寸 RGB32F、会话、激活的网格、翻转顺序、上传与命中、资源路径、设备、精度、关闭及诊断。最后再运行 `report.py` 交叉复查。外层负责核对实际来源、同一浮点模式、独占、超时、stderr、设备事件、资源警戒和排空。受控失败后未到达的步骤没有结论。CI 中的纯数值测试不能代替这一步。
