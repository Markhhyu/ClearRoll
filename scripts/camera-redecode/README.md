# 同一份 F01 升档后的机型识别

**C1-RAW-I1 · 采集前登记**　[同帧设计](../../docs/imaging-next/CAMERA-RAW-R4.md)中的 A0–A2。产品 `073a7ad7195c9939ae7f5f52f26ca4d997377149`，研究 `80f4948a`，静态评审 `d8c41249`。与静态冻结的 `05eefb82` 比对，引擎和构建入口未变。一个 GitHub 托管 Linux 作业、一个软件 Vulkan 设备、合成单图、直接宿主协议。只回答同源全幅终点的自动选型是否一致。不涉及实拍、导出、预取、桌面实际触发率或产品修改。

## 冻结判据

- B1 使用[原 F01 定义](../../engine/tests/imaging_next/controls/camera_probe/FILES.md)和该文件的固定摘要。只写入 F01，128×96 RGGB，SONY / ILCE-7M4。若规范化后没有得到 Sony / ILCE-7M4、未进入预期 Bayer 路径、关闭对照发生变化或旧版本不能读回，停止相应归因。旧批及其停止决定保持不变。
- B2 保持处理版本 2、原片白平衡、compatible16、无镜头及配置干预、内置 50D 和 2383、手动 0 EV、固定种子、关闭随机颗粒。完整请求取自 [B1](../../engine/tests/imaging_next/controls/camera_probe/b1_evidence.py)，仅改响应和半幅标志。禁止在请求手填提示。A0 全幅冷开。A1 半幅冷开后原句柄升档。A2 仅多一次同设置半幅重算，随后全幅重解码。A2 是协议级反例，桌面可能合并同设置请求。
- B3 仅上述合成探索组。原版 M 和只读观测版 T 各十个冷进程，分别在关闭、显式 A7 IV、自动下按 A0、A1、A2 顺序执行，最后重复 A0 自动。每次只打开一份文件，读回每步状态，最终采一份解码显示帧和一份完整 RGBA16 胶片帧。B4 不做性能比较。同一作业串行，单进程 115 秒，整组上限 480 秒。沿用研究线 Linux [预算检查](../composition-study/capture.py)，可用内存至少 6 GiB，进程采样高水位至多 2560 MiB。超限、诊断故障、通信或排空失败立即中止。一次采集，不拼批，不重跑既有 GPU 实验。
- 复核人先冻结判据，采集后独立从原始记录复核。A1 须见升档成功。A2 的宿主会话编号不变，源修订 0 → 1 → 2，重算后仍为原句柄，随后新建句柄。T 记录真正的提示键、会话提示、管线选项和匹配结果。关闭应为空，显式始终为 A7 IV。自动直开和升档应识别 A7 IV。只在重建前提示及选型正确、重建后缺键且提示与选型都为空、请求仍为自动时支持丢失假设。若提示和选型均保留则反驳，其他结果单列。
- 机型一致性与像素影响分判。禁止用元数据、回执中的自动模式或出图相同推断机型。只有 M/T 同格、冷开重复、同一解码源、关闭和显式跨路均逐位稳定，自动输出与对应显式或关闭对照一致，且正负控能分开，才报告本帧的像素影响。记录 RGB 至少一通道不同的像素数及最大绝对码值差。未满足时不作颜色归因。保留全部失败证据。该验证不重新签收整套 C1，不启动 C2。

## 采集后的复核入口

[采集作业](https://github.com/Markhhyu/ClearRoll/actions/runs/52483512942/job/162363716746)已结束。工作流已移除构建和采集步骤。原始工件存续期间，在仓库根目录将 `$input` 指向[工件](https://github.com/Markhhyu/ClearRoll/actions/runs/52483512942/artifacts/18128807715)解压后含 `batch.txt` 的目录。复算与反例使用研究线锁定的 Python 环境。以下命令不启动宿主。

```bash
python -B scripts/camera-redecode/independent.py "$input" > "$RUNNER_TEMP/audit.json"
python -B scripts/camera-redecode/replay.py "$input" > "$RUNNER_TEMP/replayed.json"
cmp "$RUNNER_TEMP/replayed.json" "$input/result.json"
cmp "$RUNNER_TEMP/replayed.json" docs/imaging-next/CAMERA-RAW-R4.json
python -B scripts/camera-redecode/receipt.py "$RUNNER_TEMP/audit.json"
python -B scripts/camera-redecode/controls.py "$input"
```

`independent.py` 用标准库读取 RPC、进程记录、句柄和矩阵观测、源图及渲染二进制，不读取 `result.json`。对照脚本 `controls.py` 只修改临时副本，每次只改一个条件，验证 `replay.py` 拒收后恢复。工件过期后，无参数的 `receipt.py` 只能校验[保留汇总](../../docs/imaging-next/CAMERA-RAW-R4.json)，不能替代原始记录复核。
