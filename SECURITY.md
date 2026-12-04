# 安全政策 / Security Policy

## 隐私与离线边界

- ClearRoll 的 RAW 解码、Vulkan 渲染、主体分割（ONNX / DirectML）与图库管理全部在**本机离线运行**，不会上传用户的照片或编辑记录。
- 仅在用户主动触发检查更新或使用已配置的签名内容包仓库时才会发起网络请求。
- Windows 官方发布包均附带同名 `.sha256` 校验文件，安装前请核对哈希值。

## 报告安全漏洞

如果你发现了安全漏洞（例如：
- 内容包 ZIP 安装过程中的路径穿越、签名校验绕过；
- Tauri IPC / 本地文件读写权限越界；
- 原生编解码器（LibRaw / libheif / OpenEXR / TIFF）解析恶意文件导致的内存安全问题），

**请勿在公开 Issue 中直接披露可利用细节**，请通过 GitHub 仓库的 **Security → Advisories → Report a vulnerability**（私有安全通告）提交报告，并在说明中包含：
- 受影响的 ClearRoll 版本与操作系统；
- 复现步骤或最小触发样本；
- 预期影响范围。

我们会在收到报告后尽快确认并协同修复。
