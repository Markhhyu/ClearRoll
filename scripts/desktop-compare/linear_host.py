"""Windows-only J641 research controls. Never enter the product process."""
from pathlib import Path
import json
import re
from time import perf_counter as now

from instant_host import Photo, check, config, digest, elapsed, guarded, INPUT, POST, tiff_id
from exact_nav import solve

EDIT, VISIT = "PEGX", "NFSC"


class Linear(Photo):
    def __init__(self, cfg, folder, arm, bank=None, diagnostic=False):
        super().__init__(cfg, folder, "P" if arm in EDIT else "N")
        self.arm, self.bank, self.diag = arm, bank, diagnostic
        self.install = Path(cfg["host"]).parents[4] / "resources"
        check(self.install.is_dir() and arm in EDIT+VISIT+"W", "lab setup")

    def launch(self, resources, env):
        for k in list(env):
            if k.startswith("CLEARROLL_J641_"):
                del env[k]
        if self.arm in "EX":
            env["CLEARROLL_J641_EV"] = "1"
            if self.diag:
                env["CLEARROLL_J641_EV_COUNT"] = "1"
        if self.arm in "GX":
            env["CLEARROLL_J641_GPU"] = "1"
            if self.diag:
                env["CLEARROLL_J641_GPU_TRACE"] = "1"
        if self.arm in "FSCW":
            env["CLEARROLL_J641_RAW"] = dict(F="parallel", S="active", C="load", W="store")[self.arm]
        if self.arm in "CW":
            env["CLEARROLL_J641_DIR"] = str(self.bank.resolve(strict=True))
        return super().launch(resources, env)


def raw_marks(log):
    result = []
    for line in log:
        if line.startswith("J641 tile "):
            m = re.fullmatch(r"J641 tile code=(\d+) rows=(\d+) workers=(\d+) ms=([\d.]+)",line)
            check(m, "tile record")
            result.append(dict(code=int(m[1]), rows=int(m[2]), workers=int(m[3]), ms=float(m[4]), source=0., size=0))
        if line.startswith("J641 raw "):
            m = re.fullmatch(r"J641 raw (store|hit|miss) code=(\d+) ms=([\d.]+) source_ms=([\d.]+) bytes=(\d+)",line)
            check(m, "cache record")
            result.append(dict(event=m[1], code=int(m[2]), rows=0, ms=float(m[3]),
                               source=float(m[4]), size=int(m[5])))
    return result


def capture(h, tier="live"):
    f = h.frame(tier)
    data = h.snapshot(f["slot"])
    h.release(f["slot"])
    return digest(data)


def check_path(h, arm):
    lines = h.host.stderr
    ev = lines.count("J641 ev hit")
    seed = lines.count("J641 ev seed")
    gpu = lines.count("J641 gpu hit")
    counts = [tuple(map(int,line.split()[-1].split("/"))) for line in lines if line.startswith("J641 ev pixels ")]
    dispatch = [line.split()[3] for line in lines if line.startswith("J641 gpu dispatch ")]
    check(all(0 <= a <= n and n > 0 for a,n in counts), "pixel count")
    return dict(ev=ev, seed=seed, gpu=gpu, counts=counts, print=lines.count("P527 print constants"),
                mini=sum(k.startswith("spk_minilab_j641") for k in dispatch),
                scan=sum(k.startswith("spk_spectral_epilogue_j641") for k in dispatch))


def probe(path, out, modes):
    cfg = config(path)
    out.mkdir()
    refs = json.loads((path.parent/"oracle/marks.json").read_text())
    bank = out/"bank"
    bank.mkdir()
    for a in modes.name:
        f = out/a
        f.mkdir()
        with Linear(cfg, f, a, bank, True) as h:
            h.acquire("A")
            matched = [capture(h) == refs["A"]["start"]["whole"]]
            if a in EDIT:
                for i in (0, 4, 14, 47, 72, 90):
                    h.update(INPUT[i], 2400, True)
                    matched.append(capture(h) == refs["A"][f"H{i}"]["whole"])
            matched.append(capture(h,"full") == refs["A"]["end" if a in EDIT else "full"]["whole"])
            h.finish()
        print(a, "equal",sum(matched),len(matched),raw_marks(h.host.stderr),check_path(h,a),flush=True)


if __name__ == "__main__":
    guarded(probe)
