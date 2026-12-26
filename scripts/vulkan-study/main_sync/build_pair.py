"""Compare two clean archives of one M commit. Never edit a checkout or accept image inputs."""

import hashlib
import io
import json
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path

MAIN = "824f5f5e1537ef818a9e60650aadca6e0f5cb97d"
BEFORE = "39acc462eb479943b607b08ad50214530592a42a"
AFTER = "b8974fe6910b89a1c79986a2b387c5db594436b9"
FILE = "engine/src/gpu/vulkan_gpu.cpp"
SMOKE = "scripts/vulkan-study/smoke/smoke.cpp"
PROBE = "2df932d7297365de23fc2f8a55d794bc79b67525"
SHADERS = {
    "spk_math_probe": "90ddc816d4b277963a535bf986bf35232228ee7a",
    "spk_split_probe": "41bf17f6c708ee22a8c3eac05223dba802948c59",
}
HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[2]


def require(value, reason):
    if not value:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stamp(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def manifest(root):
    out = {}
    for f in sorted(root.rglob("*")):
        require(not f.is_symlink() and f.resolve().is_relative_to(root), "link or escape")
        if f.is_file():
            require(f.stat().st_nlink == 1, "aliased file")
            out[f.relative_to(root).as_posix()] = stamp(f)
    return out


def packed(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def save(path, value):
    with path.open("xb") as f:
        f.write(packed(value) + b"\n")


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], stdin=subprocess.DEVNULL, timeout=100)


def blob(data):
    # Match Git's raw blob identity, including the length.
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def check_variant(a, b):
    require(a.keys() == b.keys() and {name for name in a if a[name] != b[name]} == {FILE}, "scope drift")


def export_pair(main, out):
    require(git(main, "rev-parse", MAIN + "^{commit}").decode().strip() == MAIN, "M not available")
    before = git(main, "cat-file", "blob", MAIN + ":" + FILE)
    patch = git(RESEARCH, "cat-file", "blob", "HEAD:" + FILE)
    smoke = git(RESEARCH, "cat-file", "blob", "HEAD:" + SMOKE)
    require((blob(before), blob(patch), blob(smoke)) == (BEFORE, AFTER, PROBE), "revision mismatch")
    # Re-extract from the identical commit, including attributes, twice in a fresh output.
    archive = git(main, "-c", "core.autocrlf=false", "archive", "--format=tar", MAIN, "engine", "assets")
    inputs = {}
    for name in ("main", "delta"):
        root = out / name / "src"
        root.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tf:
            require(all(m.isfile() or m.isdir() for m in tf), "archive contains links")
            tf.extractall(root, filter="data")
        require((root / FILE).read_bytes() == before, "M source mismatch")
        for stem, identity in SHADERS.items():
            src = root / "engine/src/shaders/vulkan" / (stem + ".comp")
            require(blob(src.read_bytes()) == identity, "probe shader changed")
        if name == "delta":
            (root / FILE).write_bytes(patch)
        with (root / "smoke.cpp").open("xb") as f:
            f.write(smoke)
        inputs[name] = manifest(root)
    check_variant(inputs["main"], inputs["delta"])
    save(out / "sources.json", inputs)
    return inputs


def source_object(tokens, root, build, file):
    """Check the compiler's operands, not a filename or flag somewhere in the line."""
    require(tokens.count("-c") == tokens.count("-o") == 1, "ambiguous compiler invocation")
    require(tokens[-2:] == ["-c", file.as_posix()], "wrong input translation unit")
    require(tokens.index("-o") == len(tokens) - 4, "unexpected source operands")
    compiler = Path(tokens[0])
    require(compiler.is_absolute() and compiler.stem in ("c++", "g++"), "unexpected C++ driver")
    flags = tokens[1:-4]
    expected = {"-O3", "-DNDEBUG", "-std=gnu++20", "-msse4.2", "-ffp-contract=off"}
    require(all(flags.count(v) == 1 for v in expected), "language or FP mode")
    for flag in flags:
        if flag.startswith("-I"):
            require(flag[2:] and ".." not in Path(flag[2:]).parts, "ambiguous include path")
        else:
            require(flag in expected | {"-DSPK_VULKAN_BACKEND=1"}, "unregistered compiler option")
    name = tokens[-3]
    rel = Path(name)
    require(
        file.is_relative_to(root)
        and not rel.is_absolute()
        and ".." not in rel.parts
        and (build / rel).resolve().is_relative_to(build)
        and (rel.name in {file.name + ".obj", file.name + ".o"}),
        "foreign object",
    )
    return name


def provenance(root, build, commands, actions):
    sources = {root / FILE, root / "smoke.cpp"}
    compiled = {}
    lines = actions.replace("\\", "/").splitlines()
    actions_cxx = [shlex.split(line) for line in lines if " -c " in line]
    for entry in commands:
        file = Path(entry["file"]).resolve()
        require(file.is_relative_to(root) or file.is_relative_to(build), "cross-source translation unit")
        if file in sources:
            require(file not in compiled and Path(entry["directory"]).resolve() == build, "build directory")
            tokens = shlex.split(entry["command"].replace("\\", "/"))
            obj = source_object(tokens, root, build, file)
            if "output" in entry:
                require(
                    (build / Path(entry["output"])).resolve() == (build / obj).resolve(),
                    "other compiler output",
                )
            match = [
                a
                for a in actions_cxx
                if a[-1] == file.as_posix() or ("-o" in a and a[a.index("-o") + 1] == obj)
            ]
            require(len(match) == 1, "missing or duplicate compile action")
            argv = match[0]
            if "-MD" in argv:
                dep = argv.index("-MD")
                require(argv[dep : dep + 5] == ["-MD", "-MT", obj, "-MF", obj + ".d"], "foreign dependency")
                argv = argv[:dep] + argv[dep + 5 :]
            require(tokens == argv, "compile command differs from build graph")
            compiled[file] = obj
    require(compiled.keys() == sources, "probe provenance")
    # Use exact Ninja-relative names. No basename, suffix or substring matches.
    libs = ["engine/lib" + n + ".a" for n in ("spektralab_engine", "spektralab_core", "spk_volk")]
    archives = [line.split(" && ") for line in lines if " qc " + libs[0] + " " in line]
    require(len(archives) == 1, "unexpected archive count")
    (ar,) = [shlex.split(a) for a in archives[0] if " qc " + libs[0] + " " in a]
    require(Path(ar[0]).stem == "ar" and ar[1:3] == ["qc", libs[0]], "bad static archive")
    require(
        ar.count(compiled[root / FILE]) == 1
        and all(
            obj.startswith("engine/CMakeFiles/")
            and ".." not in Path(obj).parts
            and (build / obj).resolve().is_relative_to(build)
            for obj in ar[3:]
        ),
        "wrong archive input",
    )
    link = lines[-1].split(" && ")
    require(
        len(link) == 3
        and (
            (link[0], link[2]) == (":", ":")
            or (
                sys.platform == "win32"
                and link[0].lower().endswith('/cmd.exe /c "cd .')
                and link[2] == 'cd ."'
            )
        ),
        "unexpected link shell",
    )
    tokens = shlex.split(link[1])
    require(Path(tokens[0]).stem in ("g++", "c++") and tokens.count("-o") == 1, "final driver")
    out = tokens.index("-o")
    exe = "m_fill.exe" if sys.platform == "win32" else "m_fill"
    require(tokens[out + 1] == exe, "foreign output")
    require(
        [s for s in tokens[1:] if not s.startswith("-")] == [compiled[root / "smoke.cpp"], exe, *libs],
        "link origin",
    )
    approved = {"-DNDEBUG", "-O3", "-static", "-o", "-ldl", "-lpthread", "-pthread"}
    if sys.platform == "win32":
        approved |= {
            "-Wl,--out-implib,libm_fill.dll.a",
            "-Wl,--major-image-version,0,--minor-image-version,0",
            "-lkernel32",
            "-luser32",
            "-lgdi32",
            "-lwinspool",
            "-lshell32",
            "-lole32",
            "-loleaut32",
            "-luuid",
            "-lcomdlg32",
            "-ladvapi32",
        }
    require(all(s in approved for s in tokens[1:] if s.startswith("-")), "unexpected link option")


def build(folder, sources, headers, glslang):
    root = folder / "src"
    build = folder / "build"
    args = [
        "cmake",
        "-G",
        "Ninja",
        "-S",
        HERE,
        "-B",
        build,
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_CXX_SCAN_FOR_MODULES=OFF",
        f"-DSTUDY_SOURCE={root.as_posix()}",
        f"-DSTUDY_SMOKE={root.as_posix()}/smoke.cpp",
        f"-DSPEKTRALAB_VULKAN_HEADERS={headers.as_posix()}",
        f"-DSPEKTRALAB_GLSLANG={glslang.as_posix()}",
    ]
    # Query a separate, unbuilt default graph. Never mix its objects into either program.
    if folder.name == "main":
        unbuilt = folder / "toolchain-default"
        probe = [unbuilt if arg == build else arg for arg in args]
        subprocess.run(probe, check=True, timeout=150)
        graph = subprocess.check_output(["ninja", "-C", unbuilt, "-t", "commands", "m_fill"], timeout=30)
        print("default graph link", graph.decode().splitlines()[-1], flush=True)
    # The study only builds fresh static binaries. Disable optional linker-produced
    # incremental dependency files on both arms. Keep the option whitelist strict.
    subprocess.run([*args, "-DCMAKE_LINK_DEPENDS_USE_LINKER=OFF"], check=True, timeout=150)
    subprocess.run(
        ["cmake", "--build", build, "--target", "m_fill", "--parallel", "4"], check=True, timeout=900
    )
    require(sources == manifest(root), "source changed during build")
    commands = json.loads((build / "compile_commands.json").read_text("utf8"))
    steps = subprocess.check_output(["ninja", "-C", build, "-t", "commands", "m_fill"], timeout=30)
    with (folder / "commands.log").open("xb") as f:
        f.write(steps)
    print("study link", steps.decode().splitlines()[-1], flush=True)
    provenance(root, build, commands, steps.decode())
    state = artifacts(folder)
    save(folder / "built.json", state)
    return state


def artifacts(folder):
    build = folder / "build"
    exe = build / ("m_fill.exe" if sys.platform == "win32" else "m_fill")
    require(
        not exe.is_symlink() and exe.stat().st_nlink == 1 and exe.resolve().parent == build,
        "foreign executable",
    )
    require(
        not (build / ("m_fill" if sys.platform == "win32" else "m_fill.exe")).exists(),
        "unexpected executable",
    )
    resources = build / "engine/resources"
    inventory = manifest(resources)
    for key in SHADERS:
        spv = resources / "vulkan" / (key + ".spv")
        require(spv.read_bytes()[:4] == b"\x03\x02#\x07", "shader missing")
    return {
        "exe": stamp(exe),
        "resources": digest(packed(inventory)),
        "count": len(inventory),
        "archive": stamp(build / "engine/libspektralab_engine.a"),
        "compilation": stamp(build / "compile_commands.json"),
        "link": stamp(folder / "commands.log"),
    }


def build_pair(main, out, headers, glslang):
    require(not out.is_relative_to(main) and not out.is_relative_to(RESEARCH), "output in checkout")
    out.mkdir()
    inputs = export_pair(main, out)
    tools = {}
    for key in ("cmake", "ninja", "g++", glslang):
        tools[Path(key).name] = (
            subprocess.check_output([key, "--version"], timeout=15).decode().splitlines()[0]
        )
    tools["glslang_binary"] = stamp(glslang)
    tools["entry"] = stamp(HERE / "CMakeLists.txt")
    tools["main"] = MAIN
    save(out / "toolchain.json", tools)
    print("toolchain", tools, flush=True)
    pair = {name: build(out / name, inputs[name], headers, glslang) for name in inputs}
    a, b = pair.values()
    require(a["resources"] == b["resources"] and a["count"] == b["count"], "resource differences")
    require(a["exe"] != b["exe"] and a["archive"] != b["archive"], "no paired program")
    print("linked", pair, flush=True)
    return pair
