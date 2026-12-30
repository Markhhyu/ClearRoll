"""Use the product's own live verification suite in an isolated profile."""
from pathlib import Path
import json
import shutil
import subprocess
import sys

from fixture import isolated, pattern

if __name__ == "__main__":
    folder, product, install = [Path(p).resolve() for p in sys.argv[1:4]]
    folder.mkdir(parents=True)
    pointer = sys.argv[4:] == ["--pointer-check"]
    if pointer:
        from stream_source import create
        create(folder / "input")
        source = folder / "input/A.dng"
    else:
        source = folder / "scene.png"
        pattern().save(source)
    env = isolated(folder / "profile")
    exe = install / "clearroll.exe"
    # No selected directory or user photographs. Only the generated chart is opened.
    driver = product / "desktop/scripts/live-verify.mjs"
    if pointer or sys.argv[4:] == ["--film-check"]:
        # Extend a local copy only. Avoid mixing its trace with the unchanged perf suite.
        src = driver.read_text(encoding="utf8")
        anchor = "    if (opts.suites.has('film')) {"
        if src.count(anchor) != 1 or src.count("import.meta.url") != 1:
            raise RuntimeError("verification driver changed")
        fragment = Path(__file__).with_name("stream-pointer.mjs" if pointer else "film-check.mjs").read_text(encoding="utf8")
        imports = {"@playwright/test": product / "desktop/node_modules/@playwright/test/index.mjs",
                   "./render-timing.mjs": driver.with_name("render-timing.mjs")}
        src = src.replace("import.meta.url", json.dumps(driver.as_uri())).replace(anchor, fragment+"\n"+anchor)
        for module, path in imports.items():
            src = src.replace(repr(module), json.dumps(path.as_uri()))
        driver = folder / "film-verify.mjs"
        driver.write_text(src, encoding="utf8")
    elif sys.argv[4:]:
        raise ValueError("unexpected option")
    cmd = [shutil.which("node"), str(driver),
           "--exe", str(exe), "--suite", "perf", "--photo", str(source),
           "--out", str(folder / "report"), "--timeout-ms", "60000"]
    with (folder / "suite.log").open("xb") as logs:
        result = subprocess.run(cmd, cwd=product, env=env, stdout=logs, stderr=logs, timeout=240)
    sys.exit(result.returncode)
