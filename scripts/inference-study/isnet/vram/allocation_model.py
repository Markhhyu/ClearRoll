"""Source-level payload scenarios for this study, never a launch decision.

Large RGB buffers use three float32 channels. Sizes are request bytes, not
allocator blocks, residency or sampled peaks. See ISNET-ALLOCATION.md.
"""

import json
import math

import ladder as L
import replay_staged

MIB = 1 << 20


def bayer(w, h, clipped):
    """Sensor order, full-size PV2 RCD with defringe and positive white levels."""
    L.number(w, 9, 65535, True)
    L.number(h, 9, 65535, True)
    L.check(type(clipped) is bool, "clipped")
    mosaic = (2 * w * h + 3) & ~3
    rgb = 12 * w * h
    # engine.cpp:987-1019. Reflected halos are capped at sensor height.
    strip = w * (12 * min(h, 260) + 16 * min(h, 272))
    recovered = 4 * w * min(h, 280)
    levels = []
    if clipped:
        for cell in (4, 8, 16, 32, 64):
            levels.append(16 * math.ceil(w / cell) * math.ceil(h / cell))
            if levels[-1] == 16:
                break
    # Coarse->fine. Only the previous solution survives the transition.
    guide = max((sum(levels[:i + 1]) + 2 * size +
                 (levels[i + 1] if i + 1 < len(levels) else 0)
                 for i, size in enumerate(levels)), default=0)
    # The recovery strip starts after the guide solve. Never sum their peaks.
    finish = recovered + (levels[0] if levels else 0)
    return dict(mosaic=mosaic, rgb=rgb, strip=strip, guideSolve=guide,
                recoveryWithGuide=finish, openPayload=mosaic + rgb + strip + max(guide, finish))


def frame(w, h):
    """One uncropped frame. Dual DIR, 35 mm, spatial effects enabled."""
    L.number(w, 9, 65535, True)
    L.number(h, 9, 65535, True)
    edge = max(w, h)
    def tier(long_edge):
        if edge <= long_edge:  # tier_image aliases the full-size source
            return 0
        scale = long_edge / edge
        return 12 * max(1, int(w * scale)) * max(1, int(h * scale))

    preview, meter = tier(3400), tier(1600)
    tier_sources = preview + meter
    p = 12 * w * h
    packed = (6 * w * h + 3) & ~3
    # pipeline.cpp:2036-2076, blur.cpp:247-281. At the same-layer
    # mixture the other branch is live. At the inter-layer mixture it
    # has been replaced by the same-layer result. No two mixtures overlap.
    sigma = 16 * edge / 35000
    fir = sigma < 3
    fixed = ("source", "cmy", "log", "same", "inter", "flat")
    planes = len(fixed) + 2 + int(fir)  # accumulator, output, optional vertical temp
    # V2141-2156 ignores persistent buffers when tracking requested-live
    # bytes. The source in "fixed" is persistent; the remaining faces are not.
    return dict(plane=p, previewSource=preview, meterSource=meter,
                sameSigma=sigma, sameKernel="FIR" if fir else "IIR",
                dirPlanes=planes, dirPayload=planes * p + tier_sources,
                dirPool=(planes - 1) * p, retained=3 * p + tier_sources,
                viewPair=5 * p + tier_sources, pack=4 * p + tier_sources + packed, packed=packed)


def scenarios():
    data = L.read(L.HERE / "staged.json")
    audited = replay_staged.replay(data)
    L.check(audited["stoppedAt"] == "png33", "history")
    result = {}
    for i, (w, h) in enumerate(L.DIMS[:3]):
        model = frame(w, h)
        item = dict(kernel=model["sameKernel"], sigma=model["sameSigma"],
                    planes=model["dirPlanes"], **{k: model[k] / MIB for k in
                    ("plane", "previewSource", "meterSource", "dirPayload", "dirPool",
                     "retained", "viewPair", "pack", "packed")})
        # At the 3400 tier, same-layer FIR has nine faces including its
        # tier input. Count Q only there, alongside the full source and M.
        item["previewDir"] = item["plane"] + 9 * item["previewSource"] + item["meterSource"]
        if i < 2:
            row = data["tiers"][i]["row"]
            item.update(oldHeap=row["heapPeak"], oldPID=row["peak"], oldPreview=row["renderPeak"],
                        oldExportSettled=row["export"],
                        heapMinusScenario=row["heapPeak"] - item["dirPayload"],
                        oldCardDrop=row["preflightFree"] - row["free"])
        result[L.LABELS[i]] = item
    for clipped in (False, True):
        result["bayerGuide" if clipped else "bayerNoGuide"] = {
            k: value / MIB for k, value in bayer(*L.TARGET, clipped).items()}
    return result


if __name__ == "__main__":
    print(json.dumps(scenarios(), indent=2))
