"""Compare recorded installed-app measurements with the desktop reference budget.

This script does not run benchmarks or fill missing measurements. Give it JSON
with source (commit, optional patch_sha256), system (OS, GPU, test frame width,
height, source_format), and measurements keyed by the names below. Every
measurement gives value, scope and a reference to the real log/file used.
"""
import argparse
import json
import math
import re
from pathlib import Path

# Explicit units: bytes are decimal MB for the installer, MiB-derived for GPU.
BUDGETS = {
    "open_to_live_ms": (1800, "installed-ui"),
    "live_render_ms": (350, "installed-ui"),
    "slider_fit_ms": (100, "installed-ui"),
    "full_view_ms": (400, "installed-ui"),
    "tiff16_export_ms": (1500, "installed-ui"),
    "batch_three_tiff_ms": (8000, "installed-ui"),
    "installer_bytes": (220_000_000, "installer-file"),
    "peak_vram_bytes": (4 * 1024 ** 3, "installed-ui-device-peak"),
    "idle_queued_render_count": (0, "installed-ui-idle"),
}


def reference_machine(system):
    return (str(system.get("os", "")).lower().startswith("windows 11")
            and "rtx 4070 laptop" in str(system.get("gpu", "")).lower()
            and (system.get("width"), system.get("height")) in ((7028, 4688), (4688, 7028))
            and str(system.get("source_format", "")).lower() == "arw")


def audit(source, system, measurements):
    commit = str(source.get("commit", ""))
    patch = source.get("patch_sha256")
    if not re.fullmatch(r"[a-fA-F0-9]{40}", commit):
        raise ValueError("source.commit must identify the full Git commit")
    if patch is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", str(patch)):
        raise ValueError("source.patch_sha256 must identify the exact patch when provided")
    is_reference = reference_machine(system)
    metrics = {}
    for name, (limit, required_scope) in BUDGETS.items():
        item = measurements.get(name) or {}
        value, evidence, scope = item.get("value"), item.get("evidence"), item.get("scope")
        recorded = (isinstance(value, (int, float)) and not isinstance(value, bool)
                    and math.isfinite(value) and value >= 0 and isinstance(evidence, str)
                    and bool(evidence.strip()))
        if not recorded:
            metrics[name] = {"limit": limit, "required_scope": required_scope, "verdict": "not_measured"}
            continue
        if scope != required_scope or (name != "installer_bytes" and not is_reference):
            verdict = "not_comparable"
        else:
            verdict = "meets_budget" if value <= limit else "exceeds_budget"
        metrics[name] = {"limit": limit, "required_scope": required_scope,
                         "value": value, "evidence": evidence, "scope": scope, "verdict": verdict}
    return {
        "schema_version": 1, "source": source, "system": system,
        "matches_reference_machine": is_reference, "metrics": metrics,
        "all_budgets_met": all(row["verdict"] == "meets_budget" for row in metrics.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurements", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    raw = json.loads(args.measurements.read_text(encoding="utf-8"))
    doc = audit(raw["source"], raw["system"], raw["measurements"])
    with args.report.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(doc, file, indent=2, ensure_ascii=False)
        file.write("\n")


if __name__ == "__main__":
    main()
