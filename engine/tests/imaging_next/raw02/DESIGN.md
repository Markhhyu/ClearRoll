# RAW-02 · 全幅回读和离线补测

[研究计划](../../../../docs/imaging-next/RAW-QUALITY-V3.md) · [全幅准入](../raw01d_probe/README.md) · [实验记录](../../../../docs/imaging-next/RAW02.md)

工具只处理调用者提供的数组或 TIFF 流。不能从像素证明源图、拍摄条件、会话、应用的处理版本或是否被重采样。先在原生回执核对这些条件。只有完整的新批才进入比较。外部参考另起一批，不回填进旧批。

在仓库根目录按本机实验门禁和项目锁运行以下子命令。测试只用内存中的合成数据，锁定环境只跑第一条。第二条为本地补测，另需 tifffile。

```text
python -B -m unittest discover -s engine/tests/imaging_next/raw02
python -B engine/tests/imaging_next/raw02/offline_tiff.py
```

## 同坐标补测

优先 Lightroom Classic，然后 Capture One、DxO PhotoLab。仅限本机已合法授权且能离线使用的版本。在空的隔离目录与新建临时目录库中导入同一只读副本，禁用同步和自动写侧车。分别保留默认、新建中性、同目标恢复三份配方和软件版本。关闭可选锐化、降噪和镜头变形，记录无法关闭的处理。核对方向、原始视场和四角地标，发现裁边或错位就停，不自动配准或插值。中性看同一灰卡区域的白点和中灰，记录偏差。恢复在看结果前固定高光、灰阶和阴影目标及误差界限，用各端实际输出核对。没有未剪切参照时只报告画面现象。

从两端导出同原生尺寸、方向标签 1、无压缩、小端、交错 RGB TIFF16，嵌入相同 sRGB ICC。以下函数可从离线驱动调用。传入只读的 TIFF 字节、独立核对的转正尺寸以及预先指定的 ICC 字节。若 ICC 不同，先排查导出设置，禁止仅替换标签。结果是仅含 IHDR、IDAT、IEND 的 RGB16 PNG 字节，左参考、右对照。调用者在私有目录新建文件并另存脱离像素区的标签和坐标。不要把输出放入原片目录。

```python
from io import BytesIO
from compare import panel, regions, tiff_pair


def offline(reference, other, native_size, profile):
    a, b = tiff_pair(BytesIO(reference), BytesIO(other), native_size, profile)
    boxes = regions(a)
    return boxes, {name: panel(a, b, box[:3]) for name, box in boxes.items()}
```

窗口从参考图左上角开始按 512 像素网格取样。每四像素取一点用于排序，依次取平均绝对梯度、暖色占比、亮区占比、暗区占比与亮度标准差最高的剩余格。分数为零表示没有该特征。暖色只作肤色候选。输出直接复制原生矩形全部像素。复用同一组框比较多个版本时只调用一次 `regions`。浏览器按原始像素展示，系统缩放和屏幕发光需另核。

`surfaces` 对齐 RGB16 全质量预览、RGB8 软打样和 RGB16 导出，按 128 行分块计算全图整数差，过线用任一通道绝对差至少 514。软打样比较对象按 `(u16 + 128) // 257` 量化。输出仅描述文件一致性，不能给出质量排名。

## 声明与缺测

`evidence.check_capture` 用于检查补测中单侧观测声明。预期的合成编号或脱敏帧号、转正尺寸、版本、模式和恢复亮度目标由调用方独立给定。恢复以暗、中、亮三个归一化亮度与事前容差检查，不能从观测值反造目标。只接受带实际 Bayer 观测的兼容全幅记录，原版仅能作输出对照。任何问题均列出字段，缺数据时不抵消已知错配。空列表仅表示提供的声明未触发这些排除条件。

调用方须从批次回执核实来源、时序、只读副本、白灰实测及准入，另外对原始像素调用 `surfaces`。布尔声明无法认证实际测量或独立验收。原版与观测版不可混用。本轮没有符合全部条件的实拍记录。[诊断汇总](../../../../docs/imaging-next/RAW02.json)仅描述本轮阻断和早期合成读数，不能作为实拍声明输入。
