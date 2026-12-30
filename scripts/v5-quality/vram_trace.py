"""Shared process telemetry and whole-card recovery checks for R-05."""
from cell import check
from replay import number


def alive(row, key):
    item = row["accounts"][key]
    return item["known"] and item["before"] and item["after"]


def telemetry(rows):
    previous = rows[0]["ts_mono_s"] - rows[0]["gap_s"]
    for r in rows:
        a = r["accounts"]
        check(previous <= number(a["start"]) <= number(a["pdh"]) <= number(a["end"])
              <= r["ts_mono_s"] and number(a["adapter"]) > 0, "meter_window")
        previous = r["ts_mono_s"]
        for key in ("target", "worker"):
            role = a[key]
            check(all(type(role[k]) is bool for k in ("known", "before", "after"))
                  and (role["known"] or not (role["before"] or role["after"]))
                  and (role["dedicated"] is None) == (role["shared"] is None), "meter_instance")
            if role["dedicated"] is not None:
                check(role["known"] and min(number(role[k]) for k in ("dedicated", "shared")) >= 0,
                      "meter_value")


def recovery_points(rows, scans):
    exits = [i for i, r in enumerate(rows) if r["exit_code"] is not None]
    check(len(exits) == 2 and exits[1] == exits[0] + 1, "exit_pair")
    first = rows[exits[0]]["ts_mono_s"]
    fresh = rows[exits[1]+1:]
    peak = max(r["vram_used_mib"] for r in rows[:5])
    # Pre-admission, one check per recovery candidate, one before final confirmation.
    check(len(fresh) >= 4 and len(scans) == len(fresh)
          and scans[0][0] < rows[0]["ts_mono_s"] and scans[0][1] is True, "job_checks")
    for i, (when, clear) in enumerate(scans[1:]):
        check(fresh[i]["ts_mono_s"] <= number(when) <= fresh[i+1]["ts_mono_s"]
              and type(clear) is bool, "job_time")
    return first, fresh, peak


def drain(rows, scans):
    first, fresh, peak = recovery_points(rows, scans)
    check(all(s[1] for s in scans[-3:]) and all(r["vram_used_mib"] <= peak+128 for r in fresh[-4:])
          and all(not r["accounts"][k]["after"] for r in fresh for k in ("target", "worker"))
          and fresh[-1]["ts_mono_s"] - first < 5, "recovery")
    return dict(idle=peak, fresh=len(fresh), tail=[r["vram_used_mib"]-peak for r in fresh],
                final_s=fresh[-1]["ts_mono_s"]-first)


def verify_lifetimes(rows, desc, luid, worker, target, host):
    from cross_cell import signature

    telemetry(rows)
    check(all(type(p[k]) is int and p[k] > 0 for p in (worker, target) for k in ("pid", "birth"))
          and worker["pid"] != target["pid"] == host["pid"], "process_keys")
    ended = host["started"] + host["seconds"]
    check(host["started"] <= number(target["ready"]) < ended, "host_ready")
    hot = []
    returned = False
    for i, r in enumerate(rows):
        a = r["accounts"]
        known = a["target"]["known"]
        check(a["worker"]["known"] == (i >= 5) and (not known or i >= 5)
              and r["binding"] == signature([desc, luid, worker if i >= 5 else None,
                                            target if known else None]), "process_binding")
        if known:
            check(target["ready"] <= a["start"], "target_window")
        if alive(r, "target"):
            check(alive(r, "worker") and a["end"] <= ended, "lifetime")
            value = a["target"]["dedicated"]
            if value is not None and value > 0:
                hot.append(r["seq"])
        if a["start"] > ended:
            check(known and not a["target"]["before"] and not a["target"]["after"],
                  "target_exit")
            returned = True
    check(returned and any(b-a == 1 for a, b in zip(hot, hot[1:])), "host_invisible")


def verify_accounts(rows, scans, desc, luid, worker, target, host):
    verify_lifetimes(rows, desc, luid, worker, target, host)
    drain(rows, scans)


def tail_agreement(rows):
    """Describe coincident decreases, without identifying processes or netting their memory."""
    accounts = [r["accounts"] for r in rows]
    # vram_meter.select bounds the original byte counts below 2**53.
    check(all(0 <= number(v) < 2**33 for a in accounts for v in a["other"].values()),
          "background_mib")
    common = set.intersection(*(set(a["other"]) for a in accounts))

    def drops(values):
        x, y, z = map(number, values)
        return x-y, y-z

    tail = accounts[-3:]
    adapter = drops(a["adapter"] for a in tail)
    count = 0
    if min(adapter) > 0:
        count = sum(drops(a["other"][k] for a in tail) == adapter for k in common)
    return len(common), count, adapter
