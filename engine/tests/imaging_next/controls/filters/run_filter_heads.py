"""CLI coordinator for the R4-02/R4-04 enlarger dichroic filter-head experiment.

Executes `default_minilab` and `reference_optical` serially in two separate,
environment-scrubbed subprocesses, verifies printing-node proof and raw frame
integrity, separates base tint / zero-referenced signed response / 6-pair
differences, preserves the original default +0.4 (> 5 RGB16) criterion, and
writes all outputs strictly inside the caller-supplied empty `--output` folder.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from filter_heads_core import (  # noqa: E402
    CANONICAL_RENDER_ORDER,
    EVIDENCE_SCHEMA_VERSION,
    EXIT_ERROR,
    EXIT_PASS,
    FILM_STOCK,
    FRAME_BYTE_SIZE,
    PATCH_SHAPE,
    PATH_DEFAULT,
    PATH_OPTICAL,
    PATHS,
    PRINT_STOCK,
    STOCK_PAIR_KEY,
    evaluate_experiment,
    format_summary,
    is_finite_number,
    parse_json_strict,
    sha256_bytes,
    validate_path_nodes,
    verify_report_recomputation,
)

WORKER_SCRIPT = HERE / "filter_heads_worker.py"

ISOLATED_ENV_DIR_KEYS: tuple[str, ...] = (
    "APPDATA",
    "LOCALAPPDATA",
    "CLEARROLL_TEST_DATA_DIR",
    "WEBVIEW2_USER_DATA_FOLDER",
    "TMP",
    "TEMP",
    "TMPDIR",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
)
SCRUBBED_ENV_KEYS: tuple[str, ...] = (
    "PYTHONOPTIMIZE",
    "CLEARROLL_SHADER_RELOAD_DIR",
    "SPEKTRA_MINGW_BIN",
    "SPEKTRA_TEMP",
    "SPEKTRA_TEST_RAW",
)


def _sha256_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            total += len(chunk)
    return h.hexdigest(), total


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def _is_inside_or_same(candidate: Path, forbidden: Path) -> bool:
    try:
        candidate.resolve().relative_to(forbidden.resolve())
        return True
    except ValueError:
        return False


def validate_output_directory(output: Path, resources: Path | None = None) -> None:
    """Validate `--output` is an independent new or empty directory."""
    resolved_out = output.resolve()
    if _is_inside_or_same(resolved_out, HERE):
        raise ValueError("output directory must be outside the filters test source directory")
    if resources is not None:
        resolved_res = resources.resolve()
        if _is_inside_or_same(resolved_out, resolved_res):
            raise ValueError("output directory must be outside --resources")
        adjacent_product = resolved_res.parent / "resources_product"
        if _is_inside_or_same(resolved_out, adjacent_product):
            raise ValueError("output directory must be outside adjacent resources_product")
    if resolved_out.exists():
        if not resolved_out.is_dir():
            raise ValueError("output path already exists and is not a directory")
        if any(resolved_out.iterdir()):
            raise ValueError("use a new or empty output directory per run")


def _find_profile(resources: Path, stock: str) -> Path | None:
    primary = resources / "profiles" / f"{stock}.json"
    if primary.is_file():
        return primary
    adjacent = resources.parent / "resources_product" / "profiles" / f"{stock}.json"
    if adjacent.is_file():
        return adjacent
    return None


def inspect_inputs(library: Path, resources: Path) -> tuple[dict[str, Any], list[str]]:
    """Inspect explicit `--library` and `--resources` without executing the engine.

    Fingerprints store basenames, sizes, and SHA-256 digests only (never personal paths).
    """
    missing: list[str] = []
    fingerprints: dict[str, Any] = {}

    if library.is_file():
        digest, size = _sha256_file(library)
        fingerprints["library"] = {
            "name": library.name,
            "present": True,
            "size_bytes": size,
            "sha256": digest,
        }
    else:
        fingerprints["library"] = {"name": library.name, "present": False, "sha256": None}
        missing.append(f"library:{library.name}")

    if not resources.is_dir():
        fingerprints["resources_dir"] = {"name": resources.name, "present": False}
        missing.append(f"resources_dir:{resources.name}")
        return fingerprints, missing
    fingerprints["resources_dir"] = {"name": resources.name, "present": True}

    index_path = resources / "minilab" / "index.json"
    lut_file_name: str | None = None
    if index_path.is_file():
        digest, size = _sha256_file(index_path)
        fingerprints["minilab_index"] = {
            "name": "minilab/index.json",
            "present": True,
            "size_bytes": size,
            "sha256": digest,
        }
        try:
            index_text = index_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            missing.append("minilab_index_invalid_json:minilab/index.json")
        else:
            index_doc, index_err = parse_json_strict(index_text)
            if index_err is not None or not isinstance(index_doc, dict):
                missing.append("minilab_index_invalid_json:minilab/index.json")
            else:
                pairs = index_doc.get("pairs")
                pair_entry = pairs.get(STOCK_PAIR_KEY) if isinstance(pairs, dict) else None
                # Display P3 maps to ProPhoto RGB in MinilabCatalog::load (minilab.cpp).
                space_entry = pair_entry.get("ProPhoto RGB") if isinstance(pair_entry, dict) else None
                if (
                    isinstance(space_entry, dict)
                    and isinstance(space_entry.get("file"), str)
                    and space_entry["file"]
                    and "/" not in space_entry["file"]
                    and "\\" not in space_entry["file"]
                    and ".." not in space_entry["file"]
                ):
                    lut_file_name = space_entry["file"]
                else:
                    missing.append(f"minilab_index_entry:{STOCK_PAIR_KEY}|ProPhoto RGB")
    else:
        fingerprints["minilab_index"] = {"name": "minilab/index.json", "present": False, "sha256": None}
        missing.append("minilab_index:minilab/index.json")

    if lut_file_name is not None:
        lut_path = resources / "minilab" / lut_file_name
        if lut_path.is_file():
            digest, size = _sha256_file(lut_path)
            fingerprints["minilab_lut"] = {
                "name": f"minilab/{lut_file_name}",
                "present": True,
                "size_bytes": size,
                "sha256": digest,
            }
        else:
            fingerprints["minilab_lut"] = {
                "name": f"minilab/{lut_file_name}",
                "present": False,
                "sha256": None,
            }
            missing.append(f"minilab_lut:minilab/{lut_file_name}")

    for role, stock in (("film_profile", FILM_STOCK), ("print_profile", PRINT_STOCK)):
        prof_path = _find_profile(resources, stock)
        if prof_path is not None:
            digest, size = _sha256_file(prof_path)
            fingerprints[role] = {
                "name": f"profiles/{stock}.json",
                "present": True,
                "size_bytes": size,
                "sha256": digest,
            }
        else:
            fingerprints[role] = {"name": f"profiles/{stock}.json", "present": False, "sha256": None}
            missing.append(f"{role}:profiles/{stock}.json")

    if not WORKER_SCRIPT.is_file():
        missing.append(f"worker:{WORKER_SCRIPT.name}")

    return fingerprints, missing


def build_worker_env(
    path_id: str,
    path_dir: Path,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a scrubbed, isolated environment for one path subprocess."""
    if path_id not in PATHS:
        raise ValueError(f"unknown path_id: {path_id!r}")
    source = os.environ if base_env is None else base_env
    env = {
        k: v
        for k, v in source.items()
        if not k.startswith("SPK_") and k not in SCRUBBED_ENV_KEYS
    }
    env.update(
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        PYTHONUNBUFFERED="1",
        SPEKTRAFILM_NODE_TIMINGS="1",
    )
    if path_id == PATH_OPTICAL:
        env["SPK_V2_REFERENCE_OPTICAL"] = "1"
    env_root = path_dir / "env"
    env_root.mkdir(parents=True, exist_ok=True)
    for key in ISOLATED_ENV_DIR_KEYS:
        d = env_root / key
        d.mkdir(exist_ok=True)
        env[key] = str(d)
    return env


def load_path_evidence(path_id: str, path_dir: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Load and validate worker evidence.json + frames.u16 from one path directory."""
    evidence_path = path_dir / "evidence.json"
    if not evidence_path.is_file():
        return None, "missing evidence.json"
    try:
        evidence_text = evidence_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"unreadable evidence.json: {exc}"
    evidence, parse_err = parse_json_strict(evidence_text)
    if parse_err is not None:
        return None, f"invalid evidence.json: {parse_err}"

    if not isinstance(evidence, dict):
        return None, "evidence.json root must be an object"
    if evidence.get("schema") != EVIDENCE_SCHEMA_VERSION:
        return None, f"unexpected evidence schema: {evidence.get('schema')!r}"
    if evidence.get("path_id") != path_id:
        return None, f"evidence path_id {evidence.get('path_id')!r} != {path_id!r}"
    if evidence.get("frames_file") != "frames.u16":
        return None, f"unexpected frames_file: {evidence.get('frames_file')!r}"
    if evidence.get("frames_dtype") != "uint16_le":
        return None, f"unexpected frames_dtype: {evidence.get('frames_dtype')!r}"
    fshape = evidence.get("frame_shape")
    if (
        not isinstance(fshape, list)
        or len(fshape) != 3
        or any(not isinstance(v, int) or isinstance(v, bool) for v in fshape)
        or fshape != list(PATCH_SHAPE)
    ):
        return None, f"unexpected frame_shape: {fshape!r}"

    env_audit = evidence.get("env_audit")
    if not isinstance(env_audit, dict):
        return None, "missing env_audit in evidence.json"
    if env_audit.get("SPEKTRAFILM_NODE_TIMINGS") != "1" or env_audit.get("other_spk_vars") != []:
        return None, f"invalid worker env_audit: {env_audit!r}"
    expected_ref = "1" if path_id == PATH_OPTICAL else None
    if env_audit.get("SPK_V2_REFERENCE_OPTICAL") != expected_ref:
        return None, f"worker SPK_V2_REFERENCE_OPTICAL mismatch: {env_audit.get('SPK_V2_REFERENCE_OPTICAL')!r}"

    expected_order = [[c, h] for c, h in CANONICAL_RENDER_ORDER]
    if evidence.get("frames_order") != expected_order:
        return None, "frames_order does not match canonical 24-render matrix"

    renders = evidence.get("renders")
    if not isinstance(renders, list) or len(renders) != len(CANONICAL_RENDER_ORDER):
        return None, f"expected {len(CANONICAL_RENDER_ORDER)} render entries in evidence.json"

    frames_path = path_dir / "frames.u16"
    if not frames_path.is_file():
        return None, "missing frames.u16"
    try:
        packed = frames_path.read_bytes()
    except OSError as exc:
        return None, f"unreadable frames.u16: {exc}"
    expected_total_bytes = len(CANONICAL_RENDER_ORDER) * FRAME_BYTE_SIZE
    if len(packed) != expected_total_bytes:
        return None, f"frames.u16 byte size {len(packed)} != expected {expected_total_bytes}"
    actual_packed_sha = sha256_bytes(packed)
    if actual_packed_sha != evidence.get("frames_sha256"):
        return None, "frames.u16 SHA-256 does not match evidence.json"

    frames: dict[tuple[str, str], bytes] = {}
    node_times: dict[tuple[str, str], Any] = {}
    for idx, ((cond_id, head), entry) in enumerate(zip(CANONICAL_RENDER_ORDER, renders)):
        if not isinstance(entry, dict):
            return None, f"render entry {idx} is not an object"
        if entry.get("condition") != cond_id or entry.get("head") != head:
            return None, f"render entry {idx} order mismatch: got {(entry.get('condition'), entry.get('head'))!r}"
        r_shape = entry.get("shape")
        if (
            not isinstance(r_shape, list)
            or len(r_shape) != 3
            or any(not isinstance(v, int) or isinstance(v, bool) for v in r_shape)
            or r_shape != list(PATCH_SHAPE)
        ):
            return None, f"render entry {cond_id}|{head} invalid shape: {r_shape!r}"
        elapsed = entry.get("elapsed_ms")
        if not is_finite_number(elapsed) or float(elapsed) < 0.0:
            return None, f"render entry {cond_id}|{head} invalid elapsed_ms: {elapsed!r}"
        node_check = validate_path_nodes(path_id, entry.get("node_times"))
        if node_check["invalid_timings"]:
            return None, f"render entry {cond_id}|{head} invalid node_times: {node_check['invalid_timings'][0]}"
        if entry.get("printing_nodes") != node_check["printing_nodes"]:
            return (
                None,
                f"render entry {cond_id}|{head} printing_nodes mismatch: "
                f"{entry.get('printing_nodes')!r} != {node_check['printing_nodes']!r}",
            )
        if not isinstance(entry.get("path_node_ok"), bool) or entry["path_node_ok"] is not node_check["ok"]:
            return (
                None,
                f"render entry {cond_id}|{head} path_node_ok mismatch: "
                f"{entry.get('path_node_ok')!r} != {node_check['ok']!r}",
            )
        start = idx * FRAME_BYTE_SIZE
        chunk = packed[start : start + FRAME_BYTE_SIZE]
        if sha256_bytes(chunk) != entry.get("frame_sha256"):
            return None, f"frame SHA-256 mismatch at {cond_id}|{head}"
        frames[(cond_id, head)] = chunk
        node_times[(cond_id, head)] = entry.get("node_times")

    return {
        "frames": frames,
        "node_times": node_times,
        "frames_sha256": actual_packed_sha,
        "build_info": evidence.get("build_info"),
        "backend_capabilities": evidence.get("backend_capabilities"),
        "env_audit": evidence.get("env_audit"),
    }, None


def execute_path(
    path_id: str,
    library: Path,
    resources: Path,
    output: Path,
    timeout_seconds: int,
) -> dict[str, Any]:
    """Run one path worker in a fresh isolated subprocess."""
    path_dir = output / path_id
    path_dir.mkdir(parents=True, exist_ok=True)
    log_path = path_dir / "combined.log"
    cmd = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        str(WORKER_SCRIPT),
        path_id,
        str(library),
        str(resources),
    ]
    env = build_worker_env(path_id, path_dir)
    row: dict[str, Any] = {
        "status": "ERROR",
        "returncode": None,
        "log": f"{path_id}/combined.log",
        "evidence_file": f"{path_id}/evidence.json",
        "frames_file": f"{path_id}/frames.u16",
    }

    start = time.monotonic()
    with log_path.open("wb") as out_fh, subprocess.Popen(
        cmd,
        cwd=path_dir,
        env=env,
        stdin=subprocess.PIPE,
        stdout=out_fh,
        stderr=subprocess.STDOUT,
    ) as proc:
        try:
            row["returncode"] = proc.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                row["returncode"] = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                row["returncode"] = None
            row["status"] = "TIMEOUT"
            row["error"] = f"worker exceeded timeout ({timeout_seconds}s)"
        finally:
            row["seconds"] = round(time.monotonic() - start, 3)

    if row["status"] == "TIMEOUT":
        return row

    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    if row["returncode"] != 0:
        row["status"] = "ERROR"
        row["error"] = f"worker exited with returncode {row['returncode']}"
        row["tail"] = log_text[-1200:]
        return row

    loaded, load_err = load_path_evidence(path_id, path_dir)
    if load_err is not None or loaded is None:
        row["status"] = "ERROR"
        row["error"] = load_err or "failed to load worker evidence"
        row["tail"] = log_text[-1200:]
        return row

    row.update(
        status="OK",
        frames=loaded["frames"],
        node_times=loaded["node_times"],
        frames_sha256=loaded["frames_sha256"],
        build_info=loaded["build_info"],
        backend_capabilities=loaded["backend_capabilities"],
        env_audit=loaded["env_audit"],
    )
    return row


def run_experiment(
    library: Path,
    resources: Path,
    output: Path,
    timeout_seconds: int = 180,
) -> tuple[dict[str, Any], int]:
    """Run the full two-path experiment and write `<output>/report.json`."""
    validate_output_directory(output, resources)
    output.mkdir(parents=True, exist_ok=True)

    fingerprints, missing = inspect_inputs(library, resources)
    path_inputs: dict[str, dict[str, Any]] = {}

    if missing:
        for path_id in PATHS:
            path_inputs[path_id] = {
                "status": "NOT_RUN",
                "returncode": None,
                "missing": list(missing),
                "error": f"missing required inputs: {', '.join(missing)}",
            }
    else:
        for path_id in PATHS:
            try:
                path_inputs[path_id] = execute_path(
                    path_id, library, resources, output, timeout_seconds
                )
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                path_inputs[path_id] = {
                    "status": "ERROR",
                    "returncode": None,
                    "error": str(exc),
                }

    report = evaluate_experiment(
        path_inputs,
        input_fingerprints=fingerprints,
        timeout_seconds=timeout_seconds,
    )

    frames_by_path = {
        pid: path_inputs[pid]["frames"]
        for pid in PATHS
        if path_inputs[pid].get("status") == "OK" and "frames" in path_inputs[pid]
    }
    node_times_by_path = {
        pid: path_inputs[pid]["node_times"]
        for pid in PATHS
        if path_inputs[pid].get("status") == "OK" and "node_times" in path_inputs[pid]
    }
    self_check_errors = verify_report_recomputation(
        report,
        frames_by_path=frames_by_path,
        node_times_by_path=node_times_by_path,
    )
    if self_check_errors:
        raise RuntimeError(f"internal report recomputation mismatch: {self_check_errors}")

    _write_json_atomic(output / "report.json", report)
    return report, int(report["verdict"]["exit_code"])


REQUIRED_FILE_FINGERPRINTS: tuple[str, ...] = (
    "library",
    "minilab_index",
    "minilab_lut",
    "film_profile",
    "print_profile",
)


def _is_valid_sha256(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def verify_output_directory(output: Path) -> tuple[list[str], dict[str, Any] | None]:
    """Independently reload and recompute a complete two-path experiment output directory.

    Strictly rejects duplicate JSON keys, malformed structures, incomplete/NOT_RUN/ERROR/
    TIMEOUT runs, mismatched execution/experiment metadata, and any pixel/node mismatch.
    Complete, faithfully recomputable reports whose original criterion failed (`FAIL`)
    pass verification while clearly preserving their `FAIL` verdict.
    """
    if not output.is_dir():
        return ["output path is not an existing directory"], None
    report_path = output / "report.json"
    if not report_path.is_file():
        return ["missing report.json in output directory"], None
    try:
        report_text = report_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"unreadable report.json: {exc}"], None

    report, parse_err = parse_json_strict(report_text)
    if parse_err is not None:
        return [f"invalid report.json: {parse_err}"], None
    if not isinstance(report, dict):
        return [f"report.json root must be an object, got {type(report).__name__}"], None

    load_errors: list[str] = []

    # Verify required input fingerprints are present for a real completed run.
    fps = report.get("input_fingerprints")
    if not isinstance(fps, dict):
        load_errors.append("missing or invalid input_fingerprints section in report.json")
    else:
        res_dir = fps.get("resources_dir")
        if not isinstance(res_dir, dict) or res_dir.get("present") is not True:
            load_errors.append("input_fingerprints.resources_dir missing or present != True")
        for role in REQUIRED_FILE_FINGERPRINTS:
            entry = fps.get(role)
            if not isinstance(entry, dict) or entry.get("present") is not True:
                load_errors.append(f"input_fingerprints.{role} missing or present != True")
                continue
            if not _is_valid_sha256(entry.get("sha256")):
                load_errors.append(f"input_fingerprints.{role}.sha256 invalid")
            size = entry.get("size_bytes")
            if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
                load_errors.append(f"input_fingerprints.{role}.size_bytes must be a positive int")

    execution = report.get("execution")
    if not isinstance(execution, dict):
        load_errors.append("missing or invalid execution section in report.json")
        return load_errors, report
    if set(execution.keys()) != set(PATHS):
        load_errors.append(f"execution keys must be {list(PATHS)}, got {sorted(execution.keys())}")

    frames_by_path: dict[str, dict[tuple[str, str], bytes]] = {}
    node_times_by_path: dict[str, dict[tuple[str, str], Any]] = {}

    for path_id in PATHS:
        ex = execution.get(path_id)
        if not isinstance(ex, dict):
            load_errors.append(f"missing or invalid execution entry for {path_id}")
            continue
        if ex.get("status") != "OK":
            load_errors.append(
                f"{path_id}: execution status is {ex.get('status')!r}; "
                "verification requires two complete 'OK' path runs"
            )
            continue
        rc = ex.get("returncode")
        if not isinstance(rc, int) or isinstance(rc, bool) or rc != 0:
            load_errors.append(f"{path_id}: execution returncode must be 0, got {rc!r}")
        for field, expected_rel in (
            ("log", f"{path_id}/combined.log"),
            ("evidence_file", f"{path_id}/evidence.json"),
            ("frames_file", f"{path_id}/frames.u16"),
        ):
            if ex.get(field) != expected_rel:
                load_errors.append(f"{path_id}: execution.{field} expected {expected_rel!r}, got {ex.get(field)!r}")

        loaded, err = load_path_evidence(path_id, output / path_id)
        if err is not None or loaded is None:
            load_errors.append(f"{path_id}: {err}")
            continue
        if loaded["frames_sha256"] != ex.get("frames_sha256"):
            load_errors.append(f"{path_id}: frames_sha256 mismatch vs report.json")
        if loaded["env_audit"] != ex.get("env_audit"):
            load_errors.append(f"{path_id}: env_audit mismatch vs report.json")
        if loaded["build_info"] != ex.get("build_info"):
            load_errors.append(f"{path_id}: build_info mismatch vs report.json")
        if loaded["backend_capabilities"] != ex.get("backend_capabilities"):
            load_errors.append(f"{path_id}: backend_capabilities mismatch vs report.json")

        frames_by_path[path_id] = loaded["frames"]
        node_times_by_path[path_id] = loaded["node_times"]

    recompute_errors = verify_report_recomputation(
        report,
        frames_by_path=frames_by_path if len(frames_by_path) == len(PATHS) else None,
        node_times_by_path=node_times_by_path if len(node_times_by_path) == len(PATHS) else None,
        require_complete=True,
    )
    all_errors = load_errors + [e for e in recompute_errors if e not in load_errors]
    return all_errors, report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "R4-02/R4-04 enlarger dichroic filter-head response control matrix "
            "(default_minilab vs reference_optical, 50D + 2383, 64x64 synthetic patch)."
        )
    )
    parser.add_argument("--library", type=Path, help="Explicit path to ClearRoll engine shared library.")
    parser.add_argument("--resources", type=Path, help="Explicit path to merged resources directory.")
    parser.add_argument(
        "--output",
        type=Path,
        help="New or empty output directory outside resources (sole output location).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=180,
        help="Per-path subprocess timeout in seconds (default: 180).",
    )
    parser.add_argument(
        "--verify-output",
        type=Path,
        help="Offline recomputation mode: independently verify an existing output directory.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.verify_output is not None:
        if any(x is not None for x in (args.library, args.resources, args.output)):
            parser.error("--verify-output cannot be combined with --library/--resources/--output")
        errors, report = verify_output_directory(args.verify_output.resolve())
        if errors:
            for item in errors:
                print(f"VERIFY ERROR: {item}", file=sys.stderr)
            return EXIT_ERROR
        assert report is not None
        verdict = report["verdict"]
        print(
            f"VERIFY OK (report_verdict={verdict['overall_status']}, "
            f"original_criterion={verdict['original_criterion_status']}): "
            f"{format_summary(report)}"
        )
        return EXIT_PASS

    if args.library is None or args.resources is None or args.output is None:
        parser.error("--library, --resources, and --output are required unless --verify-output is used")
    if args.timeout <= 0:
        parser.error("--timeout must be a positive integer")

    try:
        report, code = run_experiment(
            args.library.resolve(),
            args.resources.resolve(),
            args.output.resolve(),
            timeout_seconds=args.timeout,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_ERROR

    print(format_summary(report))
    return code


if __name__ == "__main__":
    sys.exit(main())
