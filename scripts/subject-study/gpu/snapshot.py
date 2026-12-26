"""Build the M/R GPU subject study inputs from local Git objects only."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile

M = "824f5f5e1537ef818a9e60650aadca6e0f5cb97d"
BASE = "aeb904c5848aea2d234448f293b66382dc4f0372"
FIRST = "baa9aa9d11940384dc9fde2066d15a9605070808"
FINAL = "26a26b6355c8f0028107e4f2d65d9982ab650932"
ROOTS = {
    "CMakeLists.txt": "0e963ec016c4b0f0cef4e16aad1ce665f4a78c8b",
    "engine": "2d880497c6a814f705c026cbfced250f43d3a48b",
    "assets": "622a9ce5cce27b498dec6c93c9f684265dbed949",
}
PROBE = "engine/tests/imaging_next/baseline/gpu_local/probe.cpp"
PROBES = {"M": "d254cee213e373eaf7eb125abddbee2aa14fd4b7",
          "R": "37d9ed69dbb5db40824452d94c937ac62c4525eb"}
MODEL = "engine/resources_product/segmentation/isnet-general-use.onnx"
POWERSHELL = {"engine/" + name for name in ("build-windows.ps1", "setup-codecs.ps1",
                                             "setup-libraw.ps1", "setup-onnxruntime.ps1",
                                             "tests/build_hdr_probe.ps1")}
LOCAL = "engine/host/local_adjust.cpp"
VIEW = "engine/src/pipeline/view.hpp"
PROCESS = "engine/src/pipeline/view_process.cpp"
# Path -> (unified=3 hunk count, BASE blob, FIRST blob, FINAL blob).
PATCHES = {
    LOCAL: (4, "429a013e47fd8a661574edbedaed3bc9d52e82fb",
            "5f7ed7a5cb27c54fbac0b54acde9f05d71cf48b4", "5f7ed7a5cb27c54fbac0b54acde9f05d71cf48b4"),
    "engine/host/local_adjust.hpp": (1, "81f3dd3f12cacf882e884532447209511e9e331d",
            "d8c0dc131f8b7836d7b1ddf7f44f8b326324032f", "d8c0dc131f8b7836d7b1ddf7f44f8b326324032f"),
    VIEW: (4, "f98b5010020d68258c9cdec7dc645bb9677ea135",
           "af14843b7be935d6ea732041b719496c6be89b73", "af14843b7be935d6ea732041b719496c6be89b73"),
    PROCESS: (3, "052c9c7c74d2394559c932ca796f7a9ac6a7e398",
              "11e72ff85a4284b8d0da9a9f4d0a91cd88ab83d4", "ab687c76593d5ae954dd57a5eceb814de9cd3ea9"),
    "engine/src/shaders/shared/layer2_linear.slang": (2, "e761412427aeca206c6c82a805da15f17815649f",
            "8e9edc61f2b1439c9d2262fd0020b681daf45d2c", "d1da8e9aafad7ab5e0a9f8010937cc04ca00af84"),
    "engine/src/shaders/vulkan/spk_clarity_grid.comp": (1, "45a8ad4e97cc9ad7d9f1fb83bb2bedc884310be3",
            "a1b20aafe6939ca607ea0c7a86647b06407388ad", "e473677946965bf95af479f5f7bfd5df42e39268"),
    "engine/src/shaders/vulkan/spk_view_grade_linear.comp": (1, "0e03beea75b7a2474b5a4a9f4e052190010e37f5",
            "564dd6bb373823df5a4ba25dc6682d788662cd77", "90f9607074a2bd2a6e8851c7f2d12ffb80374aef"),
    "engine/src/shaders/vulkan/spk_view_local_linear.comp": (8, "0a52f1a7de8a66c16fa918bed84c7e7beed14709",
            "351d33067f3eed70b9ce411e47cebe5a574152e7", "fdf9ba8bbcebc934a4080df4ccf37ebc81ab978f"),
}
MAIN_ONLY = {LOCAL: "51eff077ea26c188ad9de4bc26c968bd61e93f48",
             VIEW: "4f454497048cbbe763c730fdf114ce34d9238728",
             PROCESS: "cb909796aca2fc6c5eeb62835b1b9395591da0e4"}
DIFF = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color")
HUNK = re.compile(rb"^@@ -(\d+),(\d+) \+(\d+),(\d+) @@[^\n]*\n", re.MULTILINE)


def require(test, why):
    if not test:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def blob_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def git(*args, stdin=b""):
    # No checkout, object replacement, lazy fetch or LFS expansion. The -c
    # options affect only this child process, including the tar comparison.
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1")
    return subprocess.check_output(
        ["git", "-c", "filter.lfs.process=", "-c", "filter.lfs.smudge=",
         "-c", "filter.lfs.required=false", "-c", "core.autocrlf=false", *args],
        env=env, input=stdin, timeout=120)


def verify_sources():
    require(not git("rev-parse", "--show-prefix").strip(), "run from the repository root")
    refs = {M + ":" + k: v for k, v in ROOTS.items()}
    refs.update({M + ":.gitattributes": "e5fe0765067a8f26e447082ef5b95a31785ff8ac",
                 BASE + ":" + PROBE: PROBES["M"], FINAL + ":" + PROBE: PROBES["R"]})
    require(git("rev-parse", *refs).decode().splitlines() == list(refs.values()), "source identity")
    for i, (a, b) in enumerate(((BASE, FIRST), (FIRST, FINAL)), 1):
        require(git("rev-list", "-1", "--parents", b).decode().split() == [b, a], "parent chain")
        diff = git(*DIFF, "--raw", "--no-abbrev", "-z", a, b, "--", "engine/host", "engine/src")
        expected = [f":100644 100644 {v[i]} {v[i+1]} M\0{p}\0" for p, v in PATCHES.items()
                    if v[i] != v[i+1]]
        require(diff == "".join(expected).encode(), "unexpected paths, modes or objects in " + b)


def blobs(ids):
    """Read exact Git bytes, independently checking the object and batch boundaries."""
    seen = sorted(set(ids))
    out = {}
    for start in range(0, len(seen), 32):
        batch = seen[start:start + 32]
        stream = io.BytesIO(git("cat-file", "--batch", stdin=("\n".join(batch) + "\n").encode()))
        for oid in batch:
            found, kind, count = stream.readline().decode().split()
            require(found == oid and kind == "blob" and count.isdigit(), "unexpected object")
            data = stream.read(int(count))
            require(len(data) == int(count) and stream.read(1) == b"\n" and blob_id(data) == oid,
                    "blob length or identity")
            out[oid] = data
        require(not stream.read(1), "extra batch data")
    return out


def position(data, chunk):
    """Unique full-line occurrence, including overlapping duplicate matches."""
    text, pattern = b"\n" + data, b"\n" + chunk
    i = text.find(pattern)
    require(chunk.endswith(b"\n") and i >= 0 and text.find(pattern, i + 1) < 0,
            "ambiguous or missing block")
    return i


def apply(data, chunks):
    # Locate all blocks in the unmodified input, never in text introduced
    # by another replacement. Intervening bytes are copied verbatim.
    cursor, result, lines = 0, [], []
    for before, after in chunks:
        i = position(data, before)
        require(i >= cursor and before != after, "overlap, reordering or unchanged block")
        result.extend((data[cursor:i], after))
        lines.append(data.count(b"\n", 0, i) + 1)
        cursor = i + len(before)
    return b"".join(result) + data[cursor:], lines


def reversible(data, chunks):
    result, starts = apply(data, chunks)
    restored, ends = apply(result, [(y, x) for x, y in chunks])
    require(restored == data, "reverse did not recover source")
    return result, starts, ends


def blocks(before, after, patch, count):
    old_lines, new_lines = before.splitlines(True), after.splitlines(True)
    headers = list(HUNK.finditer(patch))
    require(len(headers) == count == len(re.findall(rb"^@@", patch, re.MULTILINE)), "hunk count")
    pieces, old_pos, new_pos = [], [], []
    for k, h in enumerate(headers):
        x, n, y, m = map(int, h.groups())
        require(x > 0 and y > 0 and n >= 3 and m >= 3, "missing context")
        rows = patch[h.end():headers[k + 1].start() if k + 1 < count else None].splitlines(True)
        require(all(line[:1] in (b" ", b"-", b"+") for line in rows), "bad diff line")
        old = [line[1:] for line in rows if line[:1] != b"+"]
        new = [line[1:] for line in rows if line[:1] != b"-"]
        require(len(old) == n and old == old_lines[x-1:x-1+n] and
                len(new) == m and new == new_lines[y-1:y-1+m], "hunk disagrees with Git blobs")
        pieces.append((b"".join(old), b"".join(new)))
        old_pos.append(x)
        new_pos.append(y)
    require(reversible(before, pieces) == (after, old_pos, new_pos), "research replay")
    return pieces


def comment(line):
    return (b"    return mask;\n}\n\n// " + line + b"\n"
            b"// add/subtract refinement strokes onto the <= 1024 px weight grid.\n"
            b"// `subject_weight` already applies `feather` and `invert`, so add/erase\n"
            b"// strokes always act in the user's visible mask space.\n")


OLD = b"Separate GPU local-grade upload only. Rasterises a subject with its brush"
NEW = b"Legacy encoded (PV1) shader only. Rasterises a subject with its brush"
KEPT = b"Rasterises a subject/background mask together with its sequential brush"


def skip_comment(main, base, end, first):
    require(first == (comment(OLD), comment(NEW)), "only the exact comment block may be skipped")
    for raw, value in ((base, OLD), (end, NEW)):
        require(raw.count(b"\n", 0, position(raw, comment(value))) == 251, "comment moved")
    i = position(main, comment(KEPT))
    require(OLD not in main and NEW not in main, "unexpected main comment")
    return {"base_line": 252, "main_line": main.count(b"\n", 0, i) + 1,
            "base": OLD.decode(), "final": NEW.decode(), "retained": KEPT.decode()}


def protect(name, original, result):
    if name == LOCAL:
        begin, end = b"\nbool prepare_gpu_local_layers(", b"\nunsigned local_worker_count("
        require(original.count(begin) == result.count(begin) == 1 and
                original.split(begin)[0] == result.split(begin)[0], "CPU prefix changed")
    elif name == VIEW:
        end = b"\nstruct Request {"
        require(b"} viewport;" in original, "missing viewport")
    elif name == PROCESS:
        end = b"\nbool process(gpu::Gpu* gpu,"
        require(b"const auto& roi = req.viewport;" in original and
                b"roi.width,stride,roi.y*stride+roi.x" in original, "missing viewport packing")
    else:
        raise ValueError(name)
    require(original.count(end) == result.count(end) == 1 and
            original.split(end)[1] == result.split(end)[1], "main suffix changed")


def overlays(source):
    values = blobs(oid for v in PATCHES.values() for oid in v[1:])
    output, ledger = {}, {}
    for name, (total, a, b, c) in PATCHES.items():
        main, base, final = source[name], values[a], values[c]
        require(blob_id(main) == MAIN_ONLY.get(name, a), "unexpected main: " + name)
        patch = git(*DIFF, "--diff-algorithm=myers", "--no-indent-heuristic",
                    "--inter-hunk-context=0", "--unified=3", BASE, FINAL, "--", name)
        chunks = blocks(base, final, patch, total)
        record = {"M": blob_id(main), "base": a, "first": b, "final": c, "blocks": total}
        if name == LOCAL:
            record["skip"] = skip_comment(main, base, final, chunks.pop(0))
        result, x, y = reversible(main, chunks)
        require(result != main, "unchanged " + name)
        if name in MAIN_ONLY:
            protect(name, main, result)
        else:
            require(result == final, "wrong merged file: " + name)
        output[name] = result
        ledger[name] = dict(record, R=blob_id(result), applied=len(chunks), M_lines=x, R_lines=y)
    require(sum(v["applied"] for v in ledger.values()) == 23, "applied block count")
    return output, ledger


def valid_name(name):
    parts = name.split("/")
    return (parts[0] in ROOTS and (len(parts) == 1 or parts[0] != "CMakeLists.txt")
            and "\\" not in name and ":" not in name and "\0" not in name
            and all(p.lower() not in ("", ".", "..", ".git") and p.rstrip(". ") == p for p in parts))


def catalog(raw):
    records = {}
    names = set()
    require(raw.endswith(b"\0"), "truncated tree")
    for row in raw[:-1].split(b"\0"):
        meta, name = row.decode("utf-8").split("\t", 1)
        mode, kind, oid = meta.split()
        require(valid_name(name) and name.casefold() not in names, "invalid or duplicate path")
        require(mode in ("100644", "100755") and kind == "blob"
                and re.fullmatch("[0-9a-f]{40}", oid), "unexpected entry")
        names.add(name.casefold())
        records[name] = (mode, oid)
    return records


def sources():
    listing = catalog(git("ls-tree", "-rz", M, "--", *ROOTS))
    require(len(listing) == 696 and sum(m == "100755" for m, _ in listing.values()) == 11,
            "main inventory")
    require({p for p in listing if p.endswith(".ps1")} == POWERSHELL, "script inventory")
    require({p for p in listing if p.endswith(".onnx")} == {MODEL}
            and listing[MODEL][1] == "aae8625d60df68f7a2c7fa770814a3e6eb30612a", "model pointer")
    objects = blobs(oid for _, oid in listing.values())
    files = {name: objects[oid] for name, (_, oid) in listing.items()}
    require(sum(map(len, files.values())) == 87026426 and len(files[MODEL]) == 134
            and files[MODEL].startswith(b"version https://git-lfs.github.com/spec/v1\n"),
            "unexpected file sizes or model contents")
    return files, {p for p, (mode, _) in listing.items() if mode == "100755"}


def compare_archive(data, files):
    """Separate raw Git blobs from archive-time CRLF conversion. Never extract tar paths."""
    seen, filtered = set(), {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for item in archive:
            name = item.name
            require(valid_name(name), "unexpected tar path")
            if item.isdir():
                continue
            require(item.isreg() and name in files and name not in seen, "tar entry")
            seen.add(name)
            blob = files[name]
            other = archive.extractfile(item).read()
            if blob != other:
                require(name in POWERSHELL and b"\r\n" not in blob
                        and other == blob.replace(b"\n", b"\r\n"), "unexpected archive bytes: " + name)
                filtered[name] = {"raw": sha(blob), "archive_crlf": sha(other)}
    require(seen == set(files), "incomplete archive")
    return filtered


def plain(path):
    mode = path.lstat()
    require(not stat.S_ISLNK(mode.st_mode)
            and not getattr(mode, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "links or reparse points not permitted")
    return mode


def destination(path):
    path = Path(path)
    require(".." not in path.parts and not path.anchor.startswith(("//", "\\\\")), "local path required")
    root = Path(os.path.abspath(path))
    require(not os.path.lexists(root), "fresh directory required")
    for p in reversed(root.parents):
        require(stat.S_ISDIR(plain(p).st_mode) and not os.path.lexists(p / ".git"),
                "existing parent outside a Git worktree required")
    return root


def put(path, data, executable=False):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as stream:
        stream.write(data)
    if executable and os.name != "nt":
        path.chmod(0o755)


def verify_disk(root, wanted, executable):
    seen = set()

    def visit(folder):
        require(stat.S_ISDIR(plain(folder).st_mode), "invalid folder")
        for p in folder.iterdir():
            info = plain(p)
            if stat.S_ISDIR(info.st_mode):
                visit(p)
                continue
            name = p.relative_to(root).as_posix()
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and name in wanted
                    and name not in seen and sha(p.read_bytes()) == wanted[name], "bad file: " + name)
            if os.name != "nt":
                require(bool(info.st_mode & 0o111) == (name in executable), "bad mode: " + name)
            seen.add(name)

    visit(root)
    require(seen == set(wanted), "incomplete disk inventory")


def encode(value):
    return json.dumps(value, sort_keys=True, indent=2, allow_nan=False).encode() + b"\n"


def publish(root, original, changed, executable, probes, summary):
    require(set(changed) == set(PATCHES) and set(changed) <= set(original), "eight files required")
    require(all(valid_name(name) for name in original), "invalid output path")
    require(set(probes) == set(PROBES) and probes["M"] != probes["R"], "probe pair")
    manifests, expected, modes = {}, {}, set()
    root = destination(root)
    root.mkdir()
    for label, files in (("M", original), ("R", {**original, **changed})):
        hashes = {}
        for name, data in files.items():
            relative = f"{label}/src/{name}"
            put(root / relative, data, name in executable)
            if name in executable:
                modes.add(relative)
            expected[relative] = hashes[name] = sha(data)
        manifests[label] = hashes
        probe_file = label + "/probe.cpp"
        put(root / probe_file, probes[label])
        expected[probe_file] = sha(probes[label])
    require({p for p in original if manifests["M"][p] != manifests["R"][p]} == set(PATCHES),
            "unexpected M/R differences")
    for filename, obj in (("sources.json", manifests), ("snapshot.json", summary)):
        data = encode(obj)
        put(root / filename, data)
        expected[filename] = sha(data)
    verify_disk(root, expected, modes)
    return {k: expected[k] for k in ("sources.json", "snapshot.json")}


def materialize(path):
    root = destination(path)
    verify_sources()
    original, executable = sources()
    filters = compare_archive(git("archive", "--format=tar", M, *ROOTS), original)
    changed, ledger = overlays(original)
    objects = blobs(PROBES.values())
    probes = {k: objects[v] for k, v in PROBES.items()}
    summary = {
        "commits": {"M": M, "base": BASE, "first": FIRST, "final": FINAL},
        "roots": ROOTS, "files_per_src": len(original), "executables": sorted(executable),
        "model": {"path": MODEL, "mode": "LFS pointer only", "bytes": len(original[MODEL]),
                  "sha256": sha(original[MODEL])},
        "archive_crlf": filters, "changes": ledger,
        "probes": {k: {"git_blob": PROBES[k], "sha256": sha(v)} for k, v in probes.items()},
    }
    return publish(root, original, changed, executable, probes, summary)


if __name__ == "__main__":
    require(len(sys.argv) == 2, "usage: snapshot.py <new_external_dir>")
    print(json.dumps(materialize(sys.argv[1]), sort_keys=True))
