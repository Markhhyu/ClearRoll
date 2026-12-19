"""Balanced stock-host runs, no photos or paths in the result."""
import argparse
import json
from pathlib import Path
import tempfile
import traceback

from capture import Study, clock, generated, ms, ORDERS, require, sheet, tm


def paired(s, path, crops, count, k, observed=True, external=True):
    """Fresh process per arm, never inside the request loop."""
    pairs = []
    for i in range(count):
        order = ORDERS[i % 4]
        indices = list(range(8))[::(-1 if i % 2 else 1)][:k]
        row = dict(order=order, reverse=bool(i % 2))
        ref = None
        for arm in order:
            pre = s.obs.bracket() if external else None
            start = clock()
            data, out = s.stock(path, crops, indices, arm, observed)
            stop = clock()
            if external:
                post = s.obs.bracket()
                data.update(pre=pre, post=post, gap=(stop-start)*1000, overlap=0)
            data["envelope"] = (stop-start)*1000
            if ref is not None:
                require(ref == out, "coverage-parity")
            ref = out
            row[arm] = data
        pairs.append(row)
    return pairs


def overhead(s, path, crops):
    pairs = []
    for i, order in enumerate(ORDERS):
        row = {}
        for arm in order:
            ref = None
            group = {}
            for mode in (["clean", "observed"] if i in (0, 3) else ["observed", "clean"]):
                data, out = s.stock(path, crops, [0, 1], arm, mode == "observed")
                require(ref is None or ref == out, "observer-parity")
                ref = out
                group[mode] = data
            row[arm] = group
        pairs.append(row)
    return pairs


def run(s, scenes, task):
    path, crops = sheet(s.work, generated(scenes))
    if task == "overhead":
        return overhead(s, path, crops)
    if task == "calibrate":
        a, ref = s.stock(path, crops, [0, 1], "A", ep="cpu")
        b, out = s.stock(path, crops, [0, 1], "A", ep="cpu")
        require(out == ref, "cpu-parity")
        return [a, b]
    return paired(s, path, crops, 8, int(task))


def report_error(exc):
    # Codes and line numbers only. Never print exception text, argv or RPC bytes.
    return dict(error=type(exc).__name__, lines=[x.lineno for x in traceback.extract_tb(exc.__traceback__)])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["calibrate", "overhead", "1", "2", "4", "8"])
    for key in ("build", "ort", "scenes", "output"):
        parser.add_argument(key, type=lambda x: Path(x).resolve())
    args = parser.parse_args()
    tm.launch.contain()
    start = clock()
    with args.output.open("x", encoding="utf8") as f:
        try:
            with tempfile.TemporaryDirectory(dir=args.output.parent) as folder:
                s = Study(Path(folder), args.build, args.ort, args.output.parent / "STOP")
                try:
                    result = run(s, args.scenes, args.task)
                    s.obs.guard()
                finally:
                    s.close()
            json.dump(dict(wall=ms(start), rows=result), f, allow_nan=False)
        except BaseException as exc:
            json.dump(dict(wall=ms(start), **report_error(exc)), f)
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
