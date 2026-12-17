#!/usr/bin/env python3
"""End-to-end positive and negative checks for rawspeed_probe.

Run with the built native binary:
  python -B tests/run_tests.py --bin <out>/build/probe/rawspeed_probe.exe \
      --workdir <out>/tests/fixtures

The workdir must be fresh or empty; existing files, links and junctions are
refused and never deleted or overwritten.
"""

import argparse
import copy
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import make_fixtures  # noqa: E402
import probe  # noqa: E402

FAILURES = []


def check(cond, label, detail=""):
    print(("ok   " if cond else "FAIL ") + label +
          (f"  ({detail})" if detail else ""), flush=True)
    if not cond:
        FAILURES.append(label)
    return cond


def run(binary, arm, path=None, expect=None, cameras=None):
    row, code, out, err = probe.run_probe(binary, arm, path, cameras=cameras)
    check(True, f"{arm}:{path.name if path else 'selftest'}: schema valid")
    if expect is not None:
        check(code == expect, f"{arm}:{path.name if path else 'selftest'}: exit code",
              f"got {code}, expected {expect}")
    return row, code, out + err


def expect_valid(row, label, arm=None):
    try:
        probe.validate(row, arm)
        ok, detail = True, ""
    except ValueError as exc:
        ok, detail = False, str(exc)
    check(ok, label, detail if not ok else "")


def expect_invalid(row, label, arm=None):
    try:
        probe.validate(row, arm)
        ok, detail = True, "validator accepted invalid row"
    except ValueError as exc:
        ok, detail = False, str(exc)
    check(not ok, label, detail if ok else "")


def bad(base_row, label, mutate, arm=None):
    row = copy.deepcopy(base_row)
    mutate(row)
    expect_invalid(row, label, arm)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bin", required=True, type=Path)
    ap.add_argument("--workdir", required=True, type=Path)
    ap.add_argument("--cameras", type=Path)
    args = ap.parse_args()
    binary = str(args.bin.resolve())
    workdir = args.workdir
    try:
        fixtures = make_fixtures.make_all(workdir)
    except (FileExistsError, ValueError, OSError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    all_output = []

    row, code, text = run(binary, "selftest", None, expect=0)
    all_output.append(text)
    check(row["status"] == "self-test-pass", "selftest passes")
    selftest_row = row

    # Usage errors still emit one JSON line and exit 1.
    proc = subprocess.run([binary, "compare"], capture_output=True, text=True)
    check(proc.returncode == 1, "missing file exits 1")
    lines = proc.stdout.splitlines()
    check(len(lines) == 1, "missing file emits one JSON line")
    usage_row = json.loads(lines[0])
    probe.validate(usage_row)
    check(usage_row["status"] == "error" and usage_row["reason"] == "usage",
          "usage error contract")
    all_output.append(proc.stdout + proc.stderr)

    # Baseline DNG pair from reopen_smoke.py's generator.
    for key in ("base_a", "base_b"):
        row, code, text = run(binary, "compare", fixtures[key], expect=0)
        all_output.append(text)
        check(row["status"] == "match" and row["decision"] == "adopt_rawspeed" and
              row["adopt"] and not row["fallback"],
              f"{key}: adopts RawSpeed")
        check((row["width"], row["height"], row["pixels"]) == (1200, 192, 230400),
              f"{key}: dimensions", f'{row["width"]}x{row["height"]}')
        check(row["orientation"] == 1 and row["flip"] == 0,
              f"{key}: orientation/flip")
        c = row["compare"]
        check(c["performed"] and c["pixels_equal"] and
              c["pixels_compared"] == 230400 and c["pixel_mismatches"] == 0 and
              c["max_abs_diff"] == 0 and c["metadata_match"] and
              not c["blockers"],
              f"{key}: pixel+metadata equality",
              f'mismatches={c["pixel_mismatches"]} blockers={c["blockers"]}')
        check(c["rawspeed_sha256"] == c["libraw_sha256"] and
              len(c["rawspeed_sha256"]) == 64,
              f"{key}: effective Bayer digest")
        check(row["rawspeed"]["ok"] and not row["rawspeed"]["skipped"] and
              row["libraw"]["ok"] and not row["libraw"]["skipped"],
              f"{key}: both arms ran")
        check(row["guard"]["kind"] == "dng_bayer" and row["guard"]["is_dng"],
              f"{key}: guard classification")
        sub = row["metadata"]
        check("cfa=RGGB" in sub and "black=0,0,0,0" in sub and
              "white=65535" in sub and
              f'bayer_sha256={c["rawspeed_sha256"]}' in sub,
              f"{key}: metadata summary", sub)
        if key == "base_a":
            compare_sha = c["rawspeed_sha256"]
            compare_row = row

    # Independent single arms (separate processes, one file each).
    rs_row, _code, text = run(binary, "rawspeed", fixtures["base_a"], expect=0)
    all_output.append(text)
    check(rs_row["status"] == "ok" and rs_row["decision"] == "none" and
          rs_row["rawspeed"]["ok"] and not rs_row["rawspeed"]["skipped"] and
          rs_row["libraw"]["skipped"] and not rs_row["compare"]["performed"],
          "rawspeed arm independent")
    check(rs_row["rawspeed"]["table_ms"] > 0,
          "rawspeed loads cameras.xml table",
          f'{rs_row["rawspeed"]["table_ms"]} ms')
    check(compare_sha in rs_row["metadata"],
          "rawspeed arm digest matches compare")
    lr_row, _code, text = run(binary, "libraw", fixtures["base_a"], expect=0)
    all_output.append(text)
    check(lr_row["status"] == "ok" and lr_row["decision"] == "none" and
          lr_row["libraw"]["ok"] and not lr_row["libraw"]["skipped"] and
          lr_row["rawspeed"]["skipped"] and not lr_row["compare"]["performed"],
          "libraw arm independent")
    check(compare_sha in lr_row["metadata"],
          "libraw arm digest matches compare")
    for label, arm_row in (("rawspeed", rs_row), ("libraw", lr_row)):
        t = arm_row[label]
        s = sum(t[k] for k in ("read_ms", "table_ms", "parse_ms", "unpack_ms",
                               "adapt_ms"))
        check(t["total_ms"] + 0.01 >= s and t["total_ms"] > 0,
              f"{label}: total includes read/table/parse/unpack/adapt",
              f'total={t["total_ms"]} sum={s:.3f}')

    # Determinism across fresh processes (ignoring timings).
    row2, _code, text = run(binary, "compare", fixtures["base_a"], expect=0)
    all_output.append(text)
    check(row2["compare"]["rawspeed_sha256"] ==
          compare_row["compare"]["rawspeed_sha256"] and
          row2["status"] == compare_row["status"] and
          row2["metadata"] == compare_row["metadata"],
          "fresh-process determinism")

    # Orientation 6 from the tracked writer.
    row, _code, text = run(binary, "compare", fixtures["orientation6"], expect=0)
    all_output.append(text)
    check(row["status"] == "match" and row["orientation"] == 6 and
          row["flip"] == 6 and (row["width"], row["height"]) == (128, 96) and
          (row["oriented_width"], row["oriented_height"]) == (96, 128),
          "orientation 6 preserved",
          f'orient={row["orientation"]} flip={row["flip"]} '
          f'out={row["oriented_width"]}x{row["oriented_height"]}')

    # Metadata preservation: black/white/WB/CFA/orientation.
    row, _code, text = run(binary, "compare", fixtures["meta"], expect=0)
    all_output.append(text)
    sub = row["metadata"]
    check(row["status"] == "match" and "cfa=BGGR" in sub and
          "black=512,512,512,512" in sub and "white=4000" in sub and
          "wb=2.0000,1.0000,4.0000" in sub and
          "orient=6 flip=6" in sub,
          "black/white/WB/CFA/orientation preserved", sub)

    # ActiveArea + odd DefaultCropOrigin (crop and CFA shift).
    row, _code, text = run(binary, "compare", fixtures["crop"], expect=0)
    all_output.append(text)
    check(row["status"] == "match" and row["width"] == 100 and
          row["height"] == 72 and "crop=5,7" in row["metadata"],
          "ActiveArea/DefaultCrop origin preserved",
          row["metadata"])

    # 2x2 BlackLevel pattern.
    row, _code, text = run(binary, "compare", fixtures["black2x2"], expect=0)
    all_output.append(text)
    check(row["status"] == "match" and
          "black=100,200,300,400" in row["metadata"],
          "2x2 black pattern preserved", row["metadata"])

    # 2x2 black pattern with odd crop origin must not be adopted.
    row, _code, text = run(binary, "compare", fixtures["black2x2_odd"],
                          expect=0)
    odd_row = row
    all_output.append(text)
    check(row["status"] == "fallback" and
          row["decision"] == "fallback_libraw" and row["fallback"] and
          not row["adopt"] and
          ("rawspeed_black_pattern_unaligned" in
           row["compare"]["unconfirmed"] or
           row["compare"]["metadata_mismatches"]),
          "odd crop + 2x2 black pattern explicitly falls back",
          f'reason={row["reason"]} blockers={row["compare"]["blockers"]}')

    # Dual-illuminant calibration: pixels match but adoption must fall back.
    row, _code, text = run(binary, "compare", fixtures["dual"], expect=0)
    dual_row = row
    all_output.append(text)
    check(row["status"] == "fallback" and
          row["decision"] == "fallback_libraw" and row["fallback"] and
          not row["adopt"] and
          row["reason"] == "dng_dual_illuminant_unconfirmed" and
          row["compare"]["performed"] and row["compare"]["pixels_equal"] and
          "dng_dual_illuminant_unconfirmed" in row["compare"]["unconfirmed"],
          "dual-illuminant explicit LibRaw fallback")

    # Unsupported DNG feature: lossy JPEG is rejected before either library
    # runs (RawSpeed is built with WITH_JPEG=OFF; guard rejects it).
    row, code, text = run(binary, "compare", fixtures["unsupported_lossy"],
                          expect=2)
    hard_row = row
    all_output.append(text)
    check(row["status"] == "rejected" and
          row["decision"] == "reject" and not row["fallback"] and
          not row["adopt"] and
          row["reason"] == "dng_lossy_jpeg_unsupported" and
          not row["compare"]["performed"] and
          row["rawspeed"]["skipped"] and row["libraw"]["skipped"] and
          "dng_lossy_jpeg_unsupported" in row["guard"]["codes"],
          "unsupported lossy DNG rejected without library calls",
          row["reason"])
    row, code, text = run(binary, "compare", fixtures["unsupported_cfa"],
                          expect=2)
    all_output.append(text)
    check(row["status"] == "rejected" and row["decision"] == "reject" and
          not row["adopt"] and row["reason"] == "non_bayer_cfa" and
          row["rawspeed"]["skipped"] and row["libraw"]["skipped"] and
          "non_bayer_cfa" in row["guard"]["codes"],
          "unsupported CFA layout rejected", row["reason"])

    # Wrong images.
    wrong_rows = {}
    for key in ("wrong_png", "wrong_rgb_tiff"):
        row, _code, text = run(binary, "compare", fixtures[key], expect=2)
        wrong_rows[key] = row
        all_output.append(text)
        check(row["status"] == "rejected" and row["decision"] == "reject" and
              row["guard"]["wrong_image"] and
              row["rawspeed"]["skipped"] and row["libraw"]["skipped"],
              f"{key} rejected without library calls", row["reason"])
        rs, _code2, text2 = run(binary, "rawspeed", fixtures[key], expect=2)
        all_output.append(text2)
        check(rs["status"] == "rejected" and rs["decision"] == "reject",
              f"{key} rawspeed arm rejects")

    # Corrupt DNG: both arms fail cleanly.
    row, _code, text = run(binary, "compare", fixtures["corrupt"], expect=2)
    corrupt_row = row
    all_output.append(text)
    check(row["status"] in {"failed", "rejected"} and
          row["decision"] in {"reject", "fallback_libraw"} and
          not row["adopt"] and
          not row["compare"]["performed"],
          "corrupt DNG rejected without adoption", row["reason"])

    # ARW6 protection.
    row, _code, text = run(binary, "compare", fixtures["arw6_like"], expect=2)
    arw6_row = row
    all_output.append(text)
    check(row["status"] == "rejected" and
          row["decision"] == "fallback_libraw" and row["fallback"] and
          not row["adopt"] and row["reason"] == "arw6_unsupported" and
          row["guard"]["arw6"] and row["rawspeed"]["skipped"] and
          not row["rawspeed"]["ok"] and not row["libraw"]["skipped"],
          "ARW6 guard skips RawSpeed and keeps LibRaw")
    row, _code, text = run(binary, "rawspeed", fixtures["arw6_like"], expect=2)
    all_output.append(text)
    check(row["guard"]["arw6"] and row["rawspeed"]["skipped"] and
          row["libraw"]["skipped"] and
          row["decision"] == "fallback_libraw",
          "ARW6 rawspeed arm protected")

    # --- Validation semantics aligned with real C++ states + counterexamples ---
    wrong_row = wrong_rows["wrong_png"]
    missing_cam = workdir / "no-such-cameras.xml"
    row, _code, text = run(binary, "compare", fixtures["base_a"], expect=0,
                           cameras=missing_cam)
    all_output.append(text)
    check(row["status"] == "fallback" and
          row["decision"] == "fallback_libraw" and row["fallback"] and
          row["reason"] == "camera_table_unavailable" and
          not row["compare"]["performed"] and
          not row["rawspeed"]["ok"] and not row["rawspeed"]["skipped"] and
          row["libraw"]["ok"],
          "missing camera table falls back with arm-error evidence",
          row["reason"])
    expect_valid(row, "validate accepts camera_table_unavailable fallback")
    bad(row, "reject uncompared fallback without evidence",
        lambda m: m.update(reason="made_up_reason"))
    bad(row, "reject uncompared fallback with cleared arm error",
        lambda m: m["rawspeed"].update(error=""))
    bad(row, "reject uncompared fallback with invented blockers",
        lambda m: m["compare"].update(blockers=["pixel_mismatch"]))
    bad(row, "reject uncompared fallback without LibRaw success",
        lambda m: m["libraw"].update(ok=False, error="libraw_unpack_failed"))
    bad(row, "reject uncompared fallback claiming adoption",
        lambda m: m.update(decision="adopt_rawspeed", adopt=True,
                           fallback=False))

    row, _code, text = run(binary, "libraw", fixtures["non_dng"], expect=0)
    all_output.append(text)
    check(row["status"] == "fallback" and
          row["decision"] == "fallback_libraw" and
          row["reason"] == "non_dng_unconfirmed" and row["libraw"]["ok"] and
          row["rawspeed"]["skipped"] and
          not row["compare"]["performed"],
          "non-DNG libraw arm is explicit fallback")
    expect_valid(row, "validate accepts non-DNG libraw fallback")
    bad(row, "reject non-DNG libraw fallback with RawSpeed run",
        lambda m: m["rawspeed"].update(skipped=False,
                                       error="rawspeed_no_decoder"))
    bad(row, "reject non-DNG libraw fallback with fake reason",
        lambda m: m.update(reason="other"))
    bad(row, "reject non-DNG libraw fallback promoted to match",
        lambda m: m.update(status="match", decision="adopt_rawspeed",
                           adopt=True, fallback=False, reason=""))
    row_cmp, _code, text = run(binary, "compare", fixtures["non_dng"], expect=0)
    all_output.append(text)
    check(row_cmp["status"] == "fallback" and
          row_cmp["decision"] == "fallback_libraw" and
          row_cmp["reason"] == "non_dng_unconfirmed" and
          not row_cmp["compare"]["performed"],
          "non-DNG compare is explicit fallback")
    expect_valid(row_cmp, "validate accepts non-DNG compare fallback")
    bad(row_cmp, "reject non-DNG compare fallback with RawSpeed skipped",
        lambda m: m["rawspeed"].update(
            skipped=True, ok=False, error="", read_ms=0, table_ms=0,
            parse_ms=0, unpack_ms=0, adapt_ms=0, total_ms=0))
    bad(row_cmp, "reject non-DNG compare fallback claiming match",
        lambda m: m.update(status="match", decision="adopt_rawspeed",
                           adopt=True, fallback=False, reason=""))
    row_rs, _code, text = run(binary, "rawspeed", fixtures["non_dng"], expect=2)
    all_output.append(text)
    check(row_rs["status"] == "rejected" and
          row_rs["decision"] == "reject" and
          row_rs["reason"] == "non_dng_unconfirmed" and
          row_rs["libraw"]["skipped"] and not row_rs["libraw"]["ok"],
          "non-DNG rawspeed arm is rejected with guard evidence")
    expect_valid(row_rs, "validate accepts non-DNG rawspeed rejection")
    bad(row_rs, "reject non-DNG rawspeed rejection promoted to ok",
        lambda m: m.update(status="ok", decision="none", reason=""))
    bad(row_rs, "reject non-DNG rawspeed rejection with fake reason",
        lambda m: m.update(reason="fake_reason"))
    bad(row_rs, "reject non-DNG rawspeed rejection with LibRaw unskipped",
        lambda m: m["libraw"].update(skipped=False,
                                     error="libraw_open_unsupported"))

    row, _code, text = run(binary, "compare", fixtures["empty"], expect=2)
    all_output.append(text)
    check(row["status"] == "rejected" and row["decision"] == "reject" and
          row["reason"] == "empty_file" and row["guard"]["wrong_image"] and
          row["rawspeed"]["skipped"] and row["libraw"]["skipped"],
          "empty file rejected without library calls")
    expect_valid(row, "validate accepts empty-file rejection")
    bad(row, "reject empty-file wrong image as fallback",
        lambda m: m.update(status="fallback", decision="fallback_libraw",
                           fallback=True))
    bad(row, "reject empty-file wrong image promoted to match",
        lambda m: m.update(status="match", decision="adopt_rawspeed",
                           adopt=True, reason=""))
    bad(row, "reject wrong image without guard.wrong_image evidence",
        lambda m: m["guard"].update(wrong_image=False))
    bad(wrong_row, "reject wrong PNG as fallback",
        lambda m: m.update(status="fallback", decision="fallback_libraw",
                           fallback=True))
    bad(wrong_row, "reject wrong PNG promoted to match",
        lambda m: m.update(status="match", decision="adopt_rawspeed",
                           adopt=True, reason=""))

    expect_valid(arw6_row, "validate accepts ARW6 rejection")
    bad(arw6_row, "reject ARW6 promoted to match",
        lambda m: m.update(status="match", decision="adopt_rawspeed",
                           adopt=True, fallback=False, reason=""))
    bad(arw6_row, "reject ARW6 adopt decision",
        lambda m: m.update(decision="adopt_rawspeed", adopt=True,
                           fallback=False))
    bad(arw6_row, "reject ARW6 without guard.arw6 flag",
        lambda m: m["guard"].update(arw6=False, kind="tiff_bayer", codes=[]))
    bad(arw6_row, "reject ARW6 with RawSpeed marked ok",
        lambda m: m["rawspeed"].update(skipped=False, ok=True, error=""))

    expect_valid(hard_row, "validate accepts hard-unsupported rejection")
    bad(hard_row, "reject hard unsupported promoted to match",
        lambda m: m.update(status="match", decision="adopt_rawspeed",
                           adopt=True, fallback=False, reason=""))
    bad(hard_row, "reject hard unsupported with libraries run",
        lambda m: m["rawspeed"].update(skipped=False,
                                       error="rawspeed_decode_failed"))
    bad(hard_row, "reject hard unsupported with unrelated reason",
        lambda m: m.update(reason="not_bayer_raw"))

    expect_valid(corrupt_row, "validate accepts corrupt DNG both-arms failure")
    bad(corrupt_row, "reject failed row with empty reason",
        lambda m: m.update(reason=""))
    bad(corrupt_row, "reject failed row with invented performed compare",
        lambda m: m["compare"].update(performed=True))
    bad(corrupt_row, "reject failed row with successful arm",
        lambda m: m["rawspeed"].update(ok=True, error=""))

    match_row = compare_row
    expect_valid(match_row, "validate accepts real match row")
    expect_invalid(match_row, "reject arm mismatch on match row",
                   arm="rawspeed")
    bad(match_row, "reject match with pixels_compared=0",
        lambda m: m["compare"].update(pixels_compared=0))
    bad(match_row, "reject match with all-zero rawspeed_sha256",
        lambda m: m["compare"].update(rawspeed_sha256="0" * 64))
    bad(match_row, "reject match with all-zero digests",
        lambda m: m["compare"].update(rawspeed_sha256="0" * 64,
                                      libraw_sha256="0" * 64))
    bad(match_row, "reject match with unconfirmed nonempty",
        lambda m: m["compare"].update(
            unconfirmed=["dng_dual_illuminant_unconfirmed"]))
    bad(match_row, "reject match with unconfirmed plus blockers",
        lambda m: m["compare"].update(
            unconfirmed=["dng_dual_illuminant_unconfirmed"],
            blockers=["dng_dual_illuminant_unconfirmed"]))
    bad(match_row, "reject match with unequal digests",
        lambda m: m["compare"].update(rawspeed_sha256="f" * 64))
    bad(match_row, "reject match with forged digest not in metadata",
        lambda m: m["compare"].update(rawspeed_sha256="a" * 64,
                                      libraw_sha256="a" * 64))
    bad(match_row, "reject match with partial pixels_compared",
        lambda m: m["compare"].update(pixels_compared=m["pixels"] - 1))
    bad(match_row, "reject match with metadata_match false",
        lambda m: m["compare"].update(metadata_match=False))
    bad(match_row, "reject match with pixels_equal false",
        lambda m: m["compare"].update(pixels_equal=False))
    bad(match_row, "reject match with blockers nonempty",
        lambda m: m["compare"].update(blockers=["x"]))
    bad(match_row, "reject match with nonempty reason",
        lambda m: m.update(reason="x"))
    bad(match_row, "reject match with wrong arm",
        lambda m: m.update(arm="rawspeed"))
    bad(match_row, "reject match with adopt false",
        lambda m: m.update(adopt=False))
    bad(match_row, "reject match with guard.arw6",
        lambda m: m["guard"].update(
            arw6=True, kind="arw6", codes=["arw6_unsupported"],
            is_dng=False, is_tiff=True))
    bad(match_row, "reject match with guard.wrong_image",
        lambda m: m["guard"].update(
            wrong_image=True, kind="not_raw", is_dng=False))
    bad(match_row, "reject match with hard guard code",
        lambda m: m["guard"].update(codes=["non_bayer_cfa"]))
    bad(match_row, "reject match with soft guard code",
        lambda m: m["guard"].update(
            codes=["dng_dual_illuminant_unconfirmed"]))
    bad(match_row, "reject match with inconsistent oriented dims",
        lambda m: m.update(oriented_width=192, oriented_height=1200))
    bad(match_row, "reject match with metadata digest tamper",
        lambda m: m.update(metadata=m["metadata"].replace(
            m["compare"]["rawspeed_sha256"], "b" * 64)))

    dimrow = copy.deepcopy(match_row)
    dimrow.update(status="fallback", decision="fallback_libraw",
                  fallback=True, adopt=False, reason="pixel_mismatch")
    dimrow["compare"].update(
        performed=True, pixels_equal=False, pixels_compared=0,
        pixel_mismatches=0, max_abs_diff=0, first_mismatch="",
        metadata_match=False,
        metadata_mismatches=["raw_dimensions", "crop", "dimensions"],
        unconfirmed=[],
        blockers=["pixel_mismatch", "raw_dimensions", "crop", "dimensions"])
    expect_valid(dimrow, "validate accepts dimension-mismatch non-pixel fallback")
    bad(dimrow, "reject zero-pixel compare marked pixels_equal",
        lambda m: m["compare"].update(pixels_equal=True))
    bad(dimrow, "reject dimension fallback missing pixel_mismatch blocker",
        lambda m: m["compare"].update(
            blockers=["raw_dimensions", "crop", "dimensions"]))
    bad(dimrow, "reject dimension fallback reason not first blocker",
        lambda m: m.update(reason="dimensions"))
    bad(dimrow, "reject zero-pixel compare with mismatch count",
        lambda m: m["compare"].update(
            pixel_mismatches=1, max_abs_diff=1, first_mismatch="0,0"))
    bad(dimrow, "reject performed compare metadata_match inconsistent",
        lambda m: m["compare"].update(metadata_match=True))
    bad(dimrow, "reject nonzero pixels unequal with zero mismatches",
        lambda m: m["compare"].update(
            pixels_compared=m["pixels"], pixels_equal=False,
            pixel_mismatches=0))

    refrow = copy.deepcopy(match_row)
    refrow.update(status="rejected", decision="fallback_libraw",
                  fallback=True, adopt=False, reason="libraw_reference_failed")
    refrow["libraw"].update(ok=False, error="libraw_unpack_failed")
    refrow["compare"].update(
        performed=False, pixels_equal=False, pixels_compared=0,
        pixel_mismatches=0, max_abs_diff=0, first_mismatch="",
        metadata_match=False, metadata_mismatches=[], unconfirmed=[],
        blockers=[], libraw_sha256="")
    expect_valid(refrow, "validate accepts libraw_reference_failed rejection")
    bad(refrow, "reject libraw_reference_failed with LibRaw ok",
        lambda m: m["libraw"].update(ok=True, error=""))
    bad(refrow, "reject libraw_reference_failed with RawSpeed failed",
        lambda m: m["rawspeed"].update(ok=False,
                                       error="rawspeed_decode_failed"))
    bad(refrow, "reject libraw_reference_failed changed to reject",
        lambda m: m.update(decision="reject", fallback=False))
    bad(refrow, "reject libraw_reference_failed with zero dimensions",
        lambda m: m.update(width=0, height=0, pixels=0, oriented_width=0,
                           oriented_height=0, orientation=0, flip=-1,
                           metadata=""))

    io_row, io_code, io_out, io_err = probe.run_probe(
        binary, "compare", workdir / "no-such-input.dng")
    all_output.append(io_out + io_err)
    check(io_code == 1 and io_row["status"] == "error" and
          io_row["decision"] == "reject" and io_row["reason"] == "io_error" and
          io_row["guard"]["kind"] == "not_raw" and
          not io_row["guard"]["wrong_image"],
          "missing input returns io_error rejection")
    expect_valid(io_row, "validate accepts io_error rejection")
    expect_valid(usage_row, "validate accepts usage error")

    def clear_dual_unconfirmed(m):
        m["compare"].update(unconfirmed=[], blockers=[])
        m["compare"].update(metadata_match=True)

    bad(usage_row, "reject usage error with reject decision",
        lambda m: m.update(decision="reject"))
    bad(usage_row, "reject usage error with not_raw guard",
        lambda m: m["guard"].update(kind="not_raw"))
    bad(io_row, "reject io_error with none decision",
        lambda m: m.update(decision="none"))
    bad(io_row, "reject io_error with unknown guard",
        lambda m: m["guard"].update(kind="unknown"))
    bad(io_row, "reject io_error with wrong_image flag",
        lambda m: m["guard"].update(wrong_image=True, kind="empty_file"))

    expect_valid(selftest_row, "validate accepts selftest row")
    bad(selftest_row, "reject selftest promoted to match",
        lambda m: m.update(status="match", decision="adopt_rawspeed",
                           adopt=True, reason=""))
    expect_valid(dual_row, "validate accepts dual-illuminant fallback")
    bad(dual_row, "reject fallback with missing blockers",
        lambda m: m["compare"].update(blockers=[]))
    bad(dual_row, "reject fallback with reason not first blocker",
        lambda m: m.update(reason="made_up"))
    bad(dual_row, "reject fallback without unconfirmed evidence",
        clear_dual_unconfirmed)
    expect_valid(odd_row, "validate accepts odd-black-pattern fallback")

    # Redaction: no path, basename, camera/EXIF strings or pixel payload.
    joined = "\n".join(all_output)
    forbidden = [str(workdir), "SpektraLab", "test Bayer", "SONY",
                 "ILCE-7M5", "Exif", "EXIF"]
    for name in ("a.dng", "b.dng", "meta.dng", "crop.dng", "arw6_like.tiff",
                 "non_dng.tiff", "empty.bin"):
        forbidden.append(name)
    leaked = [token for token in forbidden if token in joined]
    check(not leaked, "output redaction", f"leaked={leaked}")
    check(all(len(line.encode()) < 4096 for text in all_output
              for line in text.splitlines()),
          "no pixel payload or large blob in output")

    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 2
    print("PASS synthetic rawspeed probe suite")
    return 0


if __name__ == "__main__":
    sys.exit(main())
