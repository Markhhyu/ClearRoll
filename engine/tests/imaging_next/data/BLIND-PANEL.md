# B3 盲评记录预检

[blind_panel.py](blind_panel.py) 用虚构记录复算打分表是否具备送人工复核的条件。
依据见[实拍、盲评与回退](../../../../docs/imaging-next/VALIDATION.md#4-实拍盲评与回退)
和[补样与补拍次序](../../../../docs/imaging-next/data/README.md#补样与补拍次序)。
工具假设预登记摘要来自独立保管的原始计划，观察者、场景、组别、左右摆位和已知退化标签已正确登记。
摘要只能核对字节一致性。这里不采集数据、不随机化、不核验身份与授权、不估算样本量，
也不读取真实清单或开启 V2。通过仅表示可以人工复核，不能据此推断用户偏好、签收科研结论或切换产品。

## 运行

Python 3.13–3.15，仅需标准库。可从任意目录指定脚本和两个文件的路径。

```text
python -B blind_panel.py PLAN.json RESPONSES.json --plan-sha256 HEX
```

`--plan-sha256` 必须完整给出一次。`HEX` 为计划原始字节的 64 位小写十六进制 SHA-256，
与回答中的 `plan_sha256` 一致。空白、换行或键序改动都需要重新核对摘要。
每个输入须为不超过 2 MiB（含）的普通本地文件，使用无 BOM 的 UTF-8 严格 JSON。
拒绝显式 UNC、特殊文件、符号链接、硬链接和链接父目录，Windows 还排除重解析点、保留名和网络驱动器。
请在稳定的本地目录运行，避免网络挂载或读取过程中替换文件与目录。
预检只读这两份输入，不联网、不写报告。标准输出只有一份 UTF-8 JSON，标准错误为空。

| 退出码 | 状态 | 含义 |
| --- | --- | --- |
| 0 | `reviewable` | 已通过预登记的表格检查，`issues` 为空 |
| 1 | `blocked` | 输入合法，汇总仍保留，`issues` 按名称升序列出全部缺口 |
| 2 | `invalid` | 参数、读取、摘要或结构错误优先，整份仅返回 `{"status":"invalid","product_eligible":false}` |

三种结果的 `product_eligible` 都是 `false`。输出不含编号和路径，小样本汇总仍需保管人确认披露范围。

## 用虚构记录复跑

在仓库根目录用 Python 执行下段代码。示例在临时目录生成输入，结束后自动清理。
这里用同一段代码计算摘要只为演示。实际复核需要事先独立保存摘要和判据。

```python
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

tool = Path("engine/tests/imaging_next/data/blind_panel.py").resolve()
plan = {
    "schema": 1, "min_observers": 1, "min_scenes": 1, "required_groups": ["G"],
    "aa_max_bp": 0, "swap_min_bp": 10000, "control_min_bp": 10000,
    "blocks": [{"id": "x", "observer": "o", "scene": "s", "group": "G",
                "primary_left": "B", "control_left": "bad"}],
}
raw = json.dumps(plan).encode("utf-8")
pin = hashlib.sha256(raw).hexdigest()
keys = ("cast", "skin", "highlights", "grain", "artifacts", "overall")
rows = [
    {"id": "x", "kind": kind, "scores": dict.fromkeys(keys, vote)}
    for kind, vote in [("primary", "left"), ("swap", "right"),
                       ("aa", "unsure"), ("control", "right")]
]
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp).resolve()
    (folder / "plan.json").write_bytes(raw)
    for answers in (rows, rows[:-1], rows + rows[:1]):
        response = {"schema": 1, "plan_sha256": pin, "answers": answers}
        (folder / "responses.json").write_bytes(json.dumps(response).encode("utf-8"))
        run = subprocess.run(
            [sys.executable, "-B", str(tool), "plan.json", "responses.json", "--plan-sha256", pin],
            cwd=folder, capture_output=True, timeout=10, check=False,
        )
        assert not run.stderr
        report = json.loads(run.stdout.decode("utf-8"))
        print(run.returncode, report["status"], report.get("issues"))
```

预期输出

```text
0 reviewable []
1 blocked ['control_absent', 'groups_short', 'missing_answers', 'observers_short', 'scenes_short']
2 invalid None
```

首轮六维各有一票 B，A/A 有一票无法判断，换边一致和退化辨别各为 1/1。
第二轮少一张退化对照，完整人数、场景、配对均为零，六维票数和换边结果仍保留。
第三轮重复提交了同一张主评表，整份拒绝。示例中的 `None` 表示输出没有 `issues` 键。
运行 `python -B engine/tests/imaging_next/data/test_blind_panel.py` 可复核更多边界。

## 如何复算

- 输入键以示例为准，逐层完全匹配。拒绝重复键、非有限数、浮点数和布尔值。
  两份 `schema` 均为整数 1。人数和场景下限均为 1 到 1,000,000，三个阈值均为 0 到 10,000 的整数基点。
- `required_groups` 非空且组名唯一。`blocks` 非空，`id` 唯一。
  编号、观察者、场景和组名均完整匹配 `[A-Za-z0-9_-]{1,40}`，区分大小写。
  每个场景只属于一个已登记组。`primary_left` 取 A 或 B，`control_left` 取 good 或 bad，右侧为另一项。
- `answers` 可空，按计划内的 `id` 和示例四种 `kind` 唯一匹配，不依赖行序。
  每张表都要填齐六维，每维仅取 `left`、`right`、`same` 或 `unsure`。缺整张计入 `missing`，
  报 `missing_answers`，不补造无法判断票。
- `coverage` 只用四张齐全的区块统计独立观察者、场景和二者配对。重复裁剪仍计入区块数与票数。
  全局不足分别报 `observers_short`、`scenes_short`。每个预登记组独立使用同样的两项门槛，
  任一不满足就计一个不足组，含没有区块的组。有不足组报 `groups_short`。
- `dimensions` 只汇总主评六维，按左右还原 A/B，保留相同和无法判断。主评和各项对照都采纳不完整区块中已收到的有效表。
  `controls` 只看 `overall`，用整数交叉乘积比较，等于阈值通过。分母为零时该项只报缺失。

| 对照 | 分子与分母 | 未达标 | 无分母 |
| --- | --- | --- | --- |
| A/A 位置偏差 | 左右票数之差的绝对值 / 全部 A/A 表 | 高于上限报 `aa_bias` | `aa_absent` |
| 换边一致率 | 换边前后明确选择同一方 A 或 B，或两次均相同的数量 / 同时收到主评和换边的区块数 | 低于下限报 `swap_inconsistent` | `swap_absent` |
| 退化辨别率 | 选择 good 的数量 / 全部退化对照表 | 低于下限报 `control_weak` | `control_absent` |

所有对照的分母都保留无法判断票。两次都选无法判断也不计为换边一致。
