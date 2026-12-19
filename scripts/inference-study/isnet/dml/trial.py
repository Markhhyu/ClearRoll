"""Lead's Windows measurement driver. Never print child output or untrusted labels."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import time

import numpy as np

import host
import quality
import replay
from replay import check
import telemetry

MODEL = Path(__file__).resolve().parents[4] / "engine/resources_product/segmentation/isnet-general-use.onnx"
STAGES = "preprocessMs runSyncMs normalizeMs maskSdfMs fullCallMs".split()


def pins(ort):
    for path, digest in [
        (ort / "onnxruntime.dll", "e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40"),
        (ort / "DirectML.dll", "9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1"),
        (MODEL, "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a")
    ]:
        with path.open("rb") as stream:
            check(hashlib.file_digest(stream, "sha256").hexdigest() == digest)


def adapter(r):
    dx = r["dxgi"]
    a = dx["adapters"][0]
    check(dx["ok"] and a["index"] == 0 and not a["isSoftware"]
          and (a["vendorId"], a["deviceId"]) != (0x1414, 0x8c)
          and not any(t in a["description"].lower() for t in ("basic render driver", "warp"))
          and a["luid"] == dx["requestedAdapterLuid"])
    return ((a["luidHigh"] & 0xffffffff) << 32) | a["luidLow"]


def identity(r, pid, ep, mode, order):
    s, rt, total = r["session"], r["runtime"], r["summary"]
    provider = "CPU" if ep == "cpu" else "DirectML"
    check(r["processId"] == pid and r["status"] == "ok" and r["selfChecks"]["ok"])
    check((r["ep"], r["mode"], r["order"]) == (ep, mode, order))
    check(rt["ortVersion"] == "1.24.4" and rt["ortApiRequested"] == rt["ortApiVersion"] == 24
          and rt["loadedFromOrtDir"] and rt["ortModuleVerified"])
    check(r["model"]["kind"] == "isnet" and r["model"]["bytes"] == MODEL.stat().st_size)
    check(s["opened"] and s["provider"] == provider and not s["sessionFallbackOccurred"]
          and s["allowFallback"] == (ep == "auto") and s["epRequestConfig"] == ("" if ep == "auto" else ep)
          and len(s["sessionCreates"]) == 1 and s["sessionCreates"][0]["ok"])
    check(s["effectiveIntraThreads"] == r["hardwareConcurrency"])
    check(not any(r["env"][k] for k in ("threadsEnvSet", "epEnvSet", "deviceEnvSet",
                                         "retouchCacheDirSet", "optLevelEnvSet")))
    check(all(o["called"] and o["ok"] for o in s["setters"].values()))
    check([s["setters"][k]["value"] for k in ("intraOp", "interOp", "graphOpt")]
          == [r["hardwareConcurrency"], 1, 1])
    if ep != "cpu":
        check(s["requestedDeviceId"] == 0 and rt["directmlLoaded"] and rt["directmlFromOrtDir"])
        check(rt["directmlVersion"].split(".")[:3] == ["1", "15", "4"])
        check(all(o["called"] and o["ok"] for o in s["dmlOptions"].values()))
    check(r["timing"]["profilingEnabled"] == (mode in ("profile", "strict")))
    check(mode != "measure" or r["timing"]["validForPerformance"])
    check(len(r["calls"]) == total["actualRunAttempts"] == total["actualRunSuccesses"] == len(order))
    check(total["ellipseFallbacks"] == total["fallbackAttempts"] == 0)
    for i, c in enumerate(r["calls"]):
        check(c["position"] == i and c["imageId"] == int(order[i]))
        check(c["runSucceeded"] and c["runAttemptsDelta"] == c["runSuccessesDelta"] == 1
              and c["actualRunSuccessesTotal"] == i + 1 and not c["ellipseSubstituted"]
              and not c["midRunFallbackOccurred"] and not c["fallbackAttemptsDelta"])
        check(c["providerBefore"] == c["providerAfterRun"] == c["providerAfterCall"] == provider)
    if mode in ("profile", "strict"):
        p = r["profile"]
        check(p["parseOk"] and p["totalNodes"] > 0 and not p["otherNodes"])
        if ep != "cpu":
            check(p["dmlNodes"] and p["dmlNodeDurUs"] > 0)
        else:
            check(p["cpuNodes"] and not p["dmlNodes"])


def extract(r, watch):
    ep, calls = r["ep"], r["calls"]
    device = ep != "cpu"
    g = watch["gpu"][0]
    hw = g.get(adapter(r), {}) if device else {}
    check(all(not v.get("ticks") and not v.get("engine") for k, v in g.items() if not device or k != adapter(r)))
    row = dict(ep=ep, provider=r["session"]["provider"], created=r["session"]["openMs"],
               n=len(calls), runs=r["summary"]["actualRunSuccesses"], deviceMatch=device,
               cached=False, fallback=False, reuse=sum(c["bufferReused"] for c in calls),
               release=r["session"]["releaseMs"],
               working=[c["timing"]["workingSetBytes"] / telemetry.MiB for c in calls],
               calls=[[c["timing"][k] for k in STAGES] for c in calls])
    row.update({k: watch[k] for k in watch if k not in ("gpu", "cancelMs")})
    row.update({k: hw.get(k) for k in telemetry.GPU})
    replay.validate(row, ep, len(calls))
    return row


class Study:
    def __init__(self, root, build, probe, ort, stop):
        pins(ort)
        self.root, self.build, self.probe, self.ort = root, build, probe, ort
        self.stop, self.end = stop, time.monotonic() + 3600
        self.monitor = telemetry.Monitor()
        self.inputs = root / "inputs"
        self.inputs.mkdir()

    def guard(self, other=None):
        telemetry.exclusive(*([other.pid] if other else []))
        check(not self.stop.exists() and time.monotonic() < self.end)

    def run(self, tag, ep, order, mode="measure", other=None, cancel=None,
            inputs=None, ort=None, model=None, reject=False):
        self.guard(other)
        work = self.root / tag
        work.mkdir()
        out = work / "out"
        start = time.perf_counter()
        proc = subprocess.Popen([self.probe, ort or self.ort, model or MODEL,
                                 inputs or self.inputs, out, order, ep, mode],
                                cwd=work, env=telemetry.env(work), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            data = self.monitor.wait(proc, start, self.stop, other, cancel)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        self.guard(other)
        if cancel:
            check(data["cancelMs"] is not None and data["cancelMs"] <= 5000 and proc.returncode != 0)
            return data
        if reject:
            check(0 < proc.returncode <= 4)
            return proc.returncode
        check(proc.returncode == 0)
        report = json.loads((out / "report.json").read_bytes(), object_pairs_hook=replay.unique)
        if mode != "invalid":
            identity(report, proc.pid, ep, mode, order)
        else:
            s = report["session"]
            check(s["requestedDeviceId"] == 15 and s["provider"] == "CPU"
                  and s["sessionFallbackOccurred"] and report["summary"]["actualRunSuccesses"] == len(order))
        return report, data, out

    def prepare(self, photos, raw, real):
        rgb, rows = [], []
        for i, file in enumerate(photos):
            self.guard()
            work = self.root / f"src{i}"
            work.mkdir()
            with host.Host(self.build, work, self.ort, MODEL, self.stop) as h:
                opened = h.open(file)
                check(h.raw == raw)
                w, ht, payload, ms, _ = h.view(1, source=True)
                start = time.perf_counter()
                pixels = np.frombuffer(payload, np.uint8).reshape(ht, w, 4)
                image = pixels[:, :, :3].astype(np.float32) / np.float32(255)
                prep = (time.perf_counter() - start) * 1000
            rows.append([opened, ms, prep, (time.perf_counter() - h.start) * 1000])
            if real:
                image.tofile(self.inputs / f"{i}.f32")
                (self.inputs / f"{i}.txt").write_text(f"{w} {ht} 1\n", encoding="ascii")
                rgb.append(image)
        return rgb, [replay.stats(col) for col in zip(*rows)]

    def singles(self, photos):
        rows = {ep: [] for ep in ("auto", "cpu", "dml")}
        for i, photo in enumerate(photos):
            eps = list(rows)
            for ep in eps[i % 3:] + eps[:i % 3]:
                self.guard()
                work = self.root / f"host{i}{ep}"
                work.mkdir()
                with host.Host(self.build, work, self.ort, MODEL, self.stop, ep) as h:
                    opened = h.open(photo)
                    def local_memory():
                        g = telemetry.readings(self.monitor.query, [h.proc.pid])[h.proc.pid]
                        readings = [x["local"] for x in g.values() if "local" in x]
                        return sum(readings) if readings else None
                    before = local_memory()
                    elapsed = h.subject()
                    after = local_memory()
                    telemetry.check_modules(h.proc, self.ort, ep != "cpu")
                total = (time.perf_counter() - h.start) * 1000
                rows[ep].append([opened, elapsed, total, *h.segment_times(ep),
                                 h.peak / telemetry.MiB, before, after])
        return {ep: [replay.stats(col) if None not in col else None for col in zip(*data)]
                for ep, data in rows.items()}

    def paired(self, rgb, real):
        rows, outputs, seen = [], [], {}
        jitter = Counter()
        for i, ep in enumerate(replay.plan(real)):
            if i:
                time.sleep(1)
            order = replay.image_order(i, len(rgb), real)
            r, data, out = self.run(f"arm{i}", ep, order)
            rows.append(extract(r, data))
            specs = {s["id"]: s for s in r["inputs"]}
            values = []
            hashes = {}
            for j, key in enumerate(map(int, order)):
                spec = specs[key]
                h, w = rgb[key].shape[:2]
                scale = min(1., 384 / max(w, h))
                dims = int(h * scale + .5), int(w * scale + .5)
                check((spec["height"], spec["width"], spec["encoded"]) == (h, w, int(real)))
                check((spec["workingHeight"], spec["workingWidth"]) == dims)
                arrays = quality.read(out, j, dims)
                digest = tuple(hashlib.sha256(v).digest() for v in arrays)
                check(hashes.setdefault(digest[0], key) == key)
                if seen.setdefault((ep, key), digest) != digest:
                    jitter[ep] += 1
                values.append((key, j, dims))
            outputs.append((out, values))
        replay.summary(rows, real)
        # Read each comparison back only after the entire timing block.
        def fetch(index):
            out, values = outputs[index]
            for key, j, dims in values:
                yield key, quality.read(out, j, dims)

        comparisons = []
        reference = dict(fetch(1))
        for i in range(1, len(rows) - 1, 2):
            a, b = (i, i + 1) if rows[i]["ep"] == "cpu" else (i + 1, i)
            for (x, cpu), (y, dml) in zip(fetch(a), fetch(b), strict=True):
                check(x == y)
                comparisons.append(("dml", x, quality.compare(cpu, dml, rgb[x], real)))
        for i in (0, -1):
            for key, vals in fetch(i):
                comparisons.append(("auto", key, quality.compare(reference[key], vals, rgb[key], real)))
        self.guard()
        return rows, aggregate(comparisons), dict(jitter)


def aggregate(comparisons):
    results = {}
    for label in ("auto", "dml"):
        worst, counts, failed, strata = {}, Counter(), Counter(), {}
        bad = set()
        for ep, key, (area, metrics, issues) in comparisons:
            if ep != label:
                continue
            strata[key] = area
            for k, v in metrics.items():
                choose = min if k in ("iou", "boundaryIoU") else max
                worst[k] = choose(worst.get(k, v), v)
                counts[k] += 1
            if issues:
                bad.add(key)
                failed.update(issues)
        results[label] = dict(worst=worst, count=dict(counts), failures=dict(failed),
                              failedImages=len(bad), strata=dict(Counter(strata.values())))
    return results
