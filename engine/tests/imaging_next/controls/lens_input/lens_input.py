"""Fixture and typed packet reader, independent of local paths and launchers."""

import re
import struct

import numpy as np

if __package__:
    from . import lens_scene as s
else:
    import lens_scene as s

W, H = s.WIDTH, s.HEIGHT
N = W * H
ORDER = tuple(
    (k, mode, 1) if mode < 5 else (k, 1, mode - 3) for k in range(3) for mode in range(12)
) + tuple((3, 1, o) for o in range(1, 9))
LENSES = ("Anchor", "Echo", "Delta")
MODES = ("off", "automatic", "manual", "half", "reverse")
HEAD = struct.Struct("<16I6d32s")
NAMES = (*s.KINDS, "ramp")


def require(condition, why):
    if not condition:
        raise ValueError(why)


def database():
    text = [
        '<lensdatabase version="2">',
        "<mount><name>Fixture mount</name></mount><mount><name>Other mount</name></mount>",
        "<camera><maker>Test</maker><model>Fixture Body</model><mount>Fixture mount</mount><cropfactor>1</cropfactor></camera>",
        "<camera><maker>Test</maker><model>Incompatible Body</model><mount>Other mount</mount><cropfactor>1</cropfactor></camera>",
    ]
    for key, model in zip(("nominal", "half", "reverse"), LENSES, strict=True):
        props = s.PROFILES[key]
        d1, d2 = props["poly5"]
        red, blue = props["tca"]
        k1, k2, k3 = props["pa"]
        text.extend(
            [
                f"<lens><maker>Test</maker><model>{model} 50mm f/4</model>",
                "<mount>Fixture mount</mount><cropfactor>1</cropfactor><aspect-ratio>3:2</aspect-ratio><calibration>",
                f'<distortion model="poly5" focal="50" k1="{d1}" k2="{d2}"/>',
                f'<tca model="linear" focal="50" kr="{red}" kb="{blue}"/>',
                f'<vignetting model="pa" focal="50" aperture="4" distance="1000" k1="{k1}" k2="{k2}" k3="{k3}"/>',
                "</calibration></lens>",
            ]
        )
    return ("\n".join(text + ["</lensdatabase>", ""])).encode("ascii")


def ramp():
    y, x = np.indices((H, W), dtype=float)
    x /= W - 1
    y /= H - 1
    return np.stack(
        (-0.25 + 1.7 * x - 0.11 * y, 0.08 + 0.13 * x + 0.78 * y, 0.95 - 0.67 * x + 0.29 * y), axis=-1
    )


def bitfield():
    bits = np.zeros((H, W), np.uint8)
    bits[32:92, 47:127] = 1
    bits[135:204, 229:300] = 1
    return bits


def fixtures():
    return tuple(
        np.ascontiguousarray(img, dtype="<f4") for img in (*[s.scene(kind) for kind in s.KINDS], ramp())
    )


def materialize(root):
    (root / "db").mkdir()
    with (root / "db/scene.xml").open("xb") as stream:
        stream.write(database())
    for i, plane in enumerate(fixtures()):
        with (root / f"scene-{i}.bin").open("xb") as stream:
            stream.write(plane.tobytes())


def orient(image, orientation):
    require(orientation in range(1, 9), "orientation")
    if orientation > 4:
        image = image.swapaxes(0, 1)
    if orientation in (3, 4, 7, 8):
        image = image[::-1]
    if orientation in (2, 3, 6, 7):
        image = image[:, ::-1]
    return image


def inverse(image, orientation):
    return orient(image, {6: 8, 8: 6}.get(orientation, orientation))


def dispatch(backend, kind, mode):
    if backend == "cpu" or not mode:
        return 0
    return 2 if kind >= 2 else 1


def signature(index, backend):
    require(backend in ("gpu", "cpu") and type(index) is int and 0 <= index < len(ORDER), "record")
    k, mode, o = ORDER[index]
    w, h = (W, H) if o <= 4 else (H, W)
    active = (4, 1, 2, 7)[k] if mode else 0
    return (
        0x3830494C,
        1,
        int(backend == "gpu"),
        index,
        k,
        mode,
        o,
        w,
        h,
        active,
        dispatch(backend, k, mode),
        max(0, mode - 2),
        int(mode >= 2),
        2 if active & 1 else 0,
        int(bool(active & 2)),
        int(bool(active & 4)),
    )


def unpack(raw, index, backend, nonce):
    require(len(raw) == HEAD.size + N * 12 + N // 8, "packet length")
    rec = HEAD.unpack_from(raw)
    require(rec[:16] == signature(index, backend), "packet identity")
    require(re.fullmatch("[a-f0-9]{32}", nonce) and rec[-1] == nonce.encode("ascii"), "packet binding")
    k, m, o, w, h = rec[4:9]
    scale, err, inv, norm, cx, cy = rec[16:22]
    require(np.isfinite(rec[16:22]).all() and 0 < scale <= 8 and abs(scale * inv - 1) < 2e-7, "scale")
    if m == 0 or k == 0:
        require(scale == 1.0, "fixed scale")
    if m == 0:
        require((norm, cx, cy) == (1.0, 0.0, 0.0), "disabled")
    else:
        expected = np.hypot(36, 24) / np.hypot(W, H) / 50.0
        require(
            max(abs(expected - norm), abs(expected * s.CX - cx), abs(expected * s.CY - cy)) < 1e-7, "center"
        )
    if backend == "gpu" and m:
        require(0 <= err <= 2.0e-5, "reference")
    else:
        require(err == 0.0, "unexpected comparison")
    img = np.frombuffer(raw, "<f4", N * 3, HEAD.size).reshape(h, w, 3)
    bits = np.unpackbits(np.frombuffer(raw, "u1", N // 8, HEAD.size + 12 * N), bitorder="little").reshape(
        h, w
    )
    require(np.isfinite(img).all() and (k == 3 or not bits.any()), "contents")
    return inverse(img, o), inverse(bits, o), scale, err


def bound(root, backend, nonce, device=None):
    original = fixtures()
    require(
        (root / "db/scene.xml").read_bytes() == database()
        and [p.name for p in (root / "db").iterdir()] == ["scene.xml"],
        "lens database",
    )
    for i, plane in enumerate(original):
        require(plane.tobytes() == (root / f"scene-{i}.bin").read_bytes(), "input")
    require({p.name for p in root.glob("lens-*.bin")} == {f"lens-{i}.bin" for i in range(44)}, "coverage")
    lines = ["begin " + backend + " " + nonce + " reject 4"]
    if backend == "gpu":
        require(bool(device), "device")
        lines.append("Vulkan 1.2 " + device)
    rgb = np.empty((44, H, W, 3), dtype="<f4")
    masks = np.empty((44, H, W), dtype="u1")
    scales = np.empty(44, dtype="<f8")
    errors = []
    for i, (k, m, o) in enumerate(ORDER):
        lines.append(f"frame {i} {k} {m} {o} {dispatch(backend, k, m)}")
        frame, clip, scale, delta = unpack((root / f"lens-{i}.bin").read_bytes(), i, backend, nonce)
        rgb[i] = frame
        masks[i] = clip
        scales[i] = scale
        errors.append(delta)
        if not m:
            require(original[k].tobytes() == frame.tobytes(), "bypass")
    lines.append("end 44 " + nonce)
    require((root / "stdout").read_text("utf8").splitlines() == lines, "receipt")
    return {"rgb": rgb, "clipped": masks, "scale": scales}, errors
