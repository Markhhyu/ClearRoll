"""Generate a host-test copy only. The original pipeline stays untouched."""

import hashlib
from pathlib import Path

PIN = "cbd96c5d488c086e2ccbebf89cd6d4d2b5c260c217436dd61d5298fe9a200f00"


def derive(engine):
    src = (Path(engine) / "src/pipeline/pipeline.cpp").read_bytes()
    if hashlib.sha256(src).hexdigest() != PIN:
        raise ValueError("review the new pipeline before observation")
    code = src.decode("utf-8")

    def append(anchor, body, before=False):
        nonlocal code
        if code.count(anchor) != 1:
            raise ValueError("ambiguous hook: " + anchor)
        code = code.replace(anchor, body + "\n" + anchor if before else anchor + "\n" + body)

    append('#include "windows_unported.hpp"', '#include "scan_points.hpp"')
    append(
        "        if (!baked_.xyz_to_rgb) return false;",
        "        scan_b2::bind(baked_.xyz_to_rgb.get(),row,scan_name,view_name,params_.io.output_color_space);",
    )

    def record(stage, extra="0"):
        return (
            "    if (!scan_b2::sample(gpu_,cur,baked_.xyz_to_rgb.get(),"
            + str(stage)
            + ","
            + extra
            + ",error)) return false;"
        )

    spectral = "    SPK_NODE(advance_if_ok(node_scan_spectral(cur, next, error), cur, next));"
    append(
        spectral,
        record(
            0,
            "(minilab_active_?1u:0u)|(dodge_burn_active_?2u:0u)|(negative_hue_active_?4u:0u)|(saunderson_wanted()?8u:0u)|(params_.io.scan_film?16u:0u)|(di_active_?32u:0u)",
        ),
        True,
    )
    append(spectral, record(1))
    correction = "    SPK_NODE(advance_if_ok(node_bw_correction(cur, next, error), cur, next));"
    append(correction, record(2), True)
    append(correction, record(3))
    end = "        SPK_NODE(advance_if_ok(node_saunderson(cur, next, error), cur, next));\n    }"
    append(end, record(4))
    configured = "    const bool configured_output = in.print_output == PrintOutput::Configured;"
    append(
        configured,
        record(
            5,
            '(configured_output?1u:0u)|((configured_output && params_.io.output_gamut_compress.algorithm!="off")?2u:0u)',
        ),
    )
    end = "            SPK_NODE(advance_if_ok(node_gamut_compress(cur, next, error), cur, next));\n        }\n    }"
    append(end, record(6))
    append("    SPK_NODE(advance_if_ok(node_scanner_backend(cur, next, error), cur, next));", record(7))
    return code.encode("utf-8")


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 3:
        raise ValueError("expected engine directory, empty output directory")
    folder = Path(sys.argv[2])
    for name, b in (
        ("pipeline.cpp", derive(sys.argv[1])),
        ("scan_points.hpp", Path(__file__).with_name("scan_points.hpp").read_bytes()),
    ):
        with (folder / name).open("xb") as f:
            f.write(b)
