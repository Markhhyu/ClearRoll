#!/usr/bin/env python3
"""Real host proof/export contract; owned fixtures, standard library only."""
import argparse
import hashlib
import os
from pathlib import Path
import struct
import tempfile

from host_smoke import Host, write_png


def good(host, method, params=None, payload=b""):
    header, pixels = host.call(method, params, payload)
    assert header.get("ok"), (method, header)
    return header["result"], pixels


def check_digest(result, path):
    data = path.read_bytes()
    assert len(data) == result["bytes"] > 0
    assert result["content_sha256"] == hashlib.sha256(data).hexdigest()


def tiff_pixels(path):
    data = path.read_bytes()
    assert data[:4] == b"II*\x00"
    at = struct.unpack_from("<I", data, 4)[0]
    fields = {}
    for i in range(struct.unpack_from("<H", data, at)[0]):
        tag, typ, count, value = struct.unpack_from("<HHII", data, at + 2 + i * 12)
        fields[tag] = (typ, count, value)
    offset, count = fields[273][2], fields[279][2]
    assert fields[259][2] == 1
    return data[offset:offset + count]


def png_chunks(path):
    png = path.read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    offset = 8
    chunks = {}
    while offset < len(png):
        length, label = struct.unpack_from(">I4s", png, offset)
        chunks.setdefault(label, bytearray()).extend(png[offset + 8:offset + 8 + length])
        offset += length + 12
    assert offset == len(png) and b"IEND" in chunks
    return chunks


def exercise_local_clipping(host, directory):
    source = directory / "local-clip.png"
    write_png(str(source), 128, 128)
    opened, _ = good(host, "open", {"path": str(source)})
    base = {"session": opened["session"], "no_film": True, "format": "tiff8",
            "display": "srgb", "color_space": "sRGB", "proof_long_edge": 128,
            "adjustments": {"exposure": -2}}
    before, _ = good(host, "render_proof", base)
    graded = {**base, "adjustments": {**base["adjustments"], "localAdjustments": [
        {"kind": "radial", "cx": 0.5, "cy": 0.5, "radius": 0.48, "exposure": 4, "feather": 0.12}
    ]}}
    proof, rgba = good(host, "render_proof", graded)
    thumb, _ = good(host, "render_proof", {**graded, "proof_long_edge": 23, "display": "display-p3"})
    stats = proof["stats"]
    assert stats == thumb["stats"] and stats["pixels"] == 128 * 128, (stats, thumb["stats"])
    assert stats["clipped_fraction"] > before["stats"]["clipped_fraction"] + 0.15, (before["stats"], stats)
    for key in ("moved_fraction", "outside_fraction"):
        assert stats[key] == before["stats"][key], (key, before["stats"], stats)
    target = directory / "local-clip.tif"
    good(host, "export_frame", {**graded, "path": str(target), "overwrite": True})
    saved = tiff_pixels(target)
    shown = bytes(value for index, value in enumerate(rgba) if index % 4 != 3)
    assert len(saved) == len(shown) == 128 * 128 * 3
    assert max(abs(a - b) for a, b in zip(saved, shown)) <= 1, "local masks must run before proof resizing/conversion"
    good(host, "close", {"session": opened["session"]})


def check_display_gamut(host, directory, base, hello):
    """PV1 can reuse output colour without a proof frame or its readbacks."""
    assert "output_gamut" in hello["view_options"]
    args = {**base, "long_edge": 0, "process_version": 1}
    view = {k: args[k] for k in ("session", "geometry", "adjustments", "process_version")}
    view.update(tier="full", generation=54, display="srgb", format="rgba16")
    _, old = good(host, "render_view", view)
    mapped = {**view, "output_gamut": True}
    result, rgba = good(host, "render_view", mapped)
    assert result["image"]["format"] == "rgba16" and result["print_cached"]
    assert "proof_stats" not in result and "proof_color_space" not in result
    assert rgba != old, "fixture must distinguish PV1 matrix-only display"
    path = directory / "display-gamut.tif"
    good(host, "export_frame", {**args, "color_space": "sRGB", "format": "tiff16", "path": str(path)})
    rgb = b"".join(rgba[i:i+6] for i in range(0, len(rgba), 8))
    assert rgb == tiff_pixels(path), "native RGB16 display changed file codes"
    _, live = good(host, "render_view", {**mapped, "tier": "live", "format": "rgba8"})
    assert live == bytes((v + 128) // 257 for v, in struct.iter_unpack("<H", rgba))
    if "viewport_roi" in hello["view_options"]:
        roi = {"x": 3, "y": 7, "width": 17, "height": 19}
        region, tile = good(host, "render_view", {**mapped, "format": "rgba8", "viewport_roi": roi})
        assert region["viewport_roi"] == roi and region["image"]["format"] == "rgba8"
        stride = result["image"]["width"] * 8
        crop = b"".join(rgba[y*stride+3*8:y*stride+20*8] for y in range(7, 26))
        _, tile16 = good(host, "render_view", {**mapped, "viewport_roi": roi})
        assert tile16 == crop
        assert tile == bytes((v + 128) // 257 for v, in struct.iter_unpack("<H", crop))
        # A local adjustment must retain the original mask coordinates.
        layers = [{"kind": "radial", "cx": 0.3, "cy": 0.2, "radius": 0.18, "exposure": -2}]
        masked = {**mapped, "adjustments": {**mapped["adjustments"], "localAdjustments": layers}}
        _, full = good(host, "render_view", masked)
        _, part = good(host, "render_view", {**masked, "viewport_roi": roi})
        assert part != crop
        assert part == b"".join(full[y*stride+3*8:y*stride+20*8] for y in range(7, 26))
        edge = {"x": result["image"]["width"]-1, "y": result["image"]["height"]-1,
                "width": 1, "height": 1}
        _, pixel = good(host, "render_view", {**mapped, "viewport_roi": edge})
        assert pixel == rgba[-8:]
    _, restored = good(host, "render_view", {**view, "output_gamut": False})
    assert restored == old
    for invalid in ({"output_gamut": 1}, {"output_gamut": True, "export_intent": True}):
        header, payload = host.call("render_view", {**view, **invalid})
        assert not header["ok"] and not payload


def exercise(host, directory):
    source = directory / "source.png"
    write_png(str(source), 96, 64)
    hello, _ = good(host, "hello")
    assert "render_proof" in hello["methods"]
    spaces = ["sRGB", "display-p3", "prophoto", "adobe-rgb", "rec2020"]
    assert hello["export_spaces"] == spaces
    assert {"png16", "webp", "avif", "jxl", "exr"} <= set(hello["output_formats"])
    params = {"auto_exposure": False, "grain_active": False, "halation_active": False, "glare_active": False}
    opened, _ = good(host, "open", {"path": str(source), "params": params})
    sid = opened["session"]
    view = {"session": sid, "tier": "full", "display": "srgb", "generation": 1}
    _, before = good(host, "render_view", view)
    base = {"session": sid, "params": params, "source_path": str(source),
            "adjustments": {"saturation": 24, "exposure": 0.4},
            "geometry": {"quarterTurns": 1, "crop": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.8}},
            "long_edge": 53, "proof_long_edge": 128, "display": "srgb", "generation": 42}
    check_display_gamut(host, directory, base, hello)
    for space in spaces:
        for fmt in ("tiff8", "tiff16"):
            request = {**base, "color_space": space, "format": fmt}
            files_before = set(directory.iterdir())
            proof, rgba = good(host, "render_proof", request)
            assert files_before == set(directory.iterdir()), "proof wrote a file"
            w, h = proof["file_width"], proof["file_height"]
            assert max(w, h) == 53 and proof["generation"] == 42
            assert proof["image"]["width"] == w and proof["image"]["height"] == h
            assert proof["image"]["color_space"] == "sRGB" and len(rgba) == w * h * 4
            assert proof["print_cached"] and proof["stats"]["pixels"] == w * h
            assert not proof["compression_simulated"]
            assert proof["bit_depth"] == (16 if fmt == "tiff16" else 8)
            for key in ("moved_fraction", "outside_fraction", "clipped_fraction"):
                assert 0 <= proof["stats"][key] <= 1
            path = directory / f"{space}-{fmt}.tif"
            written, payload = good(host, "export_frame", {**request, "path": str(path)})
            check_digest(written, path)
            assert not payload and written["width"] == w and written["height"] == h
            if space == "display-p3":
                # The monitor encoding can change without changing the file target.
                wide, rgba = good(host, "render_proof", {**request, "display": "display-p3"})
                assert wide["image"]["color_space"] == "Display P3"
                assert wide["stats"] == proof["stats"]
            if space in ("sRGB", "display-p3"):
                raw = tiff_pixels(path)
                codes = raw if fmt == "tiff8" else bytes((v * 255 + 32767) // 65535 for (v,) in struct.iter_unpack("<H", raw))
                assert codes == bytes(v for i, v in enumerate(rgba) if i % 4 != 3), "proof differs from saved file codes"
            small, thumb = good(host, "render_proof", {**request, "proof_long_edge": 17, "generation": 43})
            assert max(small["image"]["width"], small["image"]["height"]) == 17
            assert small["stats"] == proof["stats"], "statistics used preview-sized pixels"
            assert len(thumb) <= 17 * 17 * 4
    png_path = directory / "display-p3-16.png"
    png_options = {**base, "color_space": "display-p3", "format": "png16", "path": str(png_path)}
    written, payload = good(host, "export_frame", png_options)
    check_digest(written, png_path)
    assert not payload and written["width"] * written["height"] > 0
    proof, png_proof = good(host, "render_proof", png_options)
    reference_proof, tiff_proof = good(host, "render_proof", {**png_options, "format": "tiff16"})
    assert proof["bit_depth"] == reference_proof["bit_depth"] == 16 and png_proof == tiff_proof
    png = png_chunks(png_path)
    assert png[b"IHDR"][8:10] == bytes([16, 2]) and png[b"iCCP"] and png[b"eXIf"]
    # Hand the TIFF16's exact RGB codes back to write_image. Identical IDAT
    # bytes from the same encoder establish parity with the native export.
    raw = tiff_pixels(directory / "display-p3-tiff16.tif")
    rgba = b"".join(raw[i:i + 6] + b"\xff\xff" for i in range(0, len(raw), 6))
    written_path = directory / "written-16.png"
    reply, payload = good(host, "write_image", {**png_options, "path": str(written_path),
        "width": written["width"], "height": written["height"], "source_path": str(source)}, rgba)
    assert not payload and reply["exif_copied"]
    assert png_chunks(written_path)[b"IDAT"] == png[b"IDAT"]
    webp_path = directory / "srgb-lossless.webp"
    webp_options = {**base, "color_space": "sRGB", "format": "webp", "path": str(webp_path)}
    webp_result, payload = good(host, "export_frame", webp_options)
    check_digest(webp_result, webp_path)
    assert not payload
    webp_proof, pixels = good(host, "render_proof", webp_options)
    reference, rgb8 = good(host, "render_proof", {**webp_options, "format": "tiff8"})
    assert webp_proof["bit_depth"] == 8 and pixels == rgb8
    assert (webp_result["width"], webp_result["height"]) == (reference["file_width"], reference["file_height"])
    webp = webp_path.read_bytes()
    assert webp[:4] == b"RIFF" and webp[8:12] == b"WEBP"
    chunks = {}
    offset = 12
    while offset < len(webp):
        label, length = struct.unpack_from("<4sI", webp, offset)
        chunks[label] = webp[offset + 8:offset + 8 + length]
        offset += 8 + length + (length & 1)
    assert offset == len(webp) and all(chunks[label] for label in (b"ICCP", b"EXIF", b"VP8L"))
    avif_path = directory / "p3-lossless.avif"
    avif = {**base, "color_space": "display-p3", "format": "avif", "path": str(avif_path)}
    avif_result, _ = good(host, "export_frame", avif)
    check_digest(avif_result, avif_path)
    avif_proof, avif_pixels = good(host, "render_proof", avif)
    assert avif_proof["bit_depth"] == 12 and not avif_proof["compression_simulated"]
    assert avif_path.read_bytes()[4:12] == b"ftypavif"
    assert avif_proof["image"]["width"] == avif_result["width"] and avif_proof["image"]["height"] == avif_result["height"]
    assert len(avif_pixels) == avif_result["width"] * avif_result["height"] * 4
    jxl_path = directory / "16bit-lossless.jxl"
    jxl = {**png_options, "format": "jxl", "path": str(jxl_path)}
    jxl_result, _ = good(host, "export_frame", jxl)
    check_digest(jxl_result, jxl_path)
    jxl_proof, jxl_pixels = good(host, "render_proof", jxl)
    assert jxl_proof["bit_depth"] == 16 and jxl_pixels == png_proof
    assert jxl_path.read_bytes()[:12] == b"\0\0\0\x0cJXL \r\n\x87\n"
    exr_path = directory / "linear.exr"
    exr = {**base, "color_space": "sRGB", "format": "exr", "path": str(exr_path)}
    exr_result, _ = good(host, "export_frame", exr)
    check_digest(exr_result, exr_path)
    exr_proof, pixels = good(host, "render_proof", exr)
    assert exr_result["encoding"] == "linear" and exr_proof["encoding"] == "linear"
    assert exr_proof["bit_depth"] == 32 and exr_proof["stats"]["clipped_fraction"] == 0
    assert exr_path.read_bytes()[:4] == bytes.fromhex("762f3101") and len(pixels) == exr_result["width"] * exr_result["height"] * 4
    legacy = directory / "linear-from-rgba16.exr"
    receipt, _ = good(host, "write_image", {**exr, "path": str(legacy), "color_space": "display-p3",
        "width": written["width"], "height": written["height"]}, rgba)
    assert receipt["encoding"] == "linear" and legacy.read_bytes()[:4] == bytes.fromhex("762f3101")
    _, after = good(host, "render_view", view)
    assert before == after, "proof/export changed editor film result"
    for bad in ({"proof_long_edge": 0}, {"proof_long_edge": 1.5}, {"proof_long_edge": 4097},
                {"display": "prophoto"}, {"color_space": "unknown"}):
        header, payload = host.call("render_proof", {**base, "format": "png", "color_space": "sRGB", **bad})
        assert not header.get("ok") and not payload
    good(host, "cancel", {"session": sid, "progress_id": "proof-cancelled-before-start"})
    header, payload = host.call("render_proof", {**base, "progress_id": "proof-cancelled-before-start"})
    assert header.get("error", {}).get("code") == "cancelled" and not payload
    private = {**base, "format": "png", "color_space": "sRGB", "proof_long_edge": 13}
    del private["session"]
    small, pixels = good(host, "render_proof", private)
    assert pixels and max(small["image"]["width"], small["image"]["height"]) == 13
    report, _ = good(host, "memory_report")
    assert len(report["persistent"]["sessions"]) == 1, "private proof leaked a session"
    _, restored = good(host, "render_view", view)
    assert restored == before, "private proof lost the suspended editor cache"
    assert {"lzw", "preview-page"} <= set(hello["tiff_options"]), hello["tiff_options"]
    for compression in ("none", "lzw"):
        path = directory / f"preview-{compression}.tif"
        result, payload = good(host, "export_frame", {**base, "format": "tiff16", "path": str(path),
            "tiff_compression": compression, "embed_preview": True})
        check_digest(result, path)
        assert not payload
        data = path.read_bytes()
        offset = struct.unpack_from("<I", data, 4)[0]
        for page in range(2):
            assert offset and offset % 2 == 0
            count = struct.unpack_from("<H", data, offset)[0]
            tags = {struct.unpack_from("<HHII", data, offset + 2 + i * 12)[0]:
                    struct.unpack_from("<HHII", data, offset + 2 + i * 12)[3] for i in range(count)}
            assert tags[259] == (5 if compression == "lzw" else 1)
            assert tags[256] == result["width"] and tags[257] == result["height"]
            assert 34675 in tags
            if page == 1: assert tags[254] == 1
            offset = struct.unpack_from("<I", data, offset + 2 + count * 12)[0]
        assert not offset
    for bad in ({"tiff_compression": "zip"}, {"embed_preview": 1},
                {"format": "jpeg", "embed_preview": True},
                {"format": "jpeg", "tiff_compression": "lzw"},
                {"format": "jpeg", "tiff_compression": "deflate"},
                {"format": "png", "tiff_compression": "deflate"}):
        fmt = bad.get("format", "tiff16")
        result, payload = host.call("export_frame", {**base, "format": fmt, "path": str(directory / "invalid.out"), **bad})
        assert not result.get("ok") and result["error"]["code"] == "bad_request" and not payload

    # Interactive host runs probe + thumbnail requests concurrently on g_cpu_pool
    # without waiting on sequential framing or corrupting binary payloads.
    pool_reqs = []
    for idx in range(6):
        pool_reqs.append(("probe", host.send("probe", {"path": str(source)})))
        pool_reqs.append(("thumbnail", host.send("thumbnail", {"path": str(source), "long_edge": 64})))
    for kind, rid in pool_reqs:
        header, payload = host.wait(rid)
        assert header.get("ok"), (kind, header)
        if kind == "probe":
            assert header["result"]["width"] == 96 and header["result"]["height"] == 64 and not payload
        else:
            img = header["result"]["image"]
            assert img["width"] == 64 and img["height"] == 43
            assert len(payload) == img["width"] * img["height"] * 4

    # The instant card's paper border is composed around the finished pixels,
    # at the card's own resolution, and reaches both the proof and the file.
    card_base = {"session": sid, "params": params, "source_path": str(source), "format": "png",
                 "color_space": "sRGB", "long_edge": 0, "proof_long_edge": 256,
                 "display": "srgb", "generation": 77}
    card, card_px = good(host, "render_proof", {**card_base,
        "instant_frame": {"family": "polaroid600", "paper": "black", "caption": "2026 12 01\n中文"}})
    assert card["file_width"] == 96 and card["file_height"] == 64, card
    assert card["image"]["width"] == 104 and card["image"]["height"] == 87, card
    assert card_px[0] <= 26 and card_px[1] <= 26 and card_px[2] <= 28, card_px[:4]
    assert card_px[3] < 64, "proof rounded corner is transparent"
    # A dark card needs light handwriting, or the caption disappears.
    foot_top = 87 - 19
    assert any(card_px[(y * 104 + x) * 4] > 100
               for y in range(foot_top, 87) for x in range(104)), "light ink on black paper"
    bad_card, bad_payload = host.call("render_proof", {**card_base,
        "instant_frame": {"family": "polaroid600", "paper": "not-a-border"}})
    assert not bad_card.get("ok") and bad_card["error"]["code"] == "bad_request" and not bad_payload
    card_path = directory / "card-checker.tif"
    written, payload = good(host, "export_frame", {**card_base, "format": "tiff8", "path": str(card_path),
        "instant_frame": {"family": "polaroid600", "paper": "checker"}})
    assert not payload and written["width"] == 104 and written["height"] == 87, written
    raw = tiff_pixels(card_path)
    # The extreme corner is the white rounded-corner fill; sample two cells
    # just inside it instead.
    base_px = raw[(2 * 104 + 2) * 3]
    accent_px = raw[(2 * 104 + 10) * 3]
    assert 238 <= base_px <= 248 and 33 <= accent_px <= 43, (base_px, accent_px)
    card_png = directory / "card-rounded.png"
    written, payload = good(host, "export_frame", {**card_base, "format": "png", "path": str(card_png),
        "instant_frame": {"family": "polaroid600", "paper": "classic"}})
    check_digest(written, card_png)
    assert not payload and written["width"] == 104 and written["height"] == 87, written
    png = card_png.read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and png[12:16] == b"IHDR", "PNG header"
    assert png[24] == 8 and png[25] == 6, "PNG is 8-bit RGBA for rounded corners"
    card_png16 = directory / "card-rounded16.png"
    good(host, "export_frame", {**card_base, "format": "png16", "path": str(card_png16),
        "instant_frame": {"family": "polaroid600", "paper": "classic"}})
    assert png_chunks(card_png16)[b"IHDR"][8:10] == bytes([16, 6]), "PNG16 preserves the rounded-corner alpha channel"

    good(host, "close", {"session": sid})
    print("proof host: five output spaces, 8/16-bit saved-file equality, full-file stats, bounded display payload, "
          "instant card borders, cancellation, validation and private-session cleanup passed", flush=True)


def exercise_look(serial, pipeline, directory):
    source = directory / "look.png"
    write_png(str(source), 96, 64)
    opened, _ = good(serial, "open", {"path": str(source), "process_version": 2})
    base = {"process_version": 2, "no_film": True, "session": opened["session"],
            "display": "srgb", "color_space": "srgb"}
    lut = {"size": 17, "input": "linear", "output": "linear",
           "domainMin": [0, 0, 0], "domainMax": [1, 1, 1], "strength": 37}
    rgb = struct.pack("<fff", 0.25, 0.18, 0.1) * 17**3
    _, before = good(serial, "render_view", base)
    frames = []
    for strength in (37, 100):
        active = {**base, "look_lut": {**lut, "strength": strength}}
        _, preview = good(serial, "render_view", active, rgb)
        _, proof = good(serial, "render_proof", {**active, "format": "tiff8", "proof_long_edge": 96}, rgb)
        assert len(preview) == len(proof) == 96 * 64 * 4
        assert preview != before and preview not in frames
        frames.append(preview)
        assert max(abs(a - b) for a, b in zip(preview, proof)) <= 1
        shown = bytes(value for index, value in enumerate(proof) if index % 4 != 3)
        outputs = []
        for mode, host in (("serial", serial), ("pipeline", pipeline)):
            target = directory / f"look-{mode}-{strength}.tif"
            request = {**active, "format": "tiff8", "path": str(target), "source_path": str(source)}
            del request["session"]
            good(host, "export_frame", request, rgb)
            outputs.append(tiff_pixels(target))
        assert outputs[0] == outputs[1] and len(outputs[0]) == len(shown)
        assert max(abs(a - b) for a, b in zip(outputs[0], shown)) <= 1
    for descriptor, payload in ((lut, rgb[:-1]), (lut, rgb + b"0"), ({**lut, "size": 17.5}, rgb),
                                ({**lut, "domainMax": [1, 0, 1]}, rgb), ({**lut, "strength": 101}, rgb),
                                ({**lut, "input": "cineon"}, rgb), (lut, struct.pack("<f", float("nan")) + rgb[4:])):
        header, _ = serial.call("render_view", {**base, "look_lut": descriptor}, payload)
        assert not header["ok"] and header["error"]["code"] == "bad_request", header
    for invalid in (base, {**base, "process_version": 1, "look_lut": lut}):
        header, _ = serial.call("render_view", invalid, rgb)
        assert not header["ok"] and header["error"]["code"] == "bad_request", header
    _, restored = good(serial, "render_view", base)
    assert restored == before, "a look leaked into the next request"
    good(serial, "close", {"session": opened["session"]})
    print("proof host: PV2 LUT preview, proof, serial/pipeline TIFF and rejection cases passed", flush=True)


def exercise_export_pipeline(serial, pipeline, directory):
    source = directory / "pipeline-source.png"
    write_png(str(source), 97, 63)
    hello, _ = good(pipeline, "hello")
    assert hello["export_pipeline"]
    request = {
        "source_path": str(source), "format": "tiff16", "color_space": "display-p3",
        "params": {"auto_exposure": False, "grain_active": False, "halation_active": False, "glare_active": False},
        "geometry": {"quarterTurns": 1},
        "adjustments": {"localAdjustments": [
            {"kind": "radial", "cx": 0.5, "cy": 0.5, "radius": 0.3, "exposure": 0.7},
        ]},
        "scene_placement": {"highlight_pull_back": 0, "shadow_pull_back": 0, "region": [0, 0, 1, 1]},
    }
    for version in (1, 2):
        targets = []
        for mode, host in (("serial", serial), ("pipeline", pipeline)):
            target = directory / f"{mode}-pv{version}.tif"
            reply, payload = good(host, "export_frame", {**request, "process_version": version, "path": str(target)})
            assert not payload and (reply["width"], reply["height"]) == (63, 97), reply
            targets.append(target)
        assert tiff_pixels(targets[0]) == tiff_pixels(targets[1]), f"PV{version} pipeline changed export pixels"

    target = directory / "invalid-placement.tif"
    for host in (serial, pipeline):
        header, payload = host.call("export_frame", {**request, "scene_placement_side": "right", "path": str(target)})
        assert not header["ok"] and header["error"]["code"] == "bad_request", header
        assert "half-frame pair" in header["error"]["message"], header
        assert not payload and not target.exists()
    print("proof host: serial and pipeline pixels match for PV1 and PV2; both reject a right-half fit on a single image",
          flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--resources", required=True)
    args = parser.parse_args()
    for local_gpu in ("1", "0"):
        os.environ["CLEARROLL_LOCAL_GPU"] = local_gpu
        host = Host([args.host, "--resources", args.resources])
        try:
            with tempfile.TemporaryDirectory(prefix="spektralab-proof-") as directory:
                if local_gpu == "1":
                    exercise(host, Path(directory))
                    pipeline = Host([args.host, "--resources", args.resources, "--pipeline"])
                    try:
                        exercise_export_pipeline(host, pipeline, Path(directory))
                        exercise_look(host, pipeline, Path(directory))
                    finally:
                        if pipeline.p.poll() is None:
                            try:
                                good(pipeline, "shutdown")
                            finally:
                                pipeline.p.wait(timeout=20)
                exercise_local_clipping(host, Path(directory))
                print(f"proof host: file-size local clipping and TIFF parity passed (local GPU={local_gpu})", flush=True)
        finally:
            if host.p.poll() is None:
                try:
                    good(host, "shutdown")
                finally:
                    host.p.wait(timeout=20)


if __name__ == "__main__":
    main()
