"""Numerical replay of the excluded 37 x 341 tier. No device entry."""
import ladder as L
from ladder import check, number
from archived_sample25 import archived_sample, archived_partial
import proof25
import verify25 as v

TIMES = ("host_pack_ms", "host_unpack_ms", "host_map_ms", "host_unmap_ms",
         "submit_to_wait_ms", "pure_wait_ms", "total_cost_ms")


def project(entry):
    stats = entry["stats"]
    b = stats["dir21_breakdown"]
    check(entry["arm"] == "18" and not b["stream_wall_available"], "baseline")
    return dict(mode=entry["mode"], row=entry["row"], proof=entry["proof"],
                blocks=[[a["requested_bytes"], a["allocation_bytes"]] for a in stats["allocs"]],
                total=stats["device_memory_peak_bytes"], local=stats["device_local_peak_bytes"],
                upload=b["write_transfer_bytes"], read=b["read_transfer_bytes"],
                pack=b["host_pack_bytes"], unpack=b["host_unpack_bytes"],
                submits=b["submissions"], fences=b["fence_waits"],
                times={k: b[k] for k in TIMES}, drain=None, recompute=None)


def audit_prefix(e, guard, ref):
    r = e["row"]
    check(r["instant"] == guard["final_instantaneous"] and
          r["checks"] == guard["regular"] and r["mode"] == e["mode"], "binding")
    archived_sample(r, guard, r["sample"])
    check(e["proof"] == ref, "CPU reference")
    expected = v.baseline_expect("18", 37, 341)
    check(sorted(b[0] for b in e["blocks"]) == sorted(expected["req"]), "requests")
    for requested, actual in e["blocks"]:
        number(actual, requested, 256 << 20, True)
    check(sum(b[1] for b in e["blocks"]) == e["total"] == 933200 and
          0 < e["local"] <= e["total"], "allocation")
    check(e["upload"] == e["pack"] == 302904 and e["read"] == e["unpack"] == 151404
          and e["submits"] == e["fences"] == 1, "work")
    check(e["drain"] is e["recompute"] is None, "unmeasured")
    t = e["times"]
    for k in TIMES:
        number(t[k], 0, r["process_ms"] if k in ("host_pack_ms", "total_cost_ms") else r["wallMs"])
    check(0 < t["pure_wait_ms"] <= t["submit_to_wait_ms"] and
          abs(sum(t[k] for k in TIMES[:5]) - t["total_cost_ms"]) < 1e-6, "nested")
    return [r[k] for k in ("first", "gapMs", "tailMs", "wallMs", "process_ms")]


def replay(data, cpu):
    proof25.replay(cpu)
    check(data["index"] == 0 and data["hosts"] == 4 and data["valid"] == 0 and
          data["passed"] is data["promotion"] is False and data["exit"] == 1 and
          data["clean"] is data["released"] is data["postCheck"] is True, "stop")
    v.validate_prescreen(data["scan"])
    schedule = v.batch_plan(0)["schedule"]
    for l, spec in zip(data["launches"], schedule[:4], strict=True):
        c = l["launch_checks"]
        check(l["complete"] is c["complete"] is True and l["error"] is None and
              l["instant"] == c["final_instantaneous"] and c["pre"] == c["low"] and
              l["index"] == spec["order"] and all(l[k] == spec[k] for k in spec), "order")
        v.validate_locked_prestart({k: c[k] for k in ("regular", "interim", "sensors")},
                                   l["instant"], c["low"])
    rows = []
    for e, l in zip(data["prefix"], data["launches"][:3], strict=True):
        check(e["mode"] == l["mode"], "mode")
        rows.append(audit_prefix(e, l["launch_checks"], cpu[0]["18"][e["mode"]]))
    p = data["partial"]
    archived_partial(p)
    check(data["reason"] == "ownership" and data["location"] == "second-verify" and
          data["secondary"] == [] and data["childExit"] == 0 and p["stage"] == "child", "failure")
    check(all(p[k] is None for k in ("gapMs", "tailMs", "process_ms", "summary_clock_ms")),
          "unavailable")
    check(250 < p["first"] <= 1000 and 6000 <= p["ready_wait_ms"] <= p["g_start_ms"] and
          abs(p["start_to_wait_ms"] - p["g_start_ms"] - p["wallMs"]) < .001 and
          p["drained_wait_ms"] >= 1450 and p["start_to_wait_ms"] + p["drained_wait_ms"]
          <= p["x_send_ms"] <= p["proc_wait_return_ms"] <= 100000, "window")
    return dict(qualificationOnly=rows, reason=data["reason"], valid=0, performancePairs=0)


if __name__ == "__main__":
    print(replay(L.read(L.HERE / "measurements25.json"), L.read(L.HERE / "cpu25.json")))
