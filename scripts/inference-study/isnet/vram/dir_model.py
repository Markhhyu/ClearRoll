"""Counterfactuals in full-size *ordinary* planes, never observations or startup credits."""
from allocation_model import frame
from ladder import check

# Dual-radius, spatial effects enabled, 35 mm. In this range the inter-layer
# mixture takes the IIR path. Include its input even in later components.
SIZES = ((4000, 3000), (6000, 4000), (6562, 4374), (6563, 4374), (7008, 4672))


def model(dims, consume=False):
    check(dims in SIZES and type(consume) is bool, "scope")
    layout = frame(*dims)
    fir = layout["sameKernel"] == "FIR"
    plane = layout["plane"]
    live = {"cmy", "log"}
    peaks = {}

    def acquire(node, *names):
        check(not live.intersection(names), "live alias")
        live.update(names)
        if len(live) > len(peaks.get(node, ())):
            peaks[node] = sorted(live)

    def apply(node, correction, output):
        acquire(node, "logTmp")
        acquire(node, output)
        live.remove("logTmp")
        live.remove(correction)

    def diffusion(node, src, out):
        # First component's zero and later components' accumulator occupy
        # the same role. Neither overwrites an input that's still read.
        acquire(node, "acc")
        if fir and src == "same":
            acquire(node, "vertical")
            if consume:
                live.remove(src)
        acquire(node, out)
        live.discard("vertical")
        live.remove("acc")
        live.discard(src)

    for i in (1, 2):
        acquire(f"branches{i}", "same", "inter")
        if i == 1:
            acquire("sum0", "tot0")
            apply("apply1", "tot0", "flat")
        else:
            live.remove("eff")
        diffusion(f"same{i}", "same", "ds")
        diffusion(f"inter{i}", "inter", "di")
        acquire(f"sum{i}", "corr")
        live.remove("ds")
        live.remove("di")
        apply(f"apply{i+1}", "corr", f"d{i}")
        if i == 1:
            acquire("edge", "edge")
            live.remove("flat")
            acquire("eff", "eff")
            live.remove("edge")
    acquire("finish", "out")
    top = max(map(len, peaks.values()))
    return dict(kernel=layout["sameKernel"], planes=top, planeBytes=plane,
                tied=sorted(k for k, v in peaks.items() if len(v) == top), snapshots=peaks)


def pool_case(*, refs, queued, sync, barrier, existing_blocks, persistent=False):
    """One equal-size request after vertical. No other fitting block in the toy pool."""
    check(type(refs) is int and refs >= 0 and type(existing_blocks) is int and existing_blocks > 0,
          "count")
    check(all(type(flag) is bool for flag in (queued, sync, barrier, persistent)), "flags")
    eligible = not persistent and not refs and (not queued or not sync)
    check(not eligible or not queued or barrier, "missing dependency")
    return dict(reuse=eligible, blocks=existing_blocks + int(not eligible), destroy=False)


if __name__ == "__main__":
    for size in SIZES:
        for variant in (False, True):
            prediction = model(size, variant)
            print("MODEL", size, "consume", variant, prediction["planes"], prediction["tied"])
