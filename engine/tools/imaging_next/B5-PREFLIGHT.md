# B5 逐路线证据缺口预检

在提交[逐路线复核](../../../docs/imaging-next/WORK.md#route-signoff)前，用 `preflight.py` 查漏填、缺证据、缺复核和错误豁免。只检查文件中声明的路线。`ready_for_review` 表示记录已填齐，可交复核。所有结果的 `product_eligible` 都是 `false`。

工具离线运行，只读指定的普通本地文件。所有标识均作为文本处理，不打开证据、不联网、不需要凭据、不写报告。它无法核实身份独立性、证据真伪、授权或质量，也不决定 B5 签收、路线准入或产品资格。[看板](../../../docs/imaging-next/BOARD.md)上的决定仍需人工登记。诊断特批另议，V 系列及未列出的候选不在本版范围内。

## 运行一个合成示例

Windows 和 Linux 均使用 Python 3.13–3.15，只需标准库。在仓库根目录将下面的内容保存为 `routes.json`，采用无 BOM 的 UTF-8。

```json
{
  "schema": 1,
  "routes": [
    {
      "task": "P1",
      "author": "alpha",
      "reviewer": "beta",
      "scope": "仅用合成网格检查构图",
      "checks": [
        {"gate": "B1", "state": "verified", "evidence": "grid-replay"},
        {"gate": "B2", "state": "verified", "evidence": "grid-negative"},
        {"gate": "B3", "state": "na", "evidence": "synthetic-input"},
        {"gate": "B4", "state": "na", "evidence": "scope-limit", "reason": "不评估性能"}
      ]
    }
  ]
}
```

运行以下命令，唯一参数为文件路径。

```sh
python -B engine/tools/imaging_next/preflight.py routes.json
```

P1 的 B3 允许填 `na`，示例漏填了理由。退出码为 `1`，标准错误为空，标准输出只有一份 JSON。

```json
{"status":"blocked","product_eligible":false,"routes":[{"task":"P1","status":"blocked","issues":[{"gate":"B3","code":"reason_missing"}]}]}
```

在 B3 对象内补上 `"reason": "仅使用合成输入"` 后复跑，退出码为 `0`，总状态和 P1 的状态均为 `ready_for_review`，`issues` 为空数组。

## 输入与缺口

文件最多 1,048,576 字节。使用严格 JSON，各层键唯一，只允许下表中的字段。禁止非有限数和未配对的代理码位。枚举值区分大小写，不去空白。可选字段如提供必须是字符串，按 `str.strip()` 去掉两端空白后为空视作缺失。

| 对象 | 必填字段 | 可选文本字段 |
| --- | --- | --- |
| 根 | `schema` 只能是整数 `1`，`routes` 为非空数组 | 无 |
| 路线 | `task` 全文件唯一，`checks` 为数组，可为空 | `author`、`reviewer`、`scope` |
| 检查 | `gate` 在该路线内唯一，`state` 为 `verified`、`blocked` 或 `na` | `evidence`、`reason`、`unlock` |

所有路线都要逐行填写 B1–B4，只有 A1 还要填写 B0。允许豁免的项也必须有记录。

| `task` | 必须验证的项 | 可说明理由填 `na` 的项 |
| --- | --- | --- |
| A1 | B0–B4 | 无 |
| L1 | B1–B4 | 无 |
| P1、G1 | B1、B2 | B3、B4 |
| S1、C1、D1、D2 | B1、B2、B3 | B4 |

- 路线信息缺失分别报 `author_missing`、`reviewer_missing`、`scope_missing`。作者和复核人均非空且去掉两端空白后 `casefold()` 相同，报 `self_review`。这些问题的 `gate` 为 `route`。
- 整行缺失只报 `missing`。已有行缺 `evidence` 报 `evidence_missing`。证据可以是边界或阻断依据的标识。
- `blocked` 总报 `blocked`，缺阻断原因或解锁条件分别加报 `reason_missing`、`unlock_missing`。
- `na` 用在必需项时报 `required_na`。任何 `na` 缺理由都报 `reason_missing`。

## 结果与退出码

| 退出码 | 总状态 | 含义 |
| --- | --- | --- |
| 0 | `ready_for_review` | 所有申报路线的 `issues` 均为空 |
| 1 | `blocked` | 至少一条路线存在缺口。各路线独立判定，列出全部缺口 |
| 2 | `invalid` | 参数、读取、解析或结构有误。整份拒绝，优先于缺口报告 |

路线按 `task` 升序，每条路线的 `issues` 按 `(gate, code)` 字符串升序。退出码为 2 时固定返回 `{"status":"invalid","product_eligible":false,"routes":[]}`，不回显路径、输入文本或异常。

仅运行本模块的合成测试可执行以下命令。

```sh
python -B engine/tools/imaging_next/test_preflight.py
```
