// Only included by dir_overlay.py in an external research build.
// Fixed storage, one synchronous host call. No command recording or extra waits.
#pragma once
#include <cstdio>
#include <cstdint>
#include <cstring>

namespace dir06 {
using U = unsigned long long;
// Last batch opened on this recording thread. Do not read the GPU's
// dispatch-owned serial from allocation or release under buffers_mutex_.
inline thread_local U recording_batch{};
struct Point {
    U site, component, seq, allocation, requested, live, idle, pending, persistent;
    U resident, heap, high, block, batch, submits;
};
struct Edge {
    U seq, site, component, action, storage, loan, refs, queued, batch, submits, last_read;
};
struct Ledger {
    U plane, site, part, seq, allocation, count, submits, flushes;
    Point requests[12], capacities[12], resident[12], heap[12];
    Edge edges[512];
    void begin(const char* label, U bytes) {
        if (bytes < 144000000) return;
        if (std::strcmp(label, "film") == 0) {
            *this = {};
            plane = bytes;
        }
        if (plane != bytes) return;
        site = std::strcmp(label, "film") == 0 ? 0 : std::strcmp(label, "print") == 0 ? 9 : 11;
    }
    void enter(U id) { site = id; part = 0; }
    void record(U req, U live, U idle, U pending, U keep, U registered, U current, U top, U block, U batch) {
        Point p{site, part, ++seq, allocation, req, live, idle, pending, keep, registered,
                current, top, block, batch, submits};
        if (!requests[site].seq || req > requests[site].requested) requests[site] = p;
        if (live > capacities[site].live) capacities[site] = p;
        if (registered > resident[site].resident) resident[site] = p;
        if (current > heap[site].heap) heap[site] = p;
    }
    template<class B> void event(B* b, U action, U batch) {
        if (!plane || b->requested_bytes != plane || b->persistent) return;
        if (action == 3) b->dir_last = seq + 1;
        if (count < 512) {
            edges[count] = {++seq, site, part, action, b->dir_storage, b->dir_loan,
                            U(b->refs), U(b->queued), batch, submits, b->dir_last};
        }
        ++count;
    }
    static void point(const char* key, const Point& p) {
        if (p.seq) std::fprintf(stderr, "dir06 %s %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu\n",
            key, p.site, p.component, p.seq, p.allocation, p.requested, p.live, p.idle, p.pending,
            p.persistent, p.resident, p.heap, p.high, p.block, p.batch, p.submits);
    }
    void end(const char* label) {
        if (!plane) return;
        if (std::strcmp(label, "film") == 0) { enter(8); return; }
        if (std::strcmp(label, "print") == 0) { enter(10); return; }
        if (std::strcmp(label, "output-export") != 0) return;
        std::fprintf(stderr, "dir06 frame %llu %llu %llu %llu\n", plane, count, submits, flushes);
        for (int i = 0; i < 12; ++i) {
            point("req", requests[i]); point("cap", capacities[i]);
            point("reg", resident[i]); point("heap", heap[i]);
        }
        for (U i = 0; i < count && i < 512; ++i) {
            const auto& e = edges[i];
            std::fprintf(stderr, "dir06 edge %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu\n",
                e.seq, e.site, e.component, e.action, e.storage, e.loan, e.refs, e.queued,
                e.batch, e.submits, e.last_read);
        }
        plane = 0;
    }
};
inline thread_local Ledger ledger{};
}  // namespace dir06
