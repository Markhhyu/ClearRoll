"""Volume and lifecycle tables. Inputs must first pass wire_summary's full replay."""

import json
import sys
from pathlib import Path
from statistics import median

import wire_summary as summary


def traffic(pairs, arm, mode):
    data = [p[mode][arm] for p in pairs]
    proofs = [d["receipts"][0] for d in data]
    result = {"counts": [sum(r["delta"][k] for r in proofs) for k in range(5)]}
    for phase, span in (
        ("cold", slice(0, 2)),
        ("warmup", slice(2, 6)),
        ("steady", slice(6, None)),
        ("all", slice(None)),
    ):
        records = [row for r in proofs for row in r["wire"][span]]
        result[phase] = [sum(r[k] for r in records) for k in (0, 2, 3)]
    return result


def details(pairs):
    report = {}
    for arm in summary.plan.ARMS:
        report[arm] = {}
        for mode in "AB":
            info = traffic(pairs, arm, mode)
            data = [p[mode][arm] for p in pairs]
            info["slow_by_image"] = [
                sum(t[0] >= 500000 for d in data[i::4] for t in d["rows"]) for i in range(4)
            ]
            info["cold_p95"] = [
                sorted(d["warm"][0][i] for d in data)[(95 * len(data) + 99) // 100 - 1] / 1000
                for i in range(2)
            ]
            info["min_response"] = [min(d["zones"][i] for d in data) for i in range(2)]
            info["stale"] = [sum(d["stale"][i] for d in data) for i in range(3)]
            info["total_us"] = [sum(t[i] for d in data for t in d["warm"] + d["rows"]) for i in range(2)]
            report[arm][mode] = info
    report["startup"] = {
        m: {label: sum(p[m][label]["stale"] for p in pairs) for label in ("B0", "S0")} for m in "AB"
    }
    diagnostic = [p["A"]["O128"]["roundtrip"] for p in pairs]
    if all(diagnostic):
        report["diagnostic"] = {
            "medians_ms": [
                [median(d[i][j] for d in diagnostic) / 1000 for j in range(2)] for i in range(6)
            ],
            "retries": sum(p["A"]["O128"]["receipts"][2]["delta"][4] for p in pairs),
            "miss_requests_bytes": [
                sum(p["A"]["O128"]["receipts"][2]["wire"][0][i] for p in pairs) for i in (0, 2)
            ],
            "max_export_gate_us": max(
                s[3]
                for p in pairs
                for m in "AB"
                for a in ("D128", "O128")
                for field in ("warm", "rows", "roundtrip")
                for s in p[m][a][field]
            ),
            "min_export_response": [
                min(p[m][a]["export"][i] for p in pairs for m in "AB" for a in ("O128", "D128"))
                for i in range(2)
            ],
        }
    return report


if __name__ == "__main__":
    source, index, count = sys.argv[1:4]
    summary.stops(json.loads(Path(index).read_text(encoding="utf8")), int(count))
    phase = "pilot" if "--pilot" in sys.argv else "main"
    print(
        json.dumps(details(summary.parse(summary.ref.read_records(Path(source)), phase)), allow_nan=False)
    )
