"""Replay the 21 linear B1 cases. Build provenance and process receipts are external."""

import argparse
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "camera_probe"))
from b1_evidence import CASES, H, NODES, PARAMS as BASE, W, canonical, check_tap, fields, require


PARAMS = dict(BASE, exposure_compensation_ev=0, diffusion_filter_active=False, lens_aberrations_active=False)
DOCUMENTS = ("capabilities", "request", "open", "before", "after", "progress", "result", "memory")
FILES = {name + ".json" for name in DOCUMENTS} | {"complete", "input.f32", "print.u16"}


def ramp():
    y, x = np.indices((H, W), dtype=np.int32)
    rgb = np.stack((128 + 11*x + 2*y, 256 + 3*x + 8*y, 96 + 6*x + 5*y), axis=2)
    return (rgb.astype("<f4") / 4096).tobytes()


def _unique(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj), "duplicate JSON field")
    return obj


def _load(path):
    obj = json.loads(path.read_text(encoding="utf8"), object_pairs_hook=_unique)
    require(type(obj) is dict, "invalid document " + path.name)
    canonical(obj)  # also reject non-finite values
    return obj


def _state(docs, index):
    make, model = CASES[index-1]
    hint = make + " " + model if make else ""
    require(canonical(docs["request"]) == canonical(dict(PARAMS, camera_model_hint=hint)),
            "request or explicit hint mismatch")
    opened = docs["open"]
    fields(opened.get("meta"), dict(width=W, height=H, source="<in-process>"), "source")
    fields(opened.get("detected_input"), dict(input_color_space="ProPhoto RGB",
           input_cctf_decoding=False, input_color_space_source="caller"), "input space")
    params = opened.get("params")
    fields(params, PARAMS, "applied settings")
    require(canonical(params) == canonical(docs["before"]) == canonical(docs["after"]),
            "effective configuration changed")
    scale = opened.get("coupler_monotone_scale")
    require(type(scale) in (float, int) and 0 <= scale <= 1, "coupler scale")
    return canonical((params, scale)), hint


def _backend(caps):
    fields(caps, dict(engine="spektrafilm.native"), "engine")
    backend = caps.get("backend")
    fields(backend, dict(render_core="native-vulkan", gpu_available=True,
                         working_precision="float32"), "backend")
    require(backend.get("vulkan_api_version") in ("1.0", "1.2"), "Vulkan API")
    for k in ("gpu", "math_mode"):
        require(type(backend.get(k)) is str and backend[k] and backend[k] != "none", k)
    version = caps.get("version")
    require(type(version) is str and version, "engine build info")
    # Per-arm build stamps include __DATE__ and __TIME__. Retain each separately.
    return canonical((version.partition(" (")[0], backend)), version


def _completion(docs, code):
    result = docs["result"]
    fields(result, dict(case=code, tier="full", width=W, height=H, reprint=0,
                        negative_was_cached=0, device_lost=0), "result")
    stride = result.get("row_stride_px")
    require(type(stride) is int and stride == W, "unexpected Vulkan row pitch")
    pid = result.get("progress_id")
    require(type(pid) is str and pid.startswith("p") and pid[1:].isdecimal(), "progress id")
    progress = docs["progress"]
    fields(progress, dict(progress_id=pid, pct=100, auto_exposure_ev=None,
                          memory_pressure_critical=False), "progress")
    nodes = progress.get("node_times")
    require(type(nodes) is dict and NODES <= nodes.keys() and
            all(type(x) in (float, int) and x >= 0 for x in nodes.values()), "inactive film path")
    memory = docs["memory"]
    fields(memory.get("pool"), dict(pending_bytes=0), "pool")
    fields(memory.get("persistent"), dict(sessions=[]), "session cleanup")
    fields(memory.get("pressure"), dict(warn_events=0, critical_events=0, critical_pending=False),
           "memory pressure")
    return stride, sorted(nodes)


def _case(folder, arm, index, rgb):
    code = f"{index:02}"
    paths = list(folder.iterdir())
    expected = FILES if arm == "X" else FILES | {"trace.bin"}
    require({p.name for p in paths} == expected and all(p.is_file() and not p.is_symlink()
            and p.stat().st_nlink == 1 for p in paths), "unexpected case files")
    require((folder / "complete").read_bytes() == code.encode(), "incomplete case")
    require((folder / "input.f32").read_bytes() == rgb, "synthetic input changed")
    docs = {name: _load(folder / (name + ".json")) for name in DOCUMENTS}
    settings, hint = _state(docs, index)
    device, stamp = _backend(docs["capabilities"])
    path = _completion(docs, code)
    pixels = (folder / "print.u16").read_bytes()
    require(len(pixels) == W*H*8, "invalid RGBA16 length")
    rgba = np.frombuffer(pixels, dtype="<u2").reshape(-1, 4)
    require(np.all(rgba[:, 3] == 65535) and np.any(rgba[:, :3] != rgba[0, :3])
            and np.any(rgba[:, 0] != rgba[:, 1]), "empty, neutral or transparent frame")
    witness = None
    if arm != "X":
        raw = (folder / "trace.bin").read_bytes()
        try:
            with np.errstate(over="raise"):
                node = check_tap(raw, arm, index)
        except FloatingPointError as exc:
            raise ValueError("invalid bound TC-B") from exc
        require(node == 2, "expected fused upsample")
        require(raw[-2*len(rgb):] == rgb + rgb, "film or upsample input differs from ramp")
        start = 36 + len(hint.encode("ascii"))
        # A nontrivial double matrix can still become zero or identity on upload.
        bound = np.frombuffer(raw, "<f4", 9, start+144)
        require(np.isfinite(bound).all() and np.any(bound)
                and not np.array_equal(bound, np.eye(3).ravel()), "invalid bound TC-B")
        witness = node, raw[start:start+180]  # two float64 matrices and the bound float32 one
    return (settings, device, path, pixels), stamp, witness


class Replay:
    """One batch, keyed to X01. An observation failure permanently stops this batch."""

    def __init__(self):
        self.rgb = ramp()
        self.seen = set()
        self.versions = {}
        self.reference = self.trace = None
        self.failed = False

    def accept(self, arm, index, folder):
        require(not self.failed, "batch has stopped")
        try:
            require(arm in ("X", "T", "N") and type(index) is int and 1 <= index <= 7,
                    "invalid arm or index")
            key = (arm, index)
            require(self.seen or key == ("X", 1), "the first case must be X01")
            require(key not in self.seen, "repeated case")
            folder = Path(folder)
            require(folder.name == f"{index:02}" and folder.is_dir() and not folder.is_symlink(),
                    "invalid case directory")
            observed, stamp, witness = _case(folder, arm, index, self.rgb)
            require(stamp == self.versions.setdefault(arm, stamp), "mixed engine stamps")
            if self.reference is None:
                self.reference = observed
            require(self.reference == observed, "configuration, backend, path or pixels differ from X01")
            if witness is not None:
                if self.trace is None:
                    self.trace = witness
                require(self.trace == witness, "node or matrix drift")
            self.seen.add(key)
            return {"arm": arm, "case": index, "accepted": len(self.seen),
                    "rgba16_components": W*H*4, "node": "fused" if witness else None,
                    "ssf_right_multiply_count": 0 if witness else None}
        except (ValueError, OSError, TypeError) as error:
            self.failed = True
            raise ValueError(f"{arm} case {index} {error}") from error

    def report(self):
        require(not self.failed and len(self.seen) == 3*len(CASES), "incomplete batch")
        return {"scope": "C-B1-linear", "cases": len(CASES), "arms": list("XTN"),
                "synthetic": True, "c1_executed": False, "raw_config_observed": False,
                "rgba16_components_per_arm": len(CASES)*W*H*4, "output_mismatches": 0,
                "trace_cases": 2*len(CASES), "ssf_right_multiply_count": 0, "node": "fused",
                "external_build_and_process_checks_required": True}


def verify(x, t, n):
    roots = [Path(p) for p in (x, t, n)]
    require(len({p.resolve() for p in roots}) == 3, "reused arm")
    replay = Replay()
    for arm, root in zip("XTN", roots, strict=True):
        expected = {f"{i:02}" for i in range(1, 8)}
        require({p.name for p in root.iterdir()} == expected, "incomplete case roster " + arm)
        for i in range(1, 8):
            replay.accept(arm, i, root / f"{i:02}")
    return replay.report()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("x", "t", "n"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    print(canonical(verify(args.x, args.t, args.n)))
