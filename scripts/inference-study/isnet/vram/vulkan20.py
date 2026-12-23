"""Synthetic DIR-20 integration. Only the supervising gate starts processes."""
from unittest.mock import patch

from ladder import check
from test_dir09_oracle import number
from iir20 import iir20
from vulkan14 import metrics
import component10
import test_tile_oracle20 as oracle
import build18


def cpu105(text):
    """Change the two reset spacings only. Preserve the original 85-row input check."""
    text = build18.adapt(text)
    x = "constexpr uint32_t kCpu17TileX = 12u;"
    y = "cpu17_validate_meta(meta, tile_y);"
    check(text.count(x)==text.count(y)==1,"CPU anchors")
    return text.replace(x,x.replace("12u","105u")).replace(y,y+"""
    if (meta.width!=512 || meta.height!=512 || tile_y!=85)
        throw std::runtime_error("unexpected dynamic tier");
    tile_y = 105u;""")


def instrument(text):
    """Measure from child main, independently of the parent's PID registration clock."""
    for before,after in (
        ("#include <chrono>", """#include <chrono>
static std::chrono::steady_clock::time_point origin20;
static double beginDevice20, endDevice20, allocation20, ready20;
static double now20() {
    return std::chrono::duration<double,std::milli>(
        std::chrono::steady_clock::now()-origin20).count();
}"""),
        ("int main(int argc, char** argv) {",
         "int main(int argc, char** argv) {\n    origin20=std::chrono::steady_clock::now();"),
        ("check_vk(api_.vkCreateDevice(","beginDevice20=now20();\n    check_vk(api_.vkCreateDevice("),
        ('"vkCreateDevice");','"vkCreateDevice");\n    endDevice20=now20();'),
        ('"vkAllocateMemory");','"vkAllocateMemory");\n        if(!allocation20) allocation20=now20();'),
        ('std::fprintf(stdout, "DIR10_READY\\n");',
         'ready20=now20();\n    std::fprintf(stdout, "DIR10_READY\\n");'),
        ('out << "  \\"x_tiles\\": "',r'''out << "  \"startup_ms\": [" << beginDevice20 << "," << endDevice20 << ","
        << allocation20 << "," << ready20 << "],\n";
    out << "  \"x_tiles\": "''')):
        check(text.count(before)==1,"instrumentation "+before)
        text = text.replace(before,after)
    return text


def validate(row, stats, w, h, mode):
    check(not {"device_name","input_file","output_file"}.intersection(stats),"metadata")
    iir20.validate_measured_stats(stats,w,h,85)
    check(all(row[k]==v for k,v in metrics(stats).items()),"metrics")
    component10.validate(row,mode,85)
    start,end,first,ready = stats["startup_ms"]
    last = .000001
    for value in (start,end,first,ready):
        last = number(value,last,1000*row["sample"]["elapsedSec"])
    oracle.stats(stats,w,h,mode,row["wallMs"],row["sample"]["elapsedSec"])


def run(exe, case, folder, basic, native, guard, w, h, mode, count):
    import capture_vk10 as capture
    oracle.geometry(w,h)
    check(mode in oracle.MODES and guard.floor==4096 and guard.reserve==1536,"arm")
    raw,proof = {},{}
    baseline = (case/"exact.bin").read_bytes()

    def stats(record, operation, strip):
        check((operation,strip)==(mode,85),"operation")
        iir20.validate_measured_stats(record,w,h,85)
        raw.update(record)
        return metrics(record)

    def compare(expected, actual, operation, strip):
        check((operation,strip)==(mode,85),"operation")
        proof.update(oracle.verify(expected,actual,w,h,mode,baseline))

    with patch.object(capture,"compare_stats",stats),patch.object(component10,"compare",compare):
        row,failure = capture.run_one(exe,case,folder,basic,native,guard,mode,85,count)
    check(failure is None and raw and proof,"readback")
    validate(row,raw,w,h,mode)
    return dict(row=row,stats=raw,proof=proof)
