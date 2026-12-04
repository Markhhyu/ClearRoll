## 变更摘要 / Summary

<!-- 用 1–3 句说明这次改动解决了什么问题或新增了什么能力。 -->

## 验证汇报 / Verification

<!-- 请如实填写以下三块，切勿把“应该没问题”写成“已验证”（见 AGENTS.md 与 docs/VERIFY-CHECKLIST.md）。 -->

### 1. 做了什么（命令、通过数、实测数据）
- 

### 2. 没做什么（缺设备、缺样张或未触发的 CI）
- 

### 3. 维护者怎么自己核对（具体步骤与预期结果）
- 

## 检查清单 / Checklist

- [ ] 仅包含本次需求相关的最小改动，无本地绝对路径、主机名、代理端口或私密凭据
- [ ] 如改动了物理参数（曲线、密度、颗粒、光晕等），已在 profile 元数据与说明中写明官方/论文出处（或标注 `estimated`）
- [ ] 如改动了宿主/前端 wire 契约，已同步更新 `API-SPEC-callable-render-service.md` / `desktop/HOST-PROTOCOL.md` / `desktop/src/shared/protocol.ts`
- [ ] 如涉及发版，已运行 `node scripts/check-versions.mjs` 确认 6 处版本号一致（日常修复不改版本号）
