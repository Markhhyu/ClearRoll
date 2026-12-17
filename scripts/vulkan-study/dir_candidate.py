"""CR-65D-80D7 DIR local replacement candidate (research only).

``apply(root)`` performs one protected, atomic, in-place replacement on an
out-of-repository source copy of ``engine/src/pipeline/pipeline.cpp``.  It
fuses the two adjacent dual-radius DIR step-2 ``spk_lincomb3`` dispatches
(``edge_delta = d1 - d1_flat`` then ``d_eff = d_in + edge_delta``) into one
``spk_dir_eff`` dispatch computing ``d_eff = d_in + (d1 - d1_flat)`` with the
FP32 operand order preserved.

The fused shader is delivered separately as ``dir_candidate.comp``; the
research wiring copies it to ``spk_dir_eff.comp`` and registers the 5
bindings (d_in, d1, d1_flat, inline element count, d_eff) with
``SPK_PUSH_spk_dir_eff 3:1``.

The intermediate ``edge_delta`` plane and its internal barrier are removed
because the fused elementwise kernel writes a fresh ``d_eff`` plane while the
producer dispatches stay in normal command order with the engine's per-buffer
access barriers and live ``BufferRef`` handles.  The adaptive ``node_barrier``
is not a guaranteed submit/flush (``vulkan_gpu.cpp:1217``), so this removal
relies on normal dispatch ordering, memory dependencies and active references,
not on a barrier implying a flush.  The ``d_eff`` identifier and the barrier
after ``d_eff`` are preserved, as are all ``SPK_NODE`` node boundaries and the
remaining barriers.  ``neg_one`` becomes unused and is removed.  No other
kernel or node changes.

The baseline is pinned by LF-normalised SHA-256.  The repository checkout,
other git repositories/worktrees (a ``.git`` file or directory in the root or
an ancestor), symlinks/junctions, stale baselines, missing or duplicate
anchors and failed writes are refused.  Writes are staged in a temporary file,
fsynced, verified byte-for-byte and atomically moved into place as the final
step; a refusal or failure before that final replace leaves the target
byte-identical.  Rollback is discarding the external copy and rebuilding it
from clean source.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TARGET_REL = Path("engine/src/pipeline/pipeline.cpp")

# LF-normalised SHA-256 of engine/src/pipeline/pipeline.cpp at ce3ed18.
BASELINE_LF_SHA256 = "cbd96c5d488c086e2ccbebf89cd6d4d2b5c260c217436dd61d5298fe9a200f00"

# Counts pinned on the same baseline; used to prove non-target text and node
# boundaries were not moved by a replacement.
EXPECTED_SPK_NODE_OPEN = 54
EXPECTED_BASELINE_BARRIERS = 18
EXPECTED_CANDIDATE_BARRIERS = 17
EXPECTED_BASELINE_LINCOMBS = 24
EXPECTED_CANDIDATE_LINCOMBS = 22

REPLACEMENTS = [
    (
        "drop-unused-neg-one",
        """        double one[3], neg_one[3], half[3];
        fill3(one, 1.0);
        fill3(neg_one, -1.0);
        fill3(half, 0.5);""",
        """        double one[3], half[3];
        fill3(one, 1.0);
        fill3(half, 0.5);""",
    ),
    (
        "fuse-dir-eff",
        """        // Step 2: iterate only the spatial residual `d1 - d1_flat` around `d_in`.
        Image edge_delta, d_eff;
        if (!blur_.lincomb(d1, d1_flat, one, neg_one, edge_delta, error)) return false;
        d1_flat.buf.reset();
        if (!gpu_->node_barrier(error)) return false;
        if (!blur_.lincomb(d_in, edge_delta, one, one, d_eff, error)) return false;
        edge_delta.buf.reset();
        if (!gpu_->node_barrier(error)) return false;""",
        """        // Step 2: iterate only the spatial residual `d1 - d1_flat` around `d_in`.
        // CR-65D-80D7 candidate: fuse `d_eff = d_in + (d1 - d1_flat)` into one
        // `spk_dir_eff` dispatch, preserving FP32 operand order (subtract then
        // add).  The intermediate edge plane and its barrier are removed: the
        // fused elementwise kernel writes a fresh `d_eff`, relying on normal
        // dispatch order, the engine's buffer memory dependencies and live
        // references for the d_in/d1/d1_flat producers; adaptive node_barrier
        // is not a guaranteed submit/flush.  The d_eff barrier below is kept.
        Image d_eff;
        if (!alloc_like(d_in, d_eff, error)) return false;
        const uint32_t d_eff_n[1] = {uint32_t(d_in.elements())};
        if (!gpu_->dispatch("spk_dir_eff",
                            {gpu::Arg::buf(d_in.buf), gpu::Arg::buf(d1.buf),
                             gpu::Arg::buf(d1_flat.buf), gpu::Arg::inline_bytes(d_eff_n, 1),
                             gpu::Arg::buf(d_eff.buf)},
                            d_in.elements(), error)) return false;
        d1_flat.buf.reset();
        if (!gpu_->node_barrier(error)) return false;""",
    ),
]


class CandidateError(Exception):
    """The source copy, baseline, anchors or generated candidate were rejected."""


def normalize_lf(data: bytes) -> str:
    """Decode UTF-8 strictly and normalise CRLF / lone CR to LF."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CandidateError("baseline source is not valid UTF-8") from exc
    return text.replace("\r\n", "\n").replace("\r", "\n")


def lf_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_preprocessor_balance(text: str) -> None:
    depth = 0
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.lstrip()
        if not stripped.startswith("#"):
            continue
        directive = stripped[1:].lstrip().split(None, 1)
        name = directive[0] if directive else ""
        if name in ("if", "ifdef", "ifndef"):
            depth += 1
        elif name == "endif":
            depth -= 1
            if depth < 0:
                raise CandidateError(f"preprocessor #endif without #if at line {number}")
        elif name in ("else", "elif") and depth == 0:
            raise CandidateError(f"preprocessor #{name} without #if at line {number}")
    if depth != 0:
        raise CandidateError(f"preprocessor balance is {depth}, expected 0")


def _matching_brace(text: str, open_index: int) -> int:
    """Return the matching '}' for text[open_index] == '{', skipping comments/strings."""
    depth = 0
    i = open_index
    n = len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            nl = text.find("\n", i + 2)
            if nl < 0:
                raise CandidateError("unterminated line comment")
            i = nl + 1
            continue
        if ch == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            if end < 0:
                raise CandidateError("unterminated block comment")
            i = end + 2
            continue
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    i += 1
                    break
                i += 1
            else:
                raise CandidateError("unterminated string literal")
            continue
        if ch == "'":
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == "'":
                    i += 1
                    break
                i += 1
            else:
                raise CandidateError("unterminated character literal")
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
            if depth < 0:
                raise CandidateError("unbalanced closing brace")
        i += 1
    raise CandidateError("unbalanced opening brace")


def _function_span(text: str, signature: str) -> tuple[int, int]:
    start = text.find(signature)
    if start < 0 or text.find(signature, start + 1) >= 0:
        raise CandidateError(f"function signature {signature!r} must occur exactly once")
    brace = text.find("{", start)
    if brace < 0:
        raise CandidateError(f"missing function body for {signature!r}")
    end = _matching_brace(text, brace)
    return start, end + 1


def _validate_candidate(baseline: str, candidate: str) -> dict:
    if "\r" in candidate:
        raise CandidateError("generated candidate must use LF line endings only")
    if not candidate.endswith("\n"):
        raise CandidateError("generated candidate must end with a newline")
    _check_preprocessor_balance(candidate)

    def count(text: str, token: str) -> int:
        return text.count(token)

    if count(candidate, "spk_dir_eff") < 1:
        raise CandidateError("candidate is missing spk_dir_eff")
    if count(baseline, "spk_dir_eff") != 0:
        raise CandidateError("baseline unexpectedly contains spk_dir_eff")
    if count(candidate, 'gpu_->dispatch("spk_dir_eff",') != 1:
        raise CandidateError("candidate must dispatch spk_dir_eff exactly once")
    if count(candidate, "edge_delta") != 0:
        raise CandidateError("candidate left edge_delta references")
    if count(candidate, "neg_one") != 0:
        raise CandidateError("candidate left neg_one references")
    if count(candidate, "d_eff.buf.reset()") != 1:
        raise CandidateError("candidate changed the d_eff lifetime")
    if count(candidate, "SPK_NODE(") != EXPECTED_SPK_NODE_OPEN:
        raise CandidateError("candidate changed SPK_NODE boundaries")
    if count(candidate, "#define SPK_NODE(call)") != 1:
        raise CandidateError("candidate changed the SPK_NODE macro")
    if count(candidate, "gpu_->node_barrier(error)") != EXPECTED_CANDIDATE_BARRIERS:
        raise CandidateError("candidate barrier count does not match the frozen contract")
    if count(baseline, "gpu_->node_barrier(error)") != EXPECTED_BASELINE_BARRIERS:
        raise CandidateError("baseline barrier count drifted")
    if count(candidate, "blur_.lincomb(") != EXPECTED_CANDIDATE_LINCOMBS:
        raise CandidateError("candidate lincomb count does not match 9 -> 7")
    if count(baseline, "blur_.lincomb(") != EXPECTED_BASELINE_LINCOMBS:
        raise CandidateError("baseline lincomb count drifted")

    # The fused dispatch must keep the exact 5-argument order and be followed
    # immediately by the retained barrier on d_eff.
    dispatch = re.compile(
        r'gpu_->dispatch\("spk_dir_eff",\s*'
        r"\{gpu::Arg::buf\(d_in\.buf\), gpu::Arg::buf\(d1\.buf\),\s*"
        r"gpu::Arg::buf\(d1_flat\.buf\), gpu::Arg::inline_bytes\(d_eff_n, 1\),\s*"
        r"gpu::Arg::buf\(d_eff\.buf\)\},\s*"
        r"d_in\.elements\(\), error\)\) return false;\s*"
        r"d1_flat\.buf\.reset\(\);\s*"
        r"if \(!gpu_->node_barrier\(error\)\) return false;"
    )
    if len(dispatch.findall(candidate)) != 1:
        raise CandidateError("candidate dispatch/barrier shape drifted")
    if count(candidate, "const uint32_t d_eff_n[1] = {uint32_t(d_in.elements())};") != 1:
        raise CandidateError("candidate element-count binding drifted")

    # Only node_dir_couplers may differ; the files before and after it must be
    # byte-for-byte identical to the baseline.
    signature = "bool Pipeline::node_dir_couplers("
    b_start, b_end = _function_span(baseline, signature)
    c_start, c_end = _function_span(candidate, signature)
    if baseline[:b_start] != candidate[:c_start]:
        raise CandidateError("candidate changed text before node_dir_couplers")
    if baseline[b_end:] != candidate[c_end:]:
        raise CandidateError("candidate changed text after node_dir_couplers")
    body = candidate[c_start:c_end]
    if body.count("gpu_->node_barrier(error)") != 11:
        raise CandidateError("candidate node_dir_couplers barrier count drifted")
    if body.count("spk_dir_eff") < 1:
        raise CandidateError("candidate fusion is outside node_dir_couplers")
    if body.count("d_eff") < 2:
        raise CandidateError("candidate lost the d_eff identifier")

    return {
        "lincomb_calls_before": EXPECTED_BASELINE_LINCOMBS,
        "lincomb_calls_after": EXPECTED_CANDIDATE_LINCOMBS,
        "node_barriers_before": EXPECTED_BASELINE_BARRIERS,
        "node_barriers_after": EXPECTED_CANDIDATE_BARRIERS,
        "node_dir_couplers_barriers_after": body.count("gpu_->node_barrier(error)"),
        "spk_dir_eff_dispatches": 1,
    }


def build_candidate(baseline: str) -> tuple[str, list[str]]:
    """Apply every exact replacement to LF-normalised baseline text and validate."""
    text = baseline
    audit: list[str] = []
    for name, old, new in REPLACEMENTS:
        matched = text.count(old)
        if matched != 1:
            raise CandidateError(f"replacement {name!r} matched {matched} times, expected exactly 1")
        text = text.replace(old, new, 1)
        audit.append(name)
    _validate_candidate(baseline, text)
    return text, audit


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def _reject_link_components(path: Path, stop: Path | None = None) -> None:
    current = path
    while True:
        if _is_link(current):
            raise CandidateError("source copy path contains a symbolic link or junction")
        if stop is not None and current == stop:
            break
        parent = current.parent
        if parent == current:
            break
        current = parent


def _reject_git_repository(path: Path) -> None:
    for folder in (path, *path.parents):
        try:
            if os.path.lexists(folder / ".git"):
                raise CandidateError("source copy must not be in a git repository or worktree")
        except OSError as exc:
            raise CandidateError("cannot inspect source copy ancestry") from exc


def _resolve_root(root: Path) -> Path:
    if not isinstance(root, Path):
        try:
            root = Path(root)
        except TypeError as exc:
            raise CandidateError("root must be a pathlib.Path") from exc
    try:
        raw = Path(os.path.abspath(os.fspath(root)))
    except (TypeError, OSError, ValueError) as exc:
        raise CandidateError("root must be a filesystem path") from exc
    try:
        if not raw.exists():
            raise CandidateError("source copy root is missing")
        if _is_link(raw):
            raise CandidateError("source copy root must not be a symbolic link or junction")
    except OSError as exc:
        raise CandidateError("cannot inspect source copy root") from exc
    _reject_link_components(raw)
    if not raw.is_dir():
        raise CandidateError("source copy root is not a directory")
    _reject_git_repository(raw)
    try:
        resolved = raw.resolve(strict=True)
        real = os.path.normcase(os.path.realpath(str(raw)))
    except OSError as exc:
        raise CandidateError("cannot resolve source copy root") from exc
    if real != os.path.normcase(str(resolved)):
        raise CandidateError("source copy root is redirected")
    repo = REPO_ROOT.resolve()
    repo_text = os.path.normcase(str(repo))
    resolved_text = os.path.normcase(str(resolved))
    if (
        resolved_text == repo_text
        or resolved_text.startswith(repo_text + os.sep)
        or resolved == repo
        or resolved.is_relative_to(repo)
    ):
        raise CandidateError("source copy must be outside the repository checkout")
    return resolved


def _verify_temp_file(path: Path, data: bytes) -> None:
    try:
        actual = path.read_bytes()
    except OSError as exc:
        raise CandidateError("cannot verify temporary candidate source") from exc
    if actual != data:
        raise CandidateError("temporary candidate source verification failed")


def _atomic_write(target: Path, data: bytes) -> None:
    try:
        mode = stat.S_IMODE(target.stat().st_mode)
    except OSError:
        mode = None
    fd = -1
    tmp = None
    try:
        fd, name = tempfile.mkstemp(prefix=".dir_candidate-", suffix=".tmp", dir=str(target.parent))
        tmp = Path(name)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None and os.name != "nt":
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        _verify_temp_file(tmp, data)
        os.replace(tmp, target)
        tmp = None
    except FileExistsError as exc:
        raise CandidateError("temporary candidate file already exists") from exc
    except CandidateError:
        raise
    except OSError as exc:
        raise CandidateError("cannot atomically write candidate source") from exc
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def apply(root: Path) -> dict:
    """Apply the CR-65D-80D7 DIR fusion candidate to an out-of-repo source copy.

    The copy is modified in place and atomically: candidate bytes are written
    to a temporary file, fsynced, verified before replacement, and moved into
    place as the final step.  A refusal or failure before that final replace
    leaves the target byte-identical; no post-replace readback is performed.
    Rollback is discarding the copy and rebuilding it from clean source.
    """
    resolved = _resolve_root(root)
    target = resolved / TARGET_REL
    try:
        current = resolved
        for part in TARGET_REL.parts:
            current = current / part
            if _is_link(current):
                raise CandidateError("target path contains a symbolic link or junction")
        if not target.is_file():
            raise CandidateError("target source file is missing or not a regular file")
        raw = target.read_bytes()
    except OSError as exc:
        raise CandidateError("cannot read target source file") from exc

    baseline = normalize_lf(raw)
    digest = lf_sha256(baseline)
    if digest != BASELINE_LF_SHA256:
        raise CandidateError(f"baseline source drifted: LF SHA-256 {digest} != pinned {BASELINE_LF_SHA256}")

    candidate, audit = build_candidate(baseline)
    counts = _validate_candidate(baseline, candidate)
    data = candidate.encode("utf-8")
    if "\r" in candidate:
        raise CandidateError("generated candidate must use LF line endings only")
    receipt = {
        "target": TARGET_REL.as_posix(),
        "baseline_lf_sha256": BASELINE_LF_SHA256,
        "candidate_lf_sha256": lf_sha256(candidate),
        "output_sha256": hashlib.sha256(data).hexdigest(),
        "output_bytes": len(data),
        "replacements": audit,
        "counts": counts,
        "rollback": "discard the external copy and rebuild it from clean source",
    }
    _atomic_write(target, data)
    return receipt


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(2, "Invalid dir_candidate arguments. See --help.\n")


def main(argv: list[str] | None = None) -> int:
    parser = _ArgumentParser(prog="dir_candidate.py", description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="out-of-repo source copy root")
    args = parser.parse_args(argv)
    try:
        report = apply(args.root)
    except CandidateError as exc:
        print(f"dir_candidate: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
