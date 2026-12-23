#!/usr/bin/env python3
"""Static P0 analysis of the existing anonymous DIR-22 summaries.

Reads only the named anonymous aggregate records `controlStops22.json` and
`target22.json` in the vram directory, never raw logs, process data, private
images or a device.  Prints anonymous JSON to stdout; writes no files.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent

try:
    from . import diag23  # noqa: E402
except ImportError:
    _spec = importlib.util.spec_from_file_location(
        "_diag23_local", _HERE / "diag23.py")
    if _spec is None or _spec.loader is None:
        raise RuntimeError("cannot load diag23")
    _module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_module)
    diag23 = _module


def _panel_summary(analysis):
    return {
        "n": analysis["n"],
        "validated_by": analysis["validated_by"],
        "nodes": analysis["nodes"],
        "missing_bounds": analysis["missing_bounds"],
        "gpu_reads": analysis["gpu_reads"],
        "frequency_power": analysis["frequency_power"],
        "sampling_self_interference": analysis["sampling_self_interference"],
        "dir22_panel_summary": analysis["dir22_panel_summary"],
        "windows": analysis["windows"],
        "admission_authority": False,
        "hard_protections_relaxed": False,
        "static_synthetic_only": True,
        "measured": False,
        "no_reconstruction": True,
        "no_attribution": True,
    }


def build_summary():
    stops = diag23.ladder.read(_VRAM / "controlStops22.json")
    target = diag23.ladder.read(_VRAM / "target22.json")
    controls = []
    for item in stops:
        record = item["record"]
        panel = record["panels"][0]
        trace = {
            "floor": record["high"],
            "quietRows": record["scan"]["quiet"],
            "clocks": record["clocks"],
        }
        analysis = diag23.analyze_telemetry(panel, trace)
        controls.append({
            "key": item["key"],
            "panel": _panel_summary(analysis),
        })
    target_analysis = diag23.analyze_telemetry(target["panel"])
    return {
        "schema": "diag23-p0-summary-v1",
        "inputs": ["controlStops22.json", "target22.json"],
        "controls": controls,
        "target": {
            "required": target["required"],
            "state": target["state"],
            "gateMs": target["gateMs"],
            "panel": _panel_summary(target_analysis),
        },
        "admission_authority": False,
        "hard_protections_relaxed": False,
        "static_synthetic_only": True,
        "measured": False,
        "private_material": False,
        "raw_logs": False,
        "process_or_connection_info": False,
    }


def main():
    print(json.dumps(
        build_summary(), indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
