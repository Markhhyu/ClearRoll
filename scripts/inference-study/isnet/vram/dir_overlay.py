"""Pure source transforms for private build copies. Never modifies the checkout or build flags."""

from pathlib import Path

SOURCES = ("pipeline/pipeline.cpp", "pipeline/blur.cpp", "pipeline/blur.hpp",
           "gpu/vulkan_gpu.cpp", "pipeline/engine.cpp")


def replace(text, anchor, value):
    if text.count(anchor) != 1:
        raise ValueError("DIR-06 source drift: " + anchor[:48])
    return text.replace(anchor, value)


def observer(pipeline, blur, gpu, engine):
    """Mark only the original graph, including promotion/trim between stages."""
    for index, args in enumerate(("raw_tot_0, d1_flat", "corr_1, d1", "corr_2, d2")):
        call = f"if (!apply_corr({args})) return false;"
        pipeline = replace(pipeline, call, f"dir06::ledger.enter({1+3*index});\n        "
                           + call + "\n        dir06::ledger.enter(0);")
    for n in range(2):
        for j, branch in enumerate(("same", "inter")):
            end = f"raw_{branch}_{n}.buf.reset();"
            start = f"if (!diff_{branch}.empty()) {{"
            before, sep, rest = pipeline.rpartition(end)
            if not sep or pipeline.count(end) != 2 - n or start not in before:
                raise ValueError("branch marker")
            pos = before.rindex(start)
            pipeline = (before[:pos] + f"dir06::ledger.enter({2+3*n+j});\n        " + before[pos:]
                        + end + "\n        dir06::ledger.enter(0);" + rest)
    loop = "for (const Component& comp : components) {"
    blur = replace(blur, loop, loop + "\n        if (dir06::ledger.site >= 2 && dir06::ledger.site <= 6)"
                   " dir06::ledger.part = &comp - components.data();")
    start = 'emit("begin");'
    engine = replace(engine, start, start + "\n              dir06::ledger.begin(stage, image.bytes());")
    end = 'emit("end");'
    engine = replace(engine, end, end + "\n            dir06::ledger.end(stage);")

    def append(anchor, extra):
        nonlocal gpu
        gpu = replace(gpu, anchor, anchor + "\n" + extra)

    append("struct Buffer {", "    uint64_t dir_storage = 0, dir_loan = 0, dir_last = 0;")
    append("class VulkanGpu final : public Gpu {", "    uint64_t dir_serial_ = 0;")
    append("++batch_serial_;", "        dir06::recording_batch = batch_serial_;")
    append("best->refs = 1;", """                best->dir_loan = ++dir_serial_;
                best->dir_last = 0;""")
    append("best->requested_bytes = count_requested ? bytes : 0;", """
                dir06::ledger.allocation = dir_serial_;
                dir06::ledger.event(best, 2, dir06::recording_batch);""")
    append("buffers_.push_back(raw);", """        raw->dir_storage = raw->dir_loan = ++dir_serial_;
        dir06::ledger.allocation = dir_serial_;
        dir06::ledger.event(raw, 1, dir06::recording_batch);""")
    append("if (b->refs <= 0) { ++audit_.over_releases; return; }",
           "        if (b->refs == 1) dir06::ledger.event(b, 4, dir06::recording_batch);")
    # Reuse the existing critical section, after queued is set and before sync can retire it.
    gpu = replace(gpu, "void mark_queued(Buffer* b) {",
                  "void mark_queued(Buffer* b, VkAccessFlags dir_access = 0) {")
    gpu = replace(gpu, "mark_queued(bound[i].buffer);",
                  "mark_queued(bound[i].buffer, bound[i].access);")
    append("b->queued = true;", """        if (dir_access & VK_ACCESS_SHADER_READ_BIT)
            dir06::ledger.event(b, 3, dir06::recording_batch);
        if (dir_access & VK_ACCESS_SHADER_WRITE_BIT)
            dir06::ledger.event(b, 5, dir06::recording_batch);""")
    append("bool flush(std::string& error) override {", "        ++dir06::ledger.flushes;")
    append("adapt_batch_budget(submit_ms, dispatches);", "        ++dir06::ledger.submits;")
    append("frame_high_water_ = std::max(frame_high_water_, live);", """        if (dir06::ledger.plane) {
            size_t free = 0, pending = 0, keep = 0, block = 0;
            for (const Buffer* b : buffers_) {
                if (b->persistent) keep += b->bytes;
                else if (!b->refs) (b->queued ? pending : free) += b->bytes;
                if (b->dir_loan == dir06::ledger.allocation) block = b->allocation_bytes;
            }
            dir06::ledger.record(requested, live, free, pending, keep, resident,
                device_heap_bytes_.load(std::memory_order_relaxed),
                device_heap_peak_.load(std::memory_order_relaxed), block, dir06::recording_batch);
        }""")
    prefix = '#include "../dir_observe.hpp"\n'
    return tuple(prefix + text for text in (pipeline, blur, gpu, engine))


def overlay(src, *, trace=False, candidate=False):
    """Return only source texts. The owner writes to a separate disposable build tree."""
    pipeline, blur, header, gpu, engine = [(src / name).read_text(encoding="utf8") for name in SOURCES]
    if candidate:
        from dir_candidate import apply_candidate
        pipeline, blur, header = apply_candidate(pipeline, blur, header)
    if trace:
        pipeline, blur, gpu, engine = observer(pipeline, blur, gpu, engine)
    files = dict(zip(SOURCES, (pipeline, blur, header, gpu, engine)))
    if trace:
        files["dir_observe.hpp"] = Path(__file__).with_name("dir_observe.hpp").read_text(encoding="utf8")
    return files
