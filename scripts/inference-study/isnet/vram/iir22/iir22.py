#!/usr/bin/env python3
"""DIR-22 three-version 512x512 fair comparison and unpack-origin analysis.

Static synthetic module only.  Reuses the read-only DIR-21 tools and the
unchanged DIR-18/19/20 sources; never starts a process, compiles, loads a
device, uses the network, or writes outside this module.  All dynamic runs
belong to the coordinator experiment_gate.py double lock.
"""
from __future__ import annotations

import copy
import importlib
import math
from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
_REPO = _VRAM.parents[3]

WIDTH = 512
HEIGHT = 512
STRIP_ROWS = 85
PRIMARY = {"width": 37, "height": 341, "strip_rows": 85}
TIERS = (
    {"width": 37, "height": 341, "strip_rows": 85},
    {"width": 512, "height": 512, "strip_rows": 85},
)
COMPARISON_TIER = {"width": 512, "height": 512, "strip_rows": 85}
VERSIONS = ("18", "19", "20")
MODES = ("exact", "reset-x", "reset-y")
NO_FOURTH_VERSION = True
FAIRNESS_FIELDS = (
    "width",
    "height",
    "strip_rows",
    "mode",
    "flags",
    "active_mask",
    "fused_fma",
    "input_format",
    "output_format",
    "output_bytes",
)
UNPACK_DECOMPOSITION_FIELDS = (
    "host_unpack_ms",
    "host_unpack_calls",
    "host_unpack_bytes",
    "unpack_bytes_mib",
    "unpack_share_of_total_cost",
    "unpack_share_of_host_components",
    "unpack_ms_per_mib",
    "unpack_calls_per_mib",
    "unpack_bytes_per_call",
    "read_transfer_bytes",
    "host_pack_ms",
    "total_cost_ms",
)
SYNC_TRANSFER_TOTAL_COST_FIELDS = (
    "submissions",
    "fence_waits",
    "commands",
    "barriers",
    "copies",
    "copies_reported",
    "copies_model",
    "write_transfer_bytes",
    "read_transfer_bytes",
    "total_transfer_bytes",
    "host_map_ms",
    "host_unmap_ms",
    "host_pack_ms",
    "host_unpack_ms",
    "host_components_ms",
    "submit_to_wait_ms",
    "pure_wait_ms",
    "total_cost_ms",
    "stream_wall_ms",
    "stream_wall_available",
    "device_peak_bytes",
    "device_local_peak_bytes",
    "external_full_frame_bytes",
    "external_full_frame_measured",
    "total_device_plus_external_peak_bytes",
    "budget_bytes",
)
UNPACK_ORIGIN = "research_host_only"
PRODUCT_PATH_IIR_UNPACK = False
NEW_HOST_INSTRUMENTATION_REQUIRED = False
RESEARCH_HOST_EVIDENCE = {
    "18": {
        "path": "iir18/iir18_vulkan.cpp",
        "kind": "full_frame_host_staging_three_block_pack_single_readback",
        "tokens": (
            "map_upload_staging",
            "std::memcpy(out.output.data(), rb, n_bytes_)",
            "std::memcpy(base + off_frame, in.frame.data(),",
        ),
        "unpack_note": (
            "upload staging pack performs three sequential memcpys "
            "(coefficients, input frame, old accumulator); readback is one "
            "full-frame memcpy"),
    },
    "19": {
        "path": "iir19/iir19_vulkan.cpp",
        "kind": "per_tile_host_staging_lambdas",
        "tokens": (
            "pack_horizontal",
            "pack_vertical",
            "unpack_horizontal",
            "unpack_vertical",
            "vkMapMemory(device_, buffers_[buf_upload_].memory",
            "vkMapMemory(device_, buffers_[buf_readback_].memory",
        ),
        "unpack_note": (
            "per-tile upload/readback map and pack/unpack lambdas inside "
            "run_tile"),
    },
    "20": {
        "path": "iir20/iir20_vulkan.cpp",
        "kind": "batched_persistent_map_host_staging",
        "tokens": (
            "pack_horizontal",
            "pack_vertical",
            "unpack_horizontal",
            "unpack_vertical",
            "host_pack_ms_total_",
            "host_unpack_ms_total_",
            "map_ms_total_",
        ),
        "unpack_note": (
            "persistent two-slot staging map with batched pack/unpack "
            "inside run_batch"),
    },
}
PRODUCT_PATH_IIR_FILES = (
    "engine/src/pipeline/blur.cpp",
    "engine/src/core/numeric.hpp",
    "engine/src/core/halation_psf.hpp",
)
PRODUCT_PATH_UNRELATED_UNPACK_FILES = {
    "engine/host/local_grade.cpp": (
        "unpack_ms",
        "pack_ms",
        "grade_rgba_pixels",
        "grade_rgb_pixels",
    ),
    "engine/src/io/raw_decoder.hpp": (
        "unpack_ms",
        "pack_ms",
    ),
}
TRUSTED_PRODUCT_FILES = tuple(
    list(PRODUCT_PATH_IIR_FILES) +
    list(PRODUCT_PATH_UNRELATED_UNPACK_FILES.keys()))
PRODUCT_SCAN_TOKENS = (
    "pack_horizontal",
    "pack_vertical",
    "unpack_horizontal",
    "unpack_vertical",
    "iir18_vulkan",
    "iir19_vulkan",
    "iir20_vulkan",
)
MIB_BYTES = 1024 * 1024
MB_BYTES = 1000 * 1000
RATE_UNIT = "MiB (1048576 bytes; decimal MB=1000000 bytes is not used)"
_SOURCE_EVIDENCE_CACHE = None


def _load_iir21():
    full_name = "iir21.iir21"
    if full_name in sys.modules:
        return sys.modules[full_name]
    saved_path = list(sys.path)
    inserted = str(_VRAM) not in sys.path
    if inserted:
        sys.path.insert(0, str(_VRAM))
    try:
        return importlib.import_module(full_name)
    finally:
        sys.path[:] = saved_path


iir21 = _load_iir21()


def _require_versions(stats_by_version):
    if type(stats_by_version) is not dict:
        raise ValueError("stats_by_version must be a dict")
    if set(stats_by_version.keys()) != set(VERSIONS):
        raise ValueError(
            "DIR22 supports exactly versions 18, 19 and 20; no fourth version")


def _trusted_read(base: Path, rel: str, allowed) -> str:
    """Read one named trusted source; reject symlink/junction components,
    resolved-path escapes and read failures."""
    if type(rel) is not str or rel not in allowed:
        raise ValueError("untrusted source path: %r" % (rel,))
    rel_path = Path(rel)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        raise ValueError("invalid source path: %r" % (rel,))
    if base.is_symlink():
        raise ValueError("symlink base rejected: %s" % base)
    current = base
    for part in rel_path.parts:
        current = current / part
        is_link = current.is_symlink()
        junction = getattr(current, "is_junction", None)
        if junction is not None:
            try:
                is_link = is_link or bool(junction())
            except OSError as exc:
                raise ValueError(
                    "source link check failed: %s" % rel) from exc
        if is_link:
            raise ValueError("symlink source rejected: %s" % rel)
    path = base / rel_path
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("missing or unreadable trusted source: %s" % rel) from exc
    try:
        resolved.relative_to(base.resolve())
    except ValueError as exc:
        raise ValueError("source path escapes trusted base: %s" % rel) from exc
    if not path.is_file():
        raise ValueError("trusted source is not a regular file: %s" % rel)
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ValueError("read failure for trusted source: %s" % rel) from exc


def _build_source_evidence():
    research = {}
    for version in VERSIONS:
        spec = RESEARCH_HOST_EVIDENCE[version]
        text = _trusted_read(_VRAM, spec["path"], {spec["path"]})
        for token in spec["tokens"]:
            if token not in text:
                raise ValueError(
                    "research host %s missing evidence token %s" % (
                        version, token))
        research[version] = {
            "path": "scripts/inference-study/isnet/vram/" + spec["path"],
            "kind": spec["kind"],
            "tokens": list(spec["tokens"]),
            "unpack_note": spec["unpack_note"],
            "unpack_origin": "research_host",
            "has_full_frame_host_unpack": version == "18",
            "has_tile_staging_host_unpack": version in ("19", "20"),
        }
    trusted_allowed = set(TRUSTED_PRODUCT_FILES)
    product_iir = {}
    for rel in PRODUCT_PATH_IIR_FILES:
        text = _trusted_read(_REPO, rel, trusted_allowed)
        if "IIR" not in text:
            raise ValueError("product IIR source lacks IIR token: " + rel)
        for token in PRODUCT_SCAN_TOKENS:
            if token in text:
                raise ValueError(
                    "product IIR source contains tile staging token %s: %s" % (
                        token, rel))
        product_iir[rel] = {
            "path": rel,
            "exists": True,
            "has_iir": True,
            "tile_staging_pack_unpack": False,
        }
    product_matches = []
    for rel in TRUSTED_PRODUCT_FILES:
        text = _trusted_read(_REPO, rel, trusted_allowed)
        for token in PRODUCT_SCAN_TOKENS:
            if token in text:
                product_matches.append({"path": rel, "token": token})
    if product_matches:
        raise ValueError(
            "named product source unexpectedly contains IIR tile symbols")
    unrelated = {}
    for rel, tokens in PRODUCT_PATH_UNRELATED_UNPACK_FILES.items():
        text = _trusted_read(_REPO, rel, trusted_allowed)
        for token in tokens:
            if token not in text:
                raise ValueError(
                    "product evidence file %s missing token %s" % (
                        rel, token))
        for token in PRODUCT_SCAN_TOKENS:
            if token in text:
                raise ValueError(
                    "unrelated product file contains IIR tile token %s: %s" % (
                        token, rel))
        unrelated[rel] = {
            "path": rel,
            "tokens": list(tokens),
            "classification": "unrelated_product_path_unpack_pack",
            "iir_tile_staging": False,
        }
    return {
        "schema": "iir22-source-evidence-v1",
        "research_hosts": research,
        "product_iir_files": product_iir,
        "symbol_search": {
            "scope": "named trusted product source files only",
            "files": list(TRUSTED_PRODUCT_FILES),
            "symbols": list(PRODUCT_SCAN_TOKENS),
            "matches": [],
            "broad_scan": False,
            "symlinks_followed": False,
            "read_errors_ignored": False,
        },
        "unrelated_product_unpack_pack": unrelated,
        "unpack_origin": UNPACK_ORIGIN,
        "product_path_uses_iir_tile_unpack": PRODUCT_PATH_IIR_UNPACK,
        "new_host_instrumentation_required": (
            NEW_HOST_INSTRUMENTATION_REQUIRED),
        "conclusion": (
            "Within the named reviewed research hosts iir18/19/20 and the "
            "named product IIR files, for the searched tile staging pack/"
            "unpack symbols, no product IIR tile staging pack/unpack was "
            "found; named product local_grade/RAW unpack_ms/pack_ms are "
            "unrelated paths. This is source-evidence scoped to those files "
            "and symbols, not a broader device or product claim."),
    }


def source_evidence() -> dict:
    global _SOURCE_EVIDENCE_CACHE
    if _SOURCE_EVIDENCE_CACHE is None:
        _SOURCE_EVIDENCE_CACHE = _build_source_evidence()
    return copy.deepcopy(_SOURCE_EVIDENCE_CACHE)


def instrument(version, text: str) -> str:
    """Reuse iir21 strict-anchor instrumentation; no new host anchors needed."""
    if str(version).strip().lower() in ("21", "22", "iir21", "iir22",
                                        "vulkan21", "vulkan22"):
        raise ValueError("DIR22 has no fourth version")
    return iir21.instrument(version, text)


def validate_breakdown(version, stats: dict) -> dict:
    version = iir21.normalize_version(version)
    if version not in VERSIONS:
        raise ValueError("DIR22 supports only versions 18, 19 and 20")
    result = iir21.validate_breakdown(version, stats)
    result["no_fourth_version"] = True
    return result


def model_512() -> dict:
    base = iir21.model_512()
    return {
        "schema": "iir22-model-512-v1",
        "tier": dict(COMPARISON_TIER),
        "mode": "exact",
        "versions": list(VERSIONS),
        "no_fourth_version": NO_FOURTH_VERSION,
        "fourth_version": False,
        "same_condition": True,
        "fairness_scope": {
            "fields": list(FAIRNESS_FIELDS),
            "expected": {
                "width": WIDTH,
                "height": HEIGHT,
                "strip_rows": STRIP_ROWS,
                "mode": "exact",
                "flags": 15,
                "active_mask": 7,
                "fused_fma": True,
                "input_format": "IIR10IN1",
                "output_format": "raw_f32_le",
                "output_bytes": 3 * WIDTH * HEIGHT * 4,
            },
            "resident_budget_scope": "iir18 256 MiB allocation cap",
            "streaming_budget_scope": "iir19/iir20 4 MiB actual cap",
            "external_3p_scope": (
                "logical streaming bytes; iir18 external not measured"),
        },
        "iir21_model": base,
        "unpack_origin": UNPACK_ORIGIN,
        "product_path_uses_iir_tile_unpack": PRODUCT_PATH_IIR_UNPACK,
        "new_host_instrumentation_required": (
            NEW_HOST_INSTRUMENTATION_REQUIRED),
        "model_only": True,
        "measured": False,
    }


def _fairness_checks(stats_by_version):
    _require_versions(stats_by_version)
    expected = {
        "width": WIDTH,
        "height": HEIGHT,
        "strip_rows": STRIP_ROWS,
        "mode": "exact",
        "flags": 15,
        "active_mask": 7,
        "fused_fma": True,
        "input_format": "IIR10IN1",
        "output_format": "raw_f32_le",
        "output_bytes": 3 * WIDTH * HEIGHT * 4,
    }
    fields = {}
    for field in FAIRNESS_FIELDS:
        values = {version: stats_by_version[version].get(field)
                  for version in VERSIONS}
        equal = all(values[version] == values["18"]
                    for version in ("19", "20"))
        matches_expected = all(
            values[version] == expected[field] for version in VERSIONS)
        fields[field] = {
            "values": values,
            "equal_across_versions": equal,
            "matches_expected": matches_expected,
        }
        if not equal:
            raise ValueError("fairness mismatch across versions: " + field)
        if not matches_expected:
            raise ValueError("fairness expected value mismatch: " + field)
    return {
        "same_condition": True,
        "all_equal": True,
        "expected": expected,
        "fields": fields,
        "reference_equivalence_api": "iir21.reference_equivalence()",
    }


def _unpack_version_record(version, stats, breakdown):
    unpack_ms = breakdown["host_unpack_ms"]
    unpack_calls = breakdown["host_unpack_calls"]
    unpack_bytes = breakdown["host_unpack_bytes"]
    read_bytes = breakdown["read_transfer_bytes"]
    total_cost = breakdown["total_cost_ms"]
    host_components = breakdown["host_components_ms"]
    if unpack_bytes != read_bytes:
        raise ValueError(
            "host_unpack_bytes does not equal read_transfer_bytes")
    if unpack_ms <= 0 or unpack_calls < 1 or unpack_bytes < 1:
        raise ValueError("invalid unpack decomposition")
    if total_cost <= 0 or host_components <= 0:
        raise ValueError("invalid cost decomposition")
    modes = {
        "18": "single_full_frame_readback_memcpy",
        "19": "per_tile_host_staging_unpack",
        "20": "batched_persistent_map_host_staging_unpack",
    }
    unpack_bytes_mib = unpack_bytes / MIB_BYTES
    return {
        "version": version,
        "host_unpack_ms": unpack_ms,
        "host_unpack_calls": unpack_calls,
        "host_unpack_bytes": unpack_bytes,
        "unpack_bytes_mib": unpack_bytes_mib,
        "read_transfer_bytes": read_bytes,
        "host_pack_ms": breakdown["host_pack_ms"],
        "host_map_ms": breakdown["host_map_ms"],
        "host_unmap_ms": breakdown["host_unmap_ms"],
        "host_components_ms": host_components,
        "submit_to_wait_ms": breakdown["submit_to_wait_ms"],
        "pure_wait_ms": breakdown["pure_wait_ms"],
        "total_cost_ms": total_cost,
        "stream_wall_ms": breakdown["stream_wall_ms"],
        "stream_wall_available": breakdown["stream_wall_available"],
        "unpack_share_of_total_cost": unpack_ms / total_cost,
        "unpack_share_of_host_components": unpack_ms / host_components,
        "unpack_ms_per_mib": unpack_ms / unpack_bytes_mib,
        "unpack_calls_per_mib": unpack_calls / unpack_bytes_mib,
        "unpack_bytes_per_call": unpack_bytes / unpack_calls,
        "unpack_mode": modes[version],
        "unpack_origin": UNPACK_ORIGIN,
        "product_path_uses_iir_tile_unpack": PRODUCT_PATH_IIR_UNPACK,
    }


def unpack_analysis(stats_by_version: dict) -> dict:
    """Decompose host unpack and classify it from static source evidence."""
    _require_versions(stats_by_version)
    validated = {}
    for version in VERSIONS:
        stats = stats_by_version[version]
        if (stats.get("width"), stats.get("height"),
                stats.get("strip_rows")) != (WIDTH, HEIGHT, STRIP_ROWS):
            raise ValueError("unpack_analysis requires 512x512 stats")
        if stats.get("mode") != "exact":
            raise ValueError("unpack_analysis requires exact mode")
        result = validate_breakdown(version, stats)
        validated[version] = result["breakdown"]
    versions = {
        version: _unpack_version_record(
            version, stats_by_version[version], validated[version])
        for version in VERSIONS
    }
    deltas = {}
    for left, right in (("20", "19"), ("20", "18"), ("19", "18")):
        a = versions[left]
        b = versions[right]
        deltas[left + "_vs_" + right] = {
            "host_unpack_ms_delta": (
                a["host_unpack_ms"] - b["host_unpack_ms"]),
            "host_unpack_calls_delta": (
                a["host_unpack_calls"] - b["host_unpack_calls"]),
            "host_unpack_bytes_delta": (
                a["host_unpack_bytes"] - b["host_unpack_bytes"]),
            "unpack_share_of_total_cost_delta": (
                a["unpack_share_of_total_cost"] -
                b["unpack_share_of_total_cost"]),
            "unpack_share_of_host_components_delta": (
                a["unpack_share_of_host_components"] -
                b["unpack_share_of_host_components"]),
            "unpack_ms_per_mib_delta": (
                a["unpack_ms_per_mib"] - b["unpack_ms_per_mib"]),
            "unpack_calls_per_mib_delta": (
                a["unpack_calls_per_mib"] - b["unpack_calls_per_mib"]),
            "read_transfer_bytes_delta": (
                a["read_transfer_bytes"] - b["read_transfer_bytes"]),
            "host_pack_ms_delta": (
                a["host_pack_ms"] - b["host_pack_ms"]),
            "total_cost_ms_delta": (
                a["total_cost_ms"] - b["total_cost_ms"]),
        }
    evidence = source_evidence()
    return {
        "schema": "iir22-unpack-analysis-v1",
        "tier": dict(COMPARISON_TIER),
        "mode": "exact",
        "versions": versions,
        "deltas": deltas,
        "unpack_origin": UNPACK_ORIGIN,
        "product_path_uses_iir_tile_unpack": PRODUCT_PATH_IIR_UNPACK,
        "new_host_instrumentation_required": (
            NEW_HOST_INSTRUMENTATION_REQUIRED),
        "new_instrumentation_note": (
            "iir21 dir21_breakdown already measures host_unpack_ms/calls/"
            "bytes, map/unmap, pack, sync and transfer; no new host anchors "
            "are required"),
        "source_evidence": evidence,
        "conclusion": evidence["conclusion"],
        "static_synthetic_only": True,
    }


def fair_compare_512(stats_by_version: dict) -> dict:
    """Same-condition 512x512 comparison plus unpack decomposition."""
    _require_versions(stats_by_version)
    fairness = _fairness_checks(stats_by_version)
    model_versions = iir21.model_512()["versions"]
    if "copies" in stats_by_version["18"]:
        raise ValueError(
            "iir18 must not contain a copies field; report None with "
            "copies_reported=false and keep model copies separate")
    for version in ("19", "20"):
        if "copies" not in stats_by_version[version]:
            raise ValueError(
                "streaming version %s missing measured copies field" % version)
        if stats_by_version[version]["copies"] != model_versions[version]["copies"]:
            raise ValueError(
                "streaming version %s measured copies mismatch" % version)
    comparison = iir21.compare_512(stats_by_version)
    unpack = unpack_analysis(stats_by_version)
    sync_transfer_total_cost = {}
    for version in VERSIONS:
        b = comparison["measured"][version]
        stats = stats_by_version[version]
        sync_transfer_total_cost[version] = {
            "submissions": b["submissions"],
            "fence_waits": b["fence_waits"],
            "commands": stats["commands"],
            "barriers": stats["barriers"],
            "copies": stats.get("copies"),
            "copies_reported": "copies" in stats,
            "copies_model": model_versions[version]["copies"],
            "write_transfer_bytes": b["write_transfer_bytes"],
            "read_transfer_bytes": b["read_transfer_bytes"],
            "total_transfer_bytes": b["total_transfer_bytes"],
            "host_map_ms": b["host_map_ms"],
            "host_unmap_ms": b["host_unmap_ms"],
            "host_pack_ms": b["host_pack_ms"],
            "host_unpack_ms": b["host_unpack_ms"],
            "host_components_ms": b["host_components_ms"],
            "submit_to_wait_ms": b["submit_to_wait_ms"],
            "pure_wait_ms": b["pure_wait_ms"],
            "total_cost_ms": b["total_cost_ms"],
            "stream_wall_ms": b["stream_wall_ms"],
            "stream_wall_available": b["stream_wall_available"],
            "device_peak_bytes": b["device_peak_bytes"],
            "device_local_peak_bytes": b["device_local_peak_bytes"],
            "external_full_frame_bytes": b["external_full_frame_bytes"],
            "external_full_frame_measured": (
                b["external_full_frame_measured"]),
            "total_device_plus_external_peak_bytes": (
                b["total_device_plus_external_peak_bytes"]),
            "budget_bytes": b["budget_bytes"],
        }
    return {
        "schema": "iir22-fair-512-v1",
        "tier": dict(COMPARISON_TIER),
        "mode": "exact",
        "versions": list(VERSIONS),
        "no_fourth_version": NO_FOURTH_VERSION,
        "fourth_version": False,
        "same_condition": True,
        "fairness": fairness,
        "comparison": comparison,
        "unpack": unpack,
        "sync_transfer_total_cost": sync_transfer_total_cost,
        "unpack_origin": UNPACK_ORIGIN,
        "product_path_uses_iir_tile_unpack": PRODUCT_PATH_IIR_UNPACK,
        "new_host_instrumentation_required": (
            NEW_HOST_INSTRUMENTATION_REQUIRED),
        "static_synthetic_only": True,
    }


def qualification_checks() -> dict:
    checks = iir21.qualification_checks()
    checks["schema"] = "iir22-qualification-v1"
    checks["versions"] = list(VERSIONS)
    checks["no_fourth_version"] = NO_FOURTH_VERSION
    checks["fourth_version"] = False
    checks["unpack_origin"] = UNPACK_ORIGIN
    checks["product_path_uses_iir_tile_unpack"] = PRODUCT_PATH_IIR_UNPACK
    checks["new_host_instrumentation_required"] = (
        NEW_HOST_INSTRUMENTATION_REQUIRED)
    return checks


def reference_equivalence() -> dict:
    ref = iir21.reference_equivalence()
    ref["schema"] = "iir22-reference-v1"
    ref["versions"] = list(VERSIONS)
    ref["no_fourth_version"] = NO_FOURTH_VERSION
    ref["unpack_origin"] = UNPACK_ORIGIN
    return ref


def interface_list() -> dict:
    return {
        "schema": "iir22-interface-v1",
        "module": "iir22",
        "reused_module": "iir21",
        "reused_versions": list(VERSIONS),
        "versions": list(VERSIONS),
        "no_fourth_version": NO_FOURTH_VERSION,
        "fourth_version": False,
        "tiers": [dict(t) for t in TIERS],
        "primary": dict(PRIMARY),
        "comparison_tier": dict(COMPARISON_TIER),
        "modes": list(MODES),
        "instrument_api": (
            "instrument(version, text) delegates to iir21 strict-anchor "
            "instrumentation"),
        "new_host_instrumentation_required": (
            NEW_HOST_INSTRUMENTATION_REQUIRED),
        "unpack_origin": UNPACK_ORIGIN,
        "product_path_uses_iir_tile_unpack": PRODUCT_PATH_IIR_UNPACK,
        "product_path_iir_files": list(PRODUCT_PATH_IIR_FILES),
        "product_path_unrelated_unpack_pack_files": list(
            PRODUCT_PATH_UNRELATED_UNPACK_FILES.keys()),
        "trusted_source_files": list(TRUSTED_PRODUCT_FILES),
        "symbol_search_scope": "named trusted product source files only",
        "symlinks_followed": False,
        "read_errors_ignored": False,
        "trusted_read_checks": [
            "symlink path components rejected",
            "junction path components rejected when platform is_junction is available",
            "resolved paths must remain within the trusted base",
        ],
        "rate_unit": RATE_UNIT,
        "mib_bytes": MIB_BYTES,
        "mb_bytes": MB_BYTES,
        "iir18_copies_policy": (
            "copies field forbidden; None + copies_reported=false; "
            "copies_model=4 reported separately; streaming 19/20 measured "
            "copies 208/46"),
        "fairness_fields": list(FAIRNESS_FIELDS),
        "fairness_scope": {
            "tier": dict(COMPARISON_TIER),
            "mode": "exact",
            "flags": 15,
            "active_mask": 7,
            "fused_fma": True,
            "input_format": "IIR10IN1",
            "output_format": "raw_f32_le",
            "output_bytes": 3 * WIDTH * HEIGHT * 4,
            "resident_budget_scope": "iir18 256 MiB allocation cap",
            "streaming_budget_scope": "iir19/iir20 4 MiB actual cap",
            "external_3p_scope": (
                "logical streaming bytes; iir18 external not measured"),
        },
        "unpack_decomposition_fields": list(
            UNPACK_DECOMPOSITION_FIELDS),
        "sync_transfer_total_cost_fields": list(
            SYNC_TRANSFER_TOTAL_COST_FIELDS),
        "api": [
            "instrument(version, text)",
            "validate_breakdown(version, stats)",
            "model_512()",
            "fair_compare_512(stats_by_version)",
            "unpack_analysis(stats_by_version)",
            "source_evidence()",
            "qualification_checks()",
            "reference_equivalence()",
            "interface_list()",
        ],
        "unpack_conclusion": (
            "Within the named reviewed research hosts iir18/19/20 and the "
            "named product IIR files, for the searched tile staging pack/"
            "unpack symbols, no product IIR tile staging pack/unpack was "
            "found; named product local_grade/RAW unpack_ms/pack_ms are "
            "unrelated paths. This is source-evidence scoped to those files "
            "and symbols, not a broader device or product claim."),
        "hard_protections_preserved": True,
        "qualification_37x341_preserved": True,
        "streaming_4mib_versions": ["19", "20"],
        "fp32_seam_tail_byte_equality": True,
        "normal_counterexamples_separate": True,
        "disconnected_negative_controls_separate": True,
        "sync_transfer_total_cost_included": True,
        "coordinator_gate": "experiment_gate.py double-lock owns all dynamic runs",
        "static_synthetic_only": True,
        "dynamic_execution": False,
        "network": False,
        "device": False,
        "model_only": True,
        "measured": False,
    }
