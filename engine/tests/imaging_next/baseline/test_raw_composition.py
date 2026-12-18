"""Small public fixtures. No photo directory or host required."""

import struct

import numpy as np
import pytest
import raw_checks as c
import raw_composition as run


def sample(w, h, dtype=np.uint16):
    x = (np.arange(w) + 0.5) / w
    y = (np.arange(h)[:, None] + 0.5) / h
    d = c.distance(x, y, h / w)
    mask = np.clip((0.08 - d) / 0.028, 0, 1)
    blank = np.zeros((h, w, 3), dtype)
    rgb = blank.copy()
    rgb[:, :, 0] = mask * np.iinfo(dtype).max
    return blank, rgb


@pytest.mark.parametrize("w,h", [(400, 267), (267, 400), (478, 200)])
@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
def test_controls(w, h, dtype):
    b, p = sample(w, h, dtype)
    m = p[:, ::-1]
    assert c.stroke(p, b)["far"] == 0
    assert c.stroke(m, b, True)["d"] < 0.001
    result = c.controls([p] * 4, [b] * 4, m, 1, 2, (w, h))
    assert result["rejected"] == 11 and result["crop"][0] < 0.03
    with pytest.raises(c.Reject, match="negative accepted"):
        c.controls([p] * 4, [b] * 4, m, 1, 1, (w, h))
    with pytest.raises(c.Blind):
        c.stroke(b, b)
    p[-1, -1, 1] = 1
    with pytest.raises(c.Reject, match="far"):
        c.stroke(p, b)


def test_signal_and_grid():
    b, p = sample(400, 267)
    ev = p[:, :, 0].astype(float) * (1.5 / 65535)
    mask = np.rint(ev * 170).astype("u1")
    c.coverage(ev, mask, False)
    mask[0, 0] = 1
    with pytest.raises(c.Reject):
        c.coverage(ev, mask, False)
    p[:, :109] = 0
    assert c.stroke(p, b)["center"][0] > 0.27
    for n, peak in ((63, 256), (64, 255), (64, 256)):
        p[:] = 0
        p[74:82, 92:100, 0] = peak
        if n < 64:
            p[74, 92] = 0
        if n == 64 and peak == 256:
            assert c.stroke(p, b)["nz"] == n
        else:
            with pytest.raises(c.Blind):
                c.stroke(p, b)


@pytest.mark.parametrize("target", [1, 2])
def test_dark_target_is_uninformative(target):
    b, p = sample(400, 267, np.uint8)
    blank = [255 - b for _ in range(4)]
    blank[target][:] = 0
    with pytest.raises(c.Blind, match="invisible projection"):
        c.controls([255 - p] * 4, blank, 255 - p[:, ::-1], 1, 2, (400, 267))


@pytest.mark.parametrize("arm,hits", [("brush", "01000"), ("blank", "01111")])
def test_receipts(arm, hits):
    active = arm == "brush"
    for i, hit in enumerate(hits):
        opt = {
            "active": active,
            "uploaded": active and i == 0,
            "ms": 0,
            "width": 400 * active,
            "height": 267 * active,
            "bytes": 400 * 267 * 4 * active,
        }
        args = arm, i, (400, 267)
        c.receipt(hit == "1", opt, *args)
        with pytest.raises(c.Reject):
            c.receipt(hit == "0", opt, *args)
        for change in (
            {"uploaded": not opt["uploaded"]},
            {"ms": float("nan")},
            {"bytes": 1},
            {"active": not active},
            {"ms": -1},
        ):
            with pytest.raises(c.Reject):
                c.receipt(hit == "1", {**opt, **change}, *args)
        if not opt["uploaded"]:
            with pytest.raises(c.Reject):
                c.receipt(hit == "1", dict(opt, ms=0.01), *args)


def test_multistrip(tmp_path):
    # 600x400 at 6 bytes per pixel crosses the host's 1 MiB strip boundary.
    w, h, rows = 600, 400, 291
    fields = [
        (256, 4, 1, w),
        (257, 4, 1, h),
        (258, 3, 3, 200),
        (259, 3, 1, 1),
        (262, 3, 1, 2),
        (273, 4, 2, 208),
        (274, 3, 1, 1),
        (277, 3, 1, 3),
        (278, 4, 1, rows),
        (279, 4, 2, 216),
        (284, 3, 1, 1),
        (34675, 7, 128, 224),
    ]
    header = bytearray(352)
    struct.pack_into("<4sIH", header, 0, b"II*\0", 8, len(fields))
    for i, field in enumerate(fields):
        struct.pack_into("<HHII", header, 10 + 12 * i, *field)
    struct.pack_into("<3H", header, 200, 16, 16, 16)
    struct.pack_into("<4I", header, 208, 352, 352 + rows * w * 6, rows * w * 6, (h - rows) * w * 6)
    header[240:244], header[260:264] = b"RGB ", b"acsp"
    pixels = np.arange(w * h * 3, dtype="<u2").reshape(h, w, 3)
    path = tmp_path / "synthetic.tif"
    path.write_bytes(header + pixels.tobytes())
    decoded, _, count = c.decode_tiff(path, (w, h))
    assert count == 2 and np.array_equal(decoded, pixels)
    pixels[-1, -1, 0] ^= 1
    assert c.compare(pixels, decoded, None, None)["max"] == 1
    for pos in (212, 220, 260, 10 + 12 * 6 + 8):
        bad = header.copy()
        bad[pos] ^= 1
        path.write_bytes(bad + pixels.tobytes())
        with pytest.raises((c.Reject, c.raw_replay.ReplayError)):
            c.decode_tiff(path, (w, h))


def test_sampling(tmp_path):
    assert run.order(list(range(8))) == [2, 6, 0, 1, 3, 4, 5, 7]
    assert run.order([1]) == [1] and run.order([]) == []
    for index, code in enumerate((1, 6, 8)):
        (tmp_path / f"{index}.ARW").write_bytes(struct.pack("<4sIHHHII", b"II*\0", 8, 1, 274, 3, 1, code))
    (tmp_path / "ignore.txt").write_bytes(b"")
    assert [len(list(group)) for group in run.candidates(tmp_path)] == [1, 2]
    assert c.fit((6000, 4000), 1600) == (1600, 1067)
    assert c.fit((4000, 6000), 4096) == (2731, 4096)


def test_live_reports_full_canvas():
    image = {
        "source_width": 6000,
        "source_height": 4000,
        "processed": True,
        "geometry": run.base.STATES[0],
        "width": 960,
        "height": 640,
        "row_bytes": 7680,
        "format": "rgba16",
        "color_space": "sRGB",
    }
    reply = {"tier": "live", "process_version": 2, "generation": 1, "image": image}
    args = "preview", reply, b"\xff" * (7680 * 640), (6000, 4000), 0, None
    assert run.decode(*args)[0].shape == (640, 960, 3)
    image.update(source_width=1600, source_height=1066)
    with pytest.raises(c.Reject, match="live"):
        run.decode(*args)


def test_complete_surface_and_missing_cold(monkeypatch, tmp_path):
    probe = run.Capture(tmp_path, None)
    b, p = sample(400, 267)

    # Each target has a distinct far-field background, equal between arms.
    def fake_session(folder, source, surface, arm, states, fixed):
        out = []
        for state in states:
            image = {"brush": p, "blank": b, "mirror": p[:, ::-1]}[arm].copy()
            image[-1, -1, 2] = state % 3
            out.append(image)
        return out, arm, {"grid": (400, 267)}

    monkeypatch.setattr(probe, "session", fake_session)
    args = tmp_path / "fixture", "preview", {}
    report = probe.surface(*args)
    assert len(report["pairs"]) == 8 and len(report["runs"]) == 11
    schedule = list(run.base.schedule())
    del schedule[3]
    monkeypatch.setattr(run.base, "schedule", lambda: schedule)
    with pytest.raises(c.Reject, match="schedule"):
        probe.surface(*args)


def test_private_failure(tmp_path, monkeypatch, capsys):
    scratch = tmp_path / "isolated"
    scratch.mkdir()
    source = tmp_path / "private.ARW"
    source.write_bytes(b"synthetic")
    probe = run.Capture(tmp_path, None)
    monkeypatch.setattr(run, "candidates", lambda root: [iter([source]), iter([])])

    def fail(copy, surface, fixed):
        assert copy.parent.parent == scratch and copy.read_bytes() == b"synthetic"
        raise c.Reject("cache")

    monkeypatch.setattr(probe, "surface", fail)
    with pytest.raises(c.Reject, match="cache"):
        probe.collect(tmp_path, scratch)
    assert not list(scratch.iterdir()) and source.read_bytes() == b"synthetic"
    assert "private" not in capsys.readouterr().out


def test_no_partial_success(tmp_path, monkeypatch, capsys):
    probe = run.Capture(tmp_path, None)
    photos = [tmp_path / f"{i}.ARW" for i in range(2)]
    for i, path in enumerate(photos):
        path.write_bytes(bytes([i]))
    monkeypatch.setattr(run, "candidates", lambda root: [iter(photos), iter([])])

    def fake(copy, surface, fixed):
        fixed["open"] = ((6000, 4000), {})
        if surface == "proof" and copy.read_bytes() == bytes([0]):
            raise c.Blind("low signal")
        return {"surface": surface}

    monkeypatch.setattr(probe, "surface", fake)
    with pytest.raises(c.Reject, match="insufficient samples"):
        probe.collect(tmp_path, tmp_path)
    lines = capsys.readouterr().out
    assert '"blind":1' in lines and '"sample":1' not in lines
    assert lines.count('"sample":2') == 3
