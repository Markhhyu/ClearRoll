"""Research-only source candidate for DIR-06 (CR-65F-FULL-80D7).

The coordinator applies this transformation only to generated, isolated build
copies. ``apply_candidate(pipeline, blur, header)`` takes the unmodified LF
texts of ``engine/src/pipeline/pipeline.cpp``, ``engine/src/pipeline/blur.cpp``
and ``engine/src/pipeline/blur.hpp`` and returns the transformed texts in the
same order.

Scope: the two same-layer mixture calls in the dual-radius DIR fixed point may
consume a single, purely FIR component's input after its last read (the
vertical FIR pass) between the two axes. The zero accumulator, FP32 arithmetic,
pass order, multiply-add order, all other calls, all original barriers and
every other source path remain unchanged. The candidate adds one barrier-free
allocation option for that exact path; it does not call ``gaussian_consume``
(which would add a ``node_barrier`` call).

Anchors must occur exactly once. Missing or repeated anchors, non-LF input and
already-transformed text are rejected explicitly.
"""

from __future__ import annotations


class CandidateTransformError(ValueError):
    """The source did not match the frozen DIR-06 transformation contract."""


_CANDIDATE_TOKENS = (
    "mixture_single_fir_consume",
    "consume_barrier",
    "// DIR-06 research candidate",
)

_HEADER_MIXTURE_ANCHOR = """\
    bool mixture(const Image& img, const std::vector<Component>& components, Image& out,
                 std::string& error, double truncate = 3.0);
"""

_HEADER_MIXTURE_REPLACEMENT = """\
    bool mixture(const Image& img, const std::vector<Component>& components, Image& out,
                 std::string& error, double truncate = 3.0);

    // DIR-06 research candidate: consume the caller's single pure-FIR input
    // between the vertical and horizontal passes without adding a barrier.
    bool mixture_single_fir_consume(Image img, const std::vector<Component>& components,
                                    Image& out, std::string& error, double truncate = 3.0);
"""

_HEADER_FIR_ANCHOR = """\
    bool fir(Image img, const double sigmas[3], double truncate, const bool active[3],
             Image& out, std::string& error, const Image* acc, const double* weight,
             bool consume_input = false);
"""

_HEADER_FIR_REPLACEMENT = """\
    bool fir(Image img, const double sigmas[3], double truncate, const bool active[3],
             Image& out, std::string& error, const Image* acc, const double* weight,
             bool consume_input = false, bool consume_barrier = true);
"""

_BLUR_FIR_ANCHOR = """\
bool Blur::fir(Image img, const double sigmas[3], double truncate, const bool active[3],
               Image& out, std::string& error, const Image* acc, const double* weight,
               bool consume_input) {
"""

_BLUR_FIR_REPLACEMENT = """\
bool Blur::fir(Image img, const double sigmas[3], double truncate, const bool active[3],
               Image& out, std::string& error, const Image* acc, const double* weight,
               bool consume_input, bool consume_barrier) {
"""

_BLUR_CONSUME_ANCHOR = """\
        img.buf.reset();
        if (!gpu_->node_barrier(error) || !alloc_like(tmp, out, error)) return false;
"""

_BLUR_CONSUME_REPLACEMENT = """\
        img.buf.reset();
        if (consume_barrier) {
            if (!gpu_->node_barrier(error) || !alloc_like(tmp, out, error)) return false;
        } else if (!alloc_like(tmp, out, error)) {
            return false;
        }
"""

_BLUR_LINCOMB_ANCHOR = """\
bool Blur::lincomb(const Image& x, const Image& y, const double a[3], const double b[3],
                   Image& out, std::string& error) {
"""

_BLUR_METHOD = """\
// DIR-06 research candidate: single pure-FIR component only. All other shapes
// (IIR, mixed/pass-through channels, identity, multiple components, aliases)
// fall back to the unmodified mixture() path.
bool Blur::mixture_single_fir_consume(Image img, const std::vector<Component>& components,
                                      Image& out, std::string& error, double truncate) {
    if (components.size() != 1) return mixture(img, components, out, error, truncate);
    const Component& comp = components.front();
    if (!(is_fir(comp.sigma[0]) && is_fir(comp.sigma[1]) && is_fir(comp.sigma[2])))
        return mixture(img, components, out, error, truncate);
    if (img.buf && out.buf && img.buf.get() == out.buf.get())
        return mixture(img, components, out, error, truncate);
    Image acc;
    {
        Image zero;
        zero.h = img.h; zero.w = img.w; zero.c = img.c;
        zero.buf = gpu_->alloc_zeroed(img.bytes(), error);
        if (!zero.buf) return false;
        const bool active[3] = {true, true, true};
        if (!fir(std::move(img), comp.sigma, truncate, active, acc, error, &zero, comp.weight,
                 true, false)) return false;
    }
    if (!gpu_->node_barrier(error)) return false;
    out = std::move(acc);
    return true;
}

"""

_PIPELINE_CALL_0_ANCHOR = """\
        if (!diff_same.empty()) {
            if (!blur_.mixture(raw_same_0, diff_same, diff_same_0, error)) return false;
        } else {
            diff_same_0 = std::move(raw_same_0);
        }
"""

_PIPELINE_CALL_0_REPLACEMENT = """\
        if (!diff_same.empty()) {
            const bool same_single_fir_0 = diff_same.size() == 1 &&
                Blur::is_fir(diff_same[0].sigma[0]) &&
                Blur::is_fir(diff_same[0].sigma[1]) &&
                Blur::is_fir(diff_same[0].sigma[2]) &&
                raw_same_0.buf.get() != diff_same_0.buf.get();
            if (same_single_fir_0) {
                if (!blur_.mixture_single_fir_consume(std::move(raw_same_0), diff_same,
                                                      diff_same_0, error)) return false;
            } else if (!blur_.mixture(raw_same_0, diff_same, diff_same_0, error)) return false;
        } else {
            diff_same_0 = std::move(raw_same_0);
        }
"""

_PIPELINE_CALL_1_ANCHOR = """\
        if (!diff_same.empty()) {
            if (!blur_.mixture(raw_same_1, diff_same, diff_same_1, error)) return false;
        } else {
            diff_same_1 = std::move(raw_same_1);
        }
"""

_PIPELINE_CALL_1_REPLACEMENT = """\
        if (!diff_same.empty()) {
            const bool same_single_fir_1 = diff_same.size() == 1 &&
                Blur::is_fir(diff_same[0].sigma[0]) &&
                Blur::is_fir(diff_same[0].sigma[1]) &&
                Blur::is_fir(diff_same[0].sigma[2]) &&
                raw_same_1.buf.get() != diff_same_1.buf.get();
            if (same_single_fir_1) {
                if (!blur_.mixture_single_fir_consume(std::move(raw_same_1), diff_same,
                                                      diff_same_1, error)) return false;
            } else if (!blur_.mixture(raw_same_1, diff_same, diff_same_1, error)) return false;
        } else {
            diff_same_1 = std::move(raw_same_1);
        }
"""


def _check_text(name: str, text: str) -> None:
    if not isinstance(text, str):
        raise CandidateTransformError(f"{name}: expected str")
    if "\r" in text:
        raise CandidateTransformError(f"{name}: input must be LF text")
    for token in _CANDIDATE_TOKENS:
        if token in text:
            raise CandidateTransformError(
                f"{name}: candidate marker/symbol already present: {token!r}"
            )


def _replace_once(name: str, text: str, anchor: str, replacement: str,
                  label: str) -> str:
    count = text.count(anchor)
    if count == 0:
        raise CandidateTransformError(f"{name}: anchor missing (drift): {label}")
    if count != 1:
        raise CandidateTransformError(
            f"{name}: anchor duplicated ({count} times): {label}"
        )
    return text.replace(anchor, replacement, 1)


def apply_candidate(pipeline: str, blur: str, header: str) -> tuple[str, str, str]:
    """Return transformed ``(pipeline, blur, header)`` texts.

    Inputs are the exact LF texts of ``pipeline.cpp``, ``blur.cpp`` and
    ``blur.hpp``. No file I/O, environment access or device access is done.
    Any missing/repeated anchor, CR byte or already-present candidate symbol
    raises :class:`CandidateTransformError`.
    """
    _check_text("pipeline.cpp", pipeline)
    _check_text("blur.cpp", blur)
    _check_text("blur.hpp", header)

    header_out = _replace_once(
        "blur.hpp", header, _HEADER_MIXTURE_ANCHOR, _HEADER_MIXTURE_REPLACEMENT,
        "Blur::mixture declaration",
    )
    header_out = _replace_once(
        "blur.hpp", header_out, _HEADER_FIR_ANCHOR, _HEADER_FIR_REPLACEMENT,
        "Blur::fir declaration",
    )

    blur_out = _replace_once(
        "blur.cpp", blur, _BLUR_FIR_ANCHOR, _BLUR_FIR_REPLACEMENT,
        "Blur::fir definition",
    )
    blur_out = _replace_once(
        "blur.cpp", blur_out, _BLUR_CONSUME_ANCHOR, _BLUR_CONSUME_REPLACEMENT,
        "Blur::fir consume_input barrier/reuse",
    )
    blur_out = _replace_once(
        "blur.cpp", blur_out, _BLUR_LINCOMB_ANCHOR,
        _BLUR_METHOD + _BLUR_LINCOMB_ANCHOR,
        "Blur::lincomb insertion point",
    )

    pipeline_out = _replace_once(
        "pipeline.cpp", pipeline, _PIPELINE_CALL_0_ANCHOR,
        _PIPELINE_CALL_0_REPLACEMENT,
        "round 0 same-layer mixture call",
    )
    pipeline_out = _replace_once(
        "pipeline.cpp", pipeline_out, _PIPELINE_CALL_1_ANCHOR,
        _PIPELINE_CALL_1_REPLACEMENT,
        "round 1 same-layer mixture call",
    )
    return pipeline_out, blur_out, header_out
