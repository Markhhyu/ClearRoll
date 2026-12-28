"""I1. Read the completed Linux job in place. Never launch a probe or build."""

import hashlib
import json
import re
import shlex
import sys
from pathlib import Path

MAIN = "86eddf402de0ba116ff5ece3c51d6d1ed70b0df3"
CHECKOUT = Path("build/m-fill-source")
STUDY = Path("scripts/vulkan-study/main_sync")
GPU = "engine/src/gpu/vulkan_gpu.cpp"
GPU_IDS = {
    "main": "39acc462eb479943b607b08ad50214530592a42a",
    "delta": "b8974fe6910b89a1c79986a2b387c5db594436b9",
}
PINS = {
    "smoke.cpp": "2df932d7297365de23fc2f8a55d794bc79b67525",
    "engine/src/shaders/vulkan/spk_split_probe.comp": "41bf17f6c708ee22a8c3eac05223dba802948c59",
    "engine/src/shaders/vulkan/spk_math_probe.comp": "90ddc816d4b277963a535bf986bf35232228ee7a",
    # The previous M had the same GPU blob. These witnesses distinguish its archive.
    "assets/i18n/groupReview.json": "15b75e797bdf53284873756051f05dbd4fdaf1ea",
    "engine/host/session_handlers.cpp": "a11b6e617b1f7423cb01da4f572eff8f2509c94f",
}
ARMS = (("main", "batched"), ("main", "sync"), ("delta", "batched"), ("delta", "sync"))


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def raw(path):
    check(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1, path.name)
    return path.read_bytes()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def blob(path):
    data = raw(path)
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def inventory(root):
    files = {}
    for path in root.rglob("*"):
        check(not path.is_symlink(), "linked entry")
        if path.is_file():
            files[path.relative_to(root).as_posix()] = sha(raw(path))
    return files


def reject(call, *args):
    try:
        call(*args)
    except ValueError:
        return
    raise ValueError(f"{call.__name__} accepted a negative control")


def build_evidence(base, manifest):
    from build_pair import provenance

    src, build = base / "src", base / "build"
    check(inventory(src) == manifest, "export digest")
    for name, expected in {**PINS, GPU: GPU_IDS[base.name]}.items():
        check(blob(src / name) == expected, name)
    compile_data = raw(build / "compile_commands.json")
    actions = raw(base / "commands.log")
    commands, graph = json.loads(compile_data), actions.decode()
    objects = {}
    for name in ("smoke.cpp", GPU):
        (entry,) = [c for c in commands if Path(c["file"]) == src / name]
        tokens = shlex.split(entry["command"])
        flags = {"-O3", "-DNDEBUG", "-std=gnu++20", "-msse4.2", "-ffp-contract=off"}
        check(flags.issubset(tokens) and tokens[-2:] == ["-c", str(src / name)], "compile")
        objects[name] = tokens[tokens.index("-o") + 1]
    library = "engine/libspektralab_engine.a"
    (archive,) = [line for line in graph.splitlines() if f" qc {library} " in line]
    check(shlex.split(archive).count(objects[GPU]) == 1, "GPU archive")
    link = graph.splitlines()[-1]
    check(all(item in shlex.split(link) for item in (objects["smoke.cpp"], "m_fill", library)), "link")
    # Check the original whitelist catches a changed final link without touching the real build.
    provenance(src, build, commands, graph)
    for before, after in ((library, "../other/" + library), (" -o ", " -Wl,--dependency-file=x -o ")):
        changed = link.replace(before, after)
        check(changed != link, "vacuous link control")
        reject(provenance, src, build, commands, graph.replace(link, changed))
    resources = inventory(build / "engine/resources")
    check(all(f"vulkan/spk_{p}_probe.spv" in resources for p in ("math", "split")), "probe resources")
    state = {
        "exe": sha(raw(build / "m_fill")),
        "archive": sha(raw(build / library)),
        "count": len(resources),
        "resources": sha(json.dumps(resources, sort_keys=True, separators=(",", ":")).encode()),
        "compilation": sha(compile_data),
        "link": sha(actions),
    }
    check(state == json.loads(raw(base / "built.json")), "build digest")
    return state


def hazards(data, folder):
    """Count complete records independently, including their object tails."""
    check(0 < len(data) < 2**20 and data.endswith(b"\n"), "incomplete log")
    lines = [line.strip() for line in data.decode().split("\n") if line.strip()]
    check(lines[0].startswith("WARNING-CreateInstance-status-message(INFO / SPEC)"), "layer startup")
    check(lines[0].endswith("Khronos Validation Layer Active:"), "inactive layer")
    location = f"Settings File: Found at {folder}/vk_layer_settings.txt "
    check(lines[1].replace("\\", "/").startswith(location), "cwd")
    enable = r"Current Enables: VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION(_EXT)?\."
    check(re.fullmatch(enable, lines[2]), "sync")
    check(lines[3:5] == ["Current Disables: None.", "Objects: 1"], "disabled feature")
    instance = re.search(r"handle = (0x[0-9a-fA-F]+), type = VK_OBJECT_TYPE_INSTANCE", lines[0])
    check(instance and int(instance[1], 16), "instance")
    check(lines[5] == f"[0] {instance[1]}, type: 1, name: NULL", "instance object")
    rest = lines[6:]
    if rest and rest[0].startswith("WARNING-cache-file-error(INFO / SPEC)"):
        check(f"at {folder}/shader_validation_cache-" in rest[0] and rest[1] == "Objects: 0", "cache")
        rest = rest[2:]
    errors = []
    while rest:
        message, count, obj = rest[:3]
        rest = rest[3:]
        check(message.startswith("SYNC-HAZARD-READ-AFTER-WRITE(ERROR / SPEC)"), "other diagnosis")
        handle = re.search(r"handle = (0x[0-9a-fA-F]+), type = VK_OBJECT_TYPE_BUFFER", message)
        check(handle and int(handle[1], 16) and count == "Objects: 1", "buffer")
        check(obj == f"[0] {handle[1]}, type: 9, name: NULL", "different object")
        fields = (
            "Validation Error: [ SYNC-HAZARD-READ-AFTER-WRITE ]",
            "vkCmdDispatch():",
            f"Hazard READ_AFTER_WRITE for VkBuffer {handle[1]}[]",
            "VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, binding #0 index 0.",
            "usage: SYNC_COMPUTE_SHADER_SHADER_STORAGE_READ, prior_usage: SYNC_COPY_TRANSFER_WRITE, "
            "write_barriers: 0, command: vkCmdFillBuffer,",
        )
        check(all(field in message for field in fields), "wrong hazard")
        errors.append("\n".join((message, count, obj)))
    return errors


def arm(folder, program, mode, identity):
    from diagnostics import parse_layer

    process = json.loads(raw(folder / "process.json"))
    check((process["program"], process["mode"], process["folder"]) == (program, mode, str(folder)), "arm")
    check(type(process["exit"]) is int and process["exit"] == 0, "exit")
    check(process["identity"] == identity, "process")
    files = {"layer": "validation.log", "stdout": "stdout", "stderr": "stderr"}
    streams = {key: raw(folder / name) for key, name in files.items()}
    digests = {key: {"size": len(data), "sha256": sha(data)} for key, data in streams.items()}
    check(digests == process["streams"], "stream digest")
    expected = f"vulkan dispatch: {mode}\n" + "snapshot begin\nsnapshot end\n" * 4
    check(streams["stdout"] == b"" and streams["stderr"] == expected.encode(), "dispatch/readback")
    settings = [
        "khronos_validation.debug_action = VK_DBG_LAYER_ACTION_LOG_MSG",
        "khronos_validation.report_flags = error,warn,info",
        f"khronos_validation.log_filename = {folder}/validation.log",
    ]
    check(raw(folder / "vk_layer_settings.txt") == ("\n".join(settings) + "\n").encode(), "settings")
    # Count first, then compare all records with the original strict syntax check.
    found = hazards(streams["layer"], folder)
    check(found == parse_layer(streams["layer"], folder), "layer parser disagreement")
    return found


def controls():
    from test_main_sync import POSITIVE, PROGRAMS, classify, samples

    check(classify(samples(), PROGRAMS)["verdict"] == "reproduced_and_removed", "positive")
    rows = samples()
    rows[0]["layer"] += POSITIVE.encode()
    check(classify(rows, PROGRAMS)["hazards"] == 2, "duplicate count")
    check(len(hazards(rows[0]["layer"], rows[0]["folder"])) == 2, "independent positive")
    rows = samples()
    rows[0]["layer"] = rows[0]["layer"].removesuffix(POSITIVE.encode())
    check(classify(rows, PROGRAMS)["verdict"] == "not_reproduced", "clean baseline")
    check(not hazards(rows[0]["layer"], rows[0]["folder"]), "independent clean baseline")
    for index in (1, 2, 3):
        rows = samples()
        rows[index]["layer"] += POSITIVE.encode()
        reject(classify, rows, PROGRAMS)
    for before, after in (
        ("index 0.", "index 1."),
        ("[0] 0x12,", "[0] 0x33,"),
        ("vkCmdFillBuffer", "vkCmdCopyBuffer"),
        ("command: ", "\ncommand: "),
        ("binding #0", "binding #1"),
        ("write_barriers: 0", "write_barriers: 1"),
    ):
        rows = samples()
        old = rows[0]["layer"]
        rows[0]["layer"] = old.replace(before.encode(), after.encode())
        check(old != rows[0]["layer"], "vacuous mutation")
        reject(classify, rows, PROGRAMS)
        reject(hazards, rows[0]["layer"], rows[0]["folder"])
    print("I1 synthetic controls passed (positive, duplicate, clean, 3 protected arms, 6 mutations)")


def run(out):
    sys.path.insert(0, str(STUDY.resolve(strict=True)))
    controls()
    check(raw(CHECKOUT / ".git/HEAD").decode().strip() == MAIN, "M checkout")
    check(blob(CHECKOUT / GPU) == GPU_IDS["main"], "M source")
    tools = json.loads(raw(out / "toolchain.json"))
    check(tools["main"] == MAIN and tools["entry"] == sha(raw(STUDY / "CMakeLists.txt")), "toolchain")
    driver = json.loads(raw(out / "driver.json"))
    signatures = driver["signatures"]
    check(driver["icd"] in signatures and Path(driver["icd"]).name.startswith("lvp_icd"), "ICD")
    check(len(signatures) == 5, "runtime")
    check(all(re.fullmatch("[0-9a-f]{64}", s) for s in signatures.values()), "runtime signatures")
    required = {"libvulkan.so.1", "libvulkan_lvp.so", "VkLayer_khronos_validation.json"}
    check(required <= {Path(p).name for p in signatures}, "loader")
    sources = json.loads(raw(out / "sources.json"))
    a, b = sources["main"], sources["delta"]
    check(a.keys() == b.keys() and {name for name in a if a[name] != b[name]} == {GPU}, "scope")
    states = {name: build_evidence(out / name, sources[name]) for name in GPU_IDS}
    for key in ("exe", "archive", "resources", "count"):
        check((states["main"][key] == states["delta"][key]) == (key in ("resources", "count")), key)
    print("I1 verified M, two builds", MAIN, "files", len(a), "resources", states["main"]["count"])
    errors = [arm(out / f"{p}-{m}", p, m, states[p]) for p, m in ARMS]
    check(not any(errors[1:]), "hazard in protected arm")
    positive = errors[0]
    verdict = "reproduced_and_removed" if positive else "not_reproduced"
    expected = {"verdict": verdict, "hazards": len(positive), "first": positive[0] if positive else None}
    check(json.loads(raw(out / "result.json")) == expected, "verdict disagrees")
    print("I1", verdict, "hazards", list(map(len, errors)), "4 x 4 snapshots; values via pinned probe exit")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(strict=True))
