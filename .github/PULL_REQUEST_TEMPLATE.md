## 变更摘要 / Summary

<!-- 用 1–3 句说明这次改动解决了什么问题或新增了什么能力；如为大需求拆分的子 PR，注明所属阶段与不在本 PR 范围内的事项。 -->

## 验证汇报 / Verification

<!-- 请如实填写以下三块，切勿把“应该没问题”写成“已验证”（见 AGENTS.md 与 docs/VERIFY-CHECKLIST.md）。 -->

### 1. 做了什么（命令、通过数、实测数据）
- 

### 2. 没做什么（缺设备、缺样张或未触发的 CI）
- 

### 3. 维护者怎么自己核对（具体步骤与预期结果）
- 

## 检查清单 / Checklist

- [ ] **粒度与标准门禁**：单 PR 聚焦一件事，已通过 `node scripts/check-hygiene.mjs`、`desktop` `npm run check`（含 `eslint`/`sonarjs`/`knip`/`arch`）与对应端 `cargo clippy` / `cargo test` / `ctest`（无私密或本机路径）
- [ ] **高频交互红线**（如涉及画布/控件拖拽、笔刷、滚轮）：`pointermove` 不触发 React 重渲染、全局 store 写入、未缓存 `getBoundingClientRect()` 或整张 SVG 重建，并已补零重渲染回归单测
- [ ] **AI / 视觉能力红线**（如涉及分割、消除、自动调色）：已在多张真实难片（远景小主体、多人、杂乱背景、高像素 RAW）上实测并附可视化对比，不单凭 mock/单测过关
- [ ] **子进程与资源红线**（如涉及外部进程、日志、缓存）：已具备超时控制、父进程异常退出清理及磁盘/日志容量上限
- [ ] **物理与契约同步**：如改动物理参数已注明官方/论文出处（或 `estimated`）；如改动 wire 契约已同步 `API-SPEC-callable-render-service.md` / `desktop/HOST-PROTOCOL.md` / `desktop/src/shared/protocol.ts`
- [ ] **发版隔离**：日常修复不改 6 处版本号（发版时已运行 `node scripts/check-versions.mjs` 确认一致）
