// Controlled completion order at the real final file primitive. Synthetic bytes only.
#include "platform.hpp"
#include <filesystem>
#include <fstream>
#include <iostream>
#include <mutex>
#include <stdexcept>
#include <thread>

namespace fs = std::filesystem;
using spkhost::write_file_atomic;

static void check(bool ok) {
    if (!ok) throw std::runtime_error("publish control failed");
}

static std::string read(const fs::path& path) {
    std::ifstream file(path, std::ios::binary);
    return {std::istreambuf_iterator<char>(file), {}};
}

// One slot per exact synthetic target. No persistence, path alias or process claims.
struct Slot {
    std::mutex mutex;
    int next = 0, owner = 0;
    int issue() {
        std::lock_guard guard(mutex);
        return owner = ++next;
    }
    void cancel(int ticket) {
        std::lock_guard guard(mutex);
        if (owner == ticket) owner = 0;
    }

    bool finish(const fs::path& path, int ticket, char value, bool guarded,
                const std::function<void()>& during = [] {}, bool overwrite = true) {
        std::unique_lock hold(mutex, std::defer_lock);
        std::string error;
        // Guard lifetime extends through close and rename, not merely the callback.
        const bool ok = write_file_atomic(path, [&](std::FILE* file, std::string&) {
            check(std::fputc(value, file) == value);
            during();
            if (!guarded) return true;
            hold.lock();
            if (owner != ticket) return false;
            bool entered = false;
            std::thread rival([&] {
                entered = mutex.try_lock();
                if (entered) mutex.unlock();
            });
            rival.join();
            check(!entered);
            owner = 0; // attempts are single use, even if close/rename fails
            return true;
        }, overwrite, error);
        if (ok && guarded) check(hold.owns_lock());
        return ok;
    }
};

int main(int argc, char** argv) {
    check(argc == 2);
    auto root = spkhost::utf8_path(argv[1]);
    check(fs::create_directory(root));
    int count = 0;
    for (bool guarded : {false, true}) {
        for (std::string which : {"late", "cancel", "reuse", "other", "repeat", "noReplace", "abort"}) {
            const auto path = root / ((guarded ? "ticket-" : "plain-") + which);
            Slot slot, other;
            auto a = slot.issue();
            check(slot.owner == a); // every precheck passes
            bool ok = false;
            std::string error;
            if (which == "abort") {
                check(slot.finish(path, a, 'B', guarded));
                try {
                    slot.finish(path, slot.issue(), 'A', guarded, [] { throw 1; });
                    check(false);
                } catch (int) {}
            } else if (which == "repeat") {
                check(slot.finish(path, a, 'B', guarded));
                ok = slot.finish(path, a, 'A', guarded);
            } else {
                ok = slot.finish(path, a, 'A', guarded, [&] {
                    if (which == "cancel") slot.cancel(a);
                    else if (which == "reuse") {
                        slot.cancel(a);
                        slot.issue(); // same path and revision, new opening
                    } else if (which == "other") {
                        auto dest = fs::path(path).concat("-other");
                        check(other.finish(dest, other.issue(), 'B', guarded));
                        check(read(dest) == "B");
                        ++count;
                    } else {
                        check(slot.finish(path, slot.issue(), 'B', guarded));
                        slot.cancel(a); // late cancellation of A cannot revoke B
                    }
                }, which != "noReplace");
            }
            auto bytes = fs::exists(path) ? read(path) : "-";
            std::cout << guarded << " " << which << " " << ok << " " << bytes << std::endl;
            bool accepted = which == "other" || (!guarded && which != "noReplace" && which != "abort");
            check(ok == accepted);
            check(bytes == (accepted ? "A" : which == "reuse" || which == "cancel" ? "-" : "B"));
            if (bytes != "-") ++count;
        }
    }
    for (const auto& f : fs::directory_iterator(root)) {
        check(f.is_regular_file() && f.path().filename().string().find(".partial") == std::string::npos);
        --count;
    }
    check(!count);
}
