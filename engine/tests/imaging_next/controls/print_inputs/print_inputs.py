"""P B1/B2 supplemental cells. Only capture launches processes, under external supervision."""

import argparse
import contextlib
import itertools
import re
import subprocess
import time
import uuid
from pathlib import Path, PurePosixPath, PureWindowsPath

import print_material as mat
import print_trajectory as path
from print_checks import canonical, equal, fields, require
from print_material import GRIDS, HERE, SPACES, H, W, base, ck, dng, old, wire

KINDS = ("png", "dng")
CELLS = tuple(itertools.product(KINDS, SPACES, base.SURFACES))
SHADERS = set(base.SHADERS) | {
    "spk_bayer_rcd_direction",
    "spk_bayer_rcd_green",
    "spk_bayer_rcd_opposite",
    "spk_bayer_rcd_rgb_strip",
    "spk_bayer_chroma_defringe",
    "spk_spectral_epilogue",
    "spk_curves",
    "spk_print_expose_develop",
    "spk_cam16ucs_compress",
    "spk_view_cam16",
    "spk_view_pack",
    "spk_matmul3",
}


def tools():
    files = [
        Path(__file__),
        Path(mat.__file__),
        Path(path.__file__),
        HERE / "PLAN.md",
        Path(dng.__file__),
        Path(dng.wp.__file__),
        Path(mat.evidence.__file__),
        Path(dng.__file__).with_name("dcp_rpc.py"),
        old.ENGINE / "tests/host_smoke.py",
        HERE.parents[1] / "raw03a/raw03a_instrument.py",
    ]
    return {str(p.relative_to(old.ENGINE).as_posix()): base.digest(p) for p in files}


def identify(host, resources, grid):
    identity = base.identify(host, resources, grid)
    spv = {p.stem: base.digest(p) for p in (resources / "vulkan").glob("*.spv")}
    require(SHADERS <= spv.keys(), "missing SPV")
    identity.update(spv=spv, supplemental=tools())
    return identity


def registry_fixed():
    return {
        "scope": "print-inputs-v1",
        "fixtures": {k: old.digest(mat.fixture(k)) for k in KINDS},
        "icc": {"srgb": ck.ICC, "display-p3": old.digest(mat.p3_template())},
    }


def register(host, resources, grid, registry):
    """The supervisor keeps this file and its SHA-256 outside all twelve captures."""
    target = dng.local(registry)
    host, resources, grid = (p.resolve(strict=True) for p in (host, resources, grid))
    require(not target.resolve().is_relative_to(resources), "external registry only")
    rows = [{"index": i, "cell": cell, "batch": uuid.uuid4().hex} for i, cell in enumerate(CELLS, 1)]
    item = dict(
        registry_fixed(), registry=uuid.uuid4().hex, identity=identify(host, resources, grid), cells=rows
    )
    with target.open("xb") as stream:
        stream.write((canonical(item) + "\n").encode())
    return {"registry": item["registry"], "sha256": base.digest(target), "cells": rows}


def registration(file):
    raw = dng.read(file)
    item = ck.decode(raw)
    require((canonical(item) + "\n").encode() == raw, "noncanonical registration")
    fields(item, registry_fixed(), "registry")
    seen = {item["registry"]}
    require(re.fullmatch("[0-9a-f]{32}", item["registry"]) is not None, "registration id")
    numbers = {}
    for i, (row, cell) in enumerate(zip(item["cells"], CELLS, strict=True), 1):
        batch = row["batch"]
        require(re.fullmatch("[0-9a-f]{32}", batch) and batch not in seen, "batch collision")
        equal(row, {"index": i, "cell": cell, "batch": batch}, "cell registration")
        numbers[cell] = batch
        seen.add(batch)
    return item, numbers, raw


def binding(root, run, expected_registry=None):
    item, numbers, raw = registration(root / "registry.json")
    require(expected_registry is None or expected_registry == raw, "different experiment registry")
    cell = tuple(run["cell"])
    require(cell in numbers, "unregistered cell")
    equal(
        run,
        {
            "cell": cell,
            "root": run["root"],
            "batch": numbers[cell],
            "identity": item["identity"],
            "registry": item["registry"],
            "registry_sha256": old.digest(raw),
        },
        "registered run",
    )
    return cell


def stage_bytes(cell, batch):
    require(tuple(cell) in CELLS and re.fullmatch(r"[0-9a-f]{32}", batch), "cell or batch")
    labels = ["start"] + [f"grid-{arm}" for arm in GRIDS]
    for name, numbers in path.steps():
        labels.extend((f"start-{name}", f"source-{name}"))
        labels.extend(f"running-{name}-{n:02d}" for n in numbers)
        labels.append(f"done-{name}")
    labels.append("replay")
    require(len(labels) == 49, "stage count")
    return (
        "".join(f"{label} {' '.join(cell)} {batch}\n" for label in labels).encode("ascii") + b"complete\n"
    )


def filename(surface, n):
    if not n:
        return "source.f32"
    return f"{n:02d}." + ("tif" if surface == "tiff16" else "rgba")


def recordings(root, cell):
    kind, _, surface = cell
    files = {"run.json", "registry.json", f"fixture.{kind}", *(f"{a}.bin" for a in GRIDS)}
    scratch = {f"isolated-{a}" for a in GRIDS}
    for name, numbers in path.steps():
        folder = root / name
        require(folder.resolve() == folder, "linked process")
        items = {"open.json", "closed.json", "exit.json", "stderr.txt", "source.json", "source.f32"}
        for n in numbers:
            items.update((f"{n:02d}.json", filename(surface, n)))
        require({p.name for p in folder.iterdir()} - {"isolated"} == items, "process inventory")
        files.update(f"{name}/{item}" for item in items)
    require(
        {p.name for p in root.iterdir()} - scratch - {"stage", "receipt.json"}
        == {f.split("/")[0] for f in files},
        "cell inventory",
    )
    for f in files:
        p = root / f
        require(p.is_file() and p.resolve() == p and p.stat().st_nlink == 1, "invalid capture file")
    return {f: base.digest(root / f) for f in sorted(files)}


class Host(wire.Host):
    """The original success branch expects 14 prints. Check this cell's trace after draining."""

    def __exit__(self, exc_type, exc, tb):
        if exc is not None:
            return super().__exit__(exc_type, exc, tb)
        try:
            equal(self.call("shutdown"), {}, "shutdown")
            self.p.stdin.close()
            self.tail = bool(self.p.stdout.read(1))
            require(not self.tail, "unexpected stdout")
            self.p.wait(timeout=wire.remaining(self.deadline))
        except BaseException as first:
            self._cleanup(first)
            raise
        self._cleanup(None)
        require(not self.expired and not self.worker.is_alive(), "timeout or stalled reader")
        wire.check_exit(self.exit_record, self.count)
        path.check_stderr((self.directory / "stderr.txt").read_bytes(), self.directory.name == "warm")


def captured(client, folder, method, args, n, batch, cell):
    export = method == "export_frame"
    response = client.call(method, args, pixels=not export)
    session = {"session": args["session"]}
    progress = client.call("progress", session)
    if export:
        result = response
    else:
        result, data = response
        with (folder / filename(cell[2], n)).open("xb") as stream:
            stream.write(data)
    record = {
        "batch": batch,
        "cell": cell,
        "process": folder.name,
        "method": method,
        "step": n,
        "args": args,
        "result": result,
        "progress": progress,
        "params": client.call("get_params", session)["params"],
        "memory": client.call("memory_report"),
    }
    old.save(folder / (f"{n:02d}.json" if n else "source.json"), record)


def run_cell(root, run, *, deadline=None, publish=None):
    """One schedule and one set of assertions, used both during capture and offline."""
    live = deadline is not None
    cell, batch, identity = tuple(run["cell"]), run["batch"], run["identity"]
    stage_bytes(cell, batch)
    kind, space, surface = cell
    fields(
        identity,
        {
            "base": base.BASE,
            "materials": base.PINS,
            "scripts": base.tools(),
            "supplemental": tools(),
            "flags": wire.FLAGS,
            "limit": wire.LIMIT,
        },
        "B0",
    )
    require(SHADERS <= identity["spv"].keys(), "shader inventory")
    for sha in (identity["host_sha"], identity["grid_sha"], *identity["spv"].values()):
        require(re.fullmatch(r"[0-9a-f]{64}", sha), "invalid program identity")
    cls = PureWindowsPath if PureWindowsPath(run["root"]).drive else PurePosixPath
    origin = cls(run["root"])
    for p in (origin, *(cls(identity[k]) for k in ("host", "grid", "resources"))):
        require(
            p.is_absolute() and ".." not in p.parts and not str(p).startswith(("\\\\", "//")),
            "invalid registration",
        )
    source_file = f"fixture.{kind}"
    fixture = mat.fixture(kind)
    require((root / source_file).read_bytes() == fixture, "source file")
    grids = {a: mat.check_grid((root / f"{a}.bin").read_bytes(), a) for a in GRIDS}
    cmd = base.command(identity)
    opening = {"path": str(origin / source_file), "process_version": 2, "params": ck.PARAMS}
    if kind == "dng":
        opening.update(decode=mat.DECODE)
    frames, pairs = {}, []
    reference = linear = None
    for name, numbers in path.steps():
        warm = name == "warm"
        folder = root / name
        if live:
            publish(f"start-{name}")
            folder.mkdir()
            equal(base.digest(Path(cmd[0])), identity["host_sha"], "program changed")
            require((root / source_file).read_bytes() == fixture, "fixture drift")
        context = Host(cmd, folder, deadline) if live else contextlib.nullcontext()
        with context as client:
            launch = {
                "batch": batch,
                "cell": cell,
                "process": name,
                "cmd": cmd,
                "args": opening,
                "host_sha": identity["host_sha"],
            }
            if live:
                hello = client.call("hello")
                ck.device(hello, identity["resources"], surface)
                require(path.SOURCE in hello["methods"], "missing linear capture")
                opened = client.call("open", opening)
                old.save(folder / "open.json", dict(launch, hello=hello, opened=opened))
            info = base.read(folder / "open.json")
            wire.check_errors(info)
            fields(info, launch, "launch")
            hello, opened = info["hello"], info["opened"]
            device = ck.device(hello, identity["resources"], surface)
            mat.evidence.device(hello, identity["resources"])
            require("progress" in hello["methods"], "progress unsupported")
            sid = opened["session"]
            require(re.fullmatch(r"s[0-9]+", sid), "wire session")
            config = {"device": device, "opened": mat.opened(opened, kind)}
            if reference is None:
                reference = config
            equal(config, reference, "cold/warm device or settings")
            previous, engine_sid = 0, None
            for n in (0, *numbers):
                target = str(origin / name / filename(surface, n))
                method = ck.METHOD[surface] if n else path.SOURCE
                args = path.request(surface, space, n, sid, target)
                if live:
                    publish(f"running-{name}-{n:02d}" if n else f"source-{name}")
                    captured(client, folder, method, args, n, batch, cell)
                record = base.read(folder / (f"{n:02d}.json" if n else "source.json"))
                fields(
                    record,
                    {
                        "batch": batch,
                        "cell": cell,
                        "process": name,
                        "method": method,
                        "step": n,
                        "args": args,
                    },
                    "render request",
                )
                pid, session = path.status(record, n, warm, opened["params"])
                require(pid > previous and engine_sid in (None, session), "stale progress or session")
                previous, engine_sid = pid, session
                data = dng.read(folder / filename(surface, n))
                if not n:
                    sha = path.source(data, record["result"], kind)
                    if linear is None:
                        linear = sha
                    equal(sha, linear, "linear source drift")
                    continue
                rgb = path.pixels(data, surface, space, record["result"], target)
                if warm:
                    frames[n] = rgb
                    path.restore(n, frames)
                    if n == 6:
                        controls = path.controls(frames)
                else:
                    delta = ck.identical(frames[n], rgb, f"warm/cold {n}")
                    pairs.append(
                        {
                            "step": n,
                            "arm": path.TRACK[n - 1],
                            "rgb": old.digest(rgb.tobytes()),
                            "red": old.digest(rgb[:20, -30:, :].tobytes()),
                            "warm": path.expected(n, True),
                            "cold": path.expected(n, False),
                            "delta": delta,
                        }
                    )
            if live:
                equal(client.call("close", {"session": sid}), {}, "close")
                old.save(folder / "closed.json", client.call("memory_report"))
        path.resident(base.read(folder / "closed.json"))
        exit_info = base.read(folder / "exit.json")
        wire.check_exit(exit_info, 5 + 4 * (1 + len(numbers)))
        stderr = (folder / "stderr.txt").read_bytes()
        require(
            exit_info["stderr_bytes"] == len(stderr)
            and exit_info["stderr_lines"] == path.check_stderr(stderr, warm),
            "diagnostic drain",
        )
        if live:
            publish(f"done-{name}")
    require(len(pairs) == 8, "incomplete series")
    return {
        "scope": "B1/B2 timed host only",
        "cell": cell,
        "batch": batch,
        "pairs": pairs,
        "controls": controls,
        "grids": grids,
        "source": old.digest(fixture),
        "linear": linear,
        "device": reference["device"],
        "opened": old.digest(canonical(reference["opened"]).encode()),
        "params": old.digest(canonical(reference["opened"]["params"]).encode()),
    }


def verify(root, expected_registry=None):
    root = root.resolve(strict=True)
    run = base.read(root / "run.json")
    cell = binding(root, run, expected_registry)
    expected = stage_bytes(cell, run["batch"])
    require(dng.read(root / "stage") == expected, "incomplete or foreign stage file")
    receipt = base.read(root / "receipt.json")
    equal(receipt["stage_sha256"], old.digest(expected), "stage identity")
    equal(receipt["files"], recordings(root, cell), "artifact drift")
    report = run_cell(root, run)
    equal(report, receipt["report"], "replay mismatch")
    return report


def compare(roots, registry):
    external, _, expected_registry = registration(registry)
    require(
        not any(registry.resolve().is_relative_to(r.resolve()) for r in roots),
        "external registration required",
    )
    seen, batches, inputs = set(), set(), {}
    red = {}
    reference = None
    for root in roots:
        report = verify(root, expected_registry)
        cell = tuple(report["cell"])
        require(cell not in seen and report["batch"] not in batches, "cell or batch reused")
        seen.add(cell)
        batches.add(report["batch"])
        red[cell] = [p["red"] for p in report["pairs"]]
        stable = {
            "identity": base.read(root.resolve() / "run.json")["identity"],
            "device": report["device"],
            "params": report["params"],
            "grids": report["grids"],
        }
        if reference is None:
            reference = stable
        equal(stable, reference, "program, recipe or grid drift")
        record = {k: report[k] for k in ("source", "linear", "opened")}
        equal(record, inputs.setdefault(cell[0], record), "cross-cell input changed")
    require(seen == set(CELLS), "missing cells")
    for kind, surface in itertools.product(KINDS, base.SURFACES):
        s, p = (red[kind, space, surface] for space in SPACES)
        require(all(a != b for a, b in zip(s, p, strict=True)), "unresolved red patch across color spaces")
    require(inputs["png"]["linear"] != inputs["dng"]["linear"], "unresolved input contrast")
    require(dng.read(registry) == expected_registry, "registration changed")
    return {
        "registry": external["registry"],
        "cells": len(seen),
        "pairs": 8 * len(seen),
        "processes": 9 * len(seen),
        "inputs": inputs,
        "scope": "B1/B2 timed host only",
    }


def capture(kind, space, surface, host, resources, grid, root, registry):
    deadline = time.monotonic() + wire.LIMIT
    host, resources, grid = (p.resolve(strict=True) for p in (host, resources, grid))
    root = dng.local(root).resolve()
    require(not root.is_relative_to(resources), "external output only")
    root.mkdir(exist_ok=True)
    require(not any(root.iterdir()), "cell must be empty")
    cell = kind, space, surface
    original, batches, raw = registration(registry)
    batch = batches[cell]
    expected = stage_bytes(cell, batch)
    current = "start"

    def publish(label):
        nonlocal current
        current = label
        base.mark(root, f"{label} {' '.join(cell)} {batch}" if label != "complete" else label)

    publish("start")
    try:
        identity = identify(host, resources, grid)
        equal(identity, original["identity"], "unexpected host or resources")
        with (root / "registry.json").open("xb") as stream:
            stream.write(raw)
        run = {
            "cell": cell,
            "batch": batch,
            "root": str(root),
            "identity": identity,
            "registry": original["registry"],
            "registry_sha256": old.digest(raw),
        }
        old.save(root / "run.json", run)
        with (root / f"fixture.{kind}").open("xb") as stream:
            stream.write(mat.fixture(kind))
        for arm in GRIDS:
            publish(f"grid-{arm}")
            request = {
                "width": W,
                "height": H,
                "adjustments": {"opticalDodgeBurn": mat.brush(arm)},
                "with_coverage": True,
            }
            result = subprocess.run(
                [str(grid)],
                input=(canonical(request) + "\n").encode(),
                cwd=root,
                capture_output=True,
                check=True,
                timeout=min(10, wire.remaining(deadline)),
                env=wire.isolate(root / f"isolated-{arm}"),
            )
            require(not result.stderr, "grid diagnostics")
            mat.check_grid(result.stdout, arm)
            with (root / f"{arm}.bin").open("xb") as stream:
                stream.write(result.stdout)
        report = run_cell(root, run, deadline=deadline, publish=publish)
        publish("replay")
        require(dng.read(registry) == raw, "registration changed")
        binding(root, run, raw)
        equal(identify(host, resources, grid), identity, "resource drift")
        files = recordings(root, cell)
        equal(base.read(root / "run.json"), run, "registration drift")
        equal(run_cell(root, run), report, "live/offline disagreement")
        require(dng.read(root / "stage") == expected.removesuffix(b"complete\n"), "early stage mismatch")
        old.save(
            root / "receipt.json", {"files": files, "report": report, "stage_sha256": old.digest(expected)}
        )
        wire.remaining(deadline)
        publish("complete")
        require(dng.read(root / "stage") == expected, "final stage mismatch")
        return report
    except BaseException as first:
        try:
            publish(f"failed-{current}")
        except BaseException as error:  # noqa: BLE001 - a second marker failure must not hide the first
            first.add_note(f"stage failure record: {error!r}")
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    create = actions.add_parser("register")
    for arg in ("host", "resources", "grid", "registry"):
        create.add_argument(arg, type=Path)
    collect = actions.add_parser("capture")
    collect.add_argument("kind", choices=KINDS)
    collect.add_argument("space", choices=SPACES)
    collect.add_argument("surface", choices=base.SURFACES)
    for arg in ("host", "resources", "grid", "root"):
        collect.add_argument(arg, type=Path)
    actions.add_parser("verify").add_argument("root", type=Path)
    full = actions.add_parser("compare")
    full.add_argument("roots", nargs=len(CELLS), type=Path)
    for command in (collect, full):
        command.add_argument("--registry", required=True, type=Path)
    args = vars(parser.parse_args())
    action = args.pop("action")
    entry = {"register": register, "capture": capture, "verify": verify, "compare": compare}
    print(canonical(entry[action](**args)))


if __name__ == "__main__":
    main()
