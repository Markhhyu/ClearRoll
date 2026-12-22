"""Coordinator-only offline driver. All paths and anything not on the numeric allowlist stay local."""

import argparse
import ctypes
import secrets
import shutil
import sys
import tempfile
import time
from pathlib import Path

import attribution_summary as gates
import overlap_capture as old
import overlap_probe
import wire_build as build
import wire_plan as plan
from raw_checks import Reject, check

desk, freeze = old.desk, old.freeze
emit = desk.emit


class Targets(dict):
    """Compare complete buffers locally, counting independent second-process witnesses."""

    def begin(self, first):
        self.first = first
        if first:
            self.reference = {}
        self.count = 0

    def setdefault(self, key, value=None):
        if isinstance(key, tuple) and isinstance(key[0], int) and isinstance(value, bytes):
            if self.first:
                self.reference[key] = value
            else:
                # Distinguish startup display (0) vs TIFF (1) and edit tiers
                # without exposing any pixel data or file identifiers.
                check(self.reference.get(key) == value, "paired pixels", surface=key[2] if type(key[2]) is int else 2)
                self.count += 1
        return super().setdefault(key, value)


class Proof:
    def __init__(self, mode, diagnostic, paired):
        self.mode = mode
        self.paired = paired
        self.settings = {"b": mode == "B", "audit": diagnostic, "roundtrip": diagnostic and mode == "A"}
        self.replaced = False
        self.reads = []
        self.stale = []

    def extra(self, arm):
        return 6 if self.settings["roundtrip"] and arm == "O128" else 0

    @staticmethod
    def fit(history, sample, synthetic):
        # step() keeps tuples in memory. JSON replay independently checks arrays.
        sizes = ((648, 540), (864, 720)) if synthetic else ((648, 432), (1587, 1059))
        for tier, size in enumerate(sizes):
            w, h = history["size", sample, tier]
            check((w, h) == (size[::-1] if sample % 2 else size), "Fit", tier=tier, w=w, h=h)

    def setup(self, label, metrics, synthetic):
        if not synthetic:
            gates.setup({"setup": label, "metrics": metrics}, label)
        check(
            metrics["stale"] < metrics["renders"] and (label != "S0" or not metrics["stale"]), "setup stale"
        )

    def record(self, folder, arm, i, reps, events):
        self.stale.append(sum(e["status"] != "presented" for e in events))
        check(not self.stale[-1], "presentation")
        offset = i - reps - 1
        if offset >= 0 and offset % 2 == 0:
            data = desk.read(folder / "step.json")["receipt"]
            if i == 1 + reps:
                plan.receipt(data, self.mode, 3 + reps, self.replaced)
                self.replaced = True
                if arm in ("D128", "O128"):
                    self.paired.setdefault(arm, {})[self.mode] = data
                    pair = self.paired[arm]
                    if len(pair) == 2:
                        plan.reduction(pair["A"], pair["B"], self.settings["audit"])
            else:
                plan.receipt(data, {2: "B", 4: "miss", 6: "A"}[offset], 2)
            self.reads.append(data)

    def finish(self, arm, rows, reps):
        proofs, self.reads = self.reads, []
        check(len(proofs) == 1 + self.extra(arm) // 2, "audit count")
        stale, self.stale = self.stale, []
        return {
            "receipts": proofs,
            "roundtrip": rows[3 + reps :],
            "stale": [stale[0], sum(stale[1:3]), sum(stale[3:])],
        }


def verify(out, build=build, pins="wire-pins.json"):
    saved = desk.read(out / pins)
    current = [
        build.pin.desktop_identity(out / "cargo/debug"),
        [freeze.sha(p) for p in build.inputs(out)],
        [freeze.sha(out / x / "clearroll-host.exe") for x in ("stage", "tagged")],
    ]
    check(saved == current and current[2][0] != current[2][1], "binary drift")
    return current


def prepare(out, build=build, pipe=False):
    if pipe:
        build.validate(out)
    identity = desk.read(out / "manifest.json")["identity"]
    check(identity["toolchain"]["CMAKE_BUILD_TYPE"] == "Release", "release")
    freeze.check_lock(identity, freeze.build_manifest(out / "build"))
    tested = desk.read(out / "controlled/verified.json")
    check(
        tested["passed"] == 108 and tested["manifest_sha256"] == freeze.sha(out / "manifest.json"), "CTest"
    )
    check(
        freeze.sha(out / "stage/clearroll-host.exe")
        == identity["binaries"]["engine/host/clearroll-host.exe"],
        "plain",
    )
    for host in ("stage", "tagged"):
        base = out / host / "engine"
        check(
            {p.relative_to(base).as_posix(): freeze.sha(p) for p in base.rglob("*") if p.is_file()}
            == identity["resources"],
            "assets",
        )
    for name, source in (("probe", overlap_probe.overlay), ("main", overlap_probe.host_overlay)):
        check((out / f"tagged/{name}.cpp").read_text(encoding="utf8") == source(), "probe")
    for path, expected in zip(
        build.inputs(out),
        build.sources()
        if pipe
        else [
            build.lib(),
            (build.HERE / "mask_wire.rs").read_text(encoding="utf8"),
            *build.receiver(out / "pristine"),
            build.host(),
        ],
        strict=True,
    ):
        check(path.read_text(encoding="utf8") == expected, "Rust overlay")
    ui = out / "desktop-base"
    # The copied Vite application is immutable across processes. No writable source in the repo.
    for root in ("desktop/src", "assets/i18n"):

        def listing(d):
            return {p.relative_to(d): freeze.sha(p) for p in d.rglob("*") if p.is_file()}

        check(listing(ui / root) == listing(build.ROOT / root), "ui source")
    for f in ("desktop/vite.config.ts", "desktop/index.html", "desktop/package.json"):
        check(freeze.sha(ui / f) == freeze.sha(build.ROOT / f), "web shell")
    for name in (
        "subject_driver",
        "subject_route",
        "subject_page",
        "overlap_page",
        "attribution",
        "mask_wire",
        "wire_controls",
    ):
        p = build.HERE / (name + ".mjs")
        dest = ui / p.relative_to(build.ROOT)
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(p, dest)
    desk.DRIVER = dest.with_name("subject_driver.mjs")
    for name in getattr(build, "extra_scripts", ()):
        shutil.copyfile(build.HERE / name, dest.with_name(name))
    return verify(out, build, "pipe-pins.json" if pipe else "wire-pins.json")


def run(opts, out, build=build, plan=plan, proof=Proof, pipe=False):
    pins = prepare(out, build, pipe)
    if pipe:
        resources = desk.read(out / "manifest.json")["identity"]["resources"]
        scripts = {p: freeze.sha(p) for p in desk.DRIVER.parent.glob("*.mjs")}

    def pinned():
        if pipe:
            base = opts.host / "engine"
            check(
                {p.relative_to(base).as_posix(): freeze.sha(p) for p in base.rglob("*") if p.is_file()}
                == resources
                and all(freeze.sha(p) == key for p, key in scripts.items()),
                "resource drift",
            )
        return verify(out, build, "pipe-pins.json" if pipe else "wire-pins.json")

    opts.strict = opts.gpu_local = True
    opts.paired = False
    opts.synthetic = opts.phase == "synthetic"
    opts.timed = opts.phase != "main"
    opts.model = out / "public-model"
    opts.exe = out / "cargo/debug/clearroll.exe"
    opts.host = out / ("tagged" if opts.timed else "stage")
    opts.profile = freeze.sha(opts.host / "engine/io/sRGB.icc")
    history = Targets()
    if not opts.synthetic:
        raw = Path(opts.root_file.read_text(encoding="utf-8-sig").strip())
        check(raw.is_absolute() and not raw.drive.startswith("\\\\"), "local")
        root = raw.resolve(strict=True)
        check(root.is_dir() and not root.is_relative_to(out) and not out.is_relative_to(root), "separation")

        def inventory():
            return {
                (p.name, s.st_size, s.st_mtime_ns)
                for p in root.iterdir()
                for s in [p.stat(follow_symlinks=False)]
            }

        before = inventory()
        groups = desk.candidates(root)
        selected = [next(groups[i]) for i in (0, 1, 0, 1)]
        keys = list(map(freeze.sha, selected))
        check(len(set(keys)) == 4, "distinct")
    try:
        prior = None
        attempt = secrets.randbelow(99999999) + 1
        for mode, block, arms in plan.schedule(opts.phase):
            sample = block % 4
            history.begin(block != prior)
            if block != prior:
                paired = {}
                position = 0
            prior = block
            if pipe:
                time.sleep(3)
            check(pinned() == pins, "process pins")
            opts.wire = proof(mode, opts.timed, paired)
            if pipe:
                opts.process_key = (attempt, block, position)
            opts.wire.settings["controls"] = opts.synthetic and mode == "B" and not opts.wire.settings.get("thumb")
            emit(
                mode=mode,
                batch=block,
                sample=sample,
                admission=old.resources(),
                binary_match=True,
                **({"attempt": attempt, "position": position} if pipe else {}),
            )
            position += 1
            with tempfile.TemporaryDirectory(dir=opts.scratch) as directory:
                tmp = Path(directory)
                if opts.synthetic:
                    source = tmp / "fixture.png"
                    desk.base.W, desk.base.H = 1440, 1200
                    source.write_bytes(desk.base.fixture())
                else:
                    source = tmp / "input.arw"
                    shutil.copyfile(selected[sample], source)
                    source.chmod(0o444)
                    check(freeze.sha(source) == keys[sample], "copy")
                old.drive(
                    opts,
                    tmp,
                    source,
                    sample,
                    history,
                    arms,
                    2 if opts.timed else 20,
                    opts.timed,
                    (["S1", "D128", "O128"] if pipe else ["D128", "O128"]) if opts.timed else [],
                )
                if not opts.synthetic:
                    check(freeze.sha(source) == keys[sample], "copy drift")
            if not opts.synthetic:
                check(before == inventory() and freeze.sha(selected[sample]) == keys[sample], "inventory")
            check(pinned() == pins, "process drift")
            actions = len(arms) * (5 if opts.timed else 23) + opts.wire.extra("O128")
            expected = actions * 2 + (10 + int(pipe) if opts.timed else 4)
            check(history.count == (0 if history.first else expected), "target count")
            emit(done=block, matched=history.count)
    finally:
        if not opts.synthetic:
            check(before == inventory() and list(map(freeze.sha, selected)) == keys, "original")
            emit(inventory=True)


def main(collect=run):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("synthetic", "pilot", "main"))
    for arg in ("bench", "scratch", "root-file"):
        parser.add_argument("--" + arg, type=Path, required=True)
    opts = parser.parse_args()
    out = opts.bench.resolve(strict=True)
    opts.scratch = opts.scratch.resolve(strict=True)
    check(
        not out.is_relative_to(build.ROOT)
        and opts.scratch.parent == out
        and not any(opts.scratch.iterdir()),
        "scratch",
    )
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, True, "Local\\ClearRoll-Imaging-Next-GPU")
    check(handle and ctypes.get_last_error() != 183, "mutex")
    try:
        old.resources()
        collect(opts, out)
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        check(not any(opts.scratch.iterdir()), "cleanup")
        emit(empty=True)


if __name__ == "__main__":
    try:
        main()
    except Reject as exc:
        emit(stop=str(exc), **exc.numbers)
        sys.exit(2)
    except Exception:  # noqa: BLE001 - never print private exception text
        tb = sys.exc_info()[2]
        while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
            tb = tb.tb_next
        emit(stop="private error", line=tb.tb_lineno)
        sys.exit(2)
