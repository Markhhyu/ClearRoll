"""Offline checks for aggregate IIR counters, no process or device entry."""
from math import isfinite

import ladder as L
from ladder import check
import tiers24 as plan


def schedule(index):
    check(type(index) is int and 0 <= index < len(plan.TIERS), "tier")
    arms = ("20", "host") if plan.TIERS[index][0] == 2048 else ("18", "20", "host", "device")
    qualification = [(a, m, "qualification") for a in arms for m in ("exact", "reset-x", "reset-y")]
    return (qualification + [(a, "exact", "forward") for a in arms]
            + [(a, "exact", "reverse") for a in reversed(arms)])


def counters(s, arm):
    """Project the two host protocols into a common numerical record."""
    if arm in ("18", "20"):
        b = s["dir21_breakdown"]
        return dict(upload=b["write_transfer_bytes"], read=b["read_transfer_bytes"],
                    submits=b["submissions"], unpackCalls=b["host_unpack_calls"],
                    unpackBytes=b["host_unpack_bytes"], packMs=b["host_pack_ms"],
                    unpackMs=b["host_unpack_ms"], waitMs=b["pure_wait_ms"],
                    submitMs=b["submit_to_wait_ms"], drainMs=None,
                    external=None if arm == "18" else b["external_full_frame_bytes"])
    t = s["timing"]
    return dict(upload=s["transfer"]["upload_bytes"], read=s["transfer"]["readback_bytes"],
                submits=s["sync"]["submissions"], unpackCalls=s["unpack"]["host_unpack_calls"],
                unpackBytes=s["unpack"]["host_unpack_bytes"], packMs=t["host_pack_ms_total"],
                unpackMs=t["host_unpack_ms_total"], waitMs=t["fence_wait_ms_total"],
                submitMs=t["elapsed_ms"], drainMs=s["drain"]["drain_ms"],
                external=s["external_arrays_bytes"])


def project(entry):
    s, row = entry["stats"], entry["row"]
    sample = row["sample"]
    return dict(arm=entry["arm"], mode=entry["mode"], phase=entry["phase"],
                proof=entry["proof"], tile=[s["tile_x"], s["tile_y"]],
                alloc=[[a["requested_bytes"], a["allocation_bytes"]] for a in s["allocs"]],
                total=s["device_memory_peak_bytes"], local=s["device_local_peak_bytes"],
                serialization=s.get("write_final_output_serialization_bytes"),
                first=row["first"], gap=sample["gapMs"], pidPeak=sample["peak"],
                working=sample["working"], shared=sample["shared"], free=sample["free"],
                wallMs=row["wallMs"], processMs=round(1000*sample["elapsedSec"]),
                **counters(s, entry["arm"]))


def expected(arm, w, h):
    from iir24 import iir24
    p = 12*w*h
    if arm == "18":
        return 2*p+96, p, 1, p, 1
    if arm == "20":
        tx, ty = plan.reset_spacing(w, h)
        nx, ny = (w-1)//tx+1, (h-1)//ty+1
        commands = 2*(nx+ny)
        return 5*p+96, 4*p, commands, 4*p, commands-2*(nx//2)-ny//2
    k = iir24.tile_plan(w, h, 85, arm)["chunk_count"]
    trips = k-1 if arm == "host" else 0
    extra = 72*w*trips
    return 3*p+96+extra, p+extra, k+trips, p+extra, 2*k


def replay_stopped(group):
    index = group["index"]
    order = schedule(index)
    w, h = plan.TIERS[index]
    proofs, peaks = {}, {}
    check(index == 0 and group["passed"] is False and group["released"] is True
          and type(group["exit"]) is int and group["exit"] == 1, "not the excluded tier")
    free = group["lastFree"]
    check(len(free) == 4 and all(type(x) is int and x >= 4096 for x in free), "regular")
    jitter = max(free)-min(free)
    check(jitter > 256, "stop missing")
    rows = group["rows"]
    check(len(rows) == group["hosts"] == 13 and 0 < group["gateSeconds"] < 900, "prefix")
    check(sum(x["processMs"] for x in rows) <= 1000*group["gateSeconds"]+len(rows), "batch")
    for (arm, mode, phase), row in zip(order[:13], rows, strict=True):
        check(set(row) == set("""arm mode phase proof tile alloc total local serialization first
              gap pidPeak working shared free wallMs processMs upload read submits unpackCalls
              unpackBytes packMs unpackMs waitMs submitMs drainMs external""".split()), "fields")
        check([arm, mode, phase] == [row[k] for k in ("arm", "mode", "phase")], "schedule")
        for key, val in row.items():
            if key not in ("arm", "mode", "phase", "proof", "tile", "alloc"):
                if ((key == "drainMs" and arm in ("18", "20")) or
                        (key in ("external", "serialization") and arm == "18")):
                    check(val is None, "unobserved counter")
                else:
                    check(type(val) in (int, float) and isfinite(val) and val >= 0, key)
        check(0 < row["first"] <= 1000 and 0 < row["gap"] <= 1000 and
              0 < row["pidPeak"] <= 6144 and 0 < row["working"] <= 6144 and
              row["shared"] <= 2048 and row["free"] >= 1536, "sample")
        # V18 stages input before READY. Submit already includes the wait.
        covered = row["unpackMs"] + row["submitMs"]
        if arm != "18":
            covered += row["packMs"]
        if arm in ("host", "device"):
            covered += row["drainMs"]
        check(covered <= row["wallMs"], "covered time")
        check(row["waitMs"] <= row["submitMs"] <= row["wallMs"] and
              row["wallMs"]+7450 <= row["processMs"]+1 <= 100001, "clock")
        check(all(type(x) is type(y) is int and 0 < x <= y for x, y in row["alloc"]), "allocation")
        total = sum(y for _, y in row["alloc"])
        check(0 < total == row["total"] <= (256 << 20 if arm == "18" else plan.CAP)
              and 0 < row["local"] <= total, "budget")
        peaks[arm] = max(peaks.get(arm, 0), total)
        if arm != "18":
            p = 12*w*h
            extra = row["read"]-p if arm == "host" else 0
            check(row["external"] == (3*p if arm == "20" else 2*p+extra)
                  and row["serialization"] == p, "external arrays")
        check(tuple(row[k] for k in ("upload", "read", "unpackCalls", "unpackBytes", "submits"))
              == expected(arm, w, h), "traffic")
        tile = (12, 85) if arm == "18" else plan.reset_spacing(w, h)
        check(row["tile"] == list(tile), "spacing")
        p = row["proof"]
        key = (tile, mode)
        check(proofs.setdefault(key, p) == p, "inconsistent proof")
        check(p["words"] == 3*w*h and 0 <= p["different"] <= p["words"]
              and (p["different"] == 0) == (mode == "exact"), "words")
        for axis, size, step in zip("xy", (w, h), tile, strict=True):
            q = p[axis]
            seams = (size-1)//step
            check((q["seams"], q["tail"]) == (seams, size-seams*step) and
                  q["tailWords"] == q["tail"]*(3*w*h//size), "tail")
            check(0 <= q["tailChanged"] <= min(q["tailWords"], p["different"]) and
                  0 <= q["minChangedSides"] <= p["different"], "seam")
            if mode == "reset-"+axis:
                check(q["minChangedSides"] > 0, "inactive negative control")
        check(p["different"] == {"exact": 0, "reset-x": 37851, "reset-y": 31533}[mode],
              "control count")
    return dict(sealed=True, promoted=False, completedPairs=0, hosts=len(rows),
                rangeAtLeastMiB=jitter, firstLate=sum(r["first"] > 250 for r in rows),
                peakAllocationBytes=peaks)


if __name__ == "__main__":
    print(replay_stopped(L.read(L.HERE / "measurements24.json")))
