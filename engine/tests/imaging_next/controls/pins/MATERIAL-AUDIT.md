# R4-03 · 材料目录一致性只读审计

`audit_material_catalog.py` 用 Python 3.10+ 标准库核对材料索引、胶片与相纸配置及二进制查找表（LUT）。它同时报告严格字节和统一换行两种结果，便于分清哪些配置仅差换行，哪些文件确实损坏。它不会修订索引或替换现有校验工具。

## 运行与判读

从仓库根目录运行以下 PowerShell 命令。可将 `py -3` 换成对应的 Python 解释器。

```powershell
$src = 'engine/tests/imaging_next/controls/pins'
py -3 -B -X utf8 "$src/test_material_catalog_audit.py" -v
py -3 -B -X utf8 "$src/audit_material_catalog.py" --resources engine/resources
py -3 -B -X utf8 "$src/audit_material_catalog.py" --resources engine/resources --policy strict
Write-Output "strict_exit=$LASTEXITCODE"

$report = Join-Path $env:TEMP ("r4-03-audit-" + [guid]::NewGuid().ToString('N') + '.json')
py -3 -B -X utf8 "$src/audit_material_catalog.py" --resources engine/resources --policy both --report $report
Write-Output "both_exit=$LASTEXITCODE report=$report"
py -3 -B -X utf8 -c "import sys; sys.path.insert(0, r'$src'); import audit_material_catalog as audit; r = audit.audit_catalog('engine/resources'); print(r['policy'], r['exit_code'], sorted(r['policies']))"
```

| 选择 | 通过条件 | 当前 B0 文件为 LF 时的退出码 |
| --- | --- | --- |
| `newline`（命令行与 Python 默认） | 配置原始字节命中摘要，或仅统一转换一次 LF 与 CRLF 后命中 | 0 |
| `strict` | 所有配置原始字节命中摘要 | 1 |
| `both` | 两种策略都通过 | 1 |

两种策略都要求目录、配置和 LUT 完整。退出码 0 表示所选策略通过，1 表示发现一致性问题，2 表示参数、资源根目录、报告写入或其他执行错误。指定 `--report` 后，即使退出码为 1 也会写出完整报告。目标父目录须已存在且位于资源树及相邻 `resources_product/` 之外。工具先在目标目录写临时文件，再原子替换报告。写入失败时保留原报告。

`audit_catalog(resources, policy=DEFAULT_POLICY)` 与命令行报告都包含 `policies.strict`、`policies.newline` 和 `comparison`。先看共同失败项，再对照 `comparison.newline_only_checks` 中仅换行不同的配置引用。终端只展开所选失败策略的前 40 项。

## 检查范围

- JSON 解析保留键值顺序。发现重复键会记录对象路径、键名和出现位置，拒绝整个文档。即使值相同、重复发生在数组或嵌套对象中，`parse_json_document` 也不会返回折叠后的对象。无效 UTF-8、非法 JSON、超深嵌套和非标准常量均会报告错误。
- 检查索引版本、配对与色彩空间、文件名、条目字段和 16 位十六进制摘要。按目录校验器的规则先查 `resources/profiles/`，再查相邻的 `resources_product/profiles/`。打包后运行时读取合并后的配置。存在 `derived_from` 时核对一层基材及对应的 `<role>_base_hash`。
- 配置先比对 FNV-1a 64 原始字节摘要。仅在未命中时尝试统一换行。混合换行、单独 CR 和其他内容改动都不能借此通过。原始字节命中时仍检查 JSON 和别名。
- LUT 按文件分组，逐条核对引用。检查原始字节摘要、按精度计算的长度、边长 65 及三通道有限且递增的定义域。共享表缺失或损坏会列出全部受影响的引用。

## 复核证据与限制

[上一轮八组反例](README.md) 中，旧校验器在坏引用位于重复键前项时漏报。新审计对两种顺序都报告 `duplicate-key`。原合成表为全零，长度合法但表头无效，新审计同时覆盖该项。旧的重写工具遇到重复键和过期摘要仍可能折叠索引。所有带写入的复现仅在临时合成副本执行。

B0 索引 SHA-256 为 `36b1fc942f33b88fa1bc4fc6bb255c0ccf1f1853014cda3df07e6cfd657307be`。共 11 对材料、22 个条目、12 张 LUT（10 张共享）、14 份配置、44 次直接配置引用。LF 副本的 44 次差异均可由统一换行解释。只把配置转换成 CRLF 后，严格策略也通过。对 27 份输入文件逐一复核 SHA-256，审计前后均相同。

本工具核对目录和字节身份。文件链接仍由操作系统解析，应使用来源已知的隔离副本。本次未验证色彩标定、渲染画质或 GPU 性能。B2 历史失败仍保留。
