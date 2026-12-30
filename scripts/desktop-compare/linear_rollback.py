"""Link a distinct diagnostic host for the failed-parameter rollback control."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from instant_guard import check, cfg_from
from linear_reject import attempt


def main(config,root,out):
    cfg=cfg_from(config)
    out.mkdir()
    src=Path(__file__).resolve().parent
    original=Path(cfg["host"])
    engine=original.parents[1]
    host=engine/"host"
    target=out/"engine/src/pipeline"
    target.mkdir(parents=True)
    cpp=target/"engine.cpp"
    shutil.copyfile(root/"engine/src/pipeline/engine.cpp",cpp)
    env=dict(os.environ,TEMP=str(out),TMP=str(out))
    def invoke(cmd,cwd=out):
        return subprocess.run(cmd,cwd=cwd,env=env,timeout=90,check=True)
    invoke(["git","apply",str(src/"j641-rollback.patch")])
    archive=out/"protected.a"
    shutil.copyfile(engine/"libspektralab_engine.a",archive)
    obj=out/"engine.cpp.obj"
    check(subprocess.check_output(["ar","t",archive],timeout=20,text=True).splitlines().count(obj.name)==1,
          "unexpected archive")
    invoke(["g++","-std=gnu++20","-O3","-DNDEBUG","-msse4.2","-DSPK_VULKAN_BACKEND=1",
            "@CMakeFiles/spektralab_pipeline.dir/includes_CXX.rsp","-I"+str(root/"engine/src/pipeline"),
            "-c",str(cpp),"-o",str(obj)],engine)
    invoke(["ar","rcs",str(archive),str(obj)])
    libs=(host/"CMakeFiles/clearroll-host.dir/linkLibs.rsp").read_text()
    check(libs.count("../libspektralab_engine.a")==1,"link inputs")
    rsp=out/"protected.rsp"
    rsp.write_text(libs.replace("../libspektralab_engine.a",'"'+archive.as_posix()+'"'))
    exe=out/"protected.exe"
    invoke(["g++","-static","-Wl,--whole-archive","CMakeFiles/clearroll-host.dir/objects.a",
            "-Wl,--no-whole-archive","-o",str(exe),"@"+str(rsp)],host)
    cfg["host"]=str(exe)
    results={arm:attempt(cfg,out/arm,arm) for arm in ("O","P","both")}
    print(results)
    for r in results.values():
        check(r["rollback"] and r["crossed_message"] and r["ae"] and r["accepted_ev"] and
              r["same_pixels"] and not r["shortcut"] and not r["ev_hits"],"rollback")
    (out/"verified.json").write_text(json.dumps(results))
    print("PASS 3 rollback pairs")


if __name__=="__main__":
    main(*(Path(p).resolve() for p in sys.argv[1:]))
