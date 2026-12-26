"""Isolated capture adapter, no GPU access on import."""
from unittest.mock import patch

import dir_capture as dc
import dir_nodes
import dir_ready
import exr09
import lifetime25
from ladder import check

ORDER = "BETTEB"


def capture(context, guard, image, dims, arm, execution, linear, record, rpc):
    pc = dc.pc
    c, tm, host = pc.c, pc.tm, pc.m.host.Host
    env, original, export = tm.env, host.segment_times, c.export

    variables = (dc.SYNC, dc.BUDGET, dc.TIMING, pc.FLAG,
                 "SPEKTRAFILM_VULKAN_BATCH_START_PX", "SPEKTRAFILM_VULKAN_SUBMIT_BUDGET_MS",
                 "SPEKTRAFILM_VULKAN_BATCH_TRACE")

    def prepared(root):
        child = env(root)
        check(not set(variables).intersection(child), "override")
        child.update(dc.MODES[execution])
        record["dispatch"] = {key: child[key] for key in variables if key in child}
        return child

    def observe(h, ep):
        log = bytes(h.log)
        lines = log.splitlines()
        marker = b"vulkan dispatch: sync" if execution == "sync" else b"vulkan dispatch: batched"
        check(marker in lines, "dispatch")
        if linear is None:
            record["nodes"] = dir_nodes.parse(log, True)
            record["trim"] = [list(map(int, line.split()[2:])) for line in lines
                              if line.startswith(b"dir25 trim ")]
        return original(h, ep)

    def output(h, path, size, photo, recipe):
        result = export(h, path, size, photo, recipe)
        if linear is not None:
            check(not linear.exists() and size == dims, "path")
            report, payload, elapsed = rpc(h, "export_frame", session=h.sid, path=str(linear),
                                           params=c.params(h, -.25), process_version=2,
                                           format="exr", color_space="sRGB",
                                           source_path=str(photo), long_edge=0)
            check(not payload and report["print_cached"] is False and report["encoding"] == "linear"
                  and "source" not in report["timings_ms"] and report["color_space"] == "sRGB"
                  and report["bytes"] == linear.stat().st_size
                  and (report["width"], report["height"]) == dims, "FP32 export")
            pressure = rpc(h, "memory_report")[0]["pressure"]
            check(not pressure["critical_pending"] and not pressure["critical_events"], "pressure")
            record.update(linear=True, uncached=True, exrMs=elapsed)
        return result

    import os
    check(not any(k in os.environ for k in variables), "env")
    with (patch.object(tm, "env", prepared), patch.object(host, "segment_times", observe),
          patch.object(c, "export", output)):
        def run(*args):
            sample, signature = pc.one(context, guard, image, dims, "T" if linear is None else "D")
            return {"sample": sample}, signature

        with patch.object(dc, "one", run):
            entry, signature = dir_ready.one(context, guard, image, dims, arm)
        record["ready"] = entry["ready"]
        check(record["dispatch"] == dc.MODES[execution], "child environment")
        return entry["sample"], signature


def identical(paths, dims, records):
    """Enforce binary32 including signed zeros after decompression."""
    original = exr09.block
    pending = []

    def words(*args):
        values = original(*args)
        if pending:
            check(pending.pop() == values.tobytes(), "FP32 mismatch")
        else:
            pending.append(values.tobytes())
        return values

    with patch.object(exr09, "block", words):
        result = exr09.compare(paths, dims, records)
    check(not pending and result["maximum"] == result["outliers"] == 0, "difference")
    return result


def inspect(record, sample, dims, arm):
    trim = record["trim"]
    if arm == "T":
        check(len(trim) == 1 and len(trim[0]) == 3 and 0 < trim[0][0]
              and 0 < trim[0][1] <= trim[0][2], "trim")
    else:
        check(trim == [], "unexpected trim")
    result = lifetime25.analyze(record["nodes"], dims, sample["trace"], arm)
    if trim:
        check(trim[0][0] >= result["trimmed"] and
              trim[0][1] >= 12 * dims[0] * dims[1] * result["trimmed"], "freed")
    return result
