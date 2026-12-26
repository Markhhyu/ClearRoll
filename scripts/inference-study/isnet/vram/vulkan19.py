"""DIR-19 build hooks and validation. No standalone device entry point."""
from unittest.mock import patch
import component10
import test_tile_oracle18 as resident
import test_tile_oracle19 as stream
from iir18 import iir18 as old
from iir19 import iir19 as new
from ladder import check
from test_dir09_oracle import number
from vulkan14 import metrics


def instrument(source):
    """Relative child times only. No output on the control pipe."""
    anchors = [
        ('#include <chrono>', '''#include <chrono>
static std::chrono::steady_clock::time_point origin19;
static double deviceStart19, deviceEnd19, firstAllocation19, ready19;
static double elapsed19() {
    return std::chrono::duration<double,std::milli>(
        std::chrono::steady_clock::now()-origin19).count();
}'''),
        ('int main(int argc, char** argv) {',
         'int main(int argc, char** argv) {\n    origin19=std::chrono::steady_clock::now();'),
        ('check_vk(api_.vkCreateDevice(', 'deviceStart19=elapsed19();\n    check_vk(api_.vkCreateDevice('),
        ('"vkCreateDevice");\n    api_.vkGetDeviceQueue','"vkCreateDevice");\n    deviceEnd19=elapsed19();\n    api_.vkGetDeviceQueue'),
        ('gpu.allocated = static_cast<uint64_t>(req.size);',
         'if(firstAllocation19==0) firstAllocation19=elapsed19();\n    gpu.allocated = static_cast<uint64_t>(req.size);'),
        ('std::fprintf(stdout, "DIR10_READY\\n");',
         'ready19=elapsed19();\n    std::fprintf(stdout, "DIR10_READY\\n");'),
        ('out << "  \\"x_tiles\\": "',r'''out << "  \"startup_ms\": [" << deviceStart19 << "," << deviceEnd19
        << "," << firstAllocation19 << "," << ready19 << "],\n";
    out << "  \"x_tiles\": "''')]
    for before,after in anchors:
        check(source.count(before)==1,"anchor "+before)
        source = source.replace(before,after)
    return source


def validate(row, stats, w, h, mode, streaming):
    check(not {"device_name","input_file","output_file"}.intersection(stats),"metadata")
    (new if streaming else old).validate_measured_stats(stats,w,h,85)
    check(all(row[k]==v for k,v in metrics(stats).items()),"metrics")
    component10.validate(row,mode,85)
    start,end,first,ready = stats["startup_ms"]
    last = .000001
    for value in (start,end,first,ready):
        last = number(value,last,1000*row["sample"]["elapsedSec"])
    (stream if streaming else resident).stats(stats,w,h,mode,row["wallMs"],row["sample"]["elapsedSec"])


def run(exe, case, folder, basic, native, guard, w, h, mode, count, streaming):
    import capture_vk10 as capture
    resident.geometry(w,h)
    check(mode in resident.MODES and guard.floor==4096 and guard.reserve==1536,"arm")
    raw, proof = {}, {}
    baseline = (case/"exact.bin").read_bytes()

    def stats(record, operation, strip):
        check((operation,strip)==(mode,85),"operation")
        (new if streaming else old).validate_measured_stats(record,w,h,85)
        raw.update(record)
        return metrics(record)

    def compare(expected, actual, operation, strip):
        check((operation,strip)==(mode,85),"operation")
        proof.update(resident.verify(expected,actual,w,h,mode,baseline))

    with patch.object(capture,"compare_stats",stats), patch.object(component10,"compare",compare):
        row, failure = capture.run_one(exe,case,folder,basic,native,guard,mode,85,count)
    check(failure is None and raw and proof,"readback")
    validate(row,raw,w,h,mode,streaming)
    return dict(row=row,stats=raw,proof=proof)
