# 两个 CPU 探针的复查方法

[结论和边界](../../../../../docs/imaging-next/PRINT-READBACK.md) · [目录矩阵](PLAN.md) · [数值矩阵](NUMERIC.md)

工具限本地、受信任、隔离的研究输入。只用当前构建对应的资源副本。禁止把可执行文件、表、读回或原始回执加入版本库。以下使用锁定研究环境。从仓库根运行测试，其他命令在本目录执行。单独执行没有主入口的测试文件不算通过。

```sh
python -B -m unittest discover -s engine/tests/imaging_next/controls/material_io
```

## 一、编译和目录复查

[原构建说明](../pins/SELECTION.md)直接编译四个核心源。此处使用已核验的 Release 构建，先按[引擎构建定义](../../../../CMakeLists.txt)准备 spektralab_core 静态库、生成头文件和同一版本的源码头。分别将 [selection_probe.cpp](../pins/selection_probe.cpp) 与 [table_probe.cpp](table_probe.cpp) 链接到同一库。两者各只有一个入口，不链接另一个探针。本批为 C++20、Release、相同浮点选项、小端 IEEE 754。先核对构建清单、原生读取源和头、核心库成员、链接映射、探针、工具及资源。只在同一设备的独占实验窗口运行，临时目录和程序状态隔离，保留每个进程的原始读数与错误。下列路径是占位名。

```sh
python -B capture_slots.py fresh-slots --probe ./selection_probe
python -B capture_slots.py fresh-slots
```

首次执行需要一个**不存在**的末级目录，每个程序均使用自己的新目录。工具只按原合成 seed 新建配置和三张表。写入每一组的新索引前和进程执行前后核对原始字节摘要。第二条是离线复算，复查 16 份索引、审计记录、退出码、标准错误和 48 个读数。它不重新检查编译身份和磁盘原件。主控另须复核起始 9 个文件及最后状态。摘要应为 selected 31、load 5、empty 9、init 3。相对原种子变化 16，其中审计无报错 5，双槽形状检查可阻断 14。

## 二、数值读回

先按[矩阵](NUMERIC.md)核对 12 项错误读回。可用 [expand 和 faults](test_material_numbers.py) 构造模拟内容，不能将其当作实际采集。独立标量检查对这些负控应退出 1。实测留存的两套文件夹只放各自的 `manifest.json` 和配对文件。读表参数依次是材料根、负片、放相材料、目标空间和编号。在**新建的空输出目录**内运行受信探针，资源根与输出不能重叠。例如第一个合成行和第一个随包行，实际用已核准的完整路径。

```sh
table_probe ROOT F0 P sRGB t00
table_probe ROOT kodak_portra_400 kodak_portra_endura sRGB t16
```

1. 合成行从 [seed](../pins/verify_selection.py) 的**原始**索引开始。用 [fixture](material_numbers.py) 传入索引原字节、TRIALS 对应元素及 [fnv1a64](../pins/verify_fixtures.py)，返回本次合成索引和表字节。写到新建的试验副本，只替换 F0 的 sRGB 文件与目录索引；缺失控制不创建指向的文件。用 [audit_catalog](../pins/audit_material_catalog.py) 的 both 策略及 [policy_check](material_slots.py) 复核每项错误与覆盖。只允许在这份新建的合成目录写入，绝不在产品目录操作。
2. 真实目录从生成构建所用基础资源与产品附加目录逐文件核实合并来源。用 [check_index、check_roles、check_audit](material_manifest.py) 验证索引字节、14 个直接配置的原字节映射和两种审计。另核对 44 次直接配置引用（11 对 × 2 槽 × 2 角色），逐一查文件名和换行分类。按 links 的固定顺序传参。**不作任何改写。**
3. 执行前锁定本次输入、编号与配对，排除已有输出。每次新建进程，不覆盖记录。原进程退出 0 代表有一条可判读的记录。还须检查标准错误为空、以 [check_request](material_numbers.py) 逐行核对请求和返回、拒绝时没有文件、输入前后字节与预期一致。成功读取返回的 `tNN.bin` 为 4 字节边长、三个下界、三个逆跨度及全部 FP32 元素，须为 3,295,528 字节。原表另存为 `tNN.lut3d`，仅在隔离副本核验。两种输入必须独立取自预先确认的源文件和原生读回。
4. 在两组目录各将 [specs](check_readback.py) 对应结果作为唯一字段 rows 写入 manifest.json，参数分别为 `synthetic` 和 `catalog`。其中只有 t14、t15 能使用异常类别。标量读回工具的输出必须写在配对目录外且文件不存在。两次检查均应退出 0。检查器拒绝原生载荷的非有限值、错序与错长；数值不可用的两种异常仅允许红轴给定值。

```sh
python -B mat_read_a.py synth-pairs synth.json
python -B check_readback.py synth-pairs synth.json
python -B mat_read_a.py catalog-pairs catalog.json
python -B check_readback.py catalog-pairs catalog.json --resources ROOT
```

合成应为 8 次读取、6 次可用，随包应为 22 次读取、22 次可用、12 张独立表。主控另用 01 的原表配上 03 的原生新输出，两个检查器都只在最后一项报错。不能单凭标量程序成功判断批次齐全，它仅验证传入的清单。复算程序再核完整清单、文件集合和外部参照。八次原生拒绝和每次进程身份保留在批次记录中，不能仅凭成对文件推断。

复查阶段若发生异常立即停止，不改动输入、不调宽阈值。交接仅给出脱敏汇总。本次没有把机器采集器、路径和编译环境写入仓库。
