"""Scoped P1-N capture/replay. Call only inside an external, monitored, exclusive study job.

No process is launched by import or verification. Only capture() starts a host.
The controller authenticates the binaries, dependencies, driver, outer signatures
and events separately. Never use user files. Keep receipts in private scratch.
"""

import hashlib
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import print_trace_stream as stream

# Resolve the unchanged P1 modules from the same print study as the numerical checks.
sys.path.insert(0, str(Path(stream.pm.__file__).resolve().parents[1] / "controls" / "print_baseline"))
import print_baseline as core

ck, wire, old = core.ck, core.wire, core.old
require, equal = ck.require, ck.equal
ORDER = stream.ORDER


def regular(p, limit):
    require(
        p.resolve() == p and p.is_file() and p.stat().st_nlink == 1 and 0 < p.stat().st_size <= limit,
        "missing, oversized or linked evidence",
    )
    return p


def write(path, data):
    with path.open("xb") as target:
        require(target.write(data) == len(data), "incomplete write")


def tools():
    base = Path(__file__).resolve().parent
    files = [
        base / p
        for p in (
            "print_narrow_run.py",
            "print_trace_stream.py",
            "print_narrow_math.py",
            "print_trace_check.py",
            "print_source.py",
            "print_scope.hpp",
            "print_observe.hpp",
        )
    ]
    modules = [stream, stream.visible, stream.numeric, stream.pm, stream.visible.mm]
    require(all(Path(m.__file__).resolve().parent == base for m in modules[:3]), "study modules")
    require(Path(stream.pm.__file__).parent == Path(stream.visible.mm.__file__).parent, "original modules")
    files += [Path(m.__file__) for m in modules[3:]]
    return {p.name: core.digest(p) for p in files}


def build_stamp(binary):
    """Bind spk_build_info() to each locked study binary before launch.

    The MinGW binary stores the static prefix and a timestamp with a
    compiler-split suffix. The returned hello must still match in full.
    """
    marker = b"spektrafilm-native 0.1.0 ("
    require(marker in binary, "missing host version")
    clock = re.findall(rb"([A-Z][a-z]{2} [0-3 ][0-9] 20[0-9]{2} \d\d:\d\d:\d\d), math=probe", binary)
    require(len(clock) == 1, "ambiguous build stamp")
    return (marker + clock[0] + b", math=probed)").decode("ascii")


def identity(hosts, resources, grid):
    require(set(hosts) == set("UT"), "two hosts")
    info = {k: core.identify(hosts[k], resources, grid) for k in "UT"}
    require(info["U"]["host_sha"] != info["T"]["host_sha"], "distinct study hosts")
    return {
        "variant": info,
        "builds": {k: build_stamp(hosts[k].read_bytes()) for k in "UT"},
        "tools": tools(),
        "kernel": {p.name: core.digest(p) for p in sorted((resources / "vulkan").glob("*.spv"))},
    }


def signature(batch, surface):
    require(
        type(batch) is str and re.fullmatch("[0-9a-f]{32}", batch) and surface in stream.LANES,
        "batch identifier",
    )
    return hashlib.sha256((batch + "-" + surface).encode()).hexdigest()[:32]


def steps(surface, batch):
    seq = ["start"]
    for i, arm in enumerate(ORDER, 1):
        name = f"cold{i:02}"
        seq.extend(["start-" + name, f"running-{name}-{stream.NUMBERS[arm[1]]:02}", "done-" + name])
    seq.append("replay")
    return ("".join(f"{s} {surface} {batch}\n" for s in seq) + "complete\n").encode("ascii")


def file_set(arm, surface):
    suffix = ".tif" if surface == "tiff16" else ".rgba"
    n = f"{stream.NUMBERS[arm[1]]:02d}"
    keys = {
        "open.json",
        n + ".json",
        n + suffix,
        "closed.json",
        "exit.json",
        "stderr.txt",
        "trace.cfg",
        "trace.bin",
    }
    if arm[1] in "BCQ":
        keys.add("carrier.f32")
    return keys


def files(root, arm, surface):
    require(root.resolve() == root and root.is_dir(), "session path")
    keys = file_set(arm, surface)
    require(
        {p.name for p in root.iterdir()} == keys | {"isolated"}
        and (root / "isolated").is_dir()
        and (root / "isolated").resolve() == root / "isolated",
        "session members",
    )
    return {
        name: core.digest(regular(root / name, (8 if name == "trace.bin" else 2) * 2**20))
        for name in sorted(keys)
    }


def inputs(root, history):
    for name in ["fixture.png", "C.bin", "Q.bin"]:
        size = 461143 if name == "fixture.png" else 384000
        contents = stream.pm.sealed(history, name, size, stream.pm.SEAL[name])
        write(root / name, contents)


def carrier(arm, grids):
    if arm[1] == "B":
        return grids["C"]
    if arm[1] in "CQ":
        return grids[arm[1]]
    return None


class Cold(core.Replay):
    def __init__(self, root, run, arm):
        self.arm = arm
        self.number = stream.NUMBERS[arm[1]]
        super().__init__(root, dict(run, identity=run["identity"]["variant"][arm[0]]))
        self.native = None
        self.stamp = run["identity"]["builds"][arm[0]]

    def begin(self, name, info):
        super().begin(name, info)
        equal(self.config["device"]["build"], self.stamp, "unregistered build")

    def step(self, number, record, data):
        wire.check_errors(record)
        equal(self.batch_id, record["batch"], "request batch")
        require(number == self.number and self.native is None and not self.warm, "cold command")
        target = self.target(number)
        progress, self.engine_sid = stream.cold_step(
            self.arm, record, self.surface, self.sid, self.params, target
        )
        expected = 4 * stream.N if self.arm[1] in "BCQ" else 0
        equal(record["memory"]["persistent"]["print_exposure_map_bytes"], expected, "map residency bytes")
        self.progress_ids.append(int(progress[1:]))
        rgb = ck.pixels(data, self.surface, number, record["result"], target)
        self.native = rgb.astype("<u2", copy=False).tobytes() if self.surface == "tiff16" else data

    def end(self, folder):
        super().end(folder)
        require(self.native is not None and len(self.progress_ids) == 1, "missing output")
        wire.check_errors(core.read(folder / "closed.json"))
        wire.check_errors(core.read(folder / "exit.json"))
        ck.fields(core.read(folder / "exit.json"), {"calls": 9, "stderr_lines": 32}, "cold exit")


class Series:
    def __init__(self, root, run, history):
        self.root = root
        self.run = run
        self.surface = run["surface"]
        self.batch = run["batch"]
        self.frames = {}
        self.traces = {}
        self.details = {}
        self.files = {}
        self.config = None
        info = run["identity"]
        equal(info["tools"], tools(), "tools")
        self.kernels = info["kernel"]
        self.builds = info["builds"]
        require(set(self.builds) == {"U", "T"}, "builds")
        self.x, self.grids = stream.anchors(history, self.surface)
        require(self.batch == signature(run["group"], self.surface), "batch binding")

    def key(self, arm):
        nonce = signature(self.batch, self.surface)
        return hashlib.sha256((nonce + "-" + arm).encode()).hexdigest()[:32]

    def path(self, arm):
        return self.root / f"cold{ORDER.index(arm) + 1:02}"

    def process(self, arm, cold):
        require(arm == ORDER[len(self.frames)] and cold.arm == arm, "process order")
        folder = self.path(arm)
        current = files(folder, arm, self.surface)
        self.files[arm] = current
        cfg = stream.cfg(self.surface, arm, self.key(arm))
        require((folder / "trace.cfg").read_bytes() == cfg, "wrong command")
        expected = carrier(arm, self.grids)
        if expected is not None:
            require((folder / "carrier.f32").read_bytes() == expected, "bad carrier")
        device = cold.config["device"]
        equal(device["build"], self.builds[arm[0]], "wrong build per arm")
        config = dict(cold.config, device=dict(device, build=self.builds))
        if self.config is None:
            self.config = config
        equal(config, self.config, "reopened material or device")
        self.frames[arm] = cold.native
        row, detail = stream.parse(
            (folder / "trace.bin").read_bytes(), self.surface, arm, self.key(arm), current["trace.bin"]
        )
        if row is None:
            if arm == "US":
                require(cold.native == self.frames["TB"], "unobserved split control drift")
            return
        self.traces[arm] = row
        self.details[arm] = detail
        for variant in detail["dispatches"]:
            require(variant.split()[2] + ".spv" in self.kernels, "unknown shader")
        if arm[1] in self.x:
            original = self.x[arm[1]]
        else:
            original = self.frames["U" + arm[1]]
        require(cold.native == original, "output changed " + arm)
        require(
            row["negative"] == self.traces["TA"]["negative"]
            and detail["host"] == self.details["TA"]["host"],
            "upstream drift " + arm,
        )
        if expected is not None:
            require(row["original_map"] == expected, "origin")
            wanted = bytes(len(expected)) if arm == "TB" else expected
            require(row["readback_map"] == row["effective_map"] == wanted, "upload or readback")
        stream.numeric.check_prefix(self.traces, self.grids)
        if arm == "TB":
            observable = stream.visible.analyze(self.surface, self.x, self.frames)
            if not observable["visible_pass"]:
                # Preserve the measured failure without requesting another process.
                old.save(self.root / "visible-failure.json", observable)
                raise ValueError("visible stop at TB")
        if arm == "TS":
            require(
                all(
                    row[k] == self.traces["TB"][k]
                    for k in ("spectral", "exposure", "curve_input", "cmy", "working")
                )
                and self.frames["TB"] == cold.native,
                "divergent zero control",
            )

    def report(self):
        require(list(self.files) == list(ORDER), "complete group required")
        data = stream.validate_combination(
            self.surface, self.x, self.frames, self.traces, self.details, self.grids
        )
        return {
            "report": data,
            "files": self.files,
            "config": stream.digest(ck.canonical(self.config).encode()),
            "group": self.run["group"],
            "batch": self.batch,
            "surface": self.surface,
        }


def stages(root, run, complete):
    expected = steps(run["surface"], run["batch"])
    if not complete:
        expected = expected.removesuffix(b"complete\n")
    require(regular(root / "stage", 8192).read_bytes() == expected, "stage history")


def replay(root, history, run, outer=None):
    """With a receipt pin, verify a closed acquisition, not an interchangeable set of runs."""
    require(root == root.resolve() and root.is_dir(), "bound root")
    table = {"run.json", "fixture.png", "C.bin", "Q.bin", "stage"} | {f"cold{i:02}" for i in range(1, 10)}
    if outer is not None:
        table.add("receipt.json")
        require(core.digest(regular(root / "receipt.json", 4 * 2**20)) == outer, "external seal")
    require({p.name for p in root.iterdir()} == table, "record inventory")
    for k in ("fixture.png", "C.bin", "Q.bin"):
        require(core.digest(regular(root / k, 2**20)) == stream.pm.SEAL[k], "frozen input")
    equal(core.read(regular(root / "run.json", 2**20)), run, "run drift")
    stages(root, run, outer is not None)
    cohort = Series(root, run, history)
    surface = cohort.surface
    for arm in ORDER:
        directory = cohort.path(arm)
        snapshot = files(directory, arm, surface)
        session = Cold(root, run, arm)
        session.begin(directory.name, core.read(directory / "open.json"))
        number = session.number
        row = core.read(directory / f"{number:02d}.json")
        suffix = ".tif" if surface == "tiff16" else ".rgba"
        session.step(number, row, (directory / (f"{number:02d}" + suffix)).read_bytes())
        session.end(directory)
        cohort.process(arm, session)
        equal(cohort.files[arm], snapshot, "changed during replay")
    report = cohort.report()
    if outer is not None:
        equal(core.read(root / "receipt.json"), report, "replay disagreement")
        require(core.digest(root / "receipt.json") == outer, "seal changed")
    size = sum((cohort.path(k) / p).stat().st_size for k in ORDER for p in report["files"][k])
    size += sum(q.stat().st_size for q in root.iterdir() if q.is_file())
    require(size <= 72 * 2**20, "recording budget")
    return report


def plan(root, group, surface, identity):
    return {
        "root": str(root),
        "surface": surface,
        "group": group,
        "batch": signature(group, surface),
        "identity": identity,
    }


def capture(root, history, group, surface, approved, hosts, resources, grid, monitor):
    """Outer registration and guard are mandatory. No automatic resumption."""
    deadline = time.monotonic() + wire.LIMIT
    require(monitor() is True, "no external guard")
    require(root == root.resolve() and not root.exists() and root.parent.is_dir(), "fresh output")
    for location in (
        old.ENGINE.parent,
        history,
        resources,
        grid.parent,
        *(p.parent for p in hosts.values()),
    ):
        require(not root.is_relative_to(location.resolve()), "isolated output")
    equal(identity(hosts, resources, grid), approved, "inputs")
    run = plan(root, group, surface, approved)
    root.mkdir()
    current = "start"

    def publish(tag):
        nonlocal current
        current = tag
        core.mark(root, tag if tag == "complete" else f"{tag} {surface} {run['batch']}")

    publish("start")
    try:
        inputs(root, history)
        core.old.save(root / "run.json", run)
        cohort = Series(root, run, history)

        def command(arm):
            path = cohort.path(arm)
            session = Cold(root, run, arm)

            def stage(label):
                if label == "start-" + path.name:
                    write(path / "trace.cfg", stream.cfg(surface, arm, cohort.key(arm)))
                    grid_data = carrier(arm, cohort.grids)
                    if grid_data is not None:
                        write(path / "carrier.f32", grid_data)
                publish(label)

            require(monitor() is True, "guard state")
            core.capture_session(session, path.name, [session.number], deadline, stage)
            cohort.process(arm, session)
            wire.remaining(deadline)

        for arm in ORDER:
            command(arm)
        publish("replay")
        equal(identity(hosts, resources, grid), approved, "postflight")
        report = cohort.report()
        equal(report, replay(root, history, run), "memory versus disk")
        old.save(root / "receipt.json", report)
        require(report["report"]["display"]["visible_pass"], "visible stop")
        wire.remaining(deadline)
        require(monitor() is True, "guard state")
        publish("complete")
        stages(root, run, True)
        return core.digest(root / "receipt.json")
    except BaseException as first:
        try:
            publish("failed-" + current)
        except (OSError, ValueError, RuntimeError) as error:
            first.add_note(f"failed stage receipt {error!r}")
        raise
