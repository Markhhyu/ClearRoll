"""Keep the measured executable fixed. Relink the mask probe against a private archive."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

from fixture import isolated
from stream_host import check


def call(args, work, env):
    out = subprocess.run([str(a) for a in args], cwd=work, timeout=120, env=env, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, errors="replace")
    if out.returncode:
        print(out.stderr[-1800:])
        raise ValueError("mask command")
    return out


def main(root, build, resources, output):
    output.mkdir()
    src = Path(__file__).resolve().parent
    libs = build/"engine"
    current = root/"engine/src/pipeline"
    env = isolated(output/"profile")
    env.update(CLEARROLL_A610_LIVE_EV="1", CLEARROLL_P527_PRINT="1")
    patch = src/"p527-fence.patch"
    cp = output/"engine/src/pipeline"
    cp.mkdir(parents=True)
    shutil.copyfile(current/"pipeline.cpp", cp/"pipeline.cpp")
    call(["git", "apply", "--check", patch], output, env)
    call(["git", "apply", patch], output, env)
    flags = ["g++", "-std=gnu++20", "-O3", "-DNDEBUG", "-DSPK_VULKAN_BACKEND=1", "-msse4.2",
             "-I"+str(libs/"generated"), "-I"+str(root/"engine/include"),
             "-I"+str(root/"engine/src"), "-I"+str(root/"engine/src/core"), "-I"+str(current)]
    measured = libs/"libspektralab_engine.a"
    fixed = output/"protected.a"
    shutil.copyfile(measured, fixed)
    obj = "pipeline.cpp.obj"
    check(call(["ar","t",fixed], output, env).stdout.splitlines().count(obj) == 1, "object name")
    call(flags + ["-c", cp/"pipeline.cpp", "-o", obj], output, env)
    call(["ar","rcs",fixed,obj], output, env)
    results = {}
    for name, archive in (("measured",measured), ("protected",fixed)):
        exe = output/(name+".exe")
        call(flags+[src/"instant_mask.cpp","-Wl,--start-group",archive,
                    libs/"libspektralab_core.a",libs/"libspk_volk.a","-Wl,--end-group",
                    "-static", "-o",exe], output, env)
        proc = call([exe,resources], output, env)
        counts = []
        for line in proc.stderr.splitlines():
            if line.startswith("P527 mask query="):
                counts.append(0)
            if line == "P527 print constants":
                counts[-1] += 1
        print(name, counts, proc.stdout.strip(), flush=True)
        check(counts == [0,1,1,0,int(name=="measured"),1] and
              proc.stderr.splitlines().count("A610 live EV") == 4, "query did not invalidate")
        results[name] = counts
    (output/"mask.json").write_text(json.dumps(results))


if __name__ == "__main__":
    main(*(Path(p).resolve() for p in sys.argv[1:]))
