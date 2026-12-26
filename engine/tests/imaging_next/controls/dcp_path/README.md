# RAW-04 合成路径夹具

范围和停止条件见 [PLAN](PLAN.md)。目标是识别解码路径和表应用各自的可观测差值。仅适用这组内置字节和配套版本。离线自测和采集分开，设备采集由主控完成。

## 调用

从本目录以锁定 Python 运行，下面省略外层实验门禁、构建核对与设备看护。实际测试从仓库根指定本目录即可。

```text
python -B dcp_path.py fixture <new_inputs>
python -B dcp_path.py capture <X|T> <arm> <host> <resources> <inputs> <new_arm_dir> [--timeout 90]
python -B dcp_path.py check <X|T> <arm> <inputs> <arm_dir>
python -B dcp_path.py verify <inputs> <root>
python -B -W error::RuntimeWarning -m unittest discover -s engine/tests/imaging_next/controls/dcp_path -p test_dcp_path.py -v
```

- `fixture` 仅生成 `source.dng`、`active.dcp`、`identity.dcp`、`wrong.dcp`，不存在 `missing.dcp`。先独立读回 IFD0，再比 [四份冻结摘要](dcp_fixture.py)。前 32 行是中性坡度，中间 32 行是四块 RGB，底部 32 行为斜线，全部采用整数 RGGB 采样。
- 目录均为工作树外本地独立目录。先 X 后 T，各依次为 `G0 C0 Cplus Gplus Gz Gw R`，每项一次 `capture`，输出到 `<root>/<X|T>/<arm>`。X 为原版，T 为同版仅增加记录的副本。主控检查两个二进制与配套资源、依赖、精确设备身份、环境、执行次序和冷启动。任一异常停批，禁止拼批。
- `capture` 只启动一个 `<host> --resources <resources> --log-level error`，继承受控环境，显式设 `SPEKTRAFILM_GPU_DEMOSAIC` 为 1 或 0，X 清除 `CR_RAW04_TRACE`，T 指向刚建的空目录 `<arm_dir>/T`。墙钟超时杀当前宿主，外部看护仍应覆盖整个进程树。按行持续排空 stderr，按帧读取 stdout 和事件。结束后执行同一 `check`。超时、缺件、错误、未排空、非零退出、非预期 RPC 或像素差异不放行。
- RPC 串行发 `hello`、`open`。R 后续按计划在同一会话调用 `redecode`。每步都额外读 `get_params` 和三个输出，最后 `close`、`memory_report`、`shutdown`，并读到 EOF。每个普通臂 9 次 RPC，R 为 29 次。每构建 11 组、33 帧。首个源的 revision 为 0，R 只应有四次成功安装，缺文件请求取前后观测，不能由客户端序号代替。
- `check` 只核一臂并输出 JSON。含 mode、arm、device、raw_config、frames。device 包含 gpu、math_mode、working_precision、render_core、vulkan_api_version、engine、version 和 host_version。frames 每步按 RPC 方法列完整负载 SHA256。X/T 的 version 只允许编译时间字段不同。两份程序路径须不同，资源路径相同。
- 预审后补强了两项。全批没有 progress_id，任何额外事件和离线非整数零的事件数均拒绝。`timings_ms.raw` 中的 fused_pack、openmp_enabled、workers 属于有效配置，随每步的 raw_config 保存。同路冷开和重开、X 和 T 均须相同。缺文件步复用上一步配置。跨解码路径单列。
- `verify` 逐臂复核并比对 14 份回执，stdout 输出汇总 JSON。没有设备调用。全部数值按零起点 y、x、R/G/B 记录，最坏并列项同时给出四个有符号差。最大值为零用 all_zero 表示本项全部分量并列。每出口按 12,288 像素、36,864 个 RGB 分量报告，alpha 另核为全满。路径差为零按本样本无法区分报告。两个显示出口各自计量。

## 交接文件

本地每臂保留以下证据。目录下的原始回执、stderr 和像素不用于共享报告。

| 文件 | 内容 |
| --- | --- |
| `stage` | ASCII start、rpc01 至 rpc09 或 rpc29、drained。drained 仅指已结束读写 |
| `receipt.json` | mode、arm、inputs、command、gpu_allowed、rpc、process。rpc 为有序 request、reply、payload 摘要，process 含超时、退出、流排空及异常计数 |
| `stderr.bin` | 本轮合成宿主的原始 stderr，包括可用的 Vulkan 初始化输出，按行复核与 SHA256 对照 |
| `<step>.linear.f32` | render_linear_print，live PV2，线性 ProPhoto RGB，紧密小端，行 1536 字节 |
| `<step>.view.u16` | render_view，full PV2，sRGB RGBA16，小端，行 1024 字节 |
| `<step>.source.u8` | render_source，full PV2，独立原图 sRGB RGBA8，行 512 字节 |
| `T/<i>.json` | T 成功换源的实测观测，10 份。普通臂 i=0，R 为 0 至 3 |
| `T/<i>.pre.f32`、`T/<i>.post.f32` | 5 次 CPU 侧车处理前后各 1 份，格式同 linear |
| `T/<i>.look.f32` | 各有效表实际四项，共 4 份，每份 48 字节 |
| `T/missing.json` | 仅 R。before、after 为源版本 1，installed_before、installed_after 为已安装数 2，staged_before、staged_after 为进入分段解码数 2 |

T 合计 25 个附件。观测 JSON 必需 i、source_revision、gpu_enabled、profile、w、h、pv、headroom、half、bayer、rcd、malvar、cpu、algorithm、interpolations、prepared、prepared_at、changes、hue_pixels、look_pixels、dual、lens、opcodes、wb 和 matrix。额外字段供主控交叉核验。GPU 的 wb 取 wb_norm，CPU 取 post_scale_pre_mul，均 4 项。GPU 矩阵 9 项，CPU 矩阵 12 项。两路径的同类参数分别要求一致。CPU 五次侧车前须同位，使用 AHD 等实际入口名称，不以 user_qual 或计时判定。独立外核必须检查预期 AHD 实际命中、真实 RCD 分派与收尾、原始参数位、上传、告警和设备回执。

## 限定

- WB 与整份矩阵由观测小数先舍回有效 FP32，拒绝非有限数和非正 WB。取矩阵前三列，再以双精度判秩并排除单位阵。保留原 JSON 数值作同路核对，完整位模式仍由主控复核。
- 同一输入上，Gplus 预判有效表后绕过 GPU Bayer，Cplus 在 CPU 侧车处加载。G0 与 C0 相差整条解码路径，不能把差全归给某个插值核。只有 C0 和 Cplus 的上游全部一致，才报告固定表的直接差。Gw 若被应用，仅表示宿主容许这份型号不符的表。
- CPU 预表 RGB 限在 [0,1]。当前桥接矩阵为恒等，线性 2.5D 表所有节点只把 HSV 明度乘 0.5，故逐分量旁算为输入乘 0.5。规定绝对误差 ≤ 1e−6，并要求不应用和重复应用的旁算可被排除。该验证不涵盖一般 DCP。
- X 无内部观测。R 在公开参数与像素之外不能证明隐藏机身提示保留，原版 open 会注入 camera_model_hint，重解码通过 get_params 取回的公开字段未包含它。胶片与 SSF 固定关闭，不进行机身签收。同步修改全部文件、程序和口径的共同错误不能仅靠跨臂相等排除。合成通过不代表机身认可、真实照片的画质收益或默认设置变更。
