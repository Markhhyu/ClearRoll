"""DIR-17 synthetic 12 MP crossover and idle/budget controls. Based on life15."""
from contextlib import ExitStack
import hashlib
import os
from statistics import median
import time
from unittest.mock import patch

from ladder import check

ORDER = "ABRRBA"
STATES = {"A": "000000000", "B": "011111010", "R": "011100010"}
SIZE = (4000, 3000)


def budget(pre, free):
    """Simulate a 24 MP reservation on the 12 MP test. No pressure injection."""
    check(type(pre) is type(free) is int and 4507 <= pre <= 8192 and 1536 <= free <= 8192,
          "protection")
    return pre < 6101 or free < 5019


def fixtures(work):
    from PIL import Image, ImageDraw
    paths = []
    for shift in (-600, 0, 600):
        p = work/f"ellipse{shift}.png"
        with Image.new("RGB", SIZE, (30, 128, 198)) as rgb:
            ImageDraw.Draw(rgb).ellipse((1000+shift, 375, 3000+shift, 2625), fill=(232, 172, 78))
            with p.open("xb") as f:
                rgb.save(f, format="PNG")
        paths.append(p)
    return paths


def capture(context, guard, photos, arm, basic, native, count):
    import capture_vk10
    import dir_capture as dc
    import host_cont1 as owner
    import ladder_capture as cap
    import reliable11
    build, work, ort, mon = context
    c, m, tm = cap.c, cap.m, cap.tm
    host = m.host.Host
    q = mon.query
    check(not q.error and not q.prime_error and not q.errors
          and tuple(q.counters) == tuple(tm.GPU) == ("local", "shared"), "init")
    token = owner.Owner(basic, tm.exclusive, build/"engine/host/clearroll-host.exe")
    control = arm in ("I", "Q")
    if control:
        photos = photos[:2]
    check((control or arm in STATES) and len(photos) == (2 if control else 3) and guard.floor == 4507 and guard.reserve == 1536, "plan")
    idle_key = "CLEARROLL_AI_IDLE_SECS"
    check(not any(k in os.environ for k in (idle_key, m.KEEP, dc.SYNC, dc.TIMING, dc.BUDGET)), "parent")
    states, masks, sessions = [], [], set()
    row = dict(rounds=[], windows=[], unload=[], checks=guard.points, segments=[])
    env, rpc = tm.env, host.rpc
    readings = tm.readings

    def read(query, pids):
        values = readings(query, pids)
        for dev, counts in values[pids[0]].items():
            if counts.get("local", 0) > 0:
                check(dev == guard.adapter, "adapter")
        return values

    def segment(start):
        shared = max(r[2] for r in obs.rows if r[0] >= start)
        free = min(r[1] for r in obs.device_rows if r[0] >= start)
        row["segments"].append([shared, free])
        return obs.peak(start)

    def child(folder):
        values = env(folder)
        check(m.KEEP not in values and dc.SYNC not in values and idle_key not in values, "child")
        return dict(values, **{dc.SYNC: "1"})

    def state(h):
        info = h.rpc("ai_runtime_status")[0]
        task = info["tasks"].get("subject-segmentation")
        live = task["loaded"] if task else False
        check(info["idle_timeout_secs"] == 90 and type(live) is bool and
              (control or live == (STATES[arm][len(states)] == "1")), "state")
        states.append(live)
        row["timeoutSec"] = info["idle_timeout_secs"]

    def unload(h, loaded):
        result, _, ms = h.rpc("ai_unload", task="subject-segmentation")
        check(type(result["unloaded"]) is int and result["unloaded"] == int(loaded)
              and not m.status(h)[1], "unload")
        row["unload"].append([result["unloaded"], ms])

    begin = end = 0
    calls = 0

    def measured(h, method, **kwargs):
        nonlocal begin, end, calls
        calls += 1
        if method == "mask_preview":
            begin = c.clock()
        reply = rpc(h, method, **kwargs)
        if method == "mask_preview":
            end = c.clock()
        if method == "hello" and "first" not in row:
            time.sleep(2)
            row["first"] = (obs.rows[0][0]-h.start)*1000 if obs.rows else None
            check(row["first"] and 0 < row["first"] <= 1000, "registration")
            hold(False)
        if method == "open":
            check((reply[0]["width"], reply[0]["height"]) == SIZE, "dimensions")
        if method == "mask_preview":
            row["rounds"][-1]["maskMs"] = reply[2]
        return reply

    def hold(wait=True):
        if wait:
            time.sleep(1.45)
        rows = obs.rows.copy()
        now = c.clock()
        window = capture_vk10.gate(rows, now, guard, obs)
        row["windows"].append(window)
        return median(r[1] for r in rows if now-1 <= r[0] <= now)

    with ExitStack() as stack:
        stack.enter_context(reliable11.protected(guard))
        original = host.__init__

        def started(h, *args):
            check(token.child is None, "child")
            original(h, *args)
            token.child = h.proc
            count()

        stack.enter_context(owner.checked_close(tm.launch.k))
        for obj, name, fn in ((host, "__init__", started), (host, "rpc", measured),
                              (tm, "env", child), (tm, "exclusive", token.guard), (tm, "readings", read),
                              (mon, "query", owner.CheckedQuery(q)),
                              (c, "Observation", cap.Samples),
                              (m, "current_ws", cap.f.checked_working_set)):
            stack.enter_context(patch.object(obj, name, fn))
        native()
        guard.stable()
        variant = "B" if control else arm
        with c.process(build, work, ort, mon, guard, variant, guard.floor, row) as (h, obs, folder):
            for i, photo in enumerate(photos):
                trial = {}
                row["rounds"].append(trial)
                trial["openMs"] = h.open(photo)
                check(not h.raw and h.sid not in sessions, "continuity")
                sessions.add(h.sid)
                state(h)
                trial["open"] = hold()
                start = c.clock()
                masks.append(c.infer(h, ort, arm))
                state(h)
                trial["live"] = hold()
                trial["peak"] = segment(start)
                if i == 1:
                    early = arm in ("R","I")
                    if control:
                        free = guard.free()
                        row["decision"] = [guard.pre, free]
                        early = arm == "I" or budget(guard.pre, free)
                    if early:
                        unload(h, True)
                    state(h)
                    row["before"] = hold()
                    if control:
                        row["restored"] = guard.free()
                        check(row["restored"] >= 3800, "restored")
                        check(states[-1] is (not early), "placement")
                    start = c.clock()
                    view, pixels, row["viewMs"] = h.rpc(
                        "render_view", session=h.sid, tier="preview", generation=1,
                        long_edge=1200, format="rgba16", display="srgb")
                    im = view["image"]
                    check(view["generation"] == 1 and view["tier"] == "preview"
                          and view["process_version"] == 2 and view["print_cached"] is False
                          and im["format"] == "rgba16"
                          and (im["width"], im["height"]) == (1200, 900)
                          and len(pixels) == 1200*900*8, "preview")
                    preview = hashlib.sha256(pixels).digest()
                    row["render"] = hold()
                    row["renderPeak"] = segment(start)
                    recipe = c.params(h, -.125)
                    start = c.clock()
                    exported, *row["exportMs"] = c.export(h, folder/"out.tif", SIZE, photo, recipe)
                    with m.Image.open(folder/"out.tif") as image:
                        check(image.size == SIZE and image.mode == "RGB"
                              and any(lo < hi for lo, hi in image.getextrema()), "export")
                    report = h.rpc("memory_report")[0]
                    pressure = report["pressure"]
                    check(not pressure["critical_pending"] and not pressure["critical_events"], "pressure")
                    row["heap"] = report["peak_vram_bytes"]/tm.MiB
                    row["export"] = hold()
                    row["exportPeak"] = segment(start)
                    state(h)
                    if not early:
                        unload(h, control or arm == "B")
                    row["released"] = hold()
                    if control:
                        state(h)
                        check(not states[-1], "cleanup")
                if i == 2:
                    unload(h, arm != "A")
                    state(h)
                c.close_image(h)
                trial["closed"] = hold()
                if arm == "I" and i == 0:
                    # No RPC between close and the idle event.
                    before_idle = calls
                    event = b"idle AI unload: released 1 session(s)"
                    while event not in h.log:
                        check(h.proc.poll() is None and not obs.failure and not guard.stop.exists()
                              and c.clock()-end < 130, "idle")
                        time.sleep(.1)
                    now = c.clock()
                    row["idle"] = [now-begin, now-end]
                    row["idleRpcs"] = calls-before_idle
                    row["eventCount"] = h.log.count(event)
                    check(now-begin >= 90 and now-end <= 130, "idle")
            check(len(set(masks)) == len(photos), "stale")
            if control:
                target = ("0101" if arm == "I" else "0111") + ("000" if early else "110")
                row["early"] = early
            else:
                target = STATES[arm]
            check("".join(str(int(s)) for s in states) == target, "states")
        token.guard()
        native()
        check(b"vulkan dispatch: sync" in h.log.splitlines() and token.child.poll() == 0
              and h.log.count(b"idle AI unload") == int(arm == "I")
              and len(row["windows"]) == (11 if control else 14), "shutdown")
        row.update(arm=arm, stages=m.stages(h, len(photos)), states=states, coverage=[len(obs.device_rows)-1, token.count])
        row["verified"] = dict(distinctInputs=len(set(masks)) == len(photos),
                               continuous=len(sessions) == len(photos) and token.child is h.proc,
                               defaultTimeout=idle_key not in os.environ and row["timeoutSec"] == 90,
                               pressureClear=not pressure["critical_pending"] and not pressure["critical_events"],
                               preview=len(pixels) == 1200*900*8, tiff16=bool(exported),
                               orientation=image.size == SIZE, icc=bool(exported),
                               isnet=b"subject segmenter: isnet-general-use.onnx " in h.log,
                               syncVulkan=b"vulkan dispatch: sync" in h.log.splitlines(),
                               noCache=row["cacheHits"] == 0, noFallback=row["cpuFallbacks"] == 0)
        check(all(row["verified"].values()), "evidence")
        check(abs(row["peak"]-(row["preflightFree"]-row["free"])) <= 512 and
              row["heap"] <= row["peak"]+512, "pid-counter")
        ticks = row["coverage"][0]
        check(ticks+2 <= token.count <= 2*ticks+1 and ticks >= row["samples"], "coverage")
    return row, (masks, preview, exported)
