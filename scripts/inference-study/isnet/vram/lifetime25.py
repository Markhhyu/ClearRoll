"""External DIR-25 build overlay. No API or default product changes."""
from dir_overlay import overlay, replace, SOURCES

# The only new caller passes a reserved size in the disposable trim arm.
# No submit, wait or staging trim. Both lock acquisitions follow trim_pool.
TRIM = """
        if (keep_bytes == size_t(-25)) {
            std::lock_guard<std::mutex> dispatch_lock(dispatch_mutex_);
            std::lock_guard<std::mutex> lock(buffers_mutex_);
            size_t freed = 0, count = 0, actual = 0;
            for (auto it = buffers_.begin(); it != buffers_.end();) {
                Buffer* b = *it;
                if (b->persistent || b->refs != 0 || b->queued) { ++it; continue; }
                it = buffers_.erase(it);
                freed += b->bytes;
                actual += b->allocation_bytes;
                ++count;
                destroy_buffer(b);
                delete b;
            }
            std::fprintf(stderr, "dir25 trim %zu %zu %zu\\n", count, freed, actual);
            return freed;
        }
"""


def sources(src, arm):
    """B = observed control, E = early FIR return, T = trim alone."""
    if arm not in ("B", "E", "T"):
        raise ValueError("arm")
    result = overlay(src, trace=True, candidate=arm == "E")
    gpu_key, engine_key = SOURCES[3:]
    gpu = result[gpu_key]
    engine = result[engine_key]
    if arm == "T":
        anchor = "size_t trim_pool(size_t keep_bytes) override {"
        gpu = replace(gpu, anchor, anchor + TRIM)
        call = 'MemoryEstimateTrace trace(session, "print", "miss", negative,'
        engine = replace(engine, call, """if (negative.bytes() == 288000000)
        session->engine->gpu->trim_pool(size_t(-25));
    """ + call)
    # 6 fenced storage, 7 physical buffer destroyed, 8 promotion.
    for anchor, action in (("b->queued = false;", 6),
                           ("vmaDestroyBuffer(allocator_, b->handle, b->allocation);", 7),
                           ("b->persistent = true;\n        return true;", 8)):
        event = f"dir06::ledger.event(b, {action}, dir06::recording_batch);"
        if action == 8:
            gpu = replace(gpu, anchor, event + "\n        " + anchor)
        else:
            gpu = replace(gpu, anchor, anchor + "\n        " + event)
    gpu = replace(gpu, "b->queued = true;", """b->queued = true;
        if (!dir_access) dir06::ledger.event(b, 9, dir06::recording_batch);""")
    header = "dir_observe.hpp"
    result[header] = replace(result[header], "b->requested_bytes != plane", "!b->dir_storage || b->bytes < plane")
    result[gpu_key], result[engine_key] = gpu, engine
    return result


def split(data):
    """Keep the original DIR-06 validator, also retain physical storage events."""
    from ladder import check
    extra = []
    regular = []
    for edge in data["edge"]:
        if edge[3] in (6, 7, 8, 9):
            extra.append(edge)
        else:
            regular.append(edge)
    frame, = data["frame"]
    check(frame[1] == len(data["edge"]) <= 512, "truncated")
    return dict(data, frame=[[frame[0], len(regular), *frame[2:]]], edge=regular), extra



def physical_events(rows, submits, arm):
    from ladder import check
    batches, completed = {}, set()
    active, pending, retired, known = {}, {}, set(), {}
    fences = destroyed = seq = done = serial = 0
    for row in rows:
        check(len(row) == 11 and all(type(n) is int and 0 <= n < 2**32 for n in row), "field")
        stamp, site, part, action, block, loan, refs, queued, batch, tick, last = row
        check(seq < stamp and done <= tick <= submits and site <= 11 and part <= 16 and
              0 < block <= loan and last <= stamp and queued <= 1 and block not in retired, "order")
        seq, done = stamp, tick
        if queued or action == 6:
            check(batch > 0 and batches.setdefault(tick, batch) == batch and
                  (action == 6 or tick not in completed), "submission")
        if action == 6:
            completed.add(tick)
        if action in (1, 2):
            check(loan > serial and refs == 1 and block not in active, "alias")
            check((action == 1 and loan == block and block not in known) or
                  (action == 2 and loan > block), "new")
            # The first borrow can come from a pre-frame idle allocation.
            check(queued == int(block in pending), "queue")
            serial = known[block] = active[block] = loan
        else:
            check(known.get(block) == loan, "unknown")
            if action in (3, 4, 5, 8, 9):
                check(active.get(block) == loan and refs >= 1, "loan")
                if action in (4, 8):
                    check(refs == 1 and queued == int(block in pending), "reference")
                    active.pop(block)
                    if action == 8:
                        check(not queued, "promote")
                        retired.add(block)
                else:
                    check(queued and pending.get(block, (batch, tick)) == (batch, tick), "batch")
                    pending[block] = (batch, tick)
            elif action == 6:
                check(not queued and tick < submits and pending.pop(block, None) == (batch, tick)
                      and bool(refs) == (block in active), "fence")
                fences += 1
            elif action == 7:
                check(not refs and not queued and block not in pending and block not in active,
                      "destroy")
                if site == 8:
                    check(arm == "T", "unexpected trim")
                    destroyed += 1
                retired.add(block)
            else:
                raise ValueError("action")
    check(not pending and not active and fences > 0, "undrained")
    check((destroyed > 0) == (arm == "T"), "trim")
    return dict(fences=fences, trimmed=destroyed, live=len(active))


def analyze(data, dims, trace, arm):
    """Report capacity >= one whole plane. Idle blocks may survive the trace."""
    import dir_nodes
    from ladder import check
    old, extra = split(data)
    index = dir_nodes.records(old, dims, trace)
    peak = dir_nodes.attribution(index, dims)
    check(arm in ("B", "T", "E") and peak["sameFIR"], "arm")
    if arm != "E":
        check(peak["eligible"], "two ties")
    values = physical_events(data["edge"], data["frame"][0][2], arm)
    loans = []
    for site in (2, 5):
        report = dir_nodes.lifetime(old, site)
        check(report["reused"] == (arm == "E"), "return")
        rows = [e for e in old["edge"] if e[1] == site]
        writes = [e for e in rows if e[3] == 5]
        read, = [e for e in rows if e[0] == report["lastRead"]]
        check(len(writes) == 2 and writes[0][4] != writes[1][4], "axes")
        if arm == "E":
            borrow, = [e for e in rows if e[0] == report["nextAlloc"]]
            check(borrow[3] == 2 and writes[1][0] > borrow[0] and
                  writes[1][4:6] == borrow[4:6] and writes[1][4] == read[4], "horizontal")
        else:
            check(read[4] != writes[1][4] and report["lastRead"] < writes[-1][0] < report["release"]
                  and writes[-1][5] != writes[-2][5], "late return")
        loans.append(report)
    return dict(peak=peak, loans=loans, **values)
