"""C/B1 off-only synthetic DNG driver. Run only under the controlling device gate."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import tempfile
import threading

import b1_evidence as ev
from b1_evidence import canonical, require
from b1_source import ROOT, build_source, _reject_git_worktree, _reject_reparse_ancestors

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parents[1] / "baseline")]
from composition import Host, call, isolated
from wp3i_fixtures import Tag, make_tiff
from raw03a_synth import write_dng

TIMEOUT = 120
REQUIRED = {"spektrafilm_constants.bin", "profiles/kodak_vision3_50d.json",
            "profiles/kodak_2383.json", "minilab/index.json",
            "minilab/kodak_vision3_50d__kodak_2383.lut3d"}
SHADERS = {"spk_tc_b", "spk_upsample_expose", "spk_upsample_expose_image",
           "spk_minilab", "spk_minilab_image", "spk_bayer_rcd_direction"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def load(path):
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=_unique)


def save(path, data):
    with path.open("x", encoding="utf8") as f:
        f.write(canonical(data) + "\n")


def new_output(path):
    _reject_reparse_ancestors(path)
    _reject_git_worktree(path)
    path.mkdir(parents=True)


def fixture_bytes():
    """Reuse RAW-03A's CFA and WP-3I's IFD packer. Only the ASCII tags vary."""
    doc = load(ROOT / "docs/imaging-next/RAW01-C1.json")
    require(doc["scope"] == "B2" and doc["executed"] is False and
            tuple((r["make"], r["model"]) for r in doc["auto"]) == ev.CASES and
            doc["bypass"]["camera_ssf_profile"] == "off", "camera declaration changed")

    def sample(x, y):
        return 1600 + 171*x + 83*y + (4800, 800, 800, 2400)[2*(y % 2) + x % 2]

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "base.dng"
        write_dng(path, ev.W, ev.H, sample)
        raw = path.read_bytes()
    tags = []
    for i in range(struct.unpack_from("<H", raw, 8)[0]):
        at = 10 + 12*i
        key, typ, count, offset = struct.unpack_from("<HHII", raw, at)
        length = count * {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 10: 8}[typ]
        start = at + 8 if length <= 4 else offset
        if key == 273:
            require(offset == len(raw) - ev.W*ev.H*2, "unexpected CFA layout")
        elif key != 50708:
            tags.append(Tag(key, typ, count, raw[start:start+length]))
    images = []
    for make, model in ev.CASES:
        strip = Tag(273, 4, 1, bytes(4))
        fields = [*tags, strip]
        for key, text in ((271, make), (272, model), (50708, model)):
            data = text.encode("ascii") + b"\0"
            fields.append(Tag(key, 2, len(data), data))
        strip.data = struct.pack("<I", len(make_tiff(fields)))
        images.append(make_tiff(fields) + raw[-ev.W*ev.H*2:])
    return images


def fixtures(folder, create=False, *, frozen=None):
    images = fixture_bytes()
    if frozen is not None:
        images = images[:len(frozen)]
        require(tuple(map(digest, images)) == frozen, "fixture digest mismatch")
    if create:
        new_output(folder)
    expected = {}
    for number, raw in enumerate(images, 1):
        path = folder / f"{number:02}.dng"
        _reject_reparse_ancestors(path)
        if create:
            with path.open("xb") as f:
                f.write(raw)
        require(path.stat().st_nlink == 1 and path.read_bytes() == raw, "unexpected synthetic DNG")
        expected[path.name] = digest(raw)
    require(set(expected) == {p.name for p in folder.iterdir()}, "unexpected fixture inventory")
    return expected


def inventory(resources):
    for rel in REQUIRED | {"vulkan/" + k + ".spv" for k in SHADERS}:
        require((resources / rel).stat().st_size > 0, "empty resource " + rel)
    files = {p.relative_to(resources).as_posix(): sha(p)
             for p in sorted(resources.rglob("*")) if p.is_file()}
    return files


def _stage(folder, text):
    (folder / "stage").write_text(text, encoding="ascii")


FAULTS = {
    "vk_error": re.compile(r"VK_ERROR", re.I),
    "device_lost": re.compile(r"device[\s_-]+(?:is[\s_-]+)?lost\b", re.I),
    "result_minus4": re.compile(r"""VkResult[\s:="'()]*-4\b""", re.I),
    "out_of_memory": re.compile(r"out[\s_-]+of[\s_-]+(?:(?:device|host)[\s_-]+)?memory", re.I),
}


def stream_stats():
    streams = {name: dict(eof=False, lines=0, error_lines=0, **dict.fromkeys(FAULTS, 0))
               for name in ("stdout", "stderr")}
    streams["stdout"]["tail_bytes"] = 0
    return streams


def inspect_line(stats, line):
    stats["lines"] += 1
    matches = [name for name, pattern in FAULTS.items() if pattern.search(line)]
    for key in matches:
        stats[key] += 1
    stats["error_lines"] += int(bool(matches))


def header_fields(value):
    """Inspect decoded strings and numeric fields, never JSON escaping or pixel data."""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                yield key
                yield from header_fields(item)
            else:
                yield f"{key}: {item}"
    elif isinstance(value, list):
        for item in value:
            yield from header_fields(item)
    else:
        yield str(value)


class Client(Host):
    def __init__(self, cmd, env):
        self.finished = threading.Event()
        self.streams = stream_stats()
        super().__init__(cmd, env=env)

    def _drain(self):
        stats = self.streams["stderr"]
        try:
            for line in self.p.stderr:
                text = line.decode("utf8", "replace")
                inspect_line(stats, text)
                self.stderr.append(text[:2048].rstrip())
                del self.stderr[:-32]
            stats["eof"] = True
        finally:
            self.finished.set()

    def read_frame(self):
        try:
            header, payload = super().read_frame()
        except EOFError:
            raise EOFError("early end of host frames") from None
        # The binary pixel payload is not a diagnostic channel.
        inspect_line(self.streams["stdout"], "\0".join(header_fields(header)))
        return header, payload

    def drain_tail(self):
        stats = self.streams["stdout"]
        for line in self.p.stdout:
            stats["tail_bytes"] += len(line)
            inspect_line(stats, line.decode("utf8", "replace"))
        stats["eof"] = True


def _session(arm, host, resources, dng, folder, i, identity, *, cameras=ev.CASES,
             client_type=None, admit=None):
    preflight = arm == "preflight"
    case = folder / f"{i:02}"
    case.mkdir()
    env = isolated(case)
    env["SPEKTRAFILM_NODE_TIMINGS"] = "1"
    trace = case / "trace.bin"
    if arm in ("T", "N"):
        env["CR_B1_TRACE"] = str(trace)
    else:
        env.pop("CR_B1_TRACE", None)
    _stage(folder, f"start{i:02}")
    client = (client_type or Client)([str(host), "--resources", str(resources)], env)
    expired = threading.Event()
    tail = threading.Thread(target=client.drain_tail, daemon=True)

    def terminate():
        expired.set()
        if client.p.poll() is None:
            client.p.kill()

    timer = threading.Timer(TIMEOUT, terminate)
    timer.start()
    row = dict(case=i, arm=arm, host=identity["host"], resources=identity["resources"],
               input=identity["inputs"][dng.name])
    if "batch" in identity:
        row["batch"] = identity["batch"]
    try:
        _stage(folder, f"running{i:02}")
        hello, _ = call(client, "hello")
        save(case / "hello.json", hello)
        require(Path(hello["resources_dir"]).samefile(resources), "wrong activated resource path")
        ev.fields(hello["backend"], dict(api="vulkan", available=True), "Vulkan")
        require(2 in hello["process_versions"] and hello["backend"]["device_name"], "PV2 or device missing")
        row.update(backend=hello["backend"], build_info=hello["build_info"])
        require(sha(dng) == row["input"] and sha(host) == row["host"], "changed input/host")
        opened, _ = call(client, "open", dict(ev.REQUEST, path=str(dng)))
        row["open"] = opened
        save(case / "open.json", opened)
        ev.check_open(i, opened, cameras=cameras)
        sid = dict(session=opened["session"])
        if not preflight:
            row["before"], _ = call(client, "get_params", sid)
            row["source"], source = call(client, "render_source", dict(sid, process_version=2,
                                                                       long_edge=0, display="srgb"))
            (case / "source.u8").write_bytes(source)
            row["render"], pixels = call(client, "render", dict(sid, tier="full",
                                                                  format="rgba16", reprint=False))
            (case / "print.u16").write_bytes(pixels)
            pid = row["render"]["engine_progress_id"]
            row["progress"], _ = call(client, "progress", dict(sid, engine_progress_id=pid))
            row["after"], _ = call(client, "get_params", sid)
        _stage(folder, f"draining{i:02}")
        call(client, "close", sid)
        call(client, "shutdown")
        tail.start()
        row["exit"] = client.p.wait(timeout=15)
    finally:
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait(timeout=15)
        if tail.ident is None:
            tail.start()
        tail.join(timeout=5)
        row["drained"] = client.finished.wait(timeout=5) and not tail.is_alive()
        timer.cancel()
        timer.join()
        for stream in (client.p.stdin, client.p.stdout, client.p.stderr):
            stream.close()
        row["timeout"] = expired.is_set()
        row["returncode"] = client.p.returncode
        row["pending"] = len(client.early)
        row["streams"] = client.streams
        (case / "stderr.tail.txt").write_text("\n".join(client.stderr), encoding="utf8")
        save(case / "receipt.json", row)
    ev.check_io(row)
    observed = row
    if not preflight:
        observed = dict(row, source_bytes=source, pixels=pixels,
                        tap=trace.read_bytes() if trace.exists() else None)
        ev.check_row(observed, cameras=cameras)
    if admit is not None:
        admit(observed, hello)
    _stage(folder, f"done{i:02}")
    return row


def _identity(host, resources, inputs, out, arm, *, batch=None):
    assets = inventory(resources)
    save(out / "resources.json", assets)
    ident = dict(arm=arm, host=sha(host), resources=digest(canonical(assets).encode()),
                 inputs=inputs, request=ev.REQUEST)
    if batch is not None:
        ident["batch"] = batch
    save(out / "identity.json", ident)
    return ident


def capture(arm, host, resources, inputs, out, preflight=None):
    new_output(out)
    i = 0
    try:
        host, resources = host.resolve(strict=True), resources.resolve(strict=True)
        ident = _identity(host, resources, fixtures(inputs), out, arm)
        if arm != "preflight":
            control = read_arm(preflight, "preflight", ident["inputs"])
            require((control[0]["host"] == ident["host"]) == (arm == "X"), "wrong control binary")
            require(control[0]["resources"] == ident["resources"], "preflight resources")
        reference = None
        for i, name in enumerate(ident["inputs"], 1):
            r = _session(arm, host, resources, inputs / name, out, i, ident)
            if arm != "preflight":
                require(r["backend"] == control[i-1]["backend"], "device changed")
            current = (r["build_info"], r["backend"])
            if reference is None:
                reference = current
            require(current == reference, "engine or device changed")
        require(sha(host) == ident["host"] and fixtures(inputs) == ident["inputs"]
                and digest(canonical(inventory(resources)).encode()) == ident["resources"],
                "end identity check")
        _stage(out, "complete")
    except BaseException:
        _stage(out, f"failed{i:02}")
        raise
    return {"batch": arm, "opened": i, "rendered": 0 if arm == "preflight" else i,
            "c1_executed": False}


def read_arm(folder, arm, inputs, *, cameras=ev.CASES):
    require((folder / "stage").read_text(encoding="ascii") == "complete", "incomplete arm")
    ident = load(folder / "identity.json")
    assets = load(folder / "resources.json")
    require((REQUIRED | {"vulkan/" + k + ".spv" for k in SHADERS}) <= assets.keys(),
            "incomplete resources")
    ev.fields(ident, dict(arm=arm, inputs=inputs, request=ev.REQUEST,
                          resources=digest(canonical(assets).encode())), "identity")
    require(len(inputs) == len(cameras) and {p.name for p in folder.iterdir() if p.is_dir()} ==
            {f"{i:02}" for i in range(1, len(cameras) + 1)}, "wrong case inventory")
    rows = []
    for i, name in enumerate(inputs, 1):
        case = folder / f"{i:02}"
        r = load(case / "receipt.json")
        hello = load(case / "hello.json")
        ev.check_io(r)
        ev.fields(r, dict(arm=arm, case=i, host=ident["host"], resources=ident["resources"],
                         input=inputs[name], timeout=False, exit=0, returncode=0, drained=True,
                         backend=hello["backend"], build_info=hello["build_info"],
                         open=load(case / "open.json")), "receipt")
        ev.check_open(i, r["open"], cameras=cameras)
        ev.fields(r["backend"], dict(api="vulkan", available=True), "device")
        require(2 in hello["process_versions"] and r["backend"]["device_name"], "PV2 or device")
        if rows:
            ev.fields(r, dict(backend=rows[0]["backend"], build_info=rows[0]["build_info"]), "host")
        tap = case / "trace.bin"
        require(tap.exists() == (arm in ("T", "N")), "wrong trace provenance")
        if arm != "preflight":
            r.update(source_bytes=(case / "source.u8").read_bytes(),
                     pixels=(case / "print.u16").read_bytes(), tap=tap.read_bytes() if tap.exists() else None)
        rows.append(r)
    return rows


def verify(folder, x, t, n, preflight):
    inputs = fixtures(folder)
    control = read_arm(preflight, "preflight", inputs)
    arms = [read_arm(out, arm, inputs) for out, arm in zip((x, t, n), "XTN", strict=True)]
    nodes = []
    for prior, a, b, c in zip(control, *arms, strict=True):
        for k in ("host", "resources", "backend", "build_info"):
            require(canonical(prior[k]) == canonical(a[k]), "preflight/X " + k)
        nodes.append(ev.check_triplet([a, b, c]))
    return dict(scope="C-B1", synthetic=True, c1_executed=False, cases=len(nodes),
                arms=["X", "T", "N"], split=nodes.count(1), fused=nodes.count(2),
                printed_rgba16_components_per_arm=len(nodes)*ev.W*ev.H*4,
                output_mismatches=0, linear_mismatches=0, applications=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build-source")
    build.add_argument("arm", choices=("T", "N"))
    build.add_argument("root", type=Path)
    commands.add_parser("fixtures").add_argument("out", type=Path)
    for name in ("preflight", "capture", "verify"):
        p = commands.add_parser(name)
        if name == "capture":
            p.add_argument("arm", choices=("X", "T", "N"))
        for key in (("inputs", "x", "t", "n") if name == "verify" else
                    ("host", "resources", "inputs", "out")):
            p.add_argument(key, type=Path)
        if name != "preflight":
            p.add_argument("--preflight", type=Path)
    args = parser.parse_args()
    if args.command == "build-source":
        build_source(args.arm, args.root)
        result = {"instrumented": args.arm}
    elif args.command == "fixtures":
        result = {"fixtures": len(fixtures(args.out, create=True))}
    else:
        control = getattr(args, "preflight", None) or args.inputs.parent / "preflight"
        if args.command == "verify":
            result = verify(args.inputs, args.x, args.t, args.n, control)
        else:
            result = capture(getattr(args, "arm", "preflight"), args.host, args.resources,
                             args.inputs.absolute(), args.out.absolute(), control)
    print(canonical(result))


if __name__ == "__main__":
    main()
