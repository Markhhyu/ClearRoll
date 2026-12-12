#!/usr/bin/env python3
"""Exercise process-version dispatch on an oriented Bayer RAW with the real Vulkan host."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from host_proof import good, tiff_pixels
from host_smoke import Host, write_dng_without_preview


def exercise(host, photo, baseline, directory, check_wb):
    params = {
        "auto_exposure": False, "grain_active": False, "glare_active": False,
        "halation_active": False, "preview_long_edge": 1920,
    }
    decode = {"raw_mode": "headroom"}
    frozen = {"process_version": 1, "params": params, "decode": decode, "no_film": True}
    opened, _ = good(host, "open", {"path": str(photo), **frozen})
    sid = {"session": opened["session"]}
    view = {**sid, **frozen, "tier": "live", "long_edge": 1024, "format": "rgba16",
            "geometry": {"quarterTurns": 1, "flipV": True}, "generation": 1}

    def decoded(identity):
        result, payload = good(host, "render_source", {**identity, "long_edge": 1400})
        image = result["image"]
        assert len(payload) == image["width"] * image["height"] * 4
        return image, payload

    original = decoded(sid)
    first, pv1 = good(host, "render_view", view)
    digest = {
        "source": hashlib.sha256(original[1]).hexdigest(),
        "view": hashlib.sha256(pv1).hexdigest(),
    }
    if baseline:
        return digest

    _, pv2 = good(host, "render_view", {**view, "process_version": 2})
    rcd = decoded(sid)
    assert rcd[0] == original[0], "RCD changed decoded dimensions/orientation"
    assert rcd[1] != original[1] and pv2 != pv1, "PV2 never installed the RCD source"

    proof = {**view, "proof_long_edge": 384, "process_version": 1,
             "color_space": "sRGB", "format": "tiff16", "long_edge": 384}
    live_header, live_proof = good(host, "render_proof", {
        key: value for key, value in proof.items() if key != "decode"
    })
    detached = {**proof, "source_path": str(photo)}
    del detached["session"]
    detached_header, detached_proof = good(host, "render_proof", detached)
    assert live_header["image"] == detached_header["image"] and live_proof == detached_proof
    assert decoded(sid) == rcd, "a frozen PV1 proof modified the live PV2 source"

    # Exporting through the editor and opening a source-only export agree.
    # The latter uses the host's staged export pipeline.
    export = {**proof, "process_version": 2}
    del export["proof_long_edge"]
    live_path = directory / "live-pv2.tif"
    source_path = directory / "source-pv2.tif"
    good(host, "export_frame", {**export, "path": str(live_path)})
    del export["session"]
    good(host, "export_frame", {**export, "path": str(source_path), "source_path": str(photo)})
    assert tiff_pixels(live_path) == tiff_pixels(source_path)

    # The synthetic DNG has no camera matrix in LibRaw's camera table.
    if check_wb:
        good(host, "redecode", {**sid, "process_version": 2, "decode": {**decode, "white_balance": {
            "mode": "custom", "temperature_k": 4500, "tint": 5,
        }}})
        assert decoded(sid)[1] != rcd[1], "RCD ignored changed white balance"
        good(host, "redecode", {**sid, "process_version": 2, "decode": decode})
        assert decoded(sid) == rcd, "RCD changed when restoring as-shot white balance"
    last, restored = good(host, "render_view", view)
    assert first["image"] == last["image"] and pv1 == restored
    assert decoded(sid) == original, "switching back to PV1 did not restore exact pixels"

    # PV2 opened directly and switched in an existing editor share a source.
    loaded, _ = good(host, "open", {"path": str(photo), **frozen, "process_version": 2})
    new_id = {"session": loaded["session"]}
    assert decoded(new_id) == rcd
    good(host, "close", new_id)
    good(host, "close", sid)
    print(f"RCD changed {sum(a != b for a, b in zip(original[1], rcd[1])):,} source bytes "
          f"at {original[0]['width']}x{original[0]['height']}. PV1 round-trip was byte-identical.")
    return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--photo", type=Path)
    parser.add_argument("--record-baseline", type=Path)
    parser.add_argument("--compare-baseline", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="clearroll-rcd-") as directory:
        photo = args.photo
        if photo is None:
            photo = Path(directory) / "diagonal.dng"
            # Odd width, EXIF rotation and several strips. This achromatic
            # diagonal grid gives different estimates in Malvar and RCD.
            write_dng_without_preview(
                photo, 173, 555, orientation=6,
                sample=lambda x, y: 5000 + 27000 * (((x + y // 2) // 3) % 2) + y * 12,
            )
        host = Host([str(args.host), "--resources", str(args.resources)])
        try:
            digest = exercise(host, photo.resolve(), args.record_baseline is not None,
                              Path(directory), check_wb=args.photo is not None)
            if args.record_baseline:
                args.record_baseline.write_text(json.dumps(digest, indent=2) + "\n", encoding="utf-8")
            if args.compare_baseline:
                assert digest == json.loads(args.compare_baseline.read_text(encoding="utf-8")), digest
                print("PV1 source and view SHA-256 match the pre-change build.")
            good(host, "shutdown")
            assert host.p.wait(timeout=15) == 0
        finally:
            if host.p.poll() is None:
                host.p.kill()
                host.p.wait(timeout=15)


if __name__ == "__main__":
    main()
