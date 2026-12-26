"""One already admitted independent process, with the DIR-10 guard."""
from unittest.mock import patch

import component10
from iir15 import iir15_gpu as tools
from ladder import check
import test_oracle15 as independent
from vulkan14 import metrics


def run(exe, case, folder, basic, native, guard, arm, caps, count):
    import capture_vk10 as capture
    side, name = arm["width"], arm["name"]
    check(arm == tools.arm_definition(name, side, side) and side in independent.SIDES, "shape")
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
            raise ValueError(f"mismatch at word {word}, row {word//(3*side)}")
        independent.plane(expected, actual, side)
        detail.update(tools.endpoint_tail_seam_report_files(
            folder/"out.bin", case/(mode+".bin"), side, side, b))
        check(detail["all_exact"], "mismatch")

    with patch.object(capture, "compare_stats", stats), patch.object(component10, "compare", compare):
        row, failure = capture.run_one(exe, case, folder, basic, native, guard, mode, b, count)
    check(failure is None and raw and detail, "capture")
    component10.validate(row, mode, b)
    independent.stats(raw, side, name, row["wallMs"], row["sample"]["elapsedSec"])
    return row, raw, detail
