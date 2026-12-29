"""One serial batch, preserving requests, reply order, byte payloads and failures."""
import json
import os
from pathlib import Path
import re
import threading
import time

from prepare import ARMS, M, R, digest, files, put, require, root, save
from checks import GRID, LAYER, TARGETS, Trial, canvas, original
from host_smoke import Host, write_png


def budget(pid=None):
    info = {k: int(v) for k, v in re.findall(r"^(\w+):\s+(\d+)", Path("/proc/meminfo").read_text(), re.M)}
    available = info["MemAvailable"]
    group = Path("/sys/fs/cgroup")
    cap = group / "memory.max"
    if cap.exists() and cap.read_text().strip() != "max":
        available = min(available, (int(cap.read_text()) - int((group / "memory.current").read_text())) // 1024)
    rss = 0
    if pid:
        path = Path(f"/proc/{pid}")
        try:
            text = (path / "status").read_text()
            match = re.search(r"VmHWM:\s+(\d+)", text)
            rss = int(match[1]) if match else 0
            for children in (path / "task").glob("*/children"):
                try:
                    require(not children.read_text().strip(), "child process")
                except (FileNotFoundError, ProcessLookupError):
                    continue
        except (FileNotFoundError, ProcessLookupError):
            pass
    require(available >= 6 * 1024**2 and rss <= 2560 * 1024, ("resource limit", available, rss))
    commit = info["CommitLimit"] - info["Committed_AS"]
    policy = int(Path("/proc/sys/vm/overcommit_memory").read_text())
    require(policy != 2 or commit >= 6 * 1024**2, "strict commit limit")
    return [available, info["SwapFree"], commit, rss, policy]


class Client(Host):
    def __init__(self, exe, res, env, out):
        self.out, self.rows, self.live = out, [], {}
        self.drained = threading.Event()
        self.count = self.generation = 0
        super().__init__([str(exe), "--resources", str(res)], env=env)

    def _drain(self):
        super()._drain()
        self.drained.set()

    def read_frame(self):
        header, data = super().read_frame()
        require("event" not in header, "unexpected event")
        row = self.rows[header["id"] - 1]
        require(row["id"] == header["id"] and "header" not in row, "duplicate or foreign response")
        self.count += 1
        row.update(header=header, receive=self.count)
        if data:
            put(self.out / (row["name"] + ".bin"), data)
        canvas.healthy(header)
        return header, data

    def issue(self, name, method, args):
        rid = self.send(method, args)
        self.rows.append(dict(id=rid, name=name, method=method, args=args))
        return rid

    def rpc(self, method, args=None):
        name = "hello" if method == "hello" else method + str(self.next_id)
        header, raw = self.wait(self.issue(name, method, args or {}))
        require(header["ok"] is True and not raw, (method, header.get("error")))
        return header["result"]

    def open(self, source):
        params = GRID if source == "grid" else original.PARAMS
        path = self.out.parent / (source + ".png")
        r = self.rpc("open", dict(path=str(path), process_version=2, params=params))
        sid = r["session"]
        require(sid and sid not in self.live and r["process_version"] == 2
                and (r["width"], r["height"]) == (320, 214 if source == "grid" else 240), "open")
        if source != "grid":
            original.check_params(r["params"])
        require(all(r["params"][k] == v for k, v in params.items()), "param delta")
        self.live[sid] = r["params"]
        return sid

    def close(self, sid):
        self.rpc("close", dict(session=sid))
        del self.live[sid]

    def request(self, name, sid, target):
        self.generation += 1
        if name.startswith("grid"):
            method = "render_linear_print"
            args = dict(geometry=dict(flipH=False),
                        adjustments=dict(opticalDodgeBurn=[] if name == "gridBlank" else [LAYER]))
        else:
            method = "render_view"
            args = original.request("preview", "blank" if name.startswith("blank") else "brush",
                                    TARGETS[target])
        args.update(session=sid, generation=self.generation)
        if name == "old":
            args["progress_id"] = "switch-away"
        return self.issue(name, method, args)

    def inspect(self, trial, rid, target):
        row = self.rows[rid - 1]
        header, data = self.wait(rid)
        require(header["ok"] is True, (row["name"], header.get("error")))
        trial.check(row["name"], target, row["args"], header["result"], data)
        sid = row["args"]["session"]
        require(self.rpc("get_params", dict(session=sid))["params"] == self.live[sid], "parameter drift")
        print("verified", row["name"], trial.hashes[row["name"]])

    def sequence(self, trial):
        def series(source, items):
            sid = self.open(source)
            for name, target in items:
                self.inspect(trial, self.request(name, sid, target), target)
            self.close(sid)

        for prefix in ("blank", "cold"):
            for target in "AFP":
                series("A", [(prefix + target, target)])
        for prefix, states in (("flip", "AAFA"), ("pan", "AAPA")):
            series("A", [(prefix + str(i), t) for i, t in enumerate(states)])
        series("grid", [(n, None) for n in ("grid0", "grid1", "grid2")])
        series("grid", [(n, None) for n in ("gridBlank", "gridRef")])
        series("B", [("coldB", "B")])
        a, b = self.open("A"), self.open("B")
        old = self.request("old", a, "F")
        cancel = self.issue("cancel", "cancel", dict(session=a, progress_id="switch-away"))
        new = self.request("newB", b, "B")
        hdr, raw = self.wait(old)
        require(hdr["ok"] is False and hdr["error"]["code"] == "cancelled" and not raw, "old success")
        ack, raw = self.wait(cancel)
        require(ack["ok"] is True and type(ack["result"]["was_running"]) is bool and not raw, "cancel")
        self.inspect(trial, new, "B")
        self.inspect(trial, self.request("repeatB", b, "B"), "B")
        self.close(a)
        self.close(b)
        return dict(running=ack["result"]["was_running"], old=hdr["error"],
                    received=[self.rows[i-1]["receive"] for i in (old, cancel, new)])


def run(folder, arm, manifest, device, baseline):
    out = folder / "evidence" / arm
    out.mkdir()
    exe, res = folder / arm / "clearroll-host", folder / "build/engine/resources"
    require(files(res) == manifest["resources"] and digest(exe.read_bytes()) == manifest["host"], "stage")
    env = {k: os.environ[k] for k in ("PATH", "VK_DRIVER_FILES", "VK_ICD_FILENAMES")}
    env.update(OMP_NUM_THREADS="1", LP_NUM_THREADS="2", SPEKTRALAB_LOCAL_THREADS="1",
               SPEKTRAFILM_VULKAN_PIPELINE_CACHE="off", SPEKTRAFILM_VULKAN_STRICT_LIMITS="1")
    for key in ("HOME", "TMP", "TEMP", "TMPDIR", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "APPDATA",
                "LOCALAPPDATA", "WEBVIEW2_USER_DATA_FOLDER", "CLEARROLL_TEST_DATA_DIR"):
        place = folder / arm / key
        place.mkdir(mode=0o700)
        env[key] = str(place)
    save(out / "env.json", {k: v for k, v in env.items() if k != "PATH"})
    samples, errors = [budget()], []
    start = time.monotonic()
    client = Client(exe, res, env, out)
    p = client.p

    def guard():
        try:
            while p.poll() is None:
                require(time.monotonic() - start < 119, "timeout")
                samples.append(budget(p.pid))
                canvas.healthy("\n".join(client.stderr))
                time.sleep(.1)
        except Exception as exc:
            errors.append(str(exc))
            p.kill()

    watchdog = threading.Thread(target=guard)
    watchdog.start()
    trial = Trial(arm, baseline)
    try:
        hello = client.rpc("hello")
        save(out / "hello.json", hello)
        require(hello["build_info"] == "spektrafilm-native 0.1.0 (Dec 29 2026 06:15:13, math=probed)",
                "unexpected build stamp")
        api = canvas.identify(hello, res, device)
        require("optical_dodge_burn" in hello["view_options"] and "cancel" in hello["methods"], "methods")
        switch = client.sequence(trial)
        client.rpc("shutdown")
        require(p.wait(timeout=10) == 0 and not client.early and client.count == len(client.rows)
                and not client.live and not client.p.stdout.read(1), "undrained protocol")
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(timeout=5)
        watchdog.join(timeout=3)
        drained = client.drained.wait(3)
        log = "\n".join(client.stderr)
        put(out / "host.log", (log + "\n").encode())
        save(out / "rows.json", client.rows)
        elapsed = time.monotonic() - start
        save(out / "exit.json", dict(code=p.returncode, pid=p.pid, seconds=elapsed, errors=errors,
                                     drained=drained, samplesKiB=samples))
        print(arm, p.returncode, elapsed, errors, log[-1800:])
    require(drained and not errors and not watchdog.is_alive() and elapsed < 119, "resource or exit")
    require(re.findall(r"vulkan dispatch: (\w+)", log) == ["batched"], "not a single batched host")
    canvas.healthy(log)
    budget()
    return dict(math=api["math_mode"], device=device, switch=switch, hashes=trial.hashes,
                results=trial.results, seconds=elapsed, peakKiB=max(row[3] for row in samples))


def main():
    folder = root()
    evidence = folder / "evidence"
    builds = json.loads((evidence / "build.json").read_text())
    names = re.findall(r"^\s*deviceName\s*=\s*(.+)$", (evidence / "device.txt").read_text(), re.M)
    require(len(names) == 1 and names[0].startswith("llvmpipe"), "wrong driver")
    put(evidence / "A.png", original.fixture())
    write_png(str(evidence / "B.png"), 320, 240)
    write_png(str(evidence / "grid.png"), 320, 214)
    inputs = {p.name: digest(p.read_bytes()) for p in evidence.glob("*.png")}
    results = {}
    for arm in ARMS:
        item = run(folder, arm, builds[arm], names[0].strip(), results.get("M", {}).get("hashes"))
        results[arm] = item
        require(item["math"] == results["M"]["math"], "math drift")
        require(inputs == {p.name: digest(p.read_bytes()) for p in evidence.glob("*.png")}, "input drift")
        save(evidence / (arm + ".result.json"), item)
        print(arm, json.dumps(item, allow_nan=False))
    save(evidence / "summary.json", dict(main=M, research=R, capture=os.environ["HEAD_SHA"],
         run=os.environ["GITHUB_RUN_ID"], attempt=1, inputs=inputs, arms=results))


if __name__ == "__main__":
    main()
