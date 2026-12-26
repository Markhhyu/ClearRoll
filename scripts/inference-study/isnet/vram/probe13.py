"""Generate an owner-only host overlay in memory. Never rewrite the product tree."""
import re
from ladder import check, number

FLAG = "DIR13_PROBE"
SOURCES = ("segmentation_model.cpp", "ai/ai_runtime.cpp", "ai/ort_session.cpp")
SLICES = ("beforeMutex", "runtimeMutex", "lookup", "runMutex", "optionsAndResolve",
          "openWrapper", "pathAndStat", "loader", "api", "createEnv", "optionsAndSelect",
          "provider", "graphConfig", "createSession", "bindAndFinish", "readyLog",
          "beforeRun", "run", "afterRun", "status", "unload", "afterUnload")
ENDS = (0, 16, 19, 22)
HEADER = r"""
#include <chrono>
#include <cstdio>
#include <cstdlib>
namespace d13 {
using C = std::chrono::steady_clock;
inline thread_local C::time_point points[23];
inline thread_local int next = -1;
inline void begin(C::time_point zero, bool enabled) {
    next = enabled ? 1 : -1;
    points[0] = zero;
}
inline void mark(int index) {
    if (next < 0) return;
    if (next != index) { next = -2; return; }
    points[next++] = C::now();
}
inline void emit(C::time_point end) {
    if (next == -1) return;
    if (next != 22) {
        std::fprintf(stderr, "dir13 invalid\n");
        return;
    }
    points[22] = end;
    char buf[1024] = "dir13";
    size_t n = 5;
    for (int i = 0; i < 23; ++i) {
        const long long ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
            points[i]-points[0]).count();
        n += std::snprintf(buf+n, sizeof(buf)-n, " %lld", ns);
    }
    std::fprintf(stderr, "%s\n", buf);
    next = -1;
}
}
"""


def revise(text, anchor, before="", after=""):
    check(text.count(anchor) == 1, "anchor "+anchor[:32])
    return text.replace(anchor, before+anchor+after)


def overlay(seg, runtime, session):
    for text in (seg, runtime, session):
        check("\r" not in text and "d13::" not in text, "source")
    seg = revise(seg, "    const auto started = Clock::now();",
                 '    const bool d13_enabled = std::getenv("DIR13_PROBE") != nullptr;\n',
                 "\n    d13::begin(started, d13_enabled);")
    for target, slot in (("ready", 16), ("inferred", 19)):
        seg = revise(seg, "            "+target+" = Clock::now();",
                     after=f"\n            if (d13::next == {slot}) d13::points[d13::next++] = {target};")
    unload = "        runtime.unload_task(kSubjectTask);"
    seg = revise(seg, unload+"\n    }\n    const auto ms",
                 before="        d13::mark(20);\n")
    seg = seg.replace("d13::mark(20);\n"+unload, "d13::mark(20);\n"+unload+"\n        d13::mark(21);")
    seg = revise(seg, '    std::fprintf(stderr, "clearroll-host info: subject provider=',
                 before="    const auto end13 = Clock::now();\n")
    seg = revise(seg, "ms(Clock::now() - inferred));")
    seg = seg.replace("ms(Clock::now() - inferred));", "ms(end13 - inferred));\n    d13::emit(end13);")
    runtime = revise(runtime, "    if (!entry.session->open(cfg, error)) {",
                     before="    d13::mark(5);\n")
    a, b = runtime.split("bool AiRuntime::with_ort_session(")
    body, c = b.split("std::chrono::seconds AiRuntime::default_idle_timeout")
    for anchor, n in (("        std::lock_guard<std::mutex> lock(mutex_);", 1),
                      ("    std::lock_guard<std::mutex> run_lock(entry->run_mutex);", 3)):
        body = revise(body, anchor, f"    d13::mark({n});\n", f"\n    d13::mark({n+1});")
    body = revise(body, "    const bool ok = fn(*entry->session, error);",
                  before="    d13::mark(15);\n")
    runtime = (a+"bool AiRuntime::with_ort_session("+body+
               "std::chrono::seconds AiRuntime::default_idle_timeout"+c)
    for anchor, n in (
            ("    const std::filesystem::path model_fs = detail::utf8_fs(model_utf8_);", 6),
            ("    if (!OrtDllLoader::instance().ensure_loaded(resources_", 7),
            ("    api_ = OrtDllLoader::instance().api();", 8),
            ("    OrtStatus* st = api_->CreateEnv(", 9),
            ("    OrtSessionOptions* options = nullptr;\n    if (!create_session_options(api_, threads_, options, error)) {", 10),
            ("        if (!append_provider(api_, mod,", 11),
            ("        // Folding this FP16 graph", 12)):
        session = revise(session, anchor, before=f"    d13::mark({n});\n")
    session = revise(session, "        st = api_->CreateSession(env_, model_fs.c_str(), options, &session_);\n        if (!st) {",
                     before="        d13::mark(13);\n", after="\n            d13::mark(14);")
    session = revise(session, "    st = api_->Run(session_, nullptr, input_names, &input_value, 1, output_names, 1, &output_value);",
                     before="    d13::mark(17);\n", after="\n    d13::mark(18);")
    return {name: HEADER+text for name, text in zip(SOURCES, (seg, runtime, session))}


def split(t, ai):
    check(type(t) is list and len(t) == len(SLICES)+1 and t[0] == 0, "count")
    for i, x in enumerate(t):
        number(x, t[i-1] if i else 0, 240*10**9, True)
    for a,b,ms in zip(ENDS[:-1], ENDS[1:], ai, strict=True):
        number(ms, 0, 240000)
        check(abs((t[b]-t[a])-round(ms*1e6)) <= 50_000, "alignment")
    check(t[14] > t[13] and t[18] > t[17] and t[21] > t[20], "empty stage")
    return dict(zip(SLICES, [(y-x)/1e6 for x,y in zip(t,t[1:])], strict=True))


def parse(log, expected):
    lines = [line for line in log.splitlines() if line.startswith(b"dir13")]
    check(len(lines) == int(expected), "telemetry count")
    if expected:
        check(re.fullmatch(rb"dir13(?: [0-9]+){23}", lines[0]), "telemetry")
        return list(map(int, lines[0].split()[1:]))
