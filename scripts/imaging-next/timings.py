"""Measure the existing node timer with independent processes and fixed B1 pixels."""

import argparse
import hashlib
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine/tests/imaging_next/baseline"))
import capture as b1


def sample(library, resources):
    sys.path.insert(0, str(ROOT / "engine/tests"))
    from spk_ctypes import Engine

    image = b1.scene()
    with Engine(library=library, resources=resources) as engine:
        backend = engine.capabilities()["backend"]
        b1.check(
            backend["render_core"] == "native-vulkan" and backend["vulkan_api_version"] == "1.2",
            "unexpected render path",
        )
        for _ in range(4):
            # New session on every render. Otherwise the negative can come from cache.
            with engine.open(image, b1.recipe("50d_2383")) as session:
                start = time.perf_counter_ns()
                frame, _ = session.render("full")
                elapsed = (time.perf_counter_ns() - start) / 1e6
                progress = session.progress()
                b1.check(progress["pct"] == 100, "incomplete render")
                nodes = sorted(progress["node_times"])
                if nodes:
                    b1.verify_nodes("default", "50d_2383", nodes)
                print(
                    json.dumps(
                        {
                            "ms": elapsed,
                            "nodes": len(nodes),
                            "gpu": backend["gpu"],
                            "sha256": hashlib.sha256(frame.tobytes()).hexdigest(),
                        }
                    )
                )


def measure(library, resources, reference):
    rows = []
    for enabled in (False, True, True, False, False, True):
        with tempfile.TemporaryDirectory(dir=library.parent) as tmp:
            env = b1.environment(Path(tmp), "default", "1.2")
            if not enabled:
                del env["SPEKTRAFILM_NODE_TIMINGS"]
            raw = subprocess.check_output(
                [sys.executable, "-B", __file__, library, resources],
                cwd=tmp,
                env=env,
                text=True,
                timeout=180,
            )
        renders = [json.loads(line) for line in raw.splitlines()]
        b1.check(len(renders) == 4, "incomplete timing series")
        for item in renders:
            b1.check(bool(item["nodes"]) == enabled, "timer did not switch")
            b1.check(item["sha256"] == reference["files"]["50d_2383.u16"]["sha256"], "timer changed pixels")
            b1.check(item["gpu"] == reference["backend"]["gpu"], "timer changed GPU")
        rows.append(
            {"enabled": enabled, "ms": [r["ms"] for r in renders[1:]], "nodes": renders[-1]["nodes"]}
        )
    off, on = (
        statistics.median(statistics.median(row["ms"]) for row in rows if row["enabled"] == mode)
        for mode in (False, True)
    )
    return {"samples": rows, "off_ms": off, "on_ms": on, "difference_ms": on - off}


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("library", type=Path)
    args.add_argument("resources", type=Path)
    options = args.parse_args()
    sample(options.library, options.resources)
