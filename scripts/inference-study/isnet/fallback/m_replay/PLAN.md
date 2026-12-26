# M · 主体推理回退的宿主差异复建

## 预登记与边界

只取 Git 中的宿主源码，交给主控在已核验的独立 M 副本上组装。依据 [AI-FALLBACK](../../../../../docs/imaging-next/AI-FALLBACK.md) 和 [原独立验收登记](../oracle/PREREGISTRATION.md)。本工具不生成整仓、不写输入、不联网、不取 LFS，不编译，不运行模型、宿主、设备或原验收器。

| 角色 | 提交 | `engine/host` 树 |
| --- | --- | --- |
| M，主线原件 | `824f5f5e1537ef818a9e60650aadca6e0f5cb97d` | `d35510a50ac52fa8bbe87671f7dbea91e5c13651` |
| A，合并第一父 | `2c2738d92d981acd9ec7c0a34a656cc0f758ede4` | `94b906987082d1edf62928cb8c1e1668edfea550` |
| B，合并点 | `704e3b0350e0dae0460b06b5365246fd03106a35` | `88c5da43b5f1e712fbc950348941c0f9f89580cf` |

B 的第二父为 `f2b8f9e9a5eb3743ef6822e319c48728dfbb0713`。按顺序核双亲。原验收基线 `ec1158db` 的宿主树等于 A。R 定义为仅把 A→B 的宿主变化放在 M 之上。只接受这 19 个普通文件，17 改、2 新，新增仅 `subject_outcome.hpp`、`subject_rpc.hpp`。排除桌面、测试、研究脚本和任何其他产品变化。

## 逐字节准入

1. M、A 各 95 个宿主文件，B 为 97 个。按 Git 原始对象名和字节核对，保留混合行尾。13 个 M=A 的修改文件及 2 个新文件直接用 B 原件。新增在 M 和 A 均须缺席。其余 4 个 M≠A 的文件禁止整件替换。
2. 后四件冻结 `git diff --no-indent-heuristic --diff-algorithm=myers --inter-hunk-context=0 --unified=3 A B -- engine/host` 的原始行范围。按整行字节唯一定位、保序、无重叠。先从 A 正向得到完整 B，反向得到完整 A，再在 M 重放并逆向还原。每处新旧片段都须唯一。缺失、重复、顺序变化、换行被规范化、前后件不符均停止。
3. `main.cpp` 五处中，第四处原单行 `m_params_schema` 在 M 已展开。核对 A/B/M 原函数，唯一适配是在 M 初始化 `schema` 后、导航注释前，原样插入 B 的一行 `schema.set("subject_ai", subject_contract());`。删除这一行即恢复 M 原函数。保留导航选项和进度处理。另四处直接套原块。
4. `mask_handlers.cpp` 三处保留 M 的视口尺寸计算，`rpc_router.cpp` 一处保留缩略图进度处理，`session_handlers.cpp` 两处保留 M 的预取和换源行为。总计 11 块，10 块原样、1 块限定适配。所有未改路径沿用 M，包括 M 与 A 另有差别的 7 个宿主文件。

## 输出与核验

在仓库根运行 `python -B scripts/inference-study/isnet/fallback/m_replay/snapshot.py <全新外部目录>`。父目录须已存在，输出不可位于 Git 工作树内。仅输出 `overlay/engine/host/` 下的 19 个文件，逐件回读、清点后最后写 `snapshot.json`。失败目录不得复用。主控先核清单，检查 M 副本对应的 17 个前件和 2 处空位，组装 R 后再核所有路径，禁止在工作树上直接覆盖。

清单 `files` 的键为从仓库根起算的路径，值含 `kind`、`M/A/B/R` 各自的 `blob`、`sha256`、`bytes`，原本缺席为 `null`。四件另列 `hunks`，记录四版起行和行数，行号从 1 起。标出唯一适配。清单同时列完整 `host_blobs` 的 M 与 R 两版路径到 Git blob 的映射。直接件恢复时换回 M 原件，新件撤除，四件做逆向字节核验。

门禁内只运行 `python -B -m unittest discover -s scripts/inference-study/isnet/fallback/m_replay -p test_snapshot.py -v`。合成对照覆盖错父、路径增减、非普通文件、缺位被占、错源、错行尾、锚点重复或缺失、反向歧义、顺序和重叠、导航丢失、回执与输出不符、拒绝覆盖。单测不读取真实 Git 材料。

## 证据上限

离线只证明宿主源码差异来源及保留边界。后续由主控按请求核 `ok`、错误码、载荷、`subject_ai`，分开本次推理、缓存、颜色或椭圆来源，区分自动释放与执行失败，保留 PV1 与 PV2 的原有差异。旧版缺字段记未知。仅凭 `loaded=false`、模型已配置或成功响应无法证明实际推理。本文不签收桌面消费、推理或完整的原 11 项验收。
