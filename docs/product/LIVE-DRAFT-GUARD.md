# 实时巡片与并发编辑保护

本轮对应[第四版计划的单张确认与保存](ROADMAP-4.md)和[巡片反例](PHOTO-WORKFLOW-4.md#single)，基线为 `main@f31ebe02`。验证对象是照片编辑记录和当前草稿。浏览时仍可更新界面、缩略图缓存和应用偏好。

## 怎么判断能否切片

- `live_state` 的 `ready` 表示编辑器可用，`saving` 表示正在保存。自动保存计时期间，两者都无法说明草稿已经落盘。用 `pendingEdits` 查看排队中的编辑、正在写入的文档和半格来源，以及尚未处理的冲突。
- 通过 `live_focus` 打开编辑目标时，如果前一张有待存编辑，保留原片、草稿和原有的自动保存定时器。读取目标期间再检查编辑器、图库和选择。发生冲突时先处理 `conflict`，不要靠重试强行切换。
- 仅巡片或重载时，白平衡元数据、片边编号、画幅和处理状态等派生值留在内存。主动调整后仍按原流程保存。手动切片仍会尝试保存已有编辑。
- 自动人像批量预览、应用与撤销要求编辑器没有待存修改。已有记录按预览或应用当时的保存凭据逐张核对，冲突项跳过。首次创建仍检查文件是否缺失，不能由此识别期间创建又删除的历史。撤销只适用于本次会话。

## 两分钟复核

在隔离的测试资料库启用代理，导入同一张公开 RAW 的两个独立副本 A 和 B，确认两张都没有编辑记录。

1. 用 `live_focus` 依次打开 A、B，每次等待出图和至少一秒，再查 `live_state` 与资料库的 `Sidecars`。两张都不应产生编辑记录。
2. 在 A 上用 `live_grade` 预览曝光 +0.20 EV，切到 B 再切回 A。用原令牌调用 `live_apply` 应被拒绝，记录数仍为零。
3. 在 B 调曝光到 +0.75 EV，自动保存前立即请求打开 A。请求应被拒，当前仍是 B。等待原定时器后只有 B 有记录，重启桌面并打开 B，曝光仍是 +0.75 EV。
4. 在测试桥中让另一读取者先提交 B 的 −0.25 EV，再从旧编辑器调到 +1.2 EV。等待自动保存，核对 `pendingEdits` 和 `conflict`。本地草稿保留 +1.2 EV，磁盘应逐字节保持另一方的记录。

## 验证记录

- **模拟桌面**　修复前，连看两张新照片会写出两份记录，目标读取期间的调整、最后一次保存结束时新排队的调整可能丢失。另复现了人像撤销后重载又写回默认值。[切片测试](../../desktop/src/state/session-open-collection.test.ts)和[人像测试](../../desktop/src/state/portraitBatch.test.ts)分别覆盖这些交接点和等待工作区锁期间新增的草稿。
- **真实存储**　修复前，人像操作仅比对内容，会接受改动后又改回原值的过期请求。[Rust 回归](../../desktop/src-tauri/src/workspace/receipts.rs)覆盖同进程和独立子进程的 A → B → A、同值重写后的过期撤销、旧请求拒绝、文件读回和新工作区重开。
- **真实桌面**　Windows 隔离开发构建通过原生 CLI 与测试桥操作，宿主为 `0.1.0+v4.1.0`。使用 [raw.pixls.us 的 CC0 样片 6928](https://raw.pixls.us/getfile.php/6928/nice/Sony%20-%20ILCE-7M4%20-%2014bit%2014bit%20uncompressed%20(3:2).ARW)。Sony A7 IV 与日常拍摄机型一致，3300 万像素、14 位无压缩 ARW 可覆盖大图异步打开。两份副本均与原始校验值一致。上述四步通过，旧令牌、未存编辑、外部改写后重复聚焦和冲突期间的切换均被拒绝。竞争写入由同一桌面的另一份原生读取结果发起，跨进程竞争另由 Rust 子进程覆盖。
- **未覆盖**　隔离资料库没有安装 YuNet 与 Face Landmarker 内容包。自动人像批量预览实测一张跳过、零写入，冲突时拒绝进入。没有验证成功检出人脸后的完整桌面应用和撤销，也没有做画质评估。

定向回归可在仓库根目录运行。

```powershell
npm --prefix desktop run test -- src/state/session-open-collection.test.ts src/state/portraitBatch.test.ts src/state/clipboard.test.ts src/state/saveReceipt.test.ts
cargo test --locked --manifest-path desktop/src-tauri/Cargo.toml workspace::
```
