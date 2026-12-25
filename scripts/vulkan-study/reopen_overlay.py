"""Generate a diagnostic-only host overlay outside the checkout. No wire changes."""

import argparse
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {
    "host/session_handlers.cpp": "d8b269c22b86b319f6ae7f82f3f0726f165e2f431944a40c5ae351fad7d77d7e",
    "host/main.cpp": "fadf52d9f26104c24f0992fe4452dea09bfe55a5ed8bc4932fa0357eb9dca156",
    "host/image_io.cpp": "5295b33617772303e29ec299fd8c901d88431b47ab5d33029bea6231d067b380",
    "src/io/raw_decoder.cpp": "92484e496088e3cdc95ce907d8234ad4d47622d653f2a267b3a151d7f2c3b40e",
}

HEADER = r"""
#pragma once
#include <cstdio>
#include <chrono>
namespace cr65 {
inline thread_local unsigned request = 0;
inline void mark(const char* label, unsigned id = request) noexcept {
    using namespace std::chrono;
    auto ns = duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
    std::fprintf(stderr, "CR65 %u %s %lld\n", id, label, static_cast<long long>(ns));
    std::fflush(stderr);
}
struct Request {
    explicit Request(unsigned id) { request = id; }
    ~Request() { request = 0; }
};
}
"""


def instrument(name, text):
    if sha256(text.encode()).hexdigest() != SOURCES[name]:
        raise ValueError("unreviewed host source")

    def replace(anchor, value, expected=1):
        nonlocal text
        if text.count(anchor) != expected:
            raise ValueError("ambiguous anchor")
        text = text.replace(anchor, value)

    def span(label, anchor, expected=1):
        replace(anchor, f'cr65::mark("+{label}");\n{anchor}\ncr65::mark("-{label}");', expected)

    if name == "host/session_handlers.cpp":
        for method in ("probe", "open", "close"):
            params = "" if method == "probe" else "HostContext& host, "
            start = f"Json m_{method}({params}const Request& q) {{"
            replace(start, start + "\n    cr65::Request diagnostic(q.id);")
        span("prefetch", "auto pre = g_prefetch.begin_open(path, options, fg_guard);")
        wait = "done_cv_.wait(lock, [&] {"
        replace(wait, 'cr65::mark("+wait");\n                ' + wait)
        done = "generation_ != wait_gen;\n                });"
        replace(done, done + '\n                cr65::mark("-wait");')
        span("trim", "        if (trim_engine) spk::view::trim_idle_memory(trim_engine);")
        span(
            "inner_probe",
            "const bool raw = probe_file(path, probe, probe_err) && probe.kind == FileKind::Raw;",
        )
        span("stage", "staged = decode_frame_staged(path, options, host.engine);")
        span("join", "join_warmer.finish();")
        warm = "std::thread warmer([&]() {"
        replace(warm, warm + '\n            cr65::mark("+warm", q.id);')
        end = "if (reply) spk_string_free(reply);\n        });"
        replace(
            end, 'if (reply) spk_string_free(reply);\n            cr65::mark("-warm", q.id);\n        });'
        )
        span(
            "session",
            "spk_session* handle = engine_open_staged(host, staged, delta_with_hint, opened, open_ms, process_version);",
        )
        release = (
            "    spk_session_release(s->handle);\n    s->handle = nullptr;\n    return Json::object();"
        )
        replace(
            release,
            '    cr65::mark("+release");\n    spk_session_release(s->handle);\n    cr65::mark("-release");\n    s->handle = nullptr;\n    return Json::object();',
        )
    elif name == "host/main.cpp":
        span("init", "g.engine = spk_engine_create(resources.c_str(), nullptr);")
    elif name == "host/image_io.cpp":
        span("probe_file", "const int status = raw.open_file(path.c_str());")
    else:
        span("open_file", "const int open_status = raw->open_file(source.c_str());", 3)
        span("unpack", "const int unpack_status = raw->unpack();", 3)
        span("process", "const int process_status = raw->dcraw_process();", 2)
        anchor = "result.width = sizes.width;"
        replace(anchor, 'cr65::mark("+pack");\n        ' + anchor)
        anchor = "result.timings.convert_ms = elapsed_ms(start);"
        replace(anchor, anchor + '\n        cr65::mark("-pack");')
    return (
        '#include "../cr65.hpp"\n' + text
        if name.startswith("host/")
        else '#include "../../cr65.hpp"\n' + text
    )


def generate(output):
    if output.resolve().is_relative_to(ROOT):
        raise ValueError("use a fresh external directory")
    files = {
        name: instrument(name, (ROOT / "engine" / name).read_text(encoding="utf8")) for name in SOURCES
    }
    output.mkdir()
    for name, text in {**files, "cr65.hpp": HEADER}.items():
        target = output / "engine" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    generate(parser.parse_args().output)
