"""Generate the complete research overlay, including real pipeline scope labels."""

import argparse
import hashlib
import json
from pathlib import Path

import gpu_overlay
import raw_overlay
from raw_pairs import Reject, check

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = Path("engine/src/pipeline")
PINS = {
    # 881e9ab: PV2 map geometry is checked before the film/print miss path.
    "engine.cpp": "3ff5cf7f5d1f70e7e01e86d381d0e32185a757a2a377e312b66f05f3f3469090",
    # 26a26b6: PV2 stroke packing changed, process() and both scope anchors are unchanged.
    "view_process.cpp": "2fb6782052a5c1a0bb5f3699e11fe5c8fe2ef32b29f33003e01ac0f81888970f",
}
# No device operations. The scope belongs to the recording thread, so
# submissions crossing a host boundary keep the original dispatch labels.
HEADER = """#pragma once
namespace cr_study {
inline thread_local const char* stage = "other";
struct Scope {
    const char* previous = stage;
    explicit Scope(const char* label) { stage = label; }
    ~Scope() { stage = previous; }
};
}
"""

COPY = """
    struct ReadCopy { uint64_t start, end, bytes; };
    std::array<ReadCopy, 512> copies_{};
    size_t copy_count_ = 0;
    void copy_to_host(void* destination, const void* mapped, size_t bytes) {
        const auto start = active_ ? now_ns() : 0;
        std::memcpy(destination, mapped, bytes);
        if (!active_) return;
        const auto end = now_ns();
        std::lock_guard<std::mutex> lock(pending_mutex_);
        if (copy_count_ == copies_.size()) {
            if (error_.empty()) error_ = "read_capacity";
            return;
        }
        copies_[copy_count_++] = {start, end, bytes};
    }
"""

# Bracket the QPC sample with the very same CPU clock used at queue submission.
# This executes during memory_report and never inside a measured request.
CLOCK = r"""
#ifdef _WIN32
        if (active_) {
            LARGE_INTEGER freq{}, counter{};
            QueryPerformanceFrequency(&freq);
            const auto before = now_ns();
            QueryPerformanceCounter(&counter);
            const auto after = now_ns();
            std::fprintf(stderr, "CRCLK [%llu,%lld,%llu,%lld]\n",
                static_cast<unsigned long long>(before), counter.QuadPart,
                static_cast<unsigned long long>(after), freq.QuadPart);
        }
#endif
        for (const auto& c : reads) {
            std::fprintf(stderr, "CRREAD [%llu,%llu,%llu]\n",
                static_cast<unsigned long long>(c.start),
                static_cast<unsigned long long>(c.end),
                static_cast<unsigned long long>(c.bytes));
        }"""


def after(text, anchor, statement):
    check(text.count(anchor) == 1, "missing or ambiguous node boundary")
    return text.replace(anchor, anchor + "\n" + statement)


def annotate(name, text):
    check(raw_overlay.lf_sha256(text) == PINS[name], "pipeline source drift")
    if name == "engine.cpp":
        text = after(
            text,
            "    const auto view_started = std::chrono::steady_clock::now();",
            '    cr_study::Scope trace_frame("other");',
        )
        for stage in ("film", "print", "pack"):
            text = after(
                text,
                f"        const auto {stage}_started = std::chrono::steady_clock::now();",
                f'        cr_study::stage = "{stage}";',
            )
        text = after(text, '    view_stamp("print_total");', '    cr_study::stage = "view";')
    else:
        text = after(
            text, "    const auto started=Clock::now();", '    cr_study::Scope trace_view("view");'
        )
        text = after(
            text, "        const auto pack_started = Clock::now();", '        cr_study::stage = "pack";'
        )
    return '#include "../gpu/gpu_stage.hpp"\n' + text


def sources():
    baseline = raw_overlay.normalize_lf((ROOT / raw_overlay.SOURCE_REL).read_bytes())
    cpp, inc, *_ = gpu_overlay.build_overlay(baseline)
    for target in ("readback", "dst"):
        source = f"std::memcpy(static_cast<unsigned char*>({target}) + "
        check(cpp.count(source) == 1, "readback copy changed")
        cpp = cpp.replace(source, source.replace("std::memcpy", "research_trace_.copy_to_host"))
    inc = after(inc, "class GpuTrace {\npublic:", COPY)
    anchor = "pending.name = trace_safe_name(kernel);"
    check(inc.count(anchor) == 1, "kernel recording changed")
    inc = inc.replace(
        anchor, 'pending.name = std::string(cr_study::stage) + "__" + trace_safe_name(kernel);'
    )
    inc = after(inc, "    void emit_snapshot() {", "        std::vector<ReadCopy> reads;")
    inc = after(
        inc,
        "            kernels.swap(pending_kernels_);",
        "            reads.assign(copies_.begin(), copies_.begin() + copy_count_);\n"
        "            copy_count_ = 0;",
    )
    inc = after(inc, "        const double period = trace_finite(period_ns_);", CLOCK)
    gpu = raw_overlay.SOURCE_REL.parent
    output = {
        raw_overlay.SOURCE_REL: cpp,
        gpu / "gpu_trace.inc": '#include "gpu_stage.hpp"\n' + inc,
        gpu / "gpu_stage.hpp": HEADER,
    }
    for name in PINS:
        output[PIPELINE / name] = annotate(
            name, raw_overlay.normalize_lf((ROOT / PIPELINE / name).read_bytes())
        )
    return output


def write(out):
    check(
        all(not p.is_symlink() and not p.is_junction() for p in (out, *out.absolute().parents)),
        "redirected output",
    )
    out = out.resolve()
    check(not out.is_relative_to(ROOT) and not out.exists(), "fresh external output required")
    files = sources()
    out.mkdir()
    for d in ["engine", "engine/src", "engine/src/gpu", "engine/src/pipeline"]:
        path = out / d
        path.mkdir()
        check(
            path.resolve() == path and not path.is_symlink() and not path.is_junction(),
            "redirected directory",
        )
    result = {}
    for relative, text in files.items():
        path = out / relative
        check(path.parent.resolve() == path.parent, "redirected directory")
        data = text.encode()
        with path.open("xb") as f:
            f.write(data)
        check(path.read_bytes() == data, "overlay mismatch")
        result[relative.as_posix()] = hashlib.sha256(data).hexdigest()
    return result


class OverlayCLI(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid overlay arguments. See --help.\n")


if __name__ == "__main__":
    parser = OverlayCLI(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    try:
        print(json.dumps(write(parser.parse_args().output), sort_keys=True))
    except (Reject, raw_overlay.OverlayError, gpu_overlay.OverlayError, OSError, ValueError):
        raise SystemExit("GPU node overlay rejected") from None
