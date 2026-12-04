# 参与贡献 / Contributing to ClearRoll

欢迎提交 Issue 与 Pull Request！无论你是摄影师、色彩科学爱好者还是桌面端工程师，都可以帮助 ClearRoll 变得更好。

## 开始之前

1. **架构与协作规范**：请先阅读 [`AGENTS.md`](AGENTS.md)（含核心原则、关键陷阱与验证规范）以及：
   - 宿主协议：[`desktop/HOST-PROTOCOL.md`](desktop/HOST-PROTOCOL.md)
   - 前端分层规则：[`desktop/docs/ARCHITECTURE-RULES.md`](desktop/docs/ARCHITECTURE-RULES.md)
   - 验证清单：[`docs/VERIFY-CHECKLIST.md`](docs/VERIFY-CHECKLIST.md)
2. **成像科学红线**：
   - 胶片与相纸参数（特性曲线、光谱灵敏度、RMS 颗粒度、光晕 PSF 等）必须有厂商技术手册、论文或行业标准出处；估算模型必须显式标注 `estimated`。
   - 不要为了掩盖渲染或调色问题而篡改实测材质模型。
3. **开源许可**：
   - 代码采用 **GPL-3.0-or-later**；
   - `engine/resources/profiles/` 与衍生胶片/相纸数据采用 **CC BY-SA 4.0**。
   - 请勿引入与 GPL-3.0 不兼容的依赖。

## 本地验证（提交 PR 前）

```powershell
# 仓库卫生与版本号一致性检查
node scripts/check-versions.mjs
node scripts/check-hygiene.mjs

# 前端类型、规范、架构守卫与单元测试
cd desktop
npm run check

# Rust 单元测试
cd src-tauri
cargo test --locked
```

如改动了 C++20 / Vulkan 引擎（`engine/`），请按 [`AGENTS.md`](AGENTS.md) 与 [`docs/VERIFY-CHECKLIST.md`](docs/VERIFY-CHECKLIST.md) 运行 `build-windows.ps1` 与 `ctest`，并在 PR 描述中如实填写 **做了什么 / 没做什么 / 如何复核**。

## 提交与隐私注意

- 切勿在代码、文档或测试夹具中提交个人真实路径（如 `C:\Users\<name>`、`E:\...`）、本机主机名、代理端口、密钥或未脱敏的私人照片。
- 个人本地环境说明可写在仓库根目录的 `AGENTS.local.md`（已在 `.gitignore` 中忽略）。
