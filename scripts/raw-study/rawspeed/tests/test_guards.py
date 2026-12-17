#!/usr/bin/env python3
"""Negative/counterexample checks for build and test output-directory guards.

Never deletes or overwrites pre-existing files: every case uses a fresh
directory under the supplied new --root and verifies old data is unchanged.
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_fixtures  # noqa: E402

FAILURES = []
OLD_DATA = b"old-data-must-remain\n"


def check(cond, label, detail=""):
    print(("ok   " if cond else "FAIL ") + label +
          (f"  ({detail})" if detail else ""), flush=True)
    if not cond:
        FAILURES.append(label)
    return cond


def run_build(build_script, out_dir=None, extra=()):
    cmd = ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(build_script)]
    if out_dir is not None:
        cmd.extend(["-OutDir", str(out_dir)])
    cmd.extend(extra)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120)


def run_python(script, *args):
    return subprocess.run([sys.executable, "-B", str(script), *map(str, args)],
                          capture_output=True, text=True, timeout=120)


def make_link(target, link):
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True, text=True)
        return proc.returncode == 0, proc.stdout + proc.stderr
    try:
        os.symlink(target, link, target_is_directory=True)
        return True, ""
    except OSError as exc:
        return False, str(exc)


def old_dir(base, name, sentinel=False):
    path = base / name
    path.mkdir(exist_ok=False)
    (path / "keep.txt").write_bytes(OLD_DATA)
    if sentinel:
        (path / ".rawspeed-out-sentinel").write_text("old sentinel\n",
                                                     encoding="utf-8")
    return path


def unchanged(path, entries):
    return ((path / "keep.txt").read_bytes() == OLD_DATA and
            sorted(p.name for p in path.iterdir()) == sorted(entries))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bin", required=True, type=Path)
    ap.add_argument("--script-dir", required=True, type=Path)
    ap.add_argument("--root", required=True, type=Path)
    args = ap.parse_args()
    binary = str(args.bin.resolve())
    script_dir = args.script_dir.resolve()
    build_script = script_dir / "build.ps1"
    tests_dir = script_dir / "tests"
    repo_root = script_dir.parents[2]

    try:
        root = make_fixtures.prepare_fresh_output_dir(args.root)
    except (FileExistsError, ValueError, OSError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    check(True, "guard root created fresh without deleting old data")

    # Static safeguard checks for the reported defects.
    build_text = build_script.read_text(encoding="utf-8")
    check("Remove-Item" not in build_text,
          "build.ps1 contains no Remove-Item")
    check(re.search(r"\$OutDir\s*=\s*[\"']\s*[\"']", build_text) is None,
          "build.ps1 has no default shared OutDir")
    check("checkout -q --force" in build_text and
          "git -C $dir status --porcelain" in build_text and
          "git -C $dir ls-files" in build_text,
          "build.ps1 always checks out and verifies complete source")
    check("libraw-ref" in build_text and
          "Refusing to reuse existing libraw-ref" in build_text,
          "build.ps1 refuses to reuse libraw-ref")
    readme = (script_dir / "README.md").read_text(encoding="utf-8")
    leaked = re.findall(r"(?<![A-Za-z])[A-Za-z]:[\\/]", readme)
    check(not leaked and "/Users/" not in readme and
          "\\Users\\" not in readme,
          "README has no local absolute user/drive paths", str(leaked))
    for script_name in ("make_fixtures.py", "run_tests.py", "probe.py"):
        path = (script_dir if script_name == "probe.py" else tests_dir) / script_name
        text = path.read_text(encoding="utf-8")
        check(not any(tok in text for tok in
                      ("unlink(", "rmtree(", "os.remove(", "shutil.move(")),
              f"{script_name} has no deletion calls")

    # build.ps1 must reject an existing directory carrying the sentinel.
    sentinel_dir = old_dir(root, "existing_sentinel", sentinel=True)
    before = (sentinel_dir / ".rawspeed-out-sentinel").read_bytes()
    res = run_build(build_script, sentinel_dir, ("-SkipTests",))
    check(res.returncode != 0 and "sentinel" in (res.stdout + res.stderr),
          "build.ps1 refuses existing sentinel OutDir",
          f"rc={res.returncode}")
    check(unchanged(sentinel_dir, ["keep.txt", ".rawspeed-out-sentinel"]) and
          (sentinel_dir / ".rawspeed-out-sentinel").read_bytes() == before,
          "existing sentinel data unchanged")

    # build.ps1 must reject even an existing empty directory (brand-new only).
    empty_dir = root / "existing_empty"
    empty_dir.mkdir(exist_ok=False)
    res = run_build(build_script, empty_dir, ("-SkipTests",))
    check(res.returncode != 0 and "brand-new" in (res.stdout + res.stderr),
          "build.ps1 requires brand-new OutDir", f"rc={res.returncode}")
    check(list(empty_dir.iterdir()) == [], "existing empty OutDir untouched")

    # build.ps1 must refuse a link/junction and not touch its target.
    link_target = old_dir(root, "link_target", sentinel=True)
    link_before = (link_target / ".rawspeed-out-sentinel").read_bytes()
    link = root / "out_link"
    made, detail = make_link(link_target, link)
    check(made, "created link/junction for guard test", detail.strip())
    if made:
        res = run_build(build_script, link, ("-SkipTests",))
        check(res.returncode != 0 and
              "link or junction" in (res.stdout + res.stderr),
              "build.ps1 refuses link/junction OutDir",
              f"rc={res.returncode}")
        check(unchanged(link_target,
                        ["keep.txt", ".rawspeed-out-sentinel"]) and
              (link_target / ".rawspeed-out-sentinel").read_bytes() ==
              link_before,
              "link target data unchanged")

    # build.ps1 must refuse OutDir inside the repository and create nothing.
    inside = script_dir / ".guard-forbidden-out"
    check(not inside.exists() and not inside.is_symlink(),
          "forbidden inside-repo path is initially absent")
    res = run_build(build_script, inside, ("-SkipTests",))
    check(res.returncode != 0 and
          "outside the repository" in (res.stdout + res.stderr),
          "build.ps1 refuses inside-repo OutDir", f"rc={res.returncode}")
    check(not inside.exists() and not inside.is_symlink(),
          "inside-repo OutDir was not created")

    # build.ps1 requires OutDir explicitly (no implicit shared default).
    res = run_build(build_script, None, ("-SkipTests",))
    check(res.returncode != 0, "build.ps1 requires explicit OutDir",
          f"rc={res.returncode}")

    # make_fixtures refuses non-empty directories and links, keeping old data.
    protected = old_dir(root, "protected_fixtures")
    try:
        make_fixtures.make_all(protected)
        refused = False
    except FileExistsError:
        refused = True
    check(refused and unchanged(protected, ["keep.txt"]),
          "make_all refuses non-empty output directory")
    res = run_python(tests_dir / "make_fixtures.py", protected)
    check(res.returncode != 0 and "refused" in res.stderr and
          unchanged(protected, ["keep.txt"]),
          "make_fixtures CLI refuses non-empty output directory")

    fixture_link_target = old_dir(root, "fixture_link_target")
    fixture_link = root / "fixture_link"
    made, detail = make_link(fixture_link_target, fixture_link)
    check(made, "created fixture link/junction", detail.strip())
    if made:
        res = run_python(tests_dir / "make_fixtures.py", fixture_link)
        check(res.returncode != 0 and "refused" in res.stderr and
              unchanged(fixture_link_target, ["keep.txt"]),
              "make_fixtures CLI refuses link/junction output")

    # run_tests refuses non-empty workdir and link, leaving old data intact.
    run_protected = old_dir(root, "protected_run_workdir")
    res = run_python(tests_dir / "run_tests.py", "--bin", binary,
                     "--workdir", run_protected)
    check(res.returncode != 0 and "refused" in res.stderr and
          unchanged(run_protected, ["keep.txt"]),
          "run_tests refuses non-empty workdir and preserves old data")

    run_link_target = old_dir(root, "run_link_target")
    run_link = root / "run_link"
    made, detail = make_link(run_link_target, run_link)
    check(made, "created run_tests link/junction", detail.strip())
    if made:
        res = run_python(tests_dir / "run_tests.py", "--bin", binary,
                         "--workdir", run_link)
        check(res.returncode != 0 and "refused" in res.stderr and
              unchanged(run_link_target, ["keep.txt"]),
              "run_tests refuses link/junction workdir")

    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
        return 2
    print("PASS build/test guard suite")
    return 0


if __name__ == "__main__":
    sys.exit(main())
