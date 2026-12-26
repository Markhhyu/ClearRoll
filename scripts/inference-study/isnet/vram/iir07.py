"""DIR-07: high-resolution dual-radius DIR / IIR memory model.

Pure standard-library, in-memory model using only public source line references
and already-published, de-identified research numbers.  It does not touch a
device, files, or the original engine sources.

Model boundaries:
  * Primary full-frame planes are FP32 RGB planes of 12*W*H bytes
    (engine/src/pipeline/image.hpp:15-27).  Small tables, alignment padding,
    driver metadata and staging are reported separately or left as residuals.
  * Non-persistent request peaks follow vulkan_gpu.cpp:2141-2156 (requested
    bytes of pooled buffers with refs > 0, persistent buffers excluded).
  * Pool capacity/state follows vulkan_gpu.cpp:1270-1289 and 2038-2139;
    trimming follows vulkan_gpu.cpp:1290-1347 and gpu.hpp:447-458.
  * DIR node/lifetime line numbers follow pipeline.cpp:1933-2119 and
    blur.cpp:38-192,247-332 at the frozen product source.
"""

from __future__ import annotations

import json
import math

MIB = 1 << 20
SMALL_SIGMA_MAX = 3.0
FILM_FORMAT_MM = 35.0
SAME_UM = 16.0
INTER_UM = 30.0
TAIL_UM = 200.0
TAIL_WEIGHT = 0.06
TAIL_SIGMA_RATIOS = (0.5360, 1.5236, 2.7684)  # numeric.cpp:108-118
CMAX_L = 64
CMAX_H = 720
CMAX_BYTES = CMAX_L * CMAX_H * 4
STATS_BYTES = 12

BOUNDARY = ((6562, 4374), (6563, 4374))
TARGET_DIMS = (7008, 4672)
HISTORY_DIMS = ((4000, 3000), (6000, 4000))
ALL_DIMS = ((4000, 3000), (6000, 4000), (6562, 4374), (6563, 4374), (7008, 4672))
TOT0_MODES = ("last_reusable", "last_blocked", "alias_retained")
READS_SEMANTICS = "conservative_bound_reads"

SOURCE_REFS = {
    "plane": "image.hpp:15-27; pipeline.cpp:69-71,887-895",
    "same_sigma": "params.hpp:194,512; pipeline.cpp:1561,1749-1758,3483-3490",
    "inter_sigma": "params.hpp:189-198; pipeline.cpp:1760-1778; numeric.cpp:108-118",
    "branch": "numeric.hpp:114; blur.cpp:247-281; blur.cpp:38-108,110-192",
    "mixture": "blur.cpp:298-332; pipeline.cpp:2059-2110",
    "apply_corr": "pipeline.cpp:2008-2027",
    "tot0": "pipeline.cpp:2052-2056",
    "cmax_stats": "cam16.hpp:40-41; view_process.cpp:305,348",
    "tiers": "engine.cpp:122,167-172,633-638,1488-1516",
    "pool": "vulkan_gpu.cpp:970-983,1270-1289,1290-1347,2038-2139,2141-2156",
    "submit": "vulkan_gpu.cpp:1204-1215,1217-1231,1531-1624; gpu.hpp:447-458",
    "heap": "vulkan_gpu.cpp:2668-2687",
    "blur_reads": "blur.cpp:92-107 (FIR vertical/horizontal bindings), 161-182 "
                  "(IIR dummy/acc bindings, horizontal then vertical)",
    "reclaim": "pipeline.cpp:3418-3420,3893-3897,4685-4688,4761; view_process.cpp:500; engine.cpp:3921-3943; main.cpp:1000-1058",
}

# Already-published de-identified records (staged.json, phase.json, dir06.json).
STAGED_HISTORY = {
    "12MP": {
        "dims": (4000, 3000), "open": 153.140625, "mask": 423.65625,
        "inferPeak": 1504.41796875, "render": 558.36328125,
        "renderPeak": 1118.56640625, "export": 800.92578125,
        "exportPeak": 1522.89453125, "closed": 23.77734375,
        "preflightFree": 4656, "free": 3132, "peak": 1522.89453125,
        "shared": 379.65625, "working": 733.41015625,
        "heapPeak": 1514.2011108398438,
    },
    "24MP": {
        "dims": (6000, 4000), "open": 290.46484375, "mask": 538.85546875,
        "inferPeak": 1106.72265625, "render": 691.421875,
        "renderPeak": 1156.32421875, "export": 1339.12109375,
        "exportPeak": 2712.5859375, "closed": 23.765625,
        "preflightFree": 4654, "free": 1939, "peak": 2712.5859375,
        "shared": 374.65625, "working": 716.23828125,
        "heapPeak": 2704.0936889648438,
    },
}

# phase.json, phase12, mode T sample (bytes).  ENDS order is
# (live, free, persistent, observed_frame_high_water); begin/end's fourth
# element is a cumulative high-water marker, never added to live/free/persist.
# PEAKS order is (requested_at_capacity_peak, stage_requested_live_peak,
# stage_live_capacity_peak, stage_resident_peak).
PHASE12_TRACE = {
    "film": {
        "begin": (0, 77563336, 276302464, 0),
        "end": (144000000, 797545928, 276302464, 1152017408),
        "peaks": (1152000144, 1152000144, 1152017408, 1507935520),
        "estimate": 720000000, "payload": None,
    },
    "print": {
        "begin": (0, 1085563336, 420302464, 1152017408),
        "end": (144000000, 77563336, 420304732, 1152017408),
        "peaks": (432000072, 432000072, 432017408, 1507937808),
        "estimate": 432000000, "payload": None,
    },
    "output-export": {
        "begin": (0, 77563336, 564304732, 1152017408),
        "end": (0, 184843336, 564304732, 1152017408),
        "peaks": (288184332, 288184332, 297442304, 931937808),
        "estimate": None, "payload": 72000000,
    },
    "after": (184843336, 0, 184843336, 0, 564304732),
}

DIR06_EVIDENCE = {
    "groups": (
        ("dir06-dt12", "stopped", "other", 1, 0),
        ("dir06-pack12", "stopped", "other", 1, 0),
        ("dir06-dt12dll", "stopped", "short-window", 2, 0),
        ("dir06-dt12mem", "stopped", "short-window", 4, 0),
        ("dir06-ready4", "stopped", "calibration", 1, 0),
    ),
    "target": {
        "batch": "dir06-target", "state": "unadmitted", "floor": 5496,
        "points": 108, "min_free": 4271, "max_free": 4722,
    },
    "phase12": {"state": "passed", "required": 4096, "done": 4},
    "phase24": {"state": "stopped", "required": 4488, "done": 0},
}


def mib(value: int | float) -> float:
    return float(value) / MIB


def tier_dims(width: int, height: int, long_edge: int) -> tuple[int, int]:
    """Tier image shape as engine.cpp:633-638 (double product, then truncate).

    Both axes are computed as ``uint32_t(double(axis) * (max_size/longest))``.
    Because the division is rounded first, IEEE-754 can land one pixel below
    the target even on the longest axis (e.g. 6562 at 3400 -> 3399).
    """
    edge = max(width, height)
    if long_edge <= 0 or edge <= long_edge:
        return width, height
    scale = float(long_edge) / float(edge)
    return (max(1, int(width * scale)), max(1, int(height * scale)))


def same_sigma(width: int, height: int) -> float:
    """Same-layer DIR sigma in pixels: 16 um * edge / 35000 um."""
    return SAME_UM * float(max(width, height)) / (FILM_FORMAT_MM * 1000.0)


def inter_sigmas(width: int, height: int) -> tuple[float, ...]:
    """Inter-layer core plus three exponential-tail Gaussian surrogates."""
    edge = float(max(width, height))
    tail = TAIL_UM * edge / (FILM_FORMAT_MM * 1000.0)
    return (INTER_UM * edge / (FILM_FORMAT_MM * 1000.0),) + tuple(
        ratio * tail for ratio in TAIL_SIGMA_RATIOS
    )


def kernel_for(sigma: float) -> str:
    if sigma <= 0.0:
        return "identity"
    return "FIR" if sigma < SMALL_SIGMA_MAX else "IIR"


def mixture_peak_planes(
    kernels: tuple[float | str, ...] | list[float | str]
) -> int:
    """Primary non-persistent planes at a mixture, excluding persistent source.

    Base at the DIR overlap is five planes (cmy, log_raw, raw_same, raw_inter,
    d1_flat; pipeline.cpp:2029-2060).  Every first/next FIR component needs
    zero+vertical+out (or accumulator+vertical+out): base+3 = 8.  Every IIR
    component needs zero+out / accumulator+out: base+2 = 7 (blur.cpp:69-71,
    146, 298-332).  Any FIR component in the mixture therefore reaches 8.
    """
    if not kernels:
        raise ValueError("mixture needs at least one component")
    branches = tuple(k if isinstance(k, str) else kernel_for(float(k))
                     for k in kernels)
    return 8 if any(branch == "FIR" for branch in branches) else 7


def summary(width: int, height: int) -> dict:
    """Frame geometry, branch classification and primary request scenarios."""
    edge = max(width, height)
    p_bytes = 12 * width * height
    q_dims = tier_dims(width, height, 3400)
    m_dims = tier_dims(width, height, 1600)
    q_bytes = 12 * q_dims[0] * q_dims[1]
    m_bytes = 12 * m_dims[0] * m_dims[1]
    bayer_bytes = (2 * width * height + 3) & ~3
    packed16_bytes = (6 * width * height + 3) & ~3
    ssig = same_sigma(width, height)
    isig = inter_sigmas(width, height)
    same_k = (kernel_for(ssig),)
    inter_k = tuple(kernel_for(s) for s in isig)
    same_peak = mixture_peak_planes(same_k)
    inter_peak = mixture_peak_planes(inter_k)
    nonpersistent = max(same_peak, inter_peak, 7)  # apply_corr #1 is at 7
    planes = nonpersistent
    dir_overlap = (planes + 1) * p_bytes + q_bytes + m_bytes
    raw_overlap = dir_overlap + bayer_bytes
    return {
        "dims": (width, height),
        "edge": edge,
        "p_bytes": p_bytes,
        "p_mib": mib(p_bytes),
        "q_dims": q_dims,
        "q_bytes": q_bytes,
        "q_mib": mib(q_bytes),
        "m_dims": m_dims,
        "m_bytes": m_bytes,
        "m_mib": mib(m_bytes),
        "bayer_bytes": bayer_bytes,
        "bayer_mib": mib(bayer_bytes),
        "packed16_bytes": packed16_bytes,
        "packed16_mib": mib(packed16_bytes),
        "same_sigma": ssig,
        "inter_sigmas": isig,
        "same_kernels": same_k,
        "inter_kernels": inter_k,
        "same_peak_planes": same_peak,
        "inter_peak_planes": inter_peak,
        "nonpersistent_peak_planes": planes,
        "nonpersistent_peak_bytes": planes * p_bytes,
        "nonpersistent_peak_mib": mib(planes * p_bytes),
        "persistent_retained_bytes": p_bytes + q_bytes + m_bytes,
        "persistent_retained_mib": mib(p_bytes + q_bytes + m_bytes),
        "dir_overlap_bytes": dir_overlap,
        "dir_overlap_mib": mib(dir_overlap),
        "raw_overlap_bytes": raw_overlap,
        "raw_overlap_mib": mib(raw_overlap),
        "view_pair_request_mib": mib(5 * p_bytes + q_bytes + m_bytes),
        "pack_request_mib": mib(4 * p_bytes + q_bytes + m_bytes + packed16_bytes),
    }


def preview_summary(width: int, height: int) -> dict:
    """Preview-tier DIR peak (Q plane) plus retained full source P and meter M."""
    full = summary(width, height)
    q_dims = full["q_dims"]
    q = 12 * q_dims[0] * q_dims[1]
    # Preview-tier mixture runs on 3400-long-edge planes; classify at edge=3400.
    preview_trace_shape = (q_dims[0], q_dims[1])
    preview_frame = summary(*preview_trace_shape)
    # nonpersistent (excluding persistent source/Q/M) is 8*Q at edge 3400.
    nonpersistent = preview_frame["nonpersistent_peak_planes"] * q
    total = full["p_bytes"] + q + full["m_bytes"] + nonpersistent
    return {
        "full_dims": (width, height),
        "q_dims": q_dims,
        "q_plane_mib": mib(q),
        "same_sigma": preview_frame["same_sigma"],
        "same_kernel": preview_frame["same_kernels"][0],
        "inter_kernels": preview_frame["inter_kernels"],
        "nonpersistent_peak_planes": preview_frame["nonpersistent_peak_planes"],
        "nonpersistent_peak_bytes": nonpersistent,
        "nonpersistent_peak_mib": mib(nonpersistent),
        "persistent_full_source_mib": full["p_mib"],
        "preview_request_including_saved_q_mib": mib(total),
        "raw_preview_request_mib": mib(total + full["bayer_bytes"]),
        "note": "P0+9Q+M: 8Q nonpersistent plus persistent full source, saved Q and M",
    }


class _PlanePool:
    """Toy equal-size P-block pool with reference counts per block.

    Mirrors vulkan_gpu.cpp:1275-1288 and 2141-2156:
      * requested/live_capacity count every non-persistent block with refs > 0
        once (an alias keeps refs > 0 and remains counted);
      * a block with refs == 0 is free/pending (queued) and still contributes
        to pool total capacity until trimmed/destroyed.
    """

    def __init__(self) -> None:
        self.capacity = 0
        self.peak = 0
        self.free: list[int] = []
        self.blocked: list[int] = []
        self.live_blocks: dict[str, int] = {}
        self.refs: dict[int, int] = {}

    def live_count(self) -> int:
        return sum(1 for block, refs in self.refs.items() if refs > 0)

    def acquire(self, name: str, alias_of: str | None = None) -> None:
        if name in self.live_blocks:
            raise ValueError(f"live alias: {name}")
        if alias_of is not None:
            if alias_of not in self.live_blocks:
                raise ValueError(f"alias of non-live plane: {alias_of}")
            block = self.live_blocks[alias_of]
            self.refs[block] += 1
        elif self.free:
            block = self.free.pop()
            self.refs[block] = 1
        else:
            self.capacity += 1
            block = self.capacity
            self.refs[block] = 1
            self.peak = max(self.peak, self.capacity)
        self.live_blocks[name] = block

    def release(self, name: str, blocked: bool = False) -> None:
        if name not in self.live_blocks:
            raise ValueError(f"release of non-live plane: {name}")
        block = self.live_blocks.pop(name)
        self.refs[block] -= 1
        if self.refs[block] == 0:
            if blocked:
                self.blocked.append(block)
            else:
                self.free.append(block)

    def retire_blocked(self) -> None:
        """Once an in-flight zero-ref block retires, it becomes free in-pool.

        Capacity is not reduced here (trim/destroy is separate); this only
        allows later allocations to reuse the block.
        """
        for block in self.blocked:
            if self.refs.get(block, 0) == 0 and block not in self.free:
                self.free.append(block)
        self.blocked.clear()


def trace_dir(width: int, height: int, *, release_tot0_early: bool = False,
              tot0_mode: str = "last_reusable") -> dict:
    """Trace the two fixed-point rounds of the dual-radius DIR node.

    Plane-level read/write, last-use, release, co-high and equal-size pool
    state are tracked.  ``reads`` is the **conservative bound-read set** (every
    storage buffer bound to the dispatch, including dummy/accumulator bindings
    on the first axis that the shader may not mathematically consume);
    ``math_reads`` gives the per-axis mathematical dependency, e.g. FIR
    vertical and IIR horizontal bind zero/acc as dummy but do not read it as
    arithmetic input.  ``last_use`` follows the conservative bound-read set
    (handle/barrier lifetime); ``math_last_use`` follows math reads.

    ``release_tot0_early`` moves only raw_tot_0's release from
    pipeline.cpp:2056 to inside apply_corr after subtract dispatch and before
    curve_interp allocation at P2025; P2024 barrier is unchanged.  The three
    ``tot0_mode`` cases are kept separate:
      * ``last_reusable``: final reference drops to refs==0 and the block is
        reusable.  In default batch mode ``queued`` alone is still reusable
        (V2062: ``!queued || !sync_dispatch_``); only ``queued &&
        sync_dispatch_`` (or a non-fitting block) is non-reusable.
      * ``last_blocked``: final reference drops to refs==0 but the block is
        non-reusable while in flight (e.g. queued && sync_dispatch_ or size
        does not fit).  Requested/live_capacity drop by one plane, while the
        zero-ref block remains in pool total capacity.  The toy retires it
        after apply_corr1 for an isolated comparison; if it stays unavailable
        across later allocations it can raise later pool capacity.
      * ``alias_retained``: another handle keeps refs>0.  V2143 (requested)
        and V1283 (live_bytes) still count the block, so there is no request
        or capacity drop and dst cannot reuse it.  The toy releases the alias
        after apply_corr1 to isolate this peak.
    """
    if tot0_mode not in TOT0_MODES:
        raise ValueError(f"unknown tot0_mode: {tot0_mode}")
    active_mode = tot0_mode if release_tot0_early else None
    pool = _PlanePool()
    live: set[str] = set()
    events: list[dict] = []
    releases: list[dict] = []
    retirements: list[dict] = []
    last_use: dict[str, dict] = {}
    math_last_use: dict[str, dict] = {}
    node_peak: dict[str, int] = {}
    barriers: list[str] = []

    def acquire(name: str) -> None:
        pool.acquire(name)
        live.add(name)

    def acquire_alias(name: str, target: str) -> None:
        pool.acquire(name, alias_of=target)
        live.add(name)

    def release(name: str, line: str, note: str = "", blocked: bool = False) -> None:
        if name not in live:
            return
        pool.release(name, blocked=blocked)
        live.remove(name)
        releases.append({"plane": name, "line": line, "note": note})

    def record(node: str, op: str, line: str, reads: tuple[str, ...],
               writes: tuple[str, ...], note: str = "",
               math_reads: tuple[str, ...] | None = None) -> None:
        if math_reads is None:
            math_reads = reads
        if not set(math_reads) <= set(reads):
            raise ValueError(f"math_reads not subset of bound reads at {node}/{op}")
        for name in reads:
            if name not in live:
                raise ValueError(f"read of non-live plane {name} at {node}/{op}")
        for name in writes:
            if name not in live:
                raise ValueError(f"write of non-live plane {name} at {node}/{op}")
            last_use[name] = {"node": node, "op": op, "line": line}
            math_last_use[name] = {"node": node, "op": op, "line": line}
        # Conservative bound-read set updates handle/barrier last_use; math
        # reads update the separate arithmetic-dependency last use.
        for name in reads:
            last_use[name] = {"node": node, "op": op, "line": line}
        for name in math_reads:
            math_last_use[name] = {"node": node, "op": op, "line": line}
        live_planes = pool.live_count()
        snapshot = {
            "node": node, "op": op, "line": line,
            "reads": list(reads), "reads_kind": READS_SEMANTICS,
            "math_reads": list(math_reads), "writes": list(writes),
            "requested_live_planes": live_planes,
            "live_capacity_planes": live_planes,
            "pool_total_capacity_planes": pool.capacity,
            "live_count": live_planes, "live": sorted(live),
            "note": note,
        }
        events.append(snapshot)
        node_peak[node] = max(node_peak.get(node, 0), live_planes)

    def barrier(line: str) -> None:
        barriers.append(line)

    def eval_raw(node: str, src: str, dst: str, line: str) -> None:
        acquire(dst)
        record(node, "eval_raw", line, (src,), (dst,))

    def lincomb(node: str, reads: tuple[str, ...], dst: str, line: str) -> None:
        acquire(dst)
        record(node, "lincomb", line, reads, (dst,))

    def mixture(node: str, src: str, kernels: tuple[str, ...],
                out: str, call_line: str) -> None:
        acc: str | None = None
        for index, branch in enumerate(kernels):
            if index == 0:
                acquire("zero")
                out_name = out if len(kernels) == 1 else f"{out}_acc0"
                if branch == "FIR":
                    acquire("v_tmp")
                    acquire(out_name)
                    record(node, "fir_v", "B92-95", (src, "zero"), ("v_tmp",),
                           f"{call_line}; blur.cpp:69-71,92-95; vertical binds "
                           f"dummy acc but math reads src only",
                           math_reads=(src,))
                    record(node, "fir_h", "B104-107", ("v_tmp", "zero"), (out_name,),
                           f"{call_line}; blur.cpp:104-107; horizontal carries "
                           f"acc/weight",
                           math_reads=("v_tmp", "zero"))
                    release("v_tmp", "B108", "FIR tmp destroyed at fir return")
                elif branch == "IIR":
                    acquire(out_name)
                    record(node, "iir_h", "B173-177", (src, "zero"), (out_name,),
                           f"{call_line}; blur.cpp:146,173-177; horizontal binds "
                           f"dummy acc but math reads src only",
                           math_reads=(src,))
                    record(node, "iir_v", "B178-182", (out_name, "zero"), (out_name,),
                           f"{call_line}; blur.cpp:178-182; vertical carries "
                           f"acc/weight (in-place out)",
                           math_reads=(out_name, "zero"))
                else:
                    raise ValueError("DIR component sigma must be positive FIR/IIR")
                acc = out_name
                release("zero", "B316", "zero destroyed after first gaussian")
            else:
                assert acc is not None
                next_name = out if index == len(kernels) - 1 else f"{out}_acc{index}"
                if branch == "FIR":
                    acquire("v_tmp")
                    acquire(next_name)
                    record(node, "fir_v", "B92-95", (src, acc), ("v_tmp",),
                           f"{call_line}; gradient component {index}; vertical "
                           f"binds acc but math reads src only",
                           math_reads=(src,))
                    record(node, "fir_h", "B104-107", ("v_tmp", acc), (next_name,),
                           f"{call_line}; blur.cpp:104-107; horizontal carries acc",
                           math_reads=("v_tmp", acc))
                    release("v_tmp", "B108", "FIR tmp destroyed at fir return")
                elif branch == "IIR":
                    acquire(next_name)
                    record(node, "iir_h", "B173-177", (src, acc), (next_name,),
                           f"{call_line}; blur.cpp:173-177; horizontal binds acc "
                           f"but math reads src only",
                           math_reads=(src,))
                    record(node, "iir_v", "B178-182", (next_name, acc), (next_name,),
                           f"{call_line}; blur.cpp:178-182; vertical carries acc "
                           f"(in-place out)",
                           math_reads=(next_name, acc))
                else:
                    raise ValueError("DIR component sigma must be positive FIR/IIR")
                release(acc, "B321", "previous accumulator released by move assignment")
                acc = next_name
            barrier("B327")

    def apply_corr(node: str, corr: str, dst: str, early: bool,
                   caller_release_line: str, early_mode: str | None = None,
                   alias_name: str | None = None) -> None:
        acquire("log_raw_0")
        record(node, "subtract", "P2013-2022", ("log_raw", corr), ("log_raw_0",),
               "receiver_sub or lincomb; last read of corr_in")
        if early:
            if early_mode == "last_reusable":
                release(corr, "P2024/P2056 (moved early; last ref reusable)",
                        "refs==0; reuse allowed in default batch even queued "
                        "(V2062 !queued||!sync_dispatch_) or after sync completion",
                        blocked=False)
            elif early_mode == "last_blocked":
                release(corr, "P2024/P2056 (moved early; refs==0 non-reusable)",
                        "refs==0 but in-flight non-reusable now (e.g. queued && "
                        "sync_dispatch_ or capacity not fitting); zero-ref block "
                        "stays in pool total capacity", blocked=True)
            elif early_mode == "alias_retained":
                release(corr, "P2024/P2056 (local moved; alias refs>0)",
                        "another handle keeps refs>0: V2143/V1283 still count the "
                        "block; dst cannot reuse it", blocked=False)
            else:
                raise ValueError("early release needs a valid tot0_mode")
        barrier("P2024")
        acquire(dst)
        record(node, "curve", "P2025-2026", ("log_raw_0",), (dst,),
               "curve_interp alloc_like dst after P2024")
        release("log_raw_0", "P2027", "apply_corr return")
        if early and early_mode == "alias_retained" and alias_name:
            release(alias_name, "P2056 alias-drop (isolated)",
                    "alias handle dropped after apply_corr1 curve for isolated "
                    "comparison; if held longer it would stay in refs>0 counts")
        if early and early_mode == "last_blocked":
            pool.retire_blocked()
            retirements.append({
                "line": "P2056 retire (isolated)",
                "note": "in-flight zero-ref block retired to free; pool total "
                        "capacity is unchanged (not destroyed); if still "
                        "non-reusable across later allocations toy capacity "
                        "would not reuse it",
            })
        if not early:
            release(corr, caller_release_line, "caller reset after apply_corr")

    # ---- round 0 / round 1, dual-radius path (pipeline.cpp:1987-2112) ----
    acquire("cmy")
    acquire("log_raw")
    eval_raw("eval_raw_same_1", "cmy", "raw_same_0", "P2037")
    eval_raw("eval_raw_inter_1", "cmy", "raw_inter_0", "P2038")
    barrier("P2039")
    lincomb("lincomb_tot_0", ("raw_same_0", "raw_inter_0"), "raw_tot_0", "P2053")
    if release_tot0_early and active_mode == "alias_retained":
        acquire_alias("raw_tot_0_alias", "raw_tot_0")
    barrier("P2054")
    apply_corr("apply_corr1", "raw_tot_0", "d1_flat", release_tot0_early, "P2056",
               early_mode=active_mode,
               alias_name="raw_tot_0_alias" if active_mode == "alias_retained" else None)
    kernels_same = (kernel_for(same_sigma(width, height)),)
    kernels_inter = tuple(kernel_for(s) for s in inter_sigmas(width, height))
    mixture("mix_same_1", "raw_same_0", kernels_same, "diff_same_0", "P2060")
    release("raw_same_0", "P2064", "reset after mixture")
    mixture("mix_inter_1", "raw_inter_0", kernels_inter, "diff_inter_0", "P2066")
    release("raw_inter_0", "P2070", "reset after mixture")
    lincomb("lincomb_corr_1", ("diff_same_0", "diff_inter_0"), "corr_1", "P2071")
    release("diff_same_0", "P2072", "reset after lincomb")
    release("diff_inter_0", "P2073", "reset after lincomb")
    barrier("P2074")
    apply_corr("apply_corr2", "corr_1", "d1", False, "P2076")
    barrier("P2077")
    lincomb("lincomb_edge_delta", ("d1", "d1_flat"), "edge_delta", "P2081")
    release("d1_flat", "P2082", "reset after edge lincomb")
    barrier("P2083")
    lincomb("lincomb_d_eff", ("cmy", "edge_delta"), "d_eff", "P2084")
    release("edge_delta", "P2085", "reset after d_eff lincomb")
    barrier("P2086")
    eval_raw("eval_raw_same_2", "d_eff", "raw_same_1", "P2089")
    eval_raw("eval_raw_inter_2", "d_eff", "raw_inter_1", "P2090")
    release("d_eff", "P2091", "reset after round-2 raw inputs")
    barrier("P2092")
    mixture("mix_same_2", "raw_same_1", kernels_same, "diff_same_1", "P2094")
    release("raw_same_1", "P2098", "reset after mixture")
    mixture("mix_inter_2", "raw_inter_1", kernels_inter, "diff_inter_1", "P2100")
    release("raw_inter_1", "P2104", "reset after mixture")
    lincomb("lincomb_corr_2", ("diff_same_1", "diff_inter_1"), "corr_2", "P2105")
    release("diff_same_1", "P2106", "reset after lincomb")
    release("diff_inter_1", "P2107", "reset after lincomb")
    barrier("P2108")
    apply_corr("apply_corr3", "corr_2", "d2", False, "P2110")
    barrier("P2111")
    lincomb("lincomb_out", ("d1", "d2"), "d_out", "P2112")
    release("d1", "P2113", "eval_step return")
    release("d2", "P2113", "eval_step return")
    release("cmy", "P2116", "node cleanup")
    release("log_raw", "P2117", "node cleanup")

    top = max(node_peak.values())
    co_high = sorted(node for node, peak in node_peak.items() if peak == top)
    apply1_events = [e for e in events if e["node"] == "apply_corr1"]
    apply1_req = max(e["requested_live_planes"] for e in apply1_events)
    apply1_livecap = max(e["live_capacity_planes"] for e in apply1_events)
    apply1_pool_total = max(e["pool_total_capacity_planes"] for e in apply1_events)
    return {
        "dims": (width, height),
        "same_kernel": kernels_same[0],
        "inter_kernels": list(kernels_inter),
        "events": events,
        "barriers": barriers,
        "last_use": last_use,
        "last_use_basis": READS_SEMANTICS,
        "math_last_use": math_last_use,
        "releases": releases,
        "retirements": retirements,
        "node_peak_planes": node_peak,
        "request_peak_planes": top,
        "request_peak_mib": mib(top * 12 * width * height),
        "live_capacity_peak_planes": max(
            e["live_capacity_planes"] for e in events
        ),
        "pool_total_capacity_peak_planes": pool.peak,
        "co_high_nodes": co_high,
        "apply_corr1_request_planes": apply1_req,
        "apply_corr1_live_capacity_planes": apply1_livecap,
        "apply_corr1_pool_total_planes": apply1_pool_total,
        "apply_corr1_peak_planes": apply1_req,
        "release_tot0_early": bool(release_tot0_early),
        "tot0_mode": active_mode,
        "reads_semantics": READS_SEMANTICS,
    }


def pool_reuse_eligible(*, refs: int, queued: bool, sync_dispatch: bool,
                        persistent: bool, fits: bool) -> bool:
    """V2038-2079 reuse predicate (non-persistent, refs==0, queue rule).

    ``queued`` alone is not a rejection: V2062 is ``!queued || !sync_dispatch_``.
    In default batch (``sync_dispatch_ == False``) a queued zero-ref block is
    reusable; only ``queued && sync_dispatch_`` (or ``fits == False``) fails.
    A block with ``refs > 0`` (alias) is still counted by V2143/V1283 and is
    not eligible for reuse.
    """
    if refs < 0:
        raise ValueError("refs")
    return bool(not persistent and refs == 0 and (not queued or not sync_dispatch)
                and fits)


def capacity_fits(block_bytes: int, request_bytes: int,
                  floor: int = 64 * MIB) -> bool:
    """V2062-2064: block >= request and difference <= max(request, 64 MiB)."""
    return bool(block_bytes >= request_bytes and
                block_bytes - request_bytes <= max(request_bytes, floor))


def prune_eligible(block_bytes: int, request_bytes: int, *, refs: int = 0,
                   queued: bool = False, persistent: bool = False,
                   floor: int = 64 * MIB) -> bool:
    """V2053-2059 idle oversized-block destruction predicate."""
    if request_bytes < MIB:
        return False
    return bool(not persistent and refs == 0 and not queued and
                block_bytes > request_bytes and
                block_bytes - request_bytes > max(request_bytes, floor))


def incompatible_trim_floor(image_bytes: int) -> int:
    """pipeline.cpp:3418-3420: 4 MiB for >=256 MiB planes, else 64 MiB."""
    return (4 << 20) if image_bytes >= (256 << 20) else (64 << 20)


def phase_trim_keep(image_bytes: int, live_bytes: int,
                    keep_free_bytes: int = 0) -> dict:
    """gpu.hpp:447-458: trim_idle_for_phase never forces an empty idle budget."""
    floor = 64 << 20
    if image_bytes < floor:
        return {"runs": False, "keep_bytes": None, "idle_budget": None,
                "flush_required": False}
    idle_budget = max(floor, keep_free_bytes)
    return {"runs": True, "keep_bytes": live_bytes + idle_budget,
            "idle_budget": idle_budget, "flush_required": True}


def trim_pool_zero_clears_staging(keep_bytes: int) -> bool:
    """V1290-1327: upload/read/transfer slots are destroyed only at keep==0."""
    if keep_bytes < 0:
        raise ValueError("keep_bytes")
    return keep_bytes == 0


def reclaim_summary(image_bytes: int, p_bytes: int) -> dict:
    """Static reclamation boundaries at a full-frame DIR/readback boundary."""
    return {
        "in_node_trim": False,
        "phase_trim": phase_trim_keep(image_bytes, p_bytes, p_bytes),
        "phase_trim_zero_free": phase_trim_keep(image_bytes, p_bytes, 0),
        "incompatible_floor_bytes": incompatible_trim_floor(image_bytes),
        "staging_cleared_keep_zero": trim_pool_zero_clears_staging(0),
        "staging_cleared_phase_keep": trim_pool_zero_clears_staging(1),
        "heap_peak_historical": True,
        "note": "release returns a handle to the pool; node_barrier is not a wait; "
                "VMA heap high-water is monotonic and trim_pool(0) is not inside DIR",
    }


def tot0_effect(width: int, height: int) -> dict:
    """Single-variable hypothesis model for early raw_tot_0 release.

    Separates three cases at apply_corr1: final reference reusable,
    refs==0 in-flight non-reusable, and alias retained (refs>0).  Requested,
    live_capacity and pool_total are distinct counters (V2141-2156, V1283,
    V1281); queued alone is not treated as non-reusable in default batch mode.
    """
    base = trace_dir(width, height, release_tot0_early=False)
    cases = {
        mode: trace_dir(width, height, release_tot0_early=True, tot0_mode=mode)
        for mode in TOT0_MODES
    }
    p_bytes = 12 * width * height

    def metrics(trace: dict) -> dict:
        return {
            "apply_corr1_request_planes": trace["apply_corr1_request_planes"],
            "apply_corr1_live_capacity_planes":
                trace["apply_corr1_live_capacity_planes"],
            "apply_corr1_pool_total_planes":
                trace["apply_corr1_pool_total_planes"],
            "stage_request_peak_planes": trace["request_peak_planes"],
            "stage_live_capacity_peak_planes":
                trace["live_capacity_peak_planes"],
            "stage_pool_total_capacity_peak_planes":
                trace["pool_total_capacity_peak_planes"],
            "co_high_nodes": trace["co_high_nodes"],
        }

    base_m = metrics(base)
    case_m = {mode: metrics(trace) for mode, trace in cases.items()}
    reusable = case_m["last_reusable"]
    blocked = case_m["last_blocked"]
    alias = case_m["alias_retained"]
    same_sequence = all(
        [(e["node"], e["op"]) for e in cases[mode]["events"]] ==
        [(e["node"], e["op"]) for e in base["events"]]
        for mode in TOT0_MODES
    )
    same_barriers = all(cases[mode]["barriers"] == base["barriers"]
                        for mode in TOT0_MODES)
    return {
        "requested_live_planes": base_m["stage_request_peak_planes"],
        "live_capacity_planes": base_m["stage_live_capacity_peak_planes"],
        "baseline": base_m,
        "cases": case_m,
        # Keep concise aliases for the reusable case used in the CLI line.
        "early_stage_peak_planes": reusable["stage_request_peak_planes"],
        "baseline_co_high": base["co_high_nodes"],
        "early_co_high": reusable["co_high_nodes"],
        "baseline_apply_corr1_planes": base_m["apply_corr1_request_planes"],
        "early_apply_corr1_planes": reusable["apply_corr1_request_planes"],
        "early_apply_corr1_live_capacity_planes":
            reusable["apply_corr1_live_capacity_planes"],
        "early_apply_corr1_pool_total_planes":
            reusable["apply_corr1_pool_total_planes"],
        "single_variable_request_drop_bytes":
            (base_m["apply_corr1_request_planes"] -
             reusable["apply_corr1_request_planes"]) * p_bytes,
        "live_capacity_drop_bytes":
            (base_m["apply_corr1_live_capacity_planes"] -
             reusable["apply_corr1_live_capacity_planes"]) * p_bytes,
        "pool_total_drop_bytes":
            (base_m["apply_corr1_pool_total_planes"] -
             reusable["apply_corr1_pool_total_planes"]) * p_bytes,
        "nonreusable_request_drop_bytes":
            (base_m["apply_corr1_request_planes"] -
             blocked["apply_corr1_request_planes"]) * p_bytes,
        "nonreusable_pool_total_drop_bytes":
            (base_m["apply_corr1_pool_total_planes"] -
             blocked["apply_corr1_pool_total_planes"]) * p_bytes,
        "alias_request_drop_bytes":
            (base_m["apply_corr1_request_planes"] -
             alias["apply_corr1_request_planes"]) * p_bytes,
        "alias_pool_total_drop_bytes":
            (base_m["apply_corr1_pool_total_planes"] -
             alias["apply_corr1_pool_total_planes"]) * p_bytes,
        "stage_request_drop_bytes": (
            base_m["stage_request_peak_planes"] -
            reusable["stage_request_peak_planes"]
        ) * p_bytes,
        "queued_default_batch_reusable": pool_reuse_eligible(
            refs=0, queued=True, sync_dispatch=False, persistent=False, fits=True),
        "queued_sync_dispatch_reusable": pool_reuse_eligible(
            refs=0, queued=True, sync_dispatch=True, persistent=False, fits=True),
        "alias_refs_positive_reusable": pool_reuse_eligible(
            refs=1, queued=False, sync_dispatch=False, persistent=False, fits=True),
        "events_equal": same_sequence,
        "barriers_equal": same_barriers,
        "reads_semantics": READS_SEMANTICS,
    }


def hypothesis() -> dict:
    """Falsifiable single-variable hypothesis, cost and fallback."""
    target = summary(*TARGET_DIMS)
    eff = tot0_effect(*TARGET_DIMS)
    cases = eff["cases"]
    return {
        "name": "H_tot0_early_release",
        "single_variable": "Move only raw_tot_0 release from pipeline.cpp:2056 (P2056) to "
                           "inside apply_corr after subtract dispatch (P2013-2022) "
                           "and before curve_interp allocation (P2025); P2024 "
                           "node_barrier stays in place; no new barrier/dispatch.",
        "predicted": {
            "apply_corr1_last_ref_reusable": {
                "request_planes": cases["last_reusable"]["apply_corr1_request_planes"],
                "live_capacity_planes":
                    cases["last_reusable"]["apply_corr1_live_capacity_planes"],
                "pool_total_capacity_planes":
                    cases["last_reusable"]["apply_corr1_pool_total_planes"],
            },
            "apply_corr1_last_ref_nonreusable": {
                "request_planes": cases["last_blocked"]["apply_corr1_request_planes"],
                "live_capacity_planes":
                    cases["last_blocked"]["apply_corr1_live_capacity_planes"],
                "pool_total_capacity_planes":
                    cases["last_blocked"]["apply_corr1_pool_total_planes"],
            },
            "apply_corr1_alias_retained": {
                "request_planes": cases["alias_retained"]["apply_corr1_request_planes"],
                "live_capacity_planes":
                    cases["alias_retained"]["apply_corr1_live_capacity_planes"],
                "pool_total_capacity_planes":
                    cases["alias_retained"]["apply_corr1_pool_total_planes"],
            },
            "apply_corr1_drop_mib": mib(eff["single_variable_request_drop_bytes"]),
            "film_stage_request_peak_planes": eff["early_stage_peak_planes"],
            "film_stage_live_capacity_peak_planes":
                eff["live_capacity_planes"],
            "film_stage_peak_mib": mib(
                eff["early_stage_peak_planes"] * target["p_bytes"]
            ),
            "film_stage_request_drop_bytes": eff["stage_request_drop_bytes"],
            "co_high_nodes_remaining": eff["early_co_high"],
            "events_and_barriers_unchanged": (
                eff["events_equal"] and eff["barriers_equal"]
            ),
            "default_batch_queued_reusable":
                eff["queued_default_batch_reusable"],
        },
        "falsifiers": [
            "film/whole-stage requested peak at 7008x4672 must remain 7P0=2622.87 MiB "
            "(plus small non-P buffers) after the single change; a material drop "
            "falsifies the co-high attribution.",
            "last-reference reusable: apply_corr1 request 7P->6P, live_capacity "
            "7P->6P and pool total capacity 7P->6P (single-variable drop P0); "
            "no drop or a larger drop falsifies.",
            "last-reference non-reusable (refs==0 in flight, e.g. queued && "
            "sync_dispatch_ or size does not fit): request 7P->6P and "
            "live_capacity 7P->6P, but pool total capacity stays 7P (zero-ref "
            "block retained); reporting pool-total or heap drop here is wrong.",
            "alias retained (refs>0): V2143 requested and V1283 live_capacity "
            "both remain 7P because the aliased block is still live, and pool "
            "total stays 7P; claiming the request drop for this case falsifies.",
            "queued alone is reusable in default batch (V2062 !queued || "
            "!sync_dispatch_); queued is non-reusable only with sync_dispatch_ "
            "or other non-fitting condition; treating every queued block as "
            "blocked falsifies the pool model.",
            "6562 FIR must stay 8P0 non-persistent and 6563 IIR must stay 7P0; "
            "a change to either side falsifies the branch/peak model.",
        ],
        "cost": [
            "Requires transferring raw_tot_0 ownership into apply_corr (or an "
            "explicit early reset at P2056); no arithmetic or dispatch change.",
            "Default batch allows reuse of refs==0 queued blocks; sync dispatch "
            "waits before release clears queued, otherwise queued&&sync_dispatch_ "
            "or non-fit sizing delays reuse.",
            "Only the last-reference-reusable case lowers pool total capacity; "
            "non-reusable retains pool total and alias retains request/live too; "
            "heap high-water is historical and unchanged by release.",
            "No product change; only a research-build source candidate.",
        ],
        "fallback": [
            "If bit-exact/pixel tolerance or barrier/hazard checks fail, restore "
            "const corr_in and reset at pipeline.cpp:2056 (zero semantic change).",
            "If refs>0 alias exists, requested/live_capacity do not drop and dst "
            "must allocate separately; if refs==0 non-reusable, request drops "
            "but pool total remains—keep allocation fallback and record both.",
            "If only request falls while heap/PID/whole-card peak stays flat, report "
            "no device-memory win and do not alter 5100/5384/5496 admission lines.",
        ],
    }


def historical_budget() -> dict:
    """Recompute published de-identified measurements and separated residuals."""
    s12 = STAGED_HISTORY["12MP"]
    s24 = STAGED_HISTORY["24MP"]
    m12 = summary(*s12["dims"])
    m24 = summary(*s24["dims"])
    target = summary(*TARGET_DIMS)
    p12 = 12 * 4000 * 3000
    p24 = 12 * 6000 * 4000
    ptarget = target["p_bytes"]

    def staged_block(s: dict, model: dict) -> dict:
        return {
            "dims": list(s["dims"]),
            "plane_mib": model["p_mib"],
            "dir_nonpersistent_mib": model["nonpersistent_peak_mib"],
            "dir_overlap_mib": model["dir_overlap_mib"],
            "heap_peak_mib": s["heapPeak"],
            "pid_peak_mib": s["peak"],
            "heap_minus_dir_overlap_mib": s["heapPeak"] - model["dir_overlap_mib"],
            "pid_minus_heap_mib": s["peak"] - s["heapPeak"],
            "shared_mib": s["shared"],
            "working_set_mib": s["working"],
            "card_free_drop_mib": s["preflightFree"] - s["free"],
            "render_peak_mib": s["renderPeak"],
            "export_settled_mib": s["export"],
            "export_settled_minus_3p_q_m_mib": s["export"] - mib(
                3 * (p12 if s is s12 else p24) + (model["q_bytes"] + model["m_bytes"])
            ),
            "note": "PID/heap/shared/working/card-drop are different counters; "
                    "heap-minus-scenario is residual capacity/overhead, not freeable.",
        }

    # Phase-12 stage trace: bytes -> MiB and explicit no-double-count residuals.
    trace = {}
    for stage, row in PHASE12_TRACE.items():
        if stage == "after":
            total, live, idle, pending, persistent = row
            trace["after"] = {
                "pool_total_mib": mib(total), "pool_live_mib": mib(live),
                "pool_idle_mib": mib(idle), "pool_pending_mib": mib(pending),
                "persistent_mib": mib(persistent),
                "sum_check": total == live + idle + pending,
                "not_a_peak": True,
            }
            continue
        req_at_cap, req_live, live_cap, resident = row["peaks"]
        begin_live, begin_free, begin_persistent, begin_fwh = row["begin"]
        end_live, end_free, end_persistent, end_fwh = row["end"]
        out = {
            "request_at_capacity_peak_bytes": req_at_cap,
            "requested_live_peak_bytes": req_live,
            "requested_live_peak_mib": mib(req_live),
            "live_capacity_peak_bytes": live_cap,
            "live_capacity_peak_mib": mib(live_cap),
            "resident_peak_bytes": resident,
            "resident_peak_mib": mib(resident),
            "begin_live_mib": mib(begin_live),
            "begin_free_mib": mib(begin_free),
            "begin_persistent_mib": mib(begin_persistent),
            "end_live_mib": mib(end_live),
            "end_free_mib": mib(end_free),
            "end_persistent_mib": mib(end_persistent),
            "estimate_additional_live_mib": (
                None if row["estimate"] is None else mib(row["estimate"])
            ),
            "payload_bytes": row["payload"],
            "payload_mib": None if row["payload"] is None else mib(row["payload"]),
            "capacity_minus_requested_live_bytes": live_cap - req_live,
            "resident_minus_live_capacity_minus_persistent_begin_bytes": (
                resident - live_cap - begin_persistent
            ),
            "frame_high_water_marker": begin_fwh,
            "note": "fourth begin/end marker is cumulative high-water, not added; "
                    "resident residual includes idle/pending/other registered "
                    "capacity and is not a live or recoverable claim.",
        }
        if stage == "film":
            out["requested_live_over_8p_bytes"] = req_live - 8 * p12
            out["live_capacity_over_8p_bytes"] = live_cap - 8 * p12
        if stage == "print":
            out["requested_live_over_3p_bytes"] = req_live - 3 * p12
            out["live_capacity_over_3p_bytes"] = live_cap - 3 * p12
        if stage == "output-export":
            expected = 2 * p12 + CMAX_BYTES + STATS_BYTES
            out["cmax_bytes"] = CMAX_BYTES
            out["stats_bytes"] = STATS_BYTES
            out["cmax_stats_bytes"] = CMAX_BYTES + STATS_BYTES
            out["expected_2p_plus_cmax_stats_bytes"] = expected
            out["requested_live_minus_2p_bytes"] = req_live - 2 * p12
            out["requested_live_equals_2p_plus_cmax_stats"] = (req_live == expected)
            out["payload_equals_align4_6wh"] = row["payload"] == 6 * 4000 * 3000
        trace[stage] = out

    resid_lo = min(
        s12["heapPeak"] - m12["dir_overlap_mib"],
        s24["heapPeak"] - m24["dir_overlap_mib"],
    )
    resid_hi = max(
        s12["heapPeak"] - m12["dir_overlap_mib"],
        s24["heapPeak"] - m24["dir_overlap_mib"],
    )
    pid_lo = min(s12["peak"] - s12["heapPeak"], s24["peak"] - s24["heapPeak"])
    pid_hi = max(s12["peak"] - s12["heapPeak"], s24["peak"] - s24["heapPeak"])
    target_heap_lo = target["raw_overlap_mib"] + resid_lo
    target_heap_hi = target["raw_overlap_mib"] + resid_hi
    target_pid_lo = target_heap_lo + pid_lo
    target_pid_hi = target_heap_hi + pid_hi
    return {
        "scenarios": {
            "12MP": staged_block(s12, m12),
            "24MP": staged_block(s24, m24),
            "boundary_6562": summary(*BOUNDARY[0]),
            "boundary_6563": summary(*BOUNDARY[1]),
            "target_7008x4672": target,
            "preview_target": preview_summary(*TARGET_DIMS),
        },
        "phase12_trace": trace,
        "target_scenario": {
            "measured": False,
            "dir_raw_overlap_mib": target["raw_overlap_mib"],
            "historical_residual_range_mib": [resid_lo, resid_hi],
            "heap_peak_scenario_mib": [target_heap_lo, target_heap_hi],
            "pid_peak_scenario_mib": [target_pid_lo, target_pid_hi],
            "note": "extrapolated scenario only; residual range is not a fixed "
                    "additive cost and target was never admitted/measured",
        },
        "evidence_status": DIR06_EVIDENCE,
        "categories_definition": {
            "request": "V2141-2156 requested_bytes for non-persistent refs>0 only; "
                       "aliased blocks count while refs>0; persistent excluded",
            "live_capacity": "V1283 b->bytes for non-persistent refs>0; aliased "
                             "blocks count once and remain live; differs from pool total",
            "persistent": "PoolStats.persistent_bytes (source/Q/M/tables); separate",
            "free_idle": "V1285 refs==0 && !queued",
            "pending": "V1284 refs==0 && queued; queued alone is reusable in "
                       "default batch (V2062 !queued || !sync_dispatch_); "
                       "non-reusable only for queued && sync_dispatch_ or non-fit",
            "pool_total": "V1281 total_bytes = live+free+pending capacity; a "
                          "refs0 non-reusable block stays allocated, so pool total "
                          "does not drop at release",
            "heap": "VMA device-local block high-water V2668-2687; historical max",
            "extra_overhead": "PID-heap difference; non-VMA/driver/DML residue",
        },
    }


def main() -> None:
    lines: list[str] = []
    for label, dims in (
        ("12MP", (4000, 3000)), ("24MP", (6000, 4000)),
        ("6562x4374", (6562, 4374)), ("6563x4374", (6563, 4374)),
        ("target", TARGET_DIMS),
    ):
        s = summary(*dims)
        lines.append(
            f"{label}: P={s['p_mib']:.2f} Q={s['q_mib']:.2f} M={s['m_mib']:.2f} "
            f"sigma={s['same_sigma']:.6f} same={s['same_kernels'][0]} "
            f"inter={','.join(s['inter_kernels'])} planes={s['nonpersistent_peak_planes']} "
            f"peak={s['nonpersistent_peak_mib']:.2f} overlap={s['dir_overlap_mib']:.2f} "
            f"raw={s['raw_overlap_mib']:.2f} MiB"
        )
    prev = preview_summary(*TARGET_DIMS)
    lines.append(
        f"preview3400(target): same={prev['same_kernel']} inter={','.join(prev['inter_kernels'])} "
        f"nonpersistent={prev['nonpersistent_peak_planes']}Q={prev['nonpersistent_peak_mib']:.2f} "
        f"request={prev['preview_request_including_saved_q_mib']:.2f} MiB"
    )
    base = trace_dir(*TARGET_DIMS)
    eff = tot0_effect(*TARGET_DIMS)
    cases = eff["cases"]

    def triple(case: dict) -> str:
        return (f"{case['apply_corr1_request_planes']}/"
                f"{case['apply_corr1_live_capacity_planes']}/"
                f"{case['apply_corr1_pool_total_planes']}")

    lines.append(
        f"IIR target trace: peak={base['request_peak_planes']}P="
        f"{base['request_peak_mib']:.2f} MiB co-high={base['co_high_nodes']}"
    )
    lines.append(
        f"H_tot0 apply_corr1 req/livecap/pooltotal planes: baseline="
        f"{triple(eff['baseline'])} last_ref_reusable={triple(cases['last_reusable'])} "
        f"last_ref_nonreusable={triple(cases['last_blocked'])} "
        f"alias_retained={triple(cases['alias_retained'])}; film peak stays "
        f"{eff['early_stage_peak_planes']}P={mib(eff['early_stage_peak_planes']*12*7008*4672):.2f} MiB; "
        f"remaining co-high={eff['early_co_high']}"
    )
    hist = historical_budget()
    for key in ("12MP", "24MP"):
        b = hist["scenarios"][key]
        lines.append(
            f"staged {key}: heap={b['heap_peak_mib']:.2f} pid={b['pid_peak_mib']:.2f} "
            f"heap-dir={b['heap_minus_dir_overlap_mib']:.2f} pid-heap={b['pid_minus_heap_mib']:.2f} "
            f"export={b['export_settled_mib']:.2f} MiB"
        )
    f = hist["phase12_trace"]["film"]
    o = hist["phase12_trace"]["output-export"]
    lines.append(
        f"phase12 film trace: req={f['requested_live_peak_mib']:.2f} "
        f"livecap={f['live_capacity_peak_mib']:.2f} resident={f['resident_peak_mib']:.2f} "
        f"persistent={f['begin_persistent_mib']:.2f} "
        f"residual={f['resident_minus_live_capacity_minus_persistent_begin_bytes']} B"
    )
    lines.append(
        f"phase12 output: req={o['requested_live_peak_mib']:.2f}MiB "
        f"({o['requested_live_peak_bytes']}B) livecap={o['live_capacity_peak_mib']:.2f}MiB "
        f"({o['live_capacity_peak_bytes']}B) payload={o['payload_mib']:.2f}MiB "
        f"({o['payload_bytes']}B) cmax+stats={o['cmax_stats_bytes']}B "
        f"check={o['requested_live_equals_2p_plus_cmax_stats']}"
    )
    t = hist["target_scenario"]
    lines.append(
        f"target scenario (unmeasured): raw overlap={t['dir_raw_overlap_mib']:.2f} "
        f"heap={t['heap_peak_scenario_mib'][0]:.2f}..{t['heap_peak_scenario_mib'][1]:.2f} "
        f"pid={t['pid_peak_scenario_mib'][0]:.2f}..{t['pid_peak_scenario_mib'][1]:.2f} MiB; "
        f"screen={hist['evidence_status']['target']['state']} "
        f"free {hist['evidence_status']['target']['min_free']}.."
        f"{hist['evidence_status']['target']['max_free']} < floor "
        f"{hist['evidence_status']['target']['floor']}"
    )
    lines.append(
        "trim: phase_floor=64MiB, incompatible_floor(P>=256MiB)=4MiB, "
        "staging_cleared_only_keep0=True, heap_peak_historical=True"
    )
    lines.append(
        "hypothesis: " + json.dumps(hypothesis()["predicted"], sort_keys=True)
    )
    print("\n".join(lines))


if __name__ == "__main__":
    main()
