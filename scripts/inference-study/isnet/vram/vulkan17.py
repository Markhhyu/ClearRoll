"""One already admitted independent process, with the DIR-10 guard."""
from unittest.mock import patch

import component10
from iir17 import iir17_gpu as tools
from ladder import check
import test_oracle17 as independent
from vulkan14 import metrics


def run(exe, case, folder, basic, native, guard, arm, caps, count):
    import capture_vk10 as capture
    w, h, name = arm["width"], arm["height"], arm["name"]
    check(arm == tools.arm_definition(name, w, h) and (w, h) in independent.TIERS, "shape")
    check(tools._validate_arm_caps(arm, caps)["valid"] and guard.reserve == 1536, "caps")
    raw, detail = {}, {}
    mode, b = arm["mode"], arm["strip_rows"]

    def stats(record, operation, height):
        check((operation, height) == (mode, b), "arm")
        result = tools.validate_arm_stats(arm, record, caps)
        check(result["ok"], "stats")
        raw.update(record)
        return metrics(raw)

    def compare(expected, actual, operation, height):
        check((operation, height) == (mode, b), "arm")
        if expected != actual:
            word = next((i//4 for i, (x, y) in enumerate(zip(expected, actual)) if x != y), -1)
            raise ValueError(f"mismatch at word {word}, row {word//(3*w)}")
        independent.plane(expected, actual, w, h, name)
        detail.update(tools.endpoint_tail_seam_report_files(
            folder/"out.bin", case/(mode+".bin"), w, h, b))
        check(detail["all_exact"], "mismatch")

    with patch.object(capture, "compare_stats", stats), patch.object(component10, "compare", compare):
        row, failure = capture.run_one(exe, case, folder, basic, native, guard, mode, b, count)
    check(failure is None and raw and detail, "capture")
    component10.validate(row, mode, b)
    independent.stats(raw, w, h, name, row["wallMs"], row["sample"]["elapsedSec"])
    return row, raw, detail
