"""Transforms for isolated B/E builds. No checkout writes or product toggles."""
from dir_overlay import SOURCES, replace
import lifetime25


# Emit only while the full-size stage recorder is active. Each record in
# dispatch() follows vkCmdDispatch and uses its exact kernel and group count.
RECORD = r"""
        if (dir06::ledger.plane && (dir06::ledger.site == 2 || dir06::ledger.site == 5
                || dir06::ledger.site == 3 || dir06::ledger.site == 6)) {
            std::fprintf(stderr, "d27 dispatch %llu %llu %s %zu %u %u %d %zu %llu %llu %llu\n",
                         dir06::ledger.site, dir06::ledger.part, kernel, size_t(n_threads),
                         unsigned(groups_x), unsigned(groups_y), int(modern_), max_x,
                         dir06::recording_batch, dir06::ledger.submits, dir06::ledger.seq);
        }"""

BARRIER = r"""
                if (dir06::ledger.plane && (dir06::ledger.site == 2 || dir06::ledger.site == 5
                || dir06::ledger.site == 3 || dir06::ledger.site == 6)
                    && stage == VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT
                    && b.requested_bytes == dir06::ledger.plane && !b.persistent) {
                    std::fprintf(stderr, "d27 barrier %llu %llu %llu %llu %llu %llu %llu %u %u %u %u %u %u %u\n",
                                 dir06::ledger.site, dir06::ledger.part, dir06::U(b.dir_storage),
                                 dir06::U(b.dir_loan), dir06::recording_batch, dir06::ledger.submits,
                                 dir06::ledger.seq, count, b.access_stage, stage, b.access,
                                 use.access, barrier.srcAccessMask, barrier.dstAccessMask);
                }"""


def sources(src, arm):
    if arm not in ("B", "E"):
        raise ValueError("isolated arm")
    files = lifetime25.sources(src, arm)
    _, blur, _, gpu, _ = SOURCES
    g = files[gpu]
    call = "vkCmdDispatch(batch_cb_, uint32_t(groups_x), uint32_t(groups_y), 1);"
    g = replace(g, call, call + RECORD)
    line = "barrier.size = VK_WHOLE_SIZE;\n                src_stages |= b.access_stage;"
    g = replace(g, line, line + BARRIER)
    issued = ("vkCmdPipelineBarrier(batch_cb_, src_stages, stage, 0, 0, nullptr, count,"
              " barriers.data(), 0, nullptr);")
    files[gpu] = replace(g, issued, issued + r"""
        if (count && stage == VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT
                && dir06::ledger.plane && (dir06::ledger.site == 2 || dir06::ledger.site == 5
                || dir06::ledger.site == 3 || dir06::ledger.site == 6))
            std::fprintf(stderr, "d27 issued %llu %llu %llu %llu %llu %u %u %u\n",
                         dir06::ledger.site, dir06::ledger.part, dir06::recording_batch,
                         dir06::ledger.submits, dir06::ledger.seq, count, src_stages, stage);""")
    text = files[blur]
    for kind, anchor in (("fir", "    if (!gpu_->dispatch(kernel_v,"),
                         ("iir", "    if (!gpu_->dispatch(kernel_h,")):
        radius = "unsigned(R)" if kind == "fir" else "0u"
        code = (
            "    if (dir06::ledger.plane && (dir06::ledger.site == 2 || dir06::ledger.site == 5\n"
            "                || dir06::ledger.site == 3 || dir06::ledger.site == 6))\n"
            f'        std::fprintf(stderr, "d27 active %llu %llu {kind} %d %d %d %u %u %u %.17g %.17g %.17g\\n",\n'
            "                     dir06::ledger.site, dir06::ledger.part, int(active[0]), int(active[1]), int(active[2]),\n"
            f"                     img.w, img.h, {radius}, sigmas[0], sigmas[1], sigmas[2]);\n")
        text = replace(text, anchor, code + anchor)
    files[blur] = text
    return files
