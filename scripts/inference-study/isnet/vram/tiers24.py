"""Restricted build variants for synthetic IIR comparison. No device access."""
from ladder import check
import build18

TIERS = ((37, 341), (512, 512), (1024, 1024), (2048, 2048), (1021, 1031))
CAP = 4 << 20


def reset_spacing(w, h):
    check((w, h) in TIERS, "tier")
    if w == 37:
        return 12, 85
    # Match the V20 plan including 2 slots per direction and allocation margin.
    for t in range(min(w, h)-1, 0, -1):
        size = 12 * max(w, h) * t
        stride = (size + 15) & ~15
        if 192 + 72*max(w, h) + 2*size + 4*stride <= CAP - (256 << 10):
            return t, t
    raise ValueError("no tile")


def full_request(w, h):
    check((w, h) in TIERS, "tier")
    n = 12*w*h
    return 192 + 3*n + 72*max(w, h) + 3*((n + 15) & ~15)


def replace(text, old, new):
    check(text.count(old) == 1, "build anchor")
    return text.replace(old, new)


def extend(text, version):
    """Extend dimension whitelist only. Never expand allocation caps."""
    check(version in (18, 20), "version")
    allowed = [(w, h) for w, h in TIERS[2:]
               if version == 20 or full_request(w, h) <= 256 << 20]
    limit = max(w*h for w, h in allowed)
    edge = max(max(size) for size in allowed)
    for old, new in (("kMaxPixels = 1000000ULL", f"kMaxPixels = {limit}ULL"),
                     ("MaxDim = 512u", f"MaxDim = {edge}u"),
                     ("MaxPixels = 512ULL * 512ULL", f"MaxPixels = {limit}ULL")):
        text = replace(text, old, new)
    for prefix in (("in.",) if version == 18 else ("in.", "")):
        suffix = "u" if version == 18 else ""

        def pair(w, h):
            return f"({prefix}width == {w}{suffix} && {prefix}height == {h}{suffix})"

        text = replace(text, pair(512, 512), " || ".join(pair(*dims) for dims in
                       [(512, 512), *allowed]))
    return text


def cpu_reference(text, dynamic):
    text = build18.adapt(text)
    text = replace(text, "kCpu17TileCount = 2u", "kCpu17TileCount = 5u")
    text = replace(text, "{37u,341u},{512u,512u}",
                   ",".join("{%du,%du}" % dims for dims in TIERS))
    if not dynamic:
        return text
    text = replace(text, "constexpr uint32_t kCpu17TileX = 12u;", "uint32_t kCpu17TileX = 12u;")
    mark = "cpu17_validate_meta(meta, tile_y);"
    rules = [f"if (meta.width == {w} && meta.height == {h}) "
             f"{{ kCpu17TileX = {reset_spacing(w,h)[0]}; tile_y = {reset_spacing(w,h)[1]}; }}"
             for w, h in TIERS]
    return replace(text, mark, "\n".join([mark, *rules]))
