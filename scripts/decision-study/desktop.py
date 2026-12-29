"""Make a private, short-lived copy of the product test driver. No changes to the product."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

from real import isolated, check, create_private

def run(a):
    create_private(a.out, a.desktop, a.photo.parent, a.exe.parent)
    script = a.desktop / "scripts/live-verify.mjs"
    js = script.read_text(encoding="utf8")
    for path, where in (("@playwright/test", "node_modules/@playwright/test/index.mjs"),
                        ("./render-timing.mjs", "scripts/render-timing.mjs")):
        check(js.count("from '"+path+"'") == 1, "driver imports")
        js = js.replace("from '"+path+"'", "from '"+(a.desktop/where).as_uri()+"'")
    js = js.replace("resolve(dirname(fileURLToPath(import.meta.url)), '..')", repr(a.desktop.as_posix()))
    marker = "    if (opts.suites.has('film')) {"
    begin = js.index(marker, js.index("await record('Open Photograph & First Render'"))
    end = js.index("    if (opts.suites.has('geometry'))", begin)
    if a.mode == "exposure":
        js = js[:begin]+Path(__file__).with_name("exposure.mjs.in").read_text(encoding="utf8")+"\n"+js[end:]
        suite = "film"
    else:
        js = js[:js.index("        await closeDesktop();", js.index("const readPosts ="))] + \
            Path(__file__).with_name("delivery.mjs.in").read_text(encoding="utf8")+"\n"+js[js.index("    if (opts.suites.has('smoke'))",js.index("const readPosts =")):]
        suite = "projects"
    driver = a.out/"test.mjs"
    driver.write_text(js,encoding="utf8")
    sample = a.out/"test.arw"
    shutil.copyfile(a.photo,sample)
    if a.mode == "exposure":
        shutil.copyfile(a.photo,a.out/"other.arw")
    with (a.out/"private.log").open("wb") as f:
        p = subprocess.run(["node",str(driver),"--suite",suite,"--photo",str(sample),
                          "--exe",str(a.exe),"--out",str(a.out/"report"),"--timeout-ms","45000"],
                          stdout=f,stderr=subprocess.STDOUT,env=isolated(a.out/"env"),
                          timeout=220,cwd=a.out)
    check(p.returncode == 0 and (a.out/"report/result.json").is_file(),"suite")

if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("mode",choices=("exposure","delivery"))
    for key in ("desktop","photo","exe","out"):
        args.add_argument("--"+key,type=lambda x:Path(x).resolve(),required=True)
    try:
        run(args.parse_args())
        print("desktop suite complete")
    except Exception as exc:
        print("STOP",type(exc).__name__)
        sys.exit(1)
