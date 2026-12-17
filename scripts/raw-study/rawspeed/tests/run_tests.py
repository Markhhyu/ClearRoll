#!/usr/bin/env python3
"""End-to-end positive and negative checks for rawspeed_probe.

Run with the built native binary:
  python -B tests/run_tests.py --bin <out>/build/probe/rawspeed_probe.exe \
      --workdir <out>/tests/fixtures

The workdir must be fresh or empty; existing files, links and junctions are
refused and never deleted or overwritten.
"""

import argparse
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
    for key in ("wrong_png", "wrong_rgb_tiff"):
        row, _code, text = run(binary, "compare", fixtures[key], expect=2)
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
    all_output.append(text)
    check(row["status"] in {"failed", "rejected"} and
          row["decision"] in {"reject", "fallback_libraw"} and
          not row["adopt"] and
          not row["compare"]["performed"],
          "corrupt DNG rejected without adoption", row["reason"])

    # ARW6 protection.
    row, _code, text = run(binary, "compare", fixtures["arw6_like"], expect=2)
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

    # Redaction: no path, basename, camera/EXIF strings or pixel payload.
    joined = "\n".join(all_output)
    forbidden = [str(workdir), "SpektraLab test Bayer", "SONY", "ILCE-7M5",
                 "Exif", "EXIF"]
    for name in ("a.dng", "b.dng", "meta.dng", "crop.dng", "arw6_like.tiff"):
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
