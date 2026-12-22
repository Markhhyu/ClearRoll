# B2 · 合成材料身份与 Minilab 选表

本实验只检查候选配置与表的绑定。保留 [旧夹具失败](README.md)和 [R4 目录审计](MATERIAL-AUDIT.md)的原始记录、判据和范围。未签收 B2 或 B5。

## 本机 CPU 结果

研究基线 `1d90a0d`，Windows x64，Python 3.15.3，MinGW g++ 16.2.0。夹具自测 8 项、判读自测 4 项通过。16 组目录共 25 次原生读取均符合预期。起始目录 9 个文件的前后 SHA-256 全部一致。下表中“目录”是旧目录检查的问题数，“严格/换行”是只读审计的两种问题数，“维护”是旧重写器检查模式的结果。对照只描述此合成目录。

| 变体 | 目录 | 严格/换行 | 维护 | 原生读取实测 |
| --- | ---: | ---: | --- | --- |
| anchor | 0 | 0/0 | 当前 | F0 的 sRGB、ProPhoto、P3 依次取 1、2、2，F1 两槽取 3，FA 取 3，X 空表 |
| newline | 0 | 4/0 | 4 处过期 | F0 改 CRLF，仍取 1，密度不变 |
| numeric | 4 | 4/4 | 4 处过期 | F0 的 base_density[40] 从 0.15 改到 0.25，配置已读入，选表拒绝 F0 身份 |
| refresh | 0 | 0/0 | 当前 | 同一改值，旧工具写入一次性副本后读回 0.25，仍取 1 |
| cross、same-path | 0 | 0/0 | 当前 | F0 的 sRGB 跨材料改指，或原名换表体，两者均取 3 |
| swap | 0 | 0/0 | 当前 | 交换 F0 两槽的文件和摘要，sRGB、ProPhoto、P3 依次取 2、1、1 |
| redirect、redirect-stale | 0、4 | 0/0、4/4 | 当前、4 处过期 | 请求 F0，内部 F1，仍读到 F0 的 0.11，查 F1 配 P，均取 3 |
| bypass、hit、paper | 0 | 0/0 | 当前 | F0 内写 X 得空表，X 内写 F0 取 1，P 内写 Q 得空表 |
| alias | 0 | 0/0 | 当前 | FA 内写 F1，继承 F0，加载后仍按 FA 取 3 |
| missing、broken | 1 | 1/1 | 表错误 | 选中缺表或末位损坏表均拒绝。仅 sRGB 缺表时 ProPhoto 仍取 2 |
| nonfinite | 0 | 0/0 | 当前 | 末项正无穷并同步表摘要，加载拒绝非有限载荷 |

**M01** 的写入只改变两个直接 `film_hash` 和两个别名 `film_base_hash`，表的全部字节不变。缺表和坏表另用新副本执行写入，均拒绝且没有文件变化。**M02** 同步表摘要后，三处 Python 检查看不出错误配对。**M06** 即使保留过期的 F0 摘要，加载器也会按有效 ID 校验 F1 的文件。后者和 numeric 的区别在于查表键改变。三者共同说明需要独立于候选索引的预期配对。只改换行没有提供画质变化证据。

## 如何重放

从仓库根目录使用 Python 3.10+、支持 C++20 的 g++。指定仓库外专属空目录 `$work`。Windows 本机按统一实验门禁执行，下列为门禁内同步批次的步骤。隔离临时目录、编译中间文件和测试输出，检查每步退出码，任一非零即停批。无需引擎构建目录、生产资源、桌面或 GPU。

```powershell
$pins = "engine/tests/imaging_next/controls/pins"
$core = "engine/src/core"
$probe = Join-Path $work "probe.exe"
g++ -std=c++20 -O0 -I $core "$pins/selection_probe.cpp" "$core/json.cpp" "$core/profile.cpp" "$core/numeric.cpp" "$core/minilab.cpp" -o $probe
if ($LASTEXITCODE) { throw "探针编译失败" }
python -B -X utf8 "$pins/test_verify_fixtures.py" -v
if ($LASTEXITCODE) { throw "夹具自测失败" }
python -B -X utf8 "$pins/test_selection.py" -v
if ($LASTEXITCODE) { throw "判读自测失败" }
python -B -X utf8 "$pins/verify_selection.py" --probe $probe --out (Join-Path $work "cases")
if ($LASTEXITCODE) { throw "选表复验失败" }
```

[重放器](verify_selection.py)只生成新的合成目录，拒绝复用已存在的输出目录。每次重放另选目录。检查 `cases/source-check.json` 的原件文件集和前后 SHA-256，再核对 `cases/report.json` 的目录问题、严格与换行两种审计、重写器实际退出状态、探针原始读数和分类。各变体及一次性写入副本留在同一批次供复核。探针不接受任意返回码作为预期拒绝，进程成功后仍需检查失败阶段及具体错误。重放通过表示观察结果与冻结预期一致，包含故意构造的错误接受。

## 真值和读数

- [夹具](verify_fixtures.py)生成 81 点光谱配置，三张小端 65³ float16 表的首值依次为 1、2、3，其余载荷为零。重放器用独立字面量重建完整表字节核对初始映射，不从变异后的文件名或摘要推导预期。
- F0 配 P 的 sRGB 取 1，ProPhoto RGB 取 2。F1 配 P 的两槽共用 3。FA 继承 F0，按别名查表，两槽也使用 3。X 为有效但未列出的胶片。分配仅用于区分查表结果，无物理标定含义。
- [原生探针](selection_probe.cpp)实际调用 [load_profile](../../../../src/core/profile.cpp#L355) 与 [MinilabCatalog](../../../../src/core/minilab.cpp#L78)。按 [Pipeline::build](../../../../src/pipeline/pipeline.cpp#L568) 的入参方式传递加载后两侧的 stock 和目的空间。记录请求、JSON 内部名、继承、有效配对、密度和解码后的载荷首值。Display P3 仅测试加载器的非 sRGB 分支。
- 空表表示加载器成功且 side 为零。完整引擎还有 [进入条件](../../../../src/pipeline/pipeline.cpp#L551)和[印相节点分支](../../../../src/pipeline/pipeline.cpp#L4033)。这里未运行引擎建帧、GPU 上传、光学回退、实际印相或画质测量。未涉及单独的 PrintLut 预览和 DI 导出接口。

## 判定边界与回退

[摘要维护工具](../../../../tools/rebake_minilab_hashes.py#L66)只核对现有表并维护索引中的配置摘要。[生成器](../../../../tools/bake_minilab_lut.cpp#L278)另行读取材料并构建表。这里未运行生成器，无法判断重生成是否改变表值或改变多少。建议另存获准的材料、继承关系、标定空间、允许共享关系、生成条件与表内容的关联记录，先做只读比较。候选工具有误时停用本目录新增入口即可，无需恢复生产索引或材料。
