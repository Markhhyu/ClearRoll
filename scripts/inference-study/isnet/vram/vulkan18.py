"""Run one protected arm after the owner has independently admitted this tier."""
from unittest.mock import patch

import component10
from iir18 import iir18 as tools
from ladder import check
import test_tile_oracle18 as independent
from vulkan14 import metrics


def validate(row, stats, w, h, mode):
    check(not {"device_name","input_file","output_file"}.intersection(stats),"metadata")
    tools.validate_measured_stats(stats,w,h,85)
    check(all(row[k]==v for k,v in metrics(stats).items()),"metrics")
    component10.validate(row,mode,85)
    independent.stats(stats,w,h,mode,row["wallMs"],row["sample"]["elapsedSec"])


def run(exe, case, folder, basic, native, guard, w, h, mode, count):
    import capture_vk10 as capture
    independent.geometry(w,h)
    check(mode in independent.MODES and guard.floor==4096 and guard.reserve==1536,"arm")
    raw = {}
    proof = {}
    baseline = (case/"exact.bin").read_bytes()

    def stats(record, operation, strip):
        check((operation,strip)==(mode,85),"operation")
        tools.validate_measured_stats(record,w,h,85)
        raw.update(record)
        return metrics(record)

    def compare(expected, actual, operation, strip):
        check((operation,strip)==(mode,85),"operation")
        proof.update(independent.verify(expected,actual,w,h,mode,baseline))

    with patch.object(capture,"compare_stats",stats), patch.object(component10,"compare",compare):
        row, failure = capture.run_one(exe,case,folder,basic,native,guard,mode,85,count)
    check(failure is None and raw and proof,"readback")
    validate(row,raw,w,h,mode)
    return dict(row=row,stats=raw,proof=proof)
