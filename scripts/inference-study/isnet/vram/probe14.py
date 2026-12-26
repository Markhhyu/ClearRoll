"""Synthetic-only in-memory overlay for the isolated DIR-13 host."""
import re

import probe13
from ladder import check


ORDER = "FMXCCXMF"
FLAG = "DIR14_SESSION"
STAGES = ("options", "append", "input", "create", "release")

INSERT = r"""
    if (const auto* which = std::getenv("DIR14_SESSION")) {
        // Reject any other model, override or backend. Keep the normal path below intact.
        auto require14 = [](bool ok) {
            if (!ok) { std::fprintf(stderr, "dir14 invalid\n"); std::_Exit(14); }
        };
        require14(d13::next == 11 && which[0] && !which[1] && std::strchr("FMXC", *which)
                  && (want_ == "auto" || want_ == "dml") && device_id_ == 0
                  && !std::getenv("CLEARROLL_ORT_OPT_LEVEL")
                  && model_fs.filename() == "isnet-general-use.onnx"
                  && std::filesystem::file_size(model_fs) == 178648008);
        auto success = [&](OrtStatus* status) { require14(status == nullptr); };
        const auto id14 = GetCurrentThreadId();
        for (int pass = 1; pass <= 2; ++pass) {
            long long wall[6], cpu[6];
            auto mark = [&](int i) {
                FILETIME created, exited, kernel, user;
                require14(id14 == GetCurrentThreadId() &&
                          GetThreadTimes(GetCurrentThread(), &created, &exited, &kernel, &user));
                auto ns = [](FILETIME f) {
                    return ((static_cast<long long>(f.dwHighDateTime) << 32) + f.dwLowDateTime) * 100;
                };
                cpu[i] = ns(kernel) + ns(user);
                wall[i] = std::chrono::duration_cast<std::chrono::nanoseconds>(
                    d13::C::now() - d13::points[0]).count();
            };
            OrtSession* trial = nullptr;
            OrtSessionOptions* opts = nullptr;
            mark(0);
            success(api_->CreateSessionOptions(&opts));
            success(api_->SetIntraOpNumThreads(opts, threads_));
            success(api_->SetInterOpNumThreads(opts, 1));
            success(api_->SetSessionGraphOptimizationLevel(
                opts, *which == 'X' ? ORT_DISABLE_ALL : ORT_ENABLE_BASIC));
            success(api_->DisableMemPattern(opts));
            success(api_->SetSessionExecutionMode(opts, ORT_SEQUENTIAL));
            auto dml = detail::dll_proc<AppendDmlFn>(
                reinterpret_cast<HMODULE>(OrtDllLoader::instance().native_handle()),
                "OrtSessionOptionsAppendExecutionProvider_DML");
            require14(dml != nullptr);
            mark(1);
            if (*which != 'C') success(dml(opts, device_id_));
            mark(2);
            {
                std::vector<char> bytes;
                if (*which == 'M') {
                    std::ifstream source(model_fs, std::ios::binary);
                    bytes.resize(178648008);
                    require14(source.read(bytes.data(), bytes.size()).good() &&
                              source.peek() == std::char_traits<char>::eof() && !source.bad());
                }
                mark(3);
                if (*which == 'M') {
                    success(api_->CreateSessionFromArray(env_, bytes.data(), bytes.size(), opts, &trial));
                } else {
                    success(api_->CreateSession(env_, model_fs.c_str(), opts, &trial));
                }
                mark(4);
                require14(trial != nullptr);
                api_->ReleaseSession(trial);
                api_->ReleaseSessionOptions(opts);
            }
            mark(5);
            char line[512];
            int n = std::snprintf(line, sizeof(line), "dir14 %c %d", *which, pass);
            for (int i = 0; i < 6; ++i)
                n += std::snprintf(line+n, sizeof(line)-n, " %lld %lld", wall[i], cpu[i]-cpu[0]);
            std::fprintf(stderr, "%s\n", line);
        }
    }
"""


def overlay(*sources):
    result = probe13.overlay(*sources)
    name = probe13.SOURCES[-1]
    result[name] = '#include <fstream>\n' + probe13.revise(
        result[name], "    d13::mark(10);\n", after=INSERT)
    return result


def parse(log, role, outer):
    rows = [x for x in log.splitlines() if x.startswith(b"dir14")]
    check(len(rows) == 2 and role in tuple(ORDER), "count")
    pairs = []
    for i, row in enumerate(rows, 1):
        prefix = f"dir14 {role} {i}".encode()
        check(re.fullmatch(prefix + rb"(?: \d+){12}", row), "session")
        pairs.append(list(map(int, row.split()[3:])))
    return validate(pairs, outer, role)


def validate(pairs, outer, role):
    check(type(pairs) is list and len(pairs) == 2, "two sessions")
    check(role in tuple(ORDER), "arm")
    last = outer[10]
    for pair in pairs:
        check(type(pair) is list and len(pair) == 12 and
              all(type(x) is int and 0 <= x <= 240*10**9 for x in pair), "clocks")
        w, t = pair[::2], pair[1::2]
        check(all(x % 100 == 0 for x in t), "thread ticks")
        check(last <= w[0] and w[-1] <= outer[11] and w == sorted(w)
              and w[3] < w[4] < w[5] and t[0] == 0 and t == sorted(t), "bracket")
        check(w[0] < w[1] and (role == "C" or w[1] < w[2]) and
              (role != "M" or w[2] < w[3]), "empty operation")
        last = w[-1]
    return pairs
