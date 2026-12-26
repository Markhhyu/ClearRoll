"""DIR-09 FIR candidate wrapper (static, offline; no device or file I/O).

``apply_candidate(pipeline, blur, header)`` keeps the exact three-text
interface of ``dir_candidate`` and reuses its passing transformation.  This
module adds a strict DIR-09 audit: only the two same-layer, single-component,
all-FIR, non-aliasing mixture calls take the candidate path; the input is
returned after the vertical pass (its last read) and before the horizontal
output allocation; ownership, in-flight reuse, barriers and sync behavior do
not change arithmetic, precision or algorithm.  Anchor drift and any
invariant violation raise ``CandidateTransformError``.
"""

from __future__ import annotations

import math

import dir_candidate

CandidateTransformError = dir_candidate.CandidateTransformError
SMALL_SIGMA_MAX = 3.0
SOURCE_REFS = {
    "pipeline_same": "pipeline.cpp:2059-2070,2093-2104 (two same-layer "
                     "mixtures; inter-layer calls untouched)",
    "fir_axes": "blur.cpp:67-107 (vertical then horizontal, second pass "
                "carries multiply-add, consume_input branch at 96-103)",
    "mixture": "blur.cpp:298-332 (zero accumulator, one component, node_barrier "
               "after each component)",
    "pool": "vulkan_gpu.cpp:2038-2079,2141-2156 (refs/queued/sync/size fit; "
            "default batch permits queued reuse V2062, sync finish clears "
            "queued before dispatch returns)",
    "barrier": "vulkan_gpu.cpp:1217-1231; gpu.hpp:370-372 (batched "
               "node_barrier checks budget; not a wait)",
}


def _require(ok: bool, why: str) -> None:
    if not ok:
        raise CandidateTransformError(why)


def _count(text: str, needle: str) -> int:
    return text.count(needle)


def _ordered(text: str, needles) -> bool:
    position = -1
    for needle in needles:
        found = text.find(needle, position + 1)
        if found < 0:
            return False
        position = found
    return True


def _fir_body(blur_out: str) -> tuple[str, str, str]:
    start = blur_out.index("bool Blur::fir(")
    end = blur_out.index("bool Blur::iir(", start)
    candidate_start = blur_out.index("bool Blur::mixture_single_fir_consume(")
    candidate_end = blur_out.index("bool Blur::lincomb(", candidate_start)
    return (blur_out[start:end],
            blur_out[candidate_start:candidate_end],
            blur_out[candidate_start:candidate_end])


def audit_candidate(pipeline: str, blur: str, header: str,
                    pipeline_out: str | None = None,
                    blur_out: str | None = None,
                    header_out: str | None = None,
                    *, raise_on_fail: bool = False) -> dict:
    """Audit the reused transform and return explicit boolean evidence."""
    provided = (
        pipeline_out is not None,
        blur_out is not None,
        header_out is not None,
    )
    if any(provided) and not all(provided):
        raise CandidateTransformError(
            "audit_candidate requires all three outputs or none")
    canonical = dir_candidate.apply_candidate(pipeline, blur, header)
    if not any(provided):
        pipeline_out, blur_out, header_out = canonical
    for name, text in (
            ("pipeline.cpp", pipeline), ("blur.cpp", blur), ("blur.hpp", header),
            ("pipeline.out", pipeline_out), ("blur.out", blur_out),
            ("header.out", header_out)):
        _require(isinstance(text, str) and "\r" not in text,
                 f"{name}: expected LF str")

    fir_body, candidate_body, _ = _fir_body(blur_out)
    pipeline_checks = {
        "two_same_layer_candidate_calls":
            _count(pipeline_out, "blur_.mixture_single_fir_consume(") == 2,
        "round0_move_only_raw_same_0":
            _count(pipeline_out, "std::move(raw_same_0), diff_same") == 1,
        "round1_move_only_raw_same_1":
            _count(pipeline_out, "std::move(raw_same_1), diff_same") == 1,
        "no_inter_layer_candidate_call":
            "mixture_single_fir_consume(std::move(raw_inter" not in pipeline_out,
        "original_mixture_calls_preserved":
            _count(pipeline_out, "blur_.mixture(") == _count(pipeline, "blur_.mixture("),
        "pipeline_barriers_unchanged":
            _count(pipeline_out, "gpu_->node_barrier")
            == _count(pipeline, "gpu_->node_barrier"),
        "pipeline_gaussian_consume_unchanged":
            _count(pipeline_out, "gaussian_consume")
            == _count(pipeline, "gaussian_consume"),
        "raw_resets_unchanged":
            _count(pipeline_out, "raw_same_0.buf.reset();")
            == _count(pipeline, "raw_same_0.buf.reset();")
            and _count(pipeline_out, "raw_same_1.buf.reset();")
            == _count(pipeline, "raw_same_1.buf.reset();"),
        "single_component_all_fir_guards":
            _count(pipeline_out, "diff_same.size() == 1") == 2
            and all(_count(pipeline_out, f"Blur::is_fir(diff_same[0].sigma[{i}])") == 2
                    for i in range(3)),
        "output_not_input_alias_guards":
            _count(pipeline_out, "raw_same_0.buf.get() != diff_same_0.buf.get();") == 1
            and _count(pipeline_out, "raw_same_1.buf.get() != diff_same_1.buf.get();") == 1,
    }
    blur_checks = {
        "candidate_method_once":
            _count(blur_out, "bool Blur::mixture_single_fir_consume(") == 1,
        "header_declarations_once":
            _count(header_out, "bool mixture_single_fir_consume(") == 1
            and _count(header_out, "bool consume_barrier = true);") == 1,
        "all_change_shapes_fall_back":
            _count(candidate_body, "components.size() != 1") >= 1
            and _count(candidate_body, "is_fir(comp.sigma[0])") >= 1
            and _count(candidate_body, "is_fir(comp.sigma[1])") >= 1
            and _count(candidate_body, "is_fir(comp.sigma[2])") >= 1
            and _count(candidate_body, "img.buf.get() == out.buf.get()") >= 1
            and _count(candidate_body, "return mixture(") >= 3,
        "zero_accumulator_preserved":
            "alloc_zeroed" in candidate_body
            and "&zero, comp.weight" in candidate_body
            and "true, false" in candidate_body,
        "no_gaussian_consume_added":
            _count(blur_out, "gaussian_consume")
            == _count(blur, "gaussian_consume"),
        "blur_dispatch_unchanged":
            _count(blur_out, "gpu_->dispatch(")
            == _count(blur, "gpu_->dispatch("),
        "only_one_post_component_barrier_added":
            _count(blur_out, "gpu_->node_barrier(error)")
            == _count(blur, "gpu_->node_barrier(error)") + 1
            and "if (!gpu_->node_barrier(error)) return false;" in candidate_body,
        "fir_consume_barrier_option":
            "bool consume_input, bool consume_barrier) {" in blur_out
            and "if (consume_barrier) {" in fir_body
            and "} else if (!alloc_like(tmp, out, error)) {" in fir_body,
        "vertical_last_read_then_reset_then_horizontal_alloc":
            _ordered(fir_body, (
                "gpu_->dispatch(kernel_v",
                "if (consume_input) {",
                "img.buf.reset();",
                "if (consume_barrier) {",
                "alloc_like(tmp, out, error)",
                "gpu_->dispatch(kernel_h",
            )),
        "horizontal_accumulation_order_unchanged":
            "const uint32_t meta_v[6] = {img.h, img.w, uint32_t(R), 0, 0, 0};"
            in fir_body
            and "const uint32_t meta_h[6] = {img.h, img.w, uint32_t(R), 1, "
                "acc ? 1u : 0u, 0};" in fir_body,
        "no_sync_or_wait_added":
            "sync_dispatch_" not in candidate_body
            and "gpu_->flush" not in candidate_body
            and "gpu_->node_barrier" in candidate_body,
    }
    checks = {**pipeline_checks, **blur_checks}
    checks.update({
        "canonical_pipeline_exact": pipeline_out == canonical[0],
        "canonical_blur_exact": blur_out == canonical[1],
        "canonical_header_exact": header_out == canonical[2],
    })
    failed = sorted(name for name, ok in checks.items() if not ok)
    audit = {
        "checks": checks,
        "failed": failed,
        "all_passed": not failed,
        "ownership_and_reuse": policy_summary()["ownership_and_reuse"],
        "barriers": policy_summary()["barriers"],
        "arithmetic": policy_summary()["arithmetic"],
        "sync_modes": policy_summary()["sync_modes"],
        "source_refs": SOURCE_REFS,
    }
    if raise_on_fail and failed:
        raise CandidateTransformError("DIR-09 FIR audit failed: " + ", ".join(failed))
    return audit


def apply_candidate(pipeline: str, blur: str, header: str) -> tuple[str, str, str]:
    """Reuse dir_candidate's transform, then enforce the DIR-09 audit."""
    pipeline_out, blur_out, header_out = dir_candidate.apply_candidate(
        pipeline, blur, header)
    audit_candidate(pipeline, blur, header, pipeline_out, blur_out, header_out,
                    raise_on_fail=True)
    return pipeline_out, blur_out, header_out


def _is_fir(sigma) -> bool:
    return (type(sigma) in (int, float) and math.isfinite(sigma)
            and 0.0 < sigma < SMALL_SIGMA_MAX)


def candidate_path_decision(*, components: int = 1,
                            sigmas=(1.0, 1.0, 1.0),
                            output_alias: bool = False,
                            extra_alias_refs: int = 0,
                            sync_dispatch: bool = False,
                            queued: bool = True,
                            fits: bool = True,
                            queued_cleared_by_sync: bool = True) -> dict:
    """Synthetic source/reuse counterexample model for the candidate path."""
    _require(type(components) is int and components >= 0, "invalid components")
    _require(type(sigmas) in (tuple, list) and len(sigmas) == 3, "invalid sigmas")
    for name, value in (("output_alias", output_alias),
                        ("sync_dispatch", sync_dispatch), ("queued", queued),
                        ("fits", fits),
                        ("queued_cleared_by_sync", queued_cleared_by_sync)):
        _require(type(value) is bool, f"invalid {name}")
    _require(type(extra_alias_refs) is int and extra_alias_refs >= 0,
             "invalid extra_alias_refs")
    fallback = []
    if components != 1:
        fallback.append("components_not_one")
    if not all(_is_fir(sigma) for sigma in sigmas):
        fallback.append("not_all_three_fir_positive_lt3")
    if output_alias:
        fallback.append("output_aliases_input")
    takes_candidate = not fallback
    refs_after_reset = extra_alias_refs
    queued_after_vertical = (False if (sync_dispatch and queued_cleared_by_sync)
                             else queued)
    reusable = bool(
        takes_candidate and refs_after_reset == 0 and fits
        and (not queued_after_vertical or not sync_dispatch))
    return {
        "takes_candidate_path": takes_candidate,
        "fallback_reasons": fallback,
        "input_last_read": "vertical FIR dispatch (blur.cpp:92-95); local "
                           "img.buf.reset() after dispatch returns, then "
                           "alloc_like(tmp, out) for horizontal output",
        "reset_before_horizontal_alloc": bool(takes_candidate),
        "extra_alias_refs": extra_alias_refs,
        "refs_after_local_reset": refs_after_reset,
        "extra_alias_blocks_reuse": extra_alias_refs > 0,
        "sync_dispatch": sync_dispatch,
        "queued_input_after_vertical": queued_after_vertical,
        "sync_finish_clears_queued": bool(sync_dispatch
                                          and queued_cleared_by_sync),
        "input_block_reusable_for_horizontal_out": reusable,
        "reuse_rule": "V2062: refs==0 and (!queued || !sync_dispatch_) and "
                      "size fit; default batch allows queued reuse; sync "
                      "finish_batch clears queued before dispatch returns",
        "inter_axis_barrier": "none added (consume_barrier=false); P2024/"
                              "P2086 and post-component node_barrier unchanged",
        "arithmetic_unchanged": True,
        "precision_unchanged": True,
        "algorithm_unchanged": True,
        "peak_benefit_condition": "takes_candidate_path and extra_alias_refs "
                                  "== 0 (last reference); extra alias keeps "
                                  "refs>0 so no block reuse and no peak drop",
    }


def policy_summary() -> dict:
    """Static description of ownership, in-flight reuse, barriers and sync."""
    return {
        "scope": "only the two same-layer mixture calls (P2060/P2094) with "
                 "components.size()==1, all three sigmas in (0,3) FIR, and "
                 "output not aliasing input; inter-layer and all other shapes "
                 "use original mixture()",
        "ownership_and_reuse": {
            "input": "Blur::fir receives Image by value; std::move(raw_same_X) "
                     "transfers the caller's handle into the candidate path",
            "last_read": "vertical FIR dispatch kernel_v reads img; after it "
                         "returns, img.buf.reset() drops the local handle "
                         "before alloc_like(tmp, out) allocates horizontal output",
            "extra_alias": "another handle keeps refs>0; the reset does not "
                           "free the block and the pool cannot reuse it, so "
                           "safety holds but the peak benefit needs refs==0",
            "zero_accumulator": "still alloc_zeroed and passed as &zero with "
                                "weight; zero + weight*v arithmetic unchanged",
        },
        "barriers": {
            "between_axes": "consume_barrier=false skips the existing "
                            "if(!node_barrier || !alloc_like) branch; no new "
                            "barrier or wait is inserted between axes",
            "post_component": "candidate calls fir(..., true, false) then one "
                              "gpu_->node_barrier(error), matching original "
                              "mixture's per-component barrier",
            "pipeline": "no pipeline node_barrier added or removed; P2024/"
                        "P2086 and all other call sites unchanged",
            "sync_mode": "node_barrier is a budget check in batched mode, not "
                         "a wait; no arithmetic or barrier semantics changed",
        },
        "arithmetic": {
            "passes": "vertical FIR first, horizontal second (meta_v/meta_h "
                      "unchanged); second pass carries acc + weight*conv",
            "precision": "FP32 weights/active/meta/table and zero accumulator "
                         "are unchanged; no gaussian_consume call",
            "algorithm": "same single component, same tmp/out allocation, same "
                         "multiply-add order; only input handle lifetime moves",
        },
        "sync_modes": {
            "default_batch": "vertical dispatch marks input queued; after "
                             "return local reset leaves refs==0; V2062 allows "
                             "queued zero-ref reuse for horizontal output",
            "sync_dispatch": "dispatch() returns finish_batch(error) in sync "
                             "mode, clearing queued before release; reuse is "
                             "eligible without adding a wait",
            "counterexample": "if a zero-ref block is queued&&sync non-reusable "
                              "or a non-fit block, fallback allocation is used; "
                              "this does not change output arithmetic",
        },
        "source_refs": SOURCE_REFS,
    }
