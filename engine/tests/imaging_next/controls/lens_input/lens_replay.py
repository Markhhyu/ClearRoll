"""Offline replay after a supervised capture of synthetic test data only."""

import argparse
import json
from pathlib import Path

if __package__:
    from . import lens_extent, lens_input, lens_line, lens_profiles, lens_report
else:
    import lens_extent
    import lens_input
    import lens_line
    import lens_profiles
    import lens_report


def combined(cpu, gpu, device, coordinates, sizes, profiles):
    c, err_cpu = lens_input.bound(cpu[0], "cpu", cpu[1])
    g, err_gpu = lens_input.bound(gpu[0], "gpu", gpu[1], device)
    frame = lens_report.compare(c, g)
    original = lens_report.report(c)
    shader = lens_report.report(g)
    detail = lens_line.diagnose(coordinates.read_bytes(), c["clipped"][36:], c["scale"][36])
    sizes_out = lens_extent.evaluate(sizes.read_bytes())
    pt = lens_profiles.evaluate(profiles.read_bytes())
    strata = {
        str(i): lens_extent.differences(c["rgb"][i - 1], c["rgb"][i], g["rgb"][i]) for i in (1, 13, 25)
    }
    return {
        "cpu": original,
        "gpu": shader,
        "cpu_reference": err_cpu,
        "gpu_reference": err_gpu,
        "pairs": frame,
        "strata": strata,
        "joint": detail,
        "extents": sizes_out,
        "profiles": pt,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cpu", "gpu", "coordinates", "sizes", "profiles", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("cpu-token", "gpu-token", "device"):
        parser.add_argument("--" + name, required=True)
    opts = parser.parse_args()
    lens_input.require(
        opts.cpu_token != opts.gpu_token and opts.cpu.resolve() != opts.gpu.resolve(), "separation"
    )
    result = combined(
        (opts.cpu, opts.cpu_token),
        (opts.gpu, opts.gpu_token),
        opts.device,
        opts.coordinates,
        opts.sizes,
        opts.profiles,
    )
    encoded = json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False)
    with opts.out.open("x", encoding="utf8") as dest:
        dest.write(encoded + "\n")
    for backend in ("cpu", "gpu"):
        print(backend, json.dumps(result[backend]["summary"], allow_nan=False))
    print("max CPU to GPU", max(row["peak"] for row in result["pairs"]))
    return int(not (result["cpu"]["summary"]["accepted"] and result["gpu"]["summary"]["accepted"]))


if __name__ == "__main__":
    raise SystemExit(main())
