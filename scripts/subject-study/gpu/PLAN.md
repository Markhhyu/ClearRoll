# M 主体局部调色 GPU 快照预注册

按[第三版正确性顺序](../../../docs/imaging-next/REVISION-3.md#正确性回流顺序)，单独准备主体在 GPU 局部调色中的修整对照。此步仅构造文件，不编译、不打开设备、不载入模型。主控负责实际取档、构建、探针链接和实测。本目录的脚本只依赖 Python 标准库和已有本地 Git 对象。

## 来源

- M 为 `824f5f5e1537ef818a9e60650aadca6e0f5cb97d`。从原始 Git blob 提取根 CMakeLists.txt、engine、assets 三项。锁定三项对象、696 个普通文件共 87,026,426 字节和相对路径。每个文件都要按原始 Git 对象身份回读。模型保持原始 134 字节 LFS 指针，不加载模型、不发起下载。
- 另用同一 M 的 Git tar 归档核路径与原字节，关闭 LFS 过滤。若五个已登记的 PowerShell 脚本按该版 .gitattributes 被转换成 CRLF，分别记录归档和原始 SHA256，落盘仍用原始 blob。其余文件出现差异、遗漏、重名或链接均停止。该核对不代表启用 LFS 展开的归档。
- 研究起点 `aeb904c5848aea2d234448f293b66382dc4f0372`，连续子提交 `baa9aa9d11940384dc9fde2066d15a9605070808`、`26a26b6355c8f0028107e4f2d65d9982ab650932`。核完整父链、两步在 engine/host 和 engine/src 下各自的精确文件集和原始对象。R 从 M 只移植这两步的净差异，不取研究树其他文件，不合 CPU 修复、桌面代码或后续实现。
- `engine/tests/imaging_next/baseline/gpu_local/probe.cpp` 单列。M 取研究起点的 `d254cee213e373eaf7eb125abddbee2aa14fd4b7`，R 取第二步的 `37d9ed69dbb5db40824452d94c937ac62c4525eb`。分别置于各自 src 之外。两份探针版本不同，后续只能在同一输入、同一判据、同一执行路径上作成对判断。

## 严格移植

Git diff 使用 Myers、三行上下文、关闭缩进启发式、外部差异工具、文本转换和重命名。以下为研究起点到第二步的净差异。先核每块对应原始字节、唯一位置和前后顺序，再核全块双向套用恢复研究两端。

| engine 下路径 | 研究差异块 | 对 M 应用 |
| --- | ---: | ---: |
| host/local_adjust.cpp | 4 | 3 |
| host/local_adjust.hpp | 1 | 1 |
| src/pipeline/view.hpp | 4 | 4 |
| src/pipeline/view_process.cpp | 3 | 3 |
| src/shaders/shared/layer2_linear.slang | 2 | 2 |
| src/shaders/vulkan/spk_clarity_grid.comp | 1 | 1 |
| src/shaders/vulkan/spk_view_grade_linear.comp | 1 | 1 |
| src/shaders/vulkan/spk_view_local_linear.comp | 8 | 8 |

只允许略过 local_adjust.cpp 第一块，必须精确位于研究两端第 252 行起的七行，核明仅一行注释从 Separate GPU 改为 Legacy encoded。M 原文为 `// Rasterises a subject/background mask together with its sequential brush`，上下文须一致，R 原样保留。其余 23 块必须按整行字节唯一匹配，严禁模糊匹配。反向还原须逐字节回到 M。

额外核对 local_adjust.cpp 中 prepare_gpu_local_layers 以外的 CPU 代码同 M，保留 view.hpp 的 Request 和 view_process.cpp 中 process 的完整主线视口、边界处理和打包。其他五份原始来源相同的文件必须直接等于最终研究版本。落盘对照 M/R 恰好八项不同，记录原始和实际生成的对象身份、落点、注释例外、探针和归档差异。任一检查失败即停止，不清理失败件。

## 接口与反例

从仓库根运行 `python -B scripts/subject-study/gpu/snapshot.py <new_external_dir>`，输出 M/src、R/src、M/probe.cpp、R/probe.cpp、sources.json 和 snapshot.json。外部目录须全新且父目录已存在，拒绝工作树内路径和链接。sources.json 按 M、R 保存相对 src 的 SHA256。

先用合成文本、临时目录与内存归档测试唯一匹配、分块漏重、反向还原、纯注释限定、CPU 和视口保持、归档过滤、路径与清单。单测不得访问实际研究对象或生成真实快照。主控验收时再独立核对真实 Git 和实际制品。此项不替代 GPU 远场、预览、撤销、旧图层或实拍验证。
