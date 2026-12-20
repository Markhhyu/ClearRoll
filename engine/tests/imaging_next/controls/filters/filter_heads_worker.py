"""Isolated single-path worker subprocess for the R4-02/R4-04 filter-head matrix.

Runs in a fresh Python interpreter with scrubbed environment and isolated cwd,
executes the 24 renders (6 shift conditions x 4 dichroic heads) for one path
(`default_minilab` or `reference_optical`), and writes raw uint16 RGB frames plus
node-timing evidence atomically into cwd.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
TESTS_ROOT = HERE.parents[2]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(TESTS_ROOT) not in sys.path:
    sys.path.insert(0, str(TESTS_ROOT))

from filter_heads_core import (  # noqa: E402
    CANONICAL_RENDER_ORDER,
    EVIDENCE_SCHEMA_VERSION,
    FRAME_BYTE_SIZE,
    PATCH_HEIGHT,
    PATCH_RGB,
    PATCH_SHAPE,
    PATCH_WIDTH,
    PATH_DEFAULT,
    PATH_OPTICAL,
    PATHS,
    render_params,
    sha256_bytes,
    validate_path_nodes,
)


def audit_worker_environment(path_id: str, env: dict[str, str] | None = None) -> dict[str, object]:
    """Verify the worker environment strictly matches the requested printing path."""
    if path_id not in PATHS:
        raise ValueError(f"unknown path_id: {path_id!r}")
    src = os.environ if env is None else env
    ref_opt = src.get("SPK_V2_REFERENCE_OPTICAL")
    timings = src.get("SPEKTRAFILM_NODE_TIMINGS")
    other_spk = sorted(k for k in src if k.startswith("SPK_") and k != "SPK_V2_REFERENCE_OPTICAL")

    if timings != "1":
        raise RuntimeError(f"SPEKTRAFILM_NODE_TIMINGS must be '1', got {timings!r}")
    if other_spk:
        raise RuntimeError(f"unexpected SPK_* environment variables leaked into worker: {other_spk}")
    if path_id == PATH_DEFAULT and ref_opt is not None:
        raise RuntimeError(
            f"default_minilab worker must not have SPK_V2_REFERENCE_OPTICAL set (got {ref_opt!r})"
        )
    if path_id == PATH_OPTICAL and ref_opt != "1":
        raise RuntimeError(
            f"reference_optical worker requires SPK_V2_REFERENCE_OPTICAL='1' (got {ref_opt!r})"
        )

    return {
        "SPK_V2_REFERENCE_OPTICAL": ref_opt,
        "SPEKTRAFILM_NODE_TIMINGS": timings,
        "other_spk_vars": other_spk,
    }


def _write_bytes_atomic(path: Path, payload: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(payload)
    tmp.replace(path)


def _write_json_atomic(path: Path, obj: object) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    _write_bytes_atomic(path, text.encode("utf-8"))


def run_worker(path_id: str, library_path: Path, resources_path: Path, out_dir: Path) -> int:
    env_audit = audit_worker_environment(path_id)

    import numpy as np
    from spk_ctypes import Engine

    patch = np.full(PATCH_SHAPE, PATCH_RGB, dtype=np.float32)
    frame_chunks: list[bytes] = []
    renders_evidence: list[dict[str, object]] = []

    with Engine(library=library_path, resources=resources_path) as engine:
        build_info = str(engine.build_info)
        caps = engine.capabilities()
        backend_caps = caps.get("backend") if isinstance(caps, dict) else None

        for cond_id, head in CANONICAL_RENDER_ORDER:
            params = render_params(cond_id, head)
            with engine.open(patch, params) as session:
                rgba, result = session.render("full")
                progress = session.progress()

            if rgba.ndim != 3 or rgba.shape[0] != PATCH_HEIGHT or rgba.shape[1] != PATCH_WIDTH or rgba.shape[2] < 3:
                raise RuntimeError(
                    f"{cond_id}|{head}: unexpected render shape {tuple(rgba.shape)}; expected ({PATCH_HEIGHT}, {PATCH_WIDTH}, >=3)"
                )
            if rgba.dtype != np.uint16:
                raise RuntimeError(
                    f"{cond_id}|{head}: unexpected render dtype {rgba.dtype}; expected uint16"
                )
            rgb16 = np.ascontiguousarray(rgba[..., :3], dtype="<u2")
            raw = rgb16.tobytes()
            if len(raw) != FRAME_BYTE_SIZE:
                raise RuntimeError(f"{cond_id}|{head}: unexpected frame byte length {len(raw)}")

            node_times = progress.get("node_times") if isinstance(progress, dict) else None
            node_check = validate_path_nodes(path_id, node_times)

            frame_chunks.append(raw)
            renders_evidence.append({
                "condition": cond_id,
                "head": head,
                "shape": list(PATCH_SHAPE),
                "frame_sha256": sha256_bytes(raw),
                "elapsed_ms": float(result.elapsed_ms),
                "node_times": node_times if isinstance(node_times, dict) else None,
                "printing_nodes": node_check["printing_nodes"],
                "path_node_ok": node_check["ok"],
            })

    packed = b"".join(frame_chunks)
    frames_path = out_dir / "frames.u16"
    _write_bytes_atomic(frames_path, packed)

    evidence = {
        "schema": EVIDENCE_SCHEMA_VERSION,
        "path_id": path_id,
        "build_info": build_info,
        "backend_capabilities": backend_caps,
        "env_audit": env_audit,
        "frames_file": "frames.u16",
        "frames_dtype": "uint16_le",
        "frame_shape": list(PATCH_SHAPE),
        "frames_sha256": sha256_bytes(packed),
        "frames_order": [[cond_id, head] for cond_id, head in CANONICAL_RENDER_ORDER],
        "renders": renders_evidence,
    }
    _write_json_atomic(out_dir / "evidence.json", evidence)
    return 0


def parent_watch() -> None:
    """Exit immediately if the coordinator process dies and closes stdin."""
    if sys.platform == "win32":
        import _winapi

        handle = _winapi.GetStdHandle(_winapi.STD_INPUT_HANDLE)
        try:
            while True:
                _winapi.PeekNamedPipe(handle, 0)
                time.sleep(0.25)
        except BrokenPipeError:
            os._exit(125)
        except OSError:
            return
    elif not os.read(0, 1):
        os._exit(125)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 3:
        print(
            "usage: filter_heads_worker.py <default_minilab|reference_optical> <library> <resources>",
            file=sys.stderr,
        )
        return 2
    path_id, library, resources = args
    return run_worker(path_id, Path(library), Path(resources), Path.cwd())


if __name__ == "__main__":
    threading.Thread(target=parent_watch, daemon=True).start()
    sys.exit(main())
