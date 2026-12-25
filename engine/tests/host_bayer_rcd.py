#!/usr/bin/env python3
"""Exercise process-version dispatch on an oriented Bayer RAW with the real Vulkan host.

render_source explicit process_version switches bind and echo the decoded
source version; illegal versions are rejected without changing the source.
"""

import argparse
import hashlib
import json
import mmap
from pathlib import Path
from tempfile import TemporaryDirectory

from host_proof import good
from host_smoke import Host, write_dng_without_preview
from wp3i_fixtures import profile_table, write_dcp
from wp3i_verify import tiff16_layout


def tiff16_digest(path):
    # Full-size camera exports span multiple strips. Hash every sample and
    # exclude metadata without keeping two 33 MP TIFFs resident in Python.
    digest = hashlib.sha256()
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        width, height, order, _, offsets, counts = tiff16_layout(data)
        for offset, count in zip(offsets, counts):
            digest.update(data[offset:offset + count])
    return width, height, order, digest.digest()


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

    def decoded(identity, expected_version=None):
        result, payload = good(host, "render_source", {**identity, "long_edge": 1400})
        if expected_version is not None:
            assert result["process_version"] == expected_version, result
        image = result["image"]
        assert len(payload) == image["width"] * image["height"] * 4
        return image, payload

    original = decoded(sid, 1)
    # Explicit render_source versions select the decoded source without a
    # preceding render_view, and switching back restores exact pixels.
    switched_pv2 = decoded({**sid, "process_version": 2}, 2)
    assert decoded({**sid, "process_version": 1}, 1) == original
    first, pv1 = good(host, "render_view", view)
    digest = {
        "source": hashlib.sha256(original[1]).hexdigest(),
        "view": hashlib.sha256(pv1).hexdigest(),
    }
    if baseline:
        return digest

    _, pv2 = good(host, "render_view", {**view, "process_version": 2})
    rcd = decoded(sid, 2)
    assert rcd == switched_pv2, "explicit PV2 source differs from a PV2 render_view switch"
    assert rcd[0] == original[0], "RCD changed decoded dimensions/orientation"
    assert rcd[1] != original[1] and pv2 != pv1, "PV2 never installed the RCD source"
    assert decoded({**sid, "process_version": 1}, 1) == original
    assert decoded({**sid, "process_version": 2}, 2) == rcd
    for bad in (None, False, "1", 0, 1.5, 99):
        reply, payload = host.call("render_source", {**sid, "long_edge": 1400, "process_version": bad})
        assert not reply.get("ok") and not payload, (bad, reply)
        assert reply["error"]["code"] == "bad_request" and "process_version" in reply["error"]["message"], (bad, reply)
    assert decoded(sid, 2) == rcd, "an illegal version changed the live decoded source"

    proof = {**view, "proof_long_edge": 384, "process_version": 1,
             "color_space": "sRGB", "format": "tiff16", "long_edge": 384}
    live_header, live_proof = good(host, "render_proof", {
        key: value for key, value in proof.items() if key != "decode"
    })
    detached = {**proof, "source_path": str(photo)}
    del detached["session"]
    detached_header, detached_proof = good(host, "render_proof", detached)
    assert live_header["image"] == detached_header["image"] and live_proof == detached_proof
    assert decoded(sid, 2) == rcd, "a frozen PV1 proof modified the live PV2 source"

    # Exporting through the editor and opening a source-only export agree.
    # The latter uses the host's staged export pipeline.
    export = {**proof, "process_version": 2, "long_edge": 0}
    del export["proof_long_edge"]
    live_path = directory / "live-pv2.tif"
    source_path = directory / "source-pv2.tif"
    good(host, "export_frame", {**export, "path": str(live_path)})
    del export["session"]
    good(host, "export_frame", {**export, "path": str(source_path), "source_path": str(photo)})
    reference = tiff16_digest(source_path)
    assert tiff16_digest(live_path) == reference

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

    # A profile can be well-formed yet leave every pixel unchanged. Merely
    # requesting one must not replace the camera's Bayer demosaicer.
    noop = directory / "unchanged.dcp"
    active = directory / "active.dcp"
    write_dcp(noop, dims=(6, 3, 1), data=profile_table(6, 3, 1, "zero"))
    write_dcp(active, look_dims=(2, 2, 1), look=[0.0, 1.0, 0.85] * 4)

    def profile_decode(path):
        return {**decode, "camera_profile": {"source": "file", "path": str(path)}}

    inactive = profile_decode(noop)
    # An inactive profile must not let RAW bypass raster-only input validation.
    for options in (decode, inactive):
        override = {**options, "input_color_space_override": "srgb"}
        rejected, _ = host.call("redecode", {**sid, "decode": override})
        assert not rejected["ok"] and rejected["error"]["code"] == "unsupported", "RAW accepted a raster ICC override"
        assert decoded(sid) == original

    for version, expected in ((1, original), (2, rcd)):
        request = {**sid, "process_version": version}
        updated, _ = good(host, "redecode", {**request, "decode": inactive})
        profile = updated["metadata"]["profile"]
        assert profile["requested"] and profile["present"] and not profile["applied"]
        assert decoded(sid) == expected, f"inactive DCP changed PV{version} Bayer pixels"
        cleared, _ = good(host, "redecode", {**request, "decode": decode})
        assert not cleared["metadata"]["profile"]["requested"]
        assert decoded(sid) == expected

    inactive_path = directory / "inactive-pv2.tif"
    good(host, "export_frame", {**export, "decode": inactive, "path": str(inactive_path),
                                 "source_path": str(photo)})
    assert tiff16_digest(inactive_path) == reference
    changed, _ = good(host, "redecode", {**sid, "process_version": 2, "decode": profile_decode(active)})
    assert changed["metadata"]["profile"]["applied"] and decoded(sid) != rcd
    good(host, "redecode", {**sid, "process_version": 2, "decode": inactive})
    assert decoded(sid) == rcd, "clearing an active profile failed to restore the Bayer source"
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
