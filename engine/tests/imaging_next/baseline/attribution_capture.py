"""Offline coordinator only. Run from the repository root, redirect stdout outside it."""

import argparse
import contextlib
import ctypes
import mmap
import secrets
import struct
import sys
import tempfile
from pathlib import Path

import attribution as model
import attribution_probe as probe
import overlap_capture as old
from raw_checks import Reject, check

desk, freeze = old.desk, old.freeze


class Collector:
    def begin(self, folder, env):
        self.folder = folder
        self.action = self.gen = self.trace = self.offset = 0
        name = "Local\\CR" + secrets.token_hex(24)
        self.mem = mmap.mmap(-1, 8192 * 256, tagname=name)
        env["CR_ATTR_MAP"] = name

    def flush(self):
        # Reuse #364's tick gates only after the desktop has finished the action.
        count = struct.unpack_from("<Q", self.mem, 192)[0]
        check(self.offset <= count < 8192, "tick cursor")
        with (self.folder / "LOCALAPPDATA/ticks").open("a", encoding="ascii") as output:
            for i in range(self.offset + 1, count + 1):
                print(*struct.unpack_from("<8Q", self.mem, 256 * i + 192), file=output)
        self.offset = count

    def bind(self, events, gpu):
        data = desk.read(self.folder / "step.json")
        self.action += 1
        check(data["action"] == self.action, "action")
        stamps = data["stamps"]

        def find(name, tier=None, trace=None):
            hits = [
                s
                for s in stamps
                if s[1] == name
                and (tier is None or (s[3] == tier and (s[4] if len(s) > 4 else None) == trace))
            ]
            check(len(hits) == 1, "stamp " + name, n=len(hits))
            return hits[0]

        gen = find("arm")[2]
        check(gen > self.gen and find("fire")[2] == find("exposure")[2] == gen, "generation")
        self.gen = gen
        state = [find(n)[0] for n in model.STATE]
        timer = [find(n)[0] for n in ("exposure", "arm", "fire")]
        tiers = []
        for tier, event in zip(model.TIERS, events, strict=True):
            tag = event["trace"]
            trace = int(tag.removeprefix("view-"))
            check(tag == f"view-{trace}" and self.trace < trace, "trace")
            self.trace = trace
            marks = [find(n, tier, None if n in ("descriptor", "keysSent") else tag) for n in model.JS]
            check(all(s[2] == gen for s in marks), "stamp generation")
            js = [s[0] for s in marks]
            _, _, _, _, _, rpc, cmd = marks[12]
            rid = rpc[0]
            check(type(rid) is int and 0 < rid < 8192, "request")
            native = struct.unpack_from("<23Q", self.mem, rid * 256)
            check(min(native[:14]) > 0, "host chain")
            relative = [x - native[0] for x in native[:14]]
            link = [rid, *native[14:], js[7] - js[6]]
            tiers.append([trace, js, rpc + cmd, relative, link])
        check(find("thumbStart")[2] == gen, "thumb generation")

        def aux(name):
            hits = [
                s[0]
                for s in stamps
                if s[1] == name
                and (s[2] == gen or s[2] == 0)
                and (name != "sent" or (s[3] == "full" and s[4] is None))
            ]
            check(len(hits) <= 1, "auxiliary")
            return hits[0] if hits else 0

        # A prior write can finish inside this action. Never pair it with a later revision.
        saves = {}
        phases = ("encodeStart", "encoded", "saved")
        for stamp in stamps:
            if stamp[1] in phases:
                now, phase, revision = stamp
                slot = saves.setdefault(revision, [revision, 0, 0, 0])
                i = 1 + phases.index(phase)
                check(slot[i] == 0 and now > 0, "save stamp")
                slot[i] = now
        extra = [aux(k) for k in ("thumbStart", "sent", "thumbDone")]
        extra.extend([list(saves.values()), sum(s[1] == "invoke" and s[4] is None for s in stamps)])
        tail = [self.action, gen, state, timer, *tiers, extra]
        model.decompose([e["us"] for e in events] + gpu + tail, self.action)
        return tail


@contextlib.contextmanager
def collector():
    obj = Collector()
    try:
        yield obj
    finally:
        if hasattr(obj, "mem"):
            obj.mem.close()


def verify(out):
    check(
        desk.read(out / "desktop-pins.json")
        == [probe.desktop_identity(out / "plain"), probe.desktop_identity(out / "cargo/debug")],
        "desktop binary drift",
    )
    tagged = out / "tagged"
    for file, source in (
        ("probe.cpp", probe.gpu),
        ("main.cpp", probe.host),
        ("rpc_transport.cpp", probe.rpc),
    ):
        check((tagged / file).read_text(encoding="utf8") == source(), "host drift")
    for file, source in (("host.rs", probe.rust_host), ("lib.rs", probe.rust_lib)):
        check(
            (out / "overlay/desktop/src-tauri/src" / file).read_text(encoding="utf8") == source(),
            "desktop drift",
        )
    probe.pinned("desktop/src-tauri/src/frame_cache.rs")
    identity = desk.read(out / "manifest.json")["identity"]
    check(identity["toolchain"]["CMAKE_BUILD_TYPE"] == "Release", "release")
    freeze.check_lock(identity, freeze.build_manifest(out / "build"))
    check(
        freeze.sha(out / "stage/clearroll-host.exe") == freeze.sha(out / "build" / freeze.ARTIFACTS[0]),
        "plain",
    )
    for host in (out / "stage", tagged):
        assets = host / "engine"
        check(
            {p.relative_to(assets).as_posix(): freeze.sha(p) for p in assets.rglob("*") if p.is_file()}
            == identity["resources"],
            "assets",
        )
    suite = out / "controlled"
    freeze.audit_junit(suite / "ctest.xml", identity["cases"])
    check(
        desk.read(suite / "verified.json")
        == {
            "manifest_sha256": freeze.sha(out / "manifest.json"),
            "junit_sha256": freeze.sha(suite / "ctest.xml"),
            "log_sha256": freeze.sha(suite / "ctest.log"),
            "passed": 108,
        },
        "missing CTest",
    )
    return [
        freeze.sha(out / f)
        for f in (
            "stage/clearroll-host.exe",
            "tagged/clearroll-host.exe",
            "plain/clearroll.exe",
            "cargo/debug/clearroll.exe",
            "plain/WebView2Loader.dll",
            "cargo/debug/WebView2Loader.dll",
        )
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("bench", "model", "scratch", "root-file"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("mode", choices=("synthetic", "pilot", "main"))
    parser.add_argument("--lean", action="store_true")
    opts = parser.parse_args()
    out = opts.bench.resolve(strict=True)
    opts.scratch = opts.scratch.resolve(strict=True)
    check(
        not out.is_relative_to(probe.ROOT)
        and opts.scratch.parent == out
        and not any(opts.scratch.iterdir()),
        "scratch",
    )
    opts.synthetic = opts.mode == "synthetic"
    opts.strict = opts.gpu_local = True
    opts.paired = False
    opts.factory = collector
    if opts.lean:
        import attribution_lean as lean

        opts.factory = lean.collector
    opts.apps = [out / "plain/clearroll.exe", out / "cargo/debug/clearroll.exe"]
    opts.plain, opts.timed_host = out / "stage", out / "tagged"
    opts.profile = freeze.sha(opts.plain / "engine/io/sRGB.icc")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, True, "Local\\ClearRoll-Imaging-Next-GPU")
    check(handle and ctypes.get_last_error() != 183, "mutex")
    try:
        old.resources()
        pins = verify(out)
        check(pins[0] != pins[1] and pins[2] != pins[3] and pins[4] == pins[5], "binary identity")
        if opts.synthetic:
            history = {}
            for mode in (False, True):
                old.resources()
                opts.timed = mode and not opts.lean
                opts.host = opts.timed_host if opts.timed else opts.plain
                opts.exe = opts.apps[int(opts.timed)]
                with tempfile.TemporaryDirectory(dir=opts.scratch) as name, opts.factory() as obj:
                    opts.attribution = obj if mode else None
                    tmp = Path(name)
                    source = tmp / "fixture.png"
                    desk.base.W, desk.base.H = 1440, 1200
                    source.write_bytes(desk.base.fixture())
                    old.drive(
                        opts,
                        tmp,
                        source,
                        0,
                        history,
                        ["S1", "D4", "O4"],
                        2,
                        True,
                        ["O4"] if opts.timed else [],
                    )
        else:
            schedule = lean.schedule if opts.lean else model.schedule
            old.capture(opts, schedule(opts.mode == "pilot"))
        check(pins == verify(out), "binary drift")
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        check(not any(opts.scratch.iterdir()), "cleanup")
        desk.emit(empty=True)


if __name__ == "__main__":
    try:
        main()
    except Reject as exc:
        desk.emit(stop=str(exc), **exc.numbers)
        sys.exit(2)
    except Exception:  # noqa: BLE001 - never expose third-party messages or private paths
        tb = sys.exc_info()[2]
        while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
            tb = tb.tb_next
        desk.emit(stop="private error", line=tb.tb_lineno)
        sys.exit(2)
