"""Drive the real installed single-photo editor in an isolated synthetic roll."""
from pathlib import Path
import json
import shutil
import subprocess
import sys

from fixture import isolated
from stream_source import create, fingerprint


def run(folder, product, install):
    folder.mkdir(parents=True)
    source = folder / "input"
    create(source)
    before = fingerprint(source)
    env = isolated(folder / "profile")
    driver = product / "desktop/scripts/live-verify.mjs"
    src = driver.read_text(encoding="utf8")
    anchor = "    if (opts.suites.has('film')) {"
    if src.count(anchor) != 1 or src.count("import.meta.url") != 1:
        raise RuntimeError("verification driver changed")
    fragment = Path(__file__).with_name("motion-pointer.mjs").read_text(encoding="utf8")
    imports = {"@playwright/test": product / "desktop/node_modules/@playwright/test/index.mjs",
               "./render-timing.mjs": driver.with_name("render-timing.mjs")}
    src = src.replace("import.meta.url", json.dumps(driver.as_uri())).replace(anchor, fragment+"\n"+anchor)
    for module, path in imports.items():
        src = src.replace(repr(module), json.dumps(path.as_uri()))
    copy = folder / "motion-verify.mjs"
    copy.write_text(src, encoding="utf8")
    cmd = [shutil.which("node"), str(copy), "--exe", str(install / "clearroll.exe"),
           "--suite", "perf", "--photo", str(source / "A.dng"),
           "--out", str(folder / "report"), "--timeout-ms", "60000"]
    with (folder / "suite.log").open("xb") as logs:
        result = subprocess.run(cmd, cwd=product, env=env, stdout=logs, stderr=logs, timeout=240)
    if before != fingerprint(source):
        raise RuntimeError("input changed")
    result.check_returncode()
    rows = json.loads((folder / "report/motion.json").read_text())
    if len(rows["drags"]) != 9 or len(rows["switches"]) != 3:
        raise RuntimeError("missing controls")
    for r in rows["drags"]:
        print(r["block"], r["mode"], r["atRelease"], round(r["toFull"], 1))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("motion_pointer.py NEW_OUTPUT PRODUCT INSTALL")
    run(*(Path(p).resolve() for p in sys.argv[1:]))
