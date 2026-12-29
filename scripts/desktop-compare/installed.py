"""Use the product's own live verification suite in an isolated profile."""
from pathlib import Path
import shutil
import subprocess
import sys

from fixture import isolated, pattern

if __name__ == "__main__":
    folder, product, install = [Path(p).resolve() for p in sys.argv[1:]]
    folder.mkdir(parents=True)
    source = folder / "scene.png"
    pattern().save(source)
    env = isolated(folder / "profile")
    exe = install / "clearroll.exe"
    # No selected directory or user photographs. Only the generated chart is opened.
    cmd = [shutil.which("node"), str(product / "desktop/scripts/live-verify.mjs"),
           "--exe", str(exe), "--suite", "perf", "--photo", str(source),
           "--out", str(folder / "report"), "--timeout-ms", "60000"]
    with (folder / "suite.log").open("xb") as logs:
        result = subprocess.run(cmd, cwd=product, env=env, stdout=logs, stderr=logs, timeout=240)
    sys.exit(result.returncode)
