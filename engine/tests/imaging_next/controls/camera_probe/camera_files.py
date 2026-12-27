"""C/B1 off-only replay of six parseable DNGs. No aliases or synthetic 07 substitute."""
import argparse
import json
import math
from pathlib import Path
import re
import secrets
import struct

import numpy as np

import camera_probe as p
import b1_evidence as ev
from b1_evidence import canonical, fields, require


CAMERAS = tuple(("Sony", m) for m in ("ILCE-7M4", "ILCE-7M3", "ILCE-7RM2",
                                      "FX3", "ILCE-7M40", "Unknown"))
DIGESTS = (
    "2342cb6779445b2972b8a04bd57fcf44a1857646f75656e38904efb20d811825",
    "f8b4c1b2fac97fecbaf92a45afb2159c543a49e0ab20824dbdaed091a13e864a",
    "6f7b7af8dfc94c5b7f14f7f592c7d5298dba05604c38c3aa94fb349bd1ffe1d6",
    "d06cd3e6ab8fca15d0baf68389f5e1472078eef90f10b9947fb793f8faceebcc",
    "3ca53064b0f2ab39d5f3e0bb1812c255e89e86dd33636a7b72c002c9747038a1",
    "1e5f8aae825c06f2bfe83cd1524c5c20d5f296376ad93159c4bf7c5664d07fff",
)
PHASES = ("preflight", "X", "T", "N")
ENV_DIRS = {"APPDATA", "LOCALAPPDATA", "CLEARROLL_TEST_DATA_DIR", "WEBVIEW2_USER_DATA_FOLDER",
            "TEMP", "TMP", "TMPDIR", "XDG_CACHE_HOME"}
COUNT = len(CAMERAS)


def local(path):
    path = Path(path)
    require(not path.anchor.startswith(("//", "\\\\")) and ".." not in path.parts, "local paths only")
    p._reject_reparse_ancestors(path)
    p._reject_git_worktree(path)
    return path.absolute()


def fixtures(folder, create=False):
    return p.fixtures(local(folder), create=create, frozen=DIGESTS)


class SerialClient(p.Client):
    """No progress_id, events, SHM or overlapping requests in this protocol."""
    def call(self, method, params=None):
        rid = self.send(method, params)
        size, length = struct.unpack("<II", self.p.stdout.read(8))
        expected = {"render_source": ev.W*ev.H*4, "render": ev.W*ev.H*8}.get(method, 0)
        require(0 < size <= 16*1024*1024 and length == expected, "frame lengths")
        raw = self.p.stdout.read(size)
        require(len(raw) == size, "short header")
        header = json.loads(raw, object_pairs_hook=p._unique)
        p.inspect_line(self.streams["stdout"], "\0".join(p.header_fields(header)))
        require(set(header) == {"id", "ok", "result"} and type(header["id"]) is int
                and header["id"] == rid and header["ok"] is True and type(header["result"]) is dict,
                "unexpected reply, event or ID")
        canonical(header)
        require(not self.streams["stdout"]["error_lines"] and not self.streams["stderr"]["error_lines"],
                "device diagnostics")
        data = self.p.stdout.read(length)
        require(len(data) == length, "short payload")
        if method in ("close", "shutdown"):
            require(header["result"] == {}, "unexpected completion")
        return header, data


def public_state(index, opened):
    ev.check_open(index, opened, cameras=CAMERAS)
    # node_upsample_expose reads this gain separately from the frozen meter.
    fields(opened["params"], dict(exposure_compensation_ev=0), "effective film exposure")
    # engine.cpp extracts this private field before applying the public recipe.
    require("camera_model_hint" not in opened["params"], "camera hint leaked into public params")
    meta = opened["metadata"]
    fields(meta, dict(orientation=1), "orientation")
    fields(meta["profile"], dict(source="embedded", unique_camera_model=CAMERAS[index-1][1],
                                  requested=False, present=False, applied=False), "embedded DNG")
    fields(meta["lens_correction"], dict(applied=False), "lens")
    fields(meta["lens_opcodes"], dict(requested="ignore", applied=False, present=False,
                                      applied_ids=[], lists={"1": 0, "2": 0, "3": 0}), "opcodes")
    cal = meta["color_calibration"]
    fields(cal, dict(requested="decoder", available=False), "single illuminant")
    require(not {"camera_to_output", "gain", "matrices_from", "applied"} & cal.keys()
            and not {"hue_sat_map", "look_table", "path"} & meta["profile"].keys(), "unexpected profile")
    scale = opened["coupler_scale"]
    require(type(scale) in (float, int) and 0 <= scale <= 1 and opened["session"] == "s1",
            "unexpected session or coupler")
    raw = opened["timings_ms"]["raw"]
    fields(raw, dict(fused_pack=False, process=0), "unpacked Bayer")
    require(type(raw["openmp_enabled"]) is bool and type(raw["workers"]) is int
            and raw["workers"] >= 1 and (raw["openmp_enabled"] or raw["workers"] == 1), "RAW threads")
    for obj, keys in ((raw, ("open", "unpack", "process", "convert", "total")),
                      (opened["timings_ms"], ("open", "decode"))):
        require(all(type(obj[k]) in (int, float) and math.isfinite(obj[k]) and obj[k] >= 0
                    for k in keys), "RAW timings")
    stable = {k: v for k, v in opened.items() if k != "timings_ms"}
    stable["raw"] = {k: raw[k] for k in ("fused_pack", "workers", "openmp_enabled")}
    return stable


def device(hello):
    fields(hello, dict(protocol=1, process_versions=[1, 2]), "wire version")
    backend, caps = hello["backend"], hello["capabilities"]
    fields(backend, dict(available=True, api="vulkan", render_core="native-vulkan"), "renderer")
    require(all(type(key) is str and key and key != "none"
                for key in (backend["device_name"], backend["math_mode"], hello["host_version"])),
            "missing device or host")
    require(backend["math_mode"].startswith("Vulkan probe passed"), "Vulkan math probe did not pass")
    fields(caps, dict(engine="spektrafilm.native", version=hello["build_info"]), "engine")
    fields(caps["backend"], dict(gpu_available=True, gpu=backend["device_name"],
           render_core=backend["render_core"], math_mode=backend["math_mode"],
           working_precision="float32", vulkan_api_version="1.2"), "activated backend")
    return {k: v for k, v in caps["backend"].items() if k != "session_cache"}


def matrix(values, label):
    require(np.isfinite(values).all() and not np.array_equal(values, np.eye(3))
            and np.linalg.matrix_rank(values.astype(np.float64)) == 3, label)


def witness(r):
    settings = r["before"]["b1"]
    fields(settings, dict(restore=1), "compatible16 exposure")
    with np.errstate(over="raise"):
        wb = np.asarray(settings["wb"], dtype="<f4")
        raw = np.asarray(settings["camera_to_output"], dtype="<f4").reshape(3, 4)
    require(np.isfinite(wb).all() and np.min(wb) == 1 and min(settings["wb"]) == 1,
            "invalid normalized WB")
    require(raw[:, 3].tobytes() == bytes(12), "RAW row padding")
    matrix(raw[:, :3], "RAW matrix")
    # check_row has already verified hint length, application count and raw conversion.
    tap = r["tap"]
    start = 36 + len(" ".join(CAMERAS[r["case"]-1]))
    matrix(np.frombuffer(tap, "<f8", 9, start).reshape(3, 3), "TC-B")
    matrix(np.frombuffer(tap, "<f4", 9, start+144).reshape(3, 3), "TC-B upload")
    return tap[start:start+180]


class Replay:
    def __init__(self, resources):
        self.resources = resources
        self.rows, self.hosts, self.reference = [], {}, {}
        self.failed = False

    def same(self, key, value):
        frozen = canonical(value)
        require(frozen == self.reference.setdefault(key, frozen), f"{key} drift")

    def admit(self, r, hello):
        require(not self.failed and len(self.rows) < COUNT*len(PHASES), "stopped or complete")
        self.failed = True
        phase, i = divmod(len(self.rows), COUNT)
        arm = PHASES[phase]
        fields(r, dict(case=i+1, arm=arm, input=DIGESTS[i], backend=hello["backend"],
                       build_info=hello["build_info"]), "case order")
        ev.check_io(r)
        require(re.fullmatch("[a-f0-9]{64}", r["host"]), "host identity")
        fields(r["streams"]["stdout"], dict(lines=4 if phase == 0 else 9), "RPC count")
        require(Path(hello["resources_dir"]) == Path(self.resources), "resource root")
        self.same("device", (r["resources"], hello["host_version"], r["backend"], device(hello)))
        require(re.fullmatch(r"spektrafilm-native 0\.1\.0 \([A-Za-z]{3} [ 0-9]\d \d{4} "
                             r"\d\d:\d\d:\d\d, math=probed\)", r["build_info"]), "engine stamp")
        self.same("build " + ("X" if phase == 0 else arm), (r["host"], r["build_info"]))
        if phase > 0:
            self.hosts[arm] = r["host"]
            require(len(set(self.hosts.values())) == phase, "duplicate host")
        opened = public_state(i+1, r["open"])
        self.same(("open", i), opened)
        self.same("recipe", (opened["params"], opened["raw"], opened["coupler_scale"]))
        if phase > 0:
            with np.errstate(over="raise"):
                node = ev.check_row(r, cameras=CAMERAS)
            require(set(r["before"]) == ({"params"} if arm == "X" else {"params", "b1"}),
                    "unexpected state")
            require(np.all(np.frombuffer(r["pixels"], "<u2")[3::4] == 65535)
                    and np.all(np.frombuffer(r["source_bytes"], "u1")[3::4] == 255), "nonopaque")
            self.same(("path", i), sorted(r["progress"]["node_times"]))
            if arm != "X":
                require(node == 2, "expected fused upsample")
                self.same("TC-B", witness(r).hex())
                x = self.rows[COUNT+i]
                require(x["source_bytes"] == r["source_bytes"] and x["pixels"] == r["pixels"],
                        "pixel mismatch")
                if arm == "N":
                    ev.check_triplet([x, self.rows[2*COUNT+i], r], cameras=CAMERAS)
        self.rows.append(r)
        self.failed = False


def payload_digest(folder, arm):
    """Only inspect dedicated evidence paths. Do not follow caches or read diagnostics."""
    codes = {f"{i+1:02}" for i in range(COUNT)}
    outputs = {"identity.json", "resources.json"}
    require({f.name for f in folder.iterdir()} == codes | outputs | {"stage"}, "arm inventory")
    paths = [folder / name for name in outputs]
    for code in sorted(codes):
        case = folder / code
        p._reject_reparse_ancestors(case)
        names = {"open.json", "hello.json", "receipt.json"}
        if arm != "preflight":
            names.update(("source.u8", "print.u16"))
        if arm in ("T", "N"):
            names.add("trace.bin")
        require({f.name for f in case.iterdir()} == names | ENV_DIRS | {"stderr.tail.txt"},
                "case inventory")
        for path in case.iterdir():
            p._reject_reparse_ancestors(path)
            if path.name in ENV_DIRS:
                require(path.is_dir(), "isolation folder")
            else:
                require(path.is_file() and path.stat().st_nlink == 1, "evidence file")
        paths.extend(case / name for name in names)
    for file in paths + [folder / "stage"]:
        p._reject_reparse_ancestors(file)
        require(file.is_file() and file.stat().st_nlink == 1, "linked evidence")
    return p.digest(canonical({f.relative_to(folder).as_posix(): p.sha(f) for f in paths}).encode())


def previous(root, inputs, count):
    """Replay complete predecessor phases in order, with a fresh random ID per preflight."""
    names = {"batch.json"} | set(PHASES[:count]) | {a + ".sha256" for a in PHASES[:count]}
    require({f.name for f in root.iterdir()} == names, "missing, extra or reused phase")
    for path in root.iterdir():
        p._reject_reparse_ancestors(path)
        if path.name not in PHASES:
            require(path.is_file() and path.stat().st_nlink == 1, "linked phase file")
    batch = p.load(root / "batch.json")
    fields(batch, dict(contract="C-B1-files-v1", root=str(root), inputs=str(inputs)), "wrong batch")
    require(re.fullmatch("[0-9a-f]{32}", batch["id"]), "invalid batch ID")
    fixed = fixtures(inputs)
    replay = Replay(batch["resources"])
    key = p.sha(root / "batch.json")
    for arm in PHASES[:count]:
        folder = root / arm
        seal = payload_digest(folder, arm)
        require((root / (arm+".sha256")).read_bytes() == seal.encode(), "changed phase")
        rows = p.read_arm(folder, arm, fixed, cameras=CAMERAS)
        identity = p.load(folder / "identity.json")
        fields(identity, dict(batch=key), "wrong predecessor")
        for i, row in enumerate(rows, 1):
            fields(row, dict(batch=key), "foreign case")
            replay.admit(row, p.load(folder / f"{i:02}" / "hello.json"))
        key = seal
    return fixed, replay, key


def capture(arm, host, resources, inputs, root):
    phase = PHASES.index(arm)
    host, resources, inputs, root = map(local, (host, resources, inputs, root))
    require(host.is_file() and resources.is_dir() and not host.is_relative_to(root),
            "invalid binary or assets")
    for directory in (inputs, resources):
        require(not directory.is_relative_to(root) and not root.is_relative_to(directory),
                "overlapping output")
    if not phase:
        p.new_output(root)
        p.save(root / "batch.json", dict(contract="C-B1-files-v1", id=secrets.token_hex(16),
                                        root=str(root), inputs=str(inputs), resources=str(resources)))
    fixed, replay, key = previous(root, inputs, phase)
    folder = root / arm
    p.new_output(folder)
    i = 0
    try:
        require(str(resources) == replay.resources, "resources directory changed")
        for item in resources.rglob("*"):
            p._reject_reparse_ancestors(item)
        identity = p._identity(host, resources, fixed, folder, arm, batch=key)
        if phase:
            require(identity["resources"] == replay.rows[0]["resources"], "resources changed")
            require((identity["host"] == replay.rows[0]["host"]) == (arm == "X")
                    and identity["host"] not in replay.hosts.values(), "wrong host")
        for i, name in enumerate(fixed, 1):
            p._session(arm, host, resources, inputs / name, folder, i, identity,
                       cameras=CAMERAS, client_type=SerialClient, admit=replay.admit)
        require(p.sha(host) == identity["host"] and fixtures(inputs) == fixed
                and p.inventory(resources) == p.load(folder / "resources.json"), "changed during capture")
        seal = payload_digest(folder, arm)
        with (root / (arm+".sha256")).open("xb") as stream:
            stream.write(seal.encode())
        p._stage(folder, "complete")
        previous(root, inputs, phase+1)
    except BaseException:
        p._stage(folder, f"failed{i:02}")
        raise
    return dict(batch=arm, opened=i, rendered=i if phase else 0, c1_executed=False, digest=seal)


def verify(inputs, root):
    _, replay, key = previous(local(root), local(inputs), len(PHASES))
    require(len(replay.rows) == COUNT*len(PHASES), "incomplete campaign")
    return dict(scope="C-B1-files", synthetic=True, cases=COUNT, preflight=COUNT, arms=list("XTN"),
                components_per_arm={"rgba8": COUNT*ev.W*ev.H*4, "rgba16": COUNT*ev.W*ev.H*4},
                trace_cases=COUNT*2, node="fused", ssf_right_multiply_count=0,
                pixel_mismatches=0, case07="blocked", c1_executed=False, digest=key,
                external_build_and_process_checks_required=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="action", required=True)
    cmd.add_parser("fixtures").add_argument("inputs", type=Path)
    for action in ("preflight", "capture", "verify"):
        sub = cmd.add_parser(action)
        if action == "capture":
            sub.add_argument("arm", choices=list("XTN"))
        if action != "verify":
            sub.add_argument("host", type=Path)
            sub.add_argument("resources", type=Path)
        sub.add_argument("inputs", type=Path)
        sub.add_argument("root", type=Path)
    args = parser.parse_args()
    if args.action == "fixtures":
        result = fixtures(args.inputs, create=True)
    elif args.action == "verify":
        result = verify(args.inputs, args.root)
    else:
        result = capture(getattr(args, "arm", "preflight"), args.host, args.resources, args.inputs, args.root)
    print(canonical(result))
