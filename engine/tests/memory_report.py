"""RFC-020 §3's acceptance probe: the engine gives memory back, and says what
it holds.

Check accounting on the Vulkan engine and the pool after a frame switch.

    python3 engine/tests/memory_report.py            # fast: the default sizes
    python3 engine/tests/memory_report.py --large    # the RFC's 102 -> 24 MP

  frame switch   open a big frame, render it, release it, open a small one --
                 and the pool is measured *between* the open and the render,
                 which is the only moment the trim is the last thing that ran.
  parity of use  the report's own arithmetic: `pool.total` partitions into
                 live + free + pending, and `total_bytes` is the two top-level
                 blocks summed. A report nobody checks is a number, not an
                 instrument.

Also `--dylib PATH`, which is how the frame-switch check is shown to be able
to fail: point it at a pre-RFC-020 build and the pool does not come back. The
same run against both engines is the evidence; a green run alone is not.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_ctypes  # noqa: E402

MB = 1 << 20
GB = 1 << 30

failures = 0


def check(ok: bool, what: str, detail: str = "") -> None:
    global failures
    print(f"{'ok  ' if ok else 'FAIL'}  {what}{('  -- ' + detail) if detail else ''}")
    if not ok:
        failures += 1


def mb(n: float) -> str:
    return f"{n / MB:,.0f} MB"


def frame(h: int, w: int) -> np.ndarray:
    """A frame with something in it: a gradient, so no kernel sees a constant
    and shortcuts. The values do not matter, the *size* does -- everything
    here is about planes of a given shape."""
    row = np.linspace(0.05, 0.9, w, dtype=np.float32)[None, :]
    col = np.linspace(0.9, 0.05, h, dtype=np.float32)[:, None]
    grey = (row * col).astype(np.float32)
    return np.repeat(grey[:, :, None], 3, axis=2)


def partitions(report: dict) -> None:
    """The report's own arithmetic, checked rather than assumed."""
    pool = report["pool"]
    parts = pool["live_bytes"] + pool["free_bytes"] + pool["pending_bytes"]
    check(parts == pool["total_bytes"],
          "pool partitions",
          f"live {mb(pool['live_bytes'])} + free {mb(pool['free_bytes'])} + "
          f"pending {mb(pool['pending_bytes'])} = {mb(parts)} "
          f"against total {mb(pool['total_bytes'])}")
    check(pool["live_buffers"] + pool["free_buffers"] + pool["pending_buffers"] == pool["buffers"],
          "and by count", f"{pool['buffers']} buffers")
    check(report["total_bytes"] == pool["total_bytes"] + report["persistent"]["bytes"],
          "total_bytes is the two blocks summed",
          f"{mb(report['total_bytes'])}")
    # The session rows are a breakdown *of* `persistent`, which is the one
    # relationship a consumer can get wrong by adding instead of nesting.
    rows = report["persistent"]["sessions"]
    check(sum(r["source_bytes"] for r in rows) == report["persistent"]["source_bytes"] and
          sum(r["cached_negative_bytes"] for r in rows) == report["persistent"]["cached_negative_bytes"],
          "persistent.sessions is the breakdown of persistent",
          f"{len(rows)} session(s)")


def frame_switch(engine, big: tuple[int, int], small: tuple[int, int]) -> dict:
    """The acceptance: a big frame's pool does not survive into a small one."""
    print(f"\n--- frame switch: {big[1]}x{big[0]} -> {small[1]}x{small[0]} ---")
    session = engine.open(frame(*big))
    _rgba, result = session.render("full")
    after_full = engine.memory_report()
    print(f"    full render {result.elapsed_ms:,.0f} ms; pool {mb(after_full['pool']['total_bytes'])}, "
          f"high-water {mb(after_full['pool']['frame_high_water_bytes'])}, "
          f"persistent {mb(after_full['persistent']['bytes'])}")
    check(after_full["pool"]["total_bytes"] > 0, "the big render left a pool",
          mb(after_full["pool"]["total_bytes"]))
    session.close()

    small_session = engine.open(frame(*small))
    # Measured here, between the open and the render: the trim on a frame
    # switch is the last thing that has run.
    after_switch = engine.memory_report()
    kept = after_switch["pool"]["total_bytes"]
    print(f"    after the switch, before rendering: pool {mb(kept)}")
    small_session.close()

    # Nothing in the shipped engine may leave the big pool behind. The bound
    # is generous on purpose -- what is being checked is that the *planes*
    # went, not the last few megabytes of constant uploads.
    check(kept <= after_full["pool"]["total_bytes"] // 10,
          "the pool came back on the frame switch",
          f"{mb(kept)} left of {mb(after_full['pool']['total_bytes'])}")
    return after_full, after_switch


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--large", action="store_true",
                        help="the RFC's own sizes: 11656x8742 (~102 MP) and 6000x4000")
    parser.add_argument("--dylib", type=Path, default=None,
                        help="an engine to probe instead of the freshly built one")
    args = parser.parse_args()

    big, small = ((8742, 11656), (4000, 6000)) if args.large else ((1300, 1700), (700, 1000))
    print(f"engine: {spk_ctypes.resolve_library(args.dylib)}")
    started = time.time()

    with spk_ctypes.Engine(dylib=args.dylib) as engine:
        print(f"build:  {engine.build_info}")
        print("\n--- the report on an empty engine ---")
        idle = engine.memory_report()
        print(json.dumps(idle, indent=2))
        partitions(idle)

        if not args.large:
            # Small sizes for the default run: the point is the plumbing, and
            # 102 MP makes this a two-minute probe. The bit above -- and the
            # `--large` run -- are what the RFC's numbers come from.
            print("\n--- a small render, to give the report something to say ---")
            session = engine.open(frame(*small))
            session.render("live")
            session.render("full")
            session.close()
            partitions(engine.memory_report())

        if args.large:
            frame_switch(engine, big, small)

    print(f"\n{time.time() - started:,.1f} s, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
