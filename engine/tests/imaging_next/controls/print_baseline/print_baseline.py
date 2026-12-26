"""Offline replay by default. Only the capture command starts the supervised old host."""

import argparse
import hashlib
import os
import re
import subprocess
import time
import uuid
from pathlib import Path, PurePosixPath, PureWindowsPath

import print_checks as ck
import print_wire as wire
from print_checks import canonical, equal, old, require

BASE = "bf752a2a407efa16afccb9c87e8f035914b25e37"
PINS = {
    "minilab/index.json": "36b1fc942f33b88fa1bc4fc6bb255c0ccf1f1853014cda3df07e6cfd657307be",
    "profiles/kodak_2383.json": "d70530a7ffe0ce291d4e5d353bfbdd2ff3fb4ae1497b0d088d039c8cd3101116",
    "profiles/kodak_vision3_50d.json": "80f1ac75e7f9ccade3728ad659d5f67165a4040083c4b30933339e941e13961d",
    "minilab/kodak_vision3_50d__kodak_2383.lut3d":
        "21bacee2a13584f98b9a4e13e496b380a4fefb198045f949adc7aa856a82a88e",
    "spektrafilm_constants.bin": "f2c06600606fa169171f58b6639d2669f372a2b39ebe9c72e3edeff5f6d7d31d",
    "io/sRGB.icc": ck.ICC,
}
SHADERS = ("spk_minilab", "spk_minilab_image", "spk_minilab_image_linear",
           "spk_optical_dodge_burn", "spk_print_exposure")
SURFACES = ("preview", "proof", "tiff16")


def digest(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        for data in iter(lambda: stream.read(1048576), b""):
            result.update(data)
        return result.hexdigest()


def read(path):
    require(path.is_file() and path.resolve() == path, "expected local receipt")
    return ck.decode(path.read_bytes())


def tools():
    return {p.name: digest(p) for p in (Path(__file__), Path(ck.__file__), Path(wire.__file__),
            Path(old.__file__), ck.HERE / "PLAN.md", Path(old.__file__).with_name("composition_grid.cpp"))}


def identify(host, resources, grid):
    hashes = {key: digest(resources / key) for key in PINS}
    equal(hashes, PINS, "material pins")
    variants = [p for p in (resources / "vulkan").glob("*.spv")
                if p.stem.startswith(("spk_minilab", "spk_optical_dodge_burn", "spk_print_exposure"))]
    spv = {p.stem: digest(p) for p in variants}
    require(set(SHADERS) <= set(spv), "missing shader")
    return dict(base=BASE, host=str(host), resources=str(resources), grid=str(grid),
                host_sha=digest(host), grid_sha=digest(grid), materials=hashes,
                spv=spv, scripts=tools(), flags=wire.FLAGS, limit=wire.LIMIT)


def command(identity):
    return [identity["host"], "--resources", identity["resources"], "--log-level", "error"]


def recordings(root):
    """Fixed names only. The replay never follows registry paths to a machine's resources."""
    files = {"fixture.png", "C.bin", "Q.bin", "run.json"}
    suffix = ".tif" if read(root / "run.json")["surface"] == "tiff16" else ".rgba"
    for name, numbers in ck.steps():
        require((root / name).resolve() == root / name, "linked session")
        files.update(f"{name}/{part}" for part in ("open.json", "exit.json", "closed.json", "stderr.txt"))
        for number in numbers:
            files.update(f"{name}/{number:02d}{ext}" for ext in (suffix, ".json"))
        actual = {p.name for p in (root / name).iterdir() if p.name != "isolated"}
        require(actual == {s.split("/")[1] for s in files if s.startswith(name + "/")},
                f"{name} capture inventory")
    require({p.name for p in root.iterdir()} - {"stage", "receipt.json", "isolated-C", "isolated-Q"} ==
            {s.split("/")[0] for s in files}, "surface inventory")
    require(all((root / p).is_file() and (root / p).resolve() == root / p for p in files),
            "unexpected capture path")
    return {p: digest(root / p) for p in sorted(files)}


def mark(root, value):
    """One exclusive creator. No sharing-sensitive rename or stale-file recreation."""
    path = root / "stage"
    flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0)
    if value.startswith("start "):
        flags |= os.O_CREAT | os.O_EXCL
    else:
        require(path.resolve() == path, "linked stage")
    data = (value + "\n").encode("ascii")
    fd = os.open(path, flags, 0o600)
    try:
        require(os.write(fd, data) == len(data), "short stage write")
    except BaseException as first:
        try:
            os.close(fd)
        except BaseException as error:
            first.add_note(f"stage close: {error!r}")
        raise
    os.close(fd)


def stage_bytes(surface, batch_id):
    require(surface in SURFACES and isinstance(batch_id, str)
            and re.fullmatch("[0-9a-f]{32}", batch_id), "invalid batch")
    labels = ["start", "grid-C", "grid-Q"]
    for name, numbers in ck.steps():
        labels.append(f"start-{name}")
        labels.extend(f"running-{name}-{number:02d}" for number in numbers)
        labels.append(f"done-{name}")
    labels.append("replay")
    require(len(labels) == 62, "stage count")
    return "".join(f"{label} {surface} {batch_id}\n" for label in labels).encode("ascii") + b"complete\n"


class Replay:
    def __init__(self, root, run):
        self.root = root
        self.batch_id = run["batch"]
        self.surface = run["surface"]
        self.identity = i = run["identity"]
        require(self.surface in SURFACES, "surface")
        ck.fields(i, dict(base=BASE, materials=PINS, scripts=tools(), flags=wire.FLAGS,
                          limit=wire.LIMIT), "inputs")
        require(set(SHADERS) <= set(i["spv"]), "shader inventory")
        for sha in (i["host_sha"], i["grid_sha"], *i["spv"].values()):
            require(re.fullmatch("[a-f0-9]{64}", sha), "binary digest")
        path = PureWindowsPath if PureWindowsPath(run["root"]).drive else PurePosixPath
        self.origin = path(run["root"])
        for target in (self.origin, path(i["host"]), path(i["resources"]), path(i["grid"])):
            require(target.is_absolute() and ".." not in target.parts, "registered path")
        self.open_args = dict(path=str(self.origin / "fixture.png"), process_version=2,
                              params=ck.PARAMS)
        require((root / "fixture.png").read_bytes() == old.fixture(), "input")
        self.grids = {arm: ck.check_grid((root / f"{arm}.bin").read_bytes(), arm) for arm in "CQ"}
        self.frames, self.pairs = {}, []
        self.config = None

    def begin(self, name, info):
        wire.check_errors(info["hello"])
        wire.check_errors(info["opened"])
        self.name = name
        self.warm = name == "warm"
        self.progress_ids = []
        self.engine_sid = None
        i = self.identity
        ck.fields(info, dict(batch=self.batch_id, process=name, cmd=command(i), args=self.open_args,
                             host_sha=i["host_sha"], method=ck.METHOD[self.surface]), "launch")
        device = ck.device(info["hello"], i["resources"], self.surface)
        self.sid = info["opened"]["session"]
        self.params = ck.opened(info["opened"])
        config = dict(device=device, params=self.params, profile=info["opened"]["input_profile"])
        if self.config is None:
            self.config = config
        equal(config, self.config, "cold/warm identity and parameters")

    def target(self, number):
        return str(self.origin / self.name / f"{number:02d}.tif")

    def step(self, number, record, data):
        wire.check_errors(record)
        equal(record["batch"], self.batch_id, "frame batch")
        target = self.target(number)
        progress, sid = ck.check_step(record, self.surface, number, self.warm, self.sid,
                                      target, self.params)
        # engine.cpp next_id() is process-global. No fixed initial value or gap size.
        value = int(progress[1:])
        require(not self.progress_ids or value > self.progress_ids[-1], "stale progress id")
        self.progress_ids.append(value)
        require(self.engine_sid in (None, sid), "engine session changed")
        self.engine_sid = sid
        image = ck.pixels(data, self.surface, number, record["result"], target)
        if self.warm:
            self.frames[number] = image
            if number == len(ck.NUMBERS):
                self.locality = ck.warm_controls(self.frames)
        else:
            delta = ck.identical(self.frames[number], image, f"cold step {number}")
            self.pairs.append(dict(step=number, arm=ck.STEPS[number-1], state=ck.STATES[number-1],
                                   warm=ck.status(number, True), cold=ck.status(number, False),
                                   rgb=old.digest(image.tobytes()), delta=delta))

    def end(self, folder):
        ck.resident(read(folder / "closed.json"))
        record = read(folder / "exit.json")
        wire.check_exit(record, 5 + 4 * len(self.progress_ids))
        stderr = (folder / "stderr.txt").read_bytes()
        require(record["stderr_bytes"] == len(stderr)
                and record["stderr_lines"] == wire.verify_stderr(stderr, self.warm), "stderr drain")

    def summary(self):
        equal([p["step"] for p in self.pairs], list(ck.NUMBERS), "incomplete cold controls")
        return dict(scope="B1/B2 node timing enabled", surface=self.surface, pairs=self.pairs,
                    controls=self.locality, grids=self.grids, device=self.config["device"],
                    params_sha=old.digest(canonical(self.params).encode()))


def replay(root):
    run = read(root / "run.json")
    batch = Replay(root, run)
    for name, numbers in ck.steps():
        folder = root / name
        batch.begin(name, read(folder / "open.json"))
        suffix = "tif" if batch.surface == "tiff16" else "rgba"
        for number in numbers:
            batch.step(number, read(folder / f"{number:02d}.json"),
                       (folder / f"{number:02d}.{suffix}").read_bytes())
        batch.end(folder)
    return batch.summary()


def verify(root):
    root = root.resolve(strict=True)
    require((root / "stage").resolve() == root / "stage", "linked stage")
    run = read(root / "run.json")
    expected = stage_bytes(run["surface"], run["batch"])
    require((root / "stage").read_bytes() == expected, "stage sequence or batch")
    receipt = read(root / "receipt.json")
    equal(receipt["stage_sha256"], old.digest(expected), "stage identity")
    equal(recordings(root), receipt["files"], "capture drift")
    report = replay(root)
    equal(report, receipt["report"], "report mismatch")
    return report


def compare(roots):
    reports = []
    seen = set()
    for surface, root in zip(SURFACES, roots, strict=True):
        report = verify(root)
        require(report["surface"] == surface, "out-of-order surfaces")
        run = read(root.resolve() / "run.json")
        require(run["batch"] not in seen, "reused batch identifier")
        seen.add(run["batch"])
        stable = dict(identity=run["identity"], device=report["device"],
                      params=report["params_sha"], grids=report["grids"])
        if not reports:
            reference = stable
        equal(stable, reference, "surface configuration or tool drift")
        reports.append(report)
    return dict(surfaces=list(SURFACES), pairs=sum(len(r["pairs"]) for r in reports),
                scope="B1/B2 node timing enabled")


def capture_session(batch, name, numbers, deadline, publish):
    folder = batch.root / name
    folder.mkdir()
    args = batch.open_args
    cmd = command(batch.identity)
    publish(f"start-{name}")
    sha = digest(Path(cmd[0]))
    equal(sha, batch.identity["host_sha"], "host changed")
    with wire.Host(cmd, folder, deadline) as client:
        hello = client.call("hello")
        ck.device(hello, batch.identity["resources"], batch.surface)
        opened = client.call("open", args)
        info = dict(batch=batch.batch_id, process=name, cmd=cmd, host_sha=sha, args=args, hello=hello,
                    opened=opened, method=ck.METHOD[batch.surface])
        old.save(folder / "open.json", info)
        batch.begin(name, info)
        session = dict(session=batch.sid)
        for number in numbers:
            publish(f"running-{name}-{number:02d}")
            request = ck.request(batch.surface, number, batch.sid, batch.target(number))
            export = batch.surface == "tiff16"
            response = client.call(info["method"], request, pixels=not export)
            progress = client.call("progress", session)
            if export:
                result = response
                data = (folder / f"{number:02d}.tif").read_bytes()
            else:
                result, data = response
                (folder / f"{number:02d}.rgba").write_bytes(data)
            record = dict(batch=batch.batch_id, args=request, result=result, progress=progress,
                          params=client.call("get_params", session)["params"],
                          memory=client.call("memory_report"))
            old.save(folder / f"{number:02d}.json", record)
            batch.step(number, record, data)
        equal(client.call("close", session), {}, "close")
        old.save(folder / "closed.json", client.call("memory_report"))
    batch.end(folder)
    publish(f"done-{name}")


def capture(surface, host, resources, grid, root):
    deadline = time.monotonic() + wire.LIMIT
    host, resources, grid = (x.resolve(strict=True) for x in (host, resources, grid))
    require(not root.is_symlink(), "linked output")
    root = root.resolve()
    require(not root.is_relative_to(old.ENGINE.parent) and not root.is_relative_to(resources),
            "output must be external")
    root.mkdir(exist_ok=True)
    require(not any(root.iterdir()), "output not empty")
    batch_id = uuid.uuid4().hex
    expected = stage_bytes(surface, batch_id)
    current = "start"

    def publish(label):
        nonlocal current
        current = label
        mark(root, f"{label} {surface} {batch_id}" if label != "complete" else label)

    # Do not append a failure to another writer's file on an exclusive-create failure.
    publish("start")
    try:
        identity = identify(host, resources, grid)
        run = dict(surface=surface, batch=batch_id, root=str(root), identity=identity)
        old.save(root / "run.json", run)
        (root / "fixture.png").write_bytes(old.fixture())
        for arm in "CQ":
            publish(f"grid-{arm}")
            tool = subprocess.run([str(grid)], input=(canonical(ck.grid_request(arm))+"\n").encode(),
                                  capture_output=True, check=True, timeout=min(10, wire.remaining(deadline)),
                                  cwd=root, env=wire.isolate(root / f"isolated-{arm}"))
            require(not tool.stderr, "grid stderr")
            (root / f"{arm}.bin").write_bytes(tool.stdout)
        batch = Replay(root, run)
        for name, numbers in ck.steps():
            capture_session(batch, name, numbers, deadline, publish)
        publish("replay")
        equal(identify(host, resources, grid), identity, "build drift")
        files = recordings(root)
        report = replay(root)
        equal(report, batch.summary(), "live/offline disagreement")
        require((root / "stage").read_bytes() == expected.removesuffix(b"complete\n"),
                "incomplete stage history")
        old.save(root / "receipt.json", dict(files=files, report=report,
                                             stage_sha256=old.digest(expected)))
        wire.remaining(deadline)
        publish("complete")
        require((root / "stage").read_bytes() == expected, "inconsistent final stage")
        return report
    except BaseException as first:
        try:
            publish(f"failed-{current}")
        except BaseException as error:
            first.add_note(f"stage failure record: {error!r}")
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    collect = commands.add_parser("capture")
    collect.add_argument("surface", choices=SURFACES)
    for arg in ("host", "resources", "grid", "root"):
        collect.add_argument(arg, type=Path)
    commands.add_parser("verify").add_argument("root", type=Path)
    commands.add_parser("compare").add_argument("roots", type=Path, nargs=3)
    args = vars(parser.parse_args())
    action = args.pop("action")
    print(canonical({"capture": capture, "verify": verify, "compare": compare}[action](**args)))


if __name__ == "__main__":
    main()
