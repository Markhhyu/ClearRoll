# 同次解析的 ActiveArea 与空间黑位

[冻结计划](PLAN.md) · [原生基线](../raw_phase/README.md) · [变体生成器](generate.py) · [判定与读回](run_origin.py)

本目录只研究一组单帧单目录合成 DNG 在全幅 Bayer 解包入口的黑位对应。
前批直接库臂与生产臂使用已封存的公开数字，本次只新增第三臂。没有更改产品解码源、
上游库、旧研究记录或默认设置。

## 首采结果

2026-12-28（UTC+8），Windows x64、MinGW GCC 16.2.0、CMake 4.4.4、Ninja 1.13.2、
Release、OpenMP 5.2 限一线程、Python 3.15.3。直接运行一次候选，
[80 格原生读回](../../../tests/imaging_next/raw_origin/observations.jsonl) 均匹配原始
ActiveArea 和对应条带。相对独立黑位真值，错位从 24 格降至 0。

| 合成输入 | 样本 | 原黑位不符 | 候选黑位不符 | 改变的槽 |
| --- | ---: | ---: | ---: | ---: |
| 统一黑位 | 40 | 0 | 0 | 0 |
| 2×2 空间表，双偶起点 | 16 | 0 | 0 | 0 |
| 2×2 空间表，至少一个奇起点 | 24 | 24 | 0 | 96 |

96 槽覆盖 28,740 个位置。97,304 个 Bayer 码值全部保留，活动区几何、CFA、
两绿增益、白位、剪切位图、原始表和其他已记录字段没有变化。
例如第 18 行 `RGGB-t1l1-40x32-b4` 的原始记录为 `[1,1,40,32]`，落地为
`[2,2,39,31]`，IFD 声明的条带偏移和解包器数据偏移均为 508。原表始终为
`[512,576,704,960]`，候选按 `[1,1]` 位移取回 `[960,704,576,512]`。
这里只证明重排查表位置足以消除这批输入的黑位误差。未测其他 DNG、真实相机、
桌面、GPU、去马赛克或成片，不能据此推断真实改善或建议产品默认。

## 如何确定原点

1. Python 从原生成器重建 80 格，按前批固定摘要逐项匹配。原生进程只接收父进程号。
   它在工作目录读固定名称 `fixture.dng`，用仓库已有的
   [摘要函数](../../../../scripts/raw-study/rawspeed/src/sha256.hpp) 检查是否属于冻结输入。
   清单只有排序后的摘要，匹配结果只有允许或拒绝。随后按原路径调用 LibRaw 一次
   `open_file`、一次 `unpack`。前置文件校验不解析标签。
2. [派生器](origin.hpp) 只读这次解析保存的 IFD。锁定版本的
   [tiff.cpp](../../../third_party/libraw-arw6/files/src/metadata/tiff.cpp#L1685-L1689)
   把 ActiveArea 写入 `t_tm,t_lm,t_vwidth,t_vheight`，再通过
   [帧选择](../../../third_party/libraw-arw6/files/src/metadata/tiff.cpp#L1915-L1945)
   记下数据偏移。核对帧、目录、偏移、布局、方向、裁切尺寸、CFA 和黑位三层读数。
   原点只取自原 IFD，不能靠 FC、样本编号、摘要、图像亮度或黑位值推断。
3. 用实际活动区左上减原始左上，得到行列偏移 `dr,dc`。原始空间表为 `R×C` 时，
   查表位置取 `((dy+dr)%R, (dx+dc)%C)`。原输出的元数据表维持原样。对 1×1 表，
   模运算仍取零号元素。[生成器](generate.py) 在构建目录中对固定源码做四处精确替换，
   涉及派生类型、一次原点读取与同一查表表达式的两个索引。复用原生产观察代码，
   去掉原命令行和直接库臂。
4. 离线分析另从生成字节的标签与黑块读回预期值，逐槽对照。生产字段逐项核对，
   Bayer 完整还原后逐码比较。原始输出保留在独立目录，公开记录只含合成数据、
   输入摘要、固定库标识和数值，像素按前批可逆差值格式存放。

## 适用范围

原生资格判断覆盖单 IFD/单帧、选中偏移、普通三色 Bayer、版本、无压缩单平面、
方向、尺寸及边距关系、原始 CFA 与落地 FC 一致、三份黑位声明一致等条件。
每次用本次元数据的副本向同一函数注入负控，不多开图。负控只测判定函数，
未解析任意外部或损坏 DNG。冻结文件清单另行限制字节、边距组合和标签集合。
仅凭这些内部字段无法识别所有未批准的边距组合或通用 DNG 变体。不同版本若三层
同时变换了黑位表，层间相等也不能证明其原始排列。这里还要核原始字节并固定源码。
这些受保护成员属于 LibRaw 内部实现，不能把本实验当作稳定公开接口或通用修复。

`origin` 读数按以下顺序保存。

| 名称 | 含义 |
| --- | --- |
| `active`、`landed` | 原始、落地的上边距、左边距、宽、高 |
| `selection` | IFD 数、帧数、首帧选择字、shot_select、IFD 声明的条带偏移、解包偏移、条带字节数 |
| `layout` | DNG 版本、子文件类型、原宽高、位深、压缩、光度类型、每点样本数、翻转、每条带行数 |
| `ifd_black`、`parsed_black`、`unpack_black` | IFD、DNG 解析和解包层，均为 common 后接 cblack[0..9] |
| `ifd_filters`、`fc`、`delta` | 未拆绿的原始模式、实际 8×2 编号、行列偏移 |

## 复算与回归

从仓库根目录运行，离线分析使用 Python 3.13 以上的标准库。

```sh
python -B -m unittest discover -s engine/tests/imaging_next/raw_origin -v
python -B engine/tools/imaging_next/raw_origin/run_origin.py --replay engine/tests/imaging_next/raw_origin/observations.jsonl
```

新环境复现实验时 `BUILD` 指向仓外新目录，`LIBRAW` 指向仓库准备脚本校验过的
0.22.3 源码和完整 overlay。默认只注册本候选的测试。独立 CI 显式指定
`-DRAW_ORIGIN_INCLUDE_PHASE_TESTS=ON` 才注册原基线测试，同时需构建 `raw_phase` 目标。

```sh
cmake -S engine/tools/imaging_next/raw_origin -B "$BUILD" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DSPEKTRALAB_LIBRAW_SOURCE="$LIBRAW" -DSPEKTRALAB_LIBRAW_OPENMP=ON
cmake --build "$BUILD" --target raw_origin --parallel 2
ctest --test-dir "$BUILD" -R '^raw_origin_' --no-tests=error --output-on-failure -V
```

原生回归会独占新建 `$BUILD/origin-evidence`，逐格对照仓内记录，不可沿用旧目录。
首采使用相同 `run_origin.py --probe ... --out ...` 入口，省略当时尚不存在的对照文件。
如有错误，保留现场和日志并停止。
