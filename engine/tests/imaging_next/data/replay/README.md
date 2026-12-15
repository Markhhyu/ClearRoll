# R4-05 · 旧作品回放与样本用途清单

`check_replay_manifest.py` 用 Python 3.10+ 标准库只读检查一份匿名 JSON 清单。它核对历史回放的版本和摘要，并检查研究、展示与封存的用途约束。它只读取指定清单，不会打开原图、侧车、许可文件或封存内容。

## 用合成数据复跑

从仓库根目录运行以下 PowerShell 命令。可将 `py -3` 换成同版本的 Python 解释器。示例在临时目录创建一份合成清单，不需要提供任何个人资料。

```powershell
$src = 'engine/tests/imaging_next/data/replay'
py -3 -B -X utf8 -m unittest discover -s $src -v
$sample = Join-Path $env:TEMP ("replay-" + [guid]::NewGuid().ToString('N') + '.json')
py -3 -B -X utf8 -c "import sys; sys.path.insert(0,sys.argv[1]); from test_check_replay_manifest import valid_manifest,manifest_bytes; from pathlib import Path; Path(sys.argv[2]).write_bytes(manifest_bytes(valid_manifest()))" $src $sample
py -3 -B -X utf8 "$src/check_replay_manifest.py" $sample
Write-Output "exit=$LASTEXITCODE"
```

合成正例应返回 0，标准输出是 JSON 报告。Python 入口为 `check_replay_manifest.check_manifest(bytes)`。退出码 1 表示内容或证据未通过，包括编码和语法错误。参数或文件读取错误返回 2。

## 清单契约

使用无 BOM 的 UTF-8 JSON。禁止重复键、未知字段、非标准常量和类型错误。匿名代号用 32 个小写十六进制字符。SHA-256 摘要用 64 个小写十六进制字符。完整示例见 [valid_manifest()](test_check_replay_manifest.py)。

顶层 `format` 固定为 `r4-05-replay-v1`，`works` 与 `samples` 均为非空数组。可选的 `hostProcessVersions` 声明宿主支持的成像版本，只允许 1 和 2，不能重复。省略时为 `[1, 2]`，空数组表示无可用版本。

### 旧作品与回放

作品记录包含唯一的 `work`、来源 `source`、许可 `license`、原始证据 `original` 和回放证据 `replay`。两侧的 `input_sha256`、`preview_sha256`、`export_sha256` 必须分别相等。版本按填入省略默认值后的结果比较，旧格式从 2 改成 3 仍会触发 `version_pair_mismatch`。

| 字段 | 省略时 | 接受值 | 未来版本 |
| --- | --- | --- | --- |
| `schemaVersion` 文件格式 | 3 | 1、2、3，保留原始声明 | 大于 3 受只读保护，不签收回放 |
| `processVersion` 成像版本 | 1 | 1、2，且宿主支持 | 大于 2 不支持 |

参照[桌面侧车解析器](../../../../../desktop/src/shared/sidecar.ts)的默认值与保护逻辑。为避免歧义，清单对显式非法字段更严格。版本必须用正整数表示，拒绝 `null`、浮点数、字符串及布尔值。整表合格并不授予旧作品覆盖写入权限。

### 样本与用途

样本沿用 [check_splits.py](../check_splits.py) 的 `sample`、`sha256`、`source`、`session`、`family`、`subjects`、`roll`、`kind`、`split`、`approved`、`history`、`training`，并增加 `use` 与 `license`。三组必须非空，样本代号与文件摘要全表唯一。同一来源、场次、家族、对象或片卷不得跨组。对象列表非空且不得重复，胶片与扫描样本必须有片卷代号。只接受布尔值 `approved=true`。

作品与样本的 `license` 均须提供 `credential_sha256` 及非空、无重复的 `uses`。旧作品回放须有 `research` 用途。样本用途如下。

| `use` | 允许的 `split` | 额外条件 | 凭据须覆盖 |
| --- | --- | --- | --- |
| `research` | `explore`、`validation` | 验证样本须未见且已排除训练重合 | `research` |
| `display` | `explore` | 禁用验证和封存样本 | `display` |
| `history_seen` | `explore` | 历史记录为 `selected` 或 `opened` | `research` |
| `sealed` | `sealed` | 未见且已排除训练重合 | `sealed` |

`validation` 和 `sealed` 必须为 `history=unseen`、`training=excluded`。作品和样本必须共用同一套匿名来源代号。验证和封存记录若与旧作品同源，或其摘要匹配任一作品原始或回放侧的输入、预览、导出摘要，工具会列出 `historical_source_conflict` 或 `historical_digest_conflict`。每条冲突给出从 1 开始的 `work_record`，摘要冲突还给出 `work_side` 和 `work_digest`。不合格作品已声明的合法来源和摘要也参与比较。探索组允许复用历史材料。

## 复核与限制

先核对整表 `passed`、`exit_code` 和 `manifest_sha256`，再看顶层 `findings`、逐条 `items` 和 `summary`。记录包含资格判定、原因和字段定位。作品还保留两侧证据和 `pairing`。单条资格不能代替整表判定。报告包含摘要，异常输入的字段名也可能出现在诊断中，请留在获准的隔离目录。

测试只用匿名合成记录。工具无法凭声明验证素材真伪、真实许可、迁移效果或封存集独立性。仍需保管人核对原始凭据与版本，继续执行[样本分组与封存规则](../../../../../docs/imaging-next/data/README.md)。
