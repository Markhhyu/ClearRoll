"""Synthetic data only. No Git object access, real snapshots, compilers or devices."""
import difflib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("subject_snapshot", Path(__file__).with_name("snapshot.py"))
snap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snap)


def diff(one, two):
    return b"".join(difflib.diff_bytes(difflib.unified_diff,
                                        one.splitlines(True), two.splitlines(True), n=3))


def fake_input():
    """Exercise 24 separated hunks with three deliberately divergent baseline files."""
    main, refs, exceptions, raw, patches = {}, {}, {}, {}, {}
    for path, (count, *_) in snap.PATCHES.items():
        common = b"".join(b"line %d\n" % i for i in range(11 * count))
        modified = common
        for i in range(count - int(path == snap.LOCAL)):
            modified = modified.replace(b"line %d\n" % (11 * i + 4), b"new %d\nextra\n" % i)
        if path == snap.LOCAL:
            prefix = b"context\n" * 251 + snap.comment(snap.OLD) + b"\nbool prepare_gpu_local_layers(\n"
            original = prefix + common + b"\nunsigned local_worker_count(\ncpu\n"
            merged = original.replace(common, modified).replace(snap.OLD, snap.NEW)
            main[path] = original.replace(snap.OLD, snap.KEPT).replace(b"cpu\n", b"original cpu\n")
        else:
            original, merged = common, modified
            main[path] = original
            if path == snap.VIEW:
                main[path] += b"\nstruct Request {\n} viewport;\n"
            elif path == snap.PROCESS:
                main[path] += (b"\nbool process(gpu::Gpu* gpu,\nconst auto& roi = req.viewport;\n"
                               b"roi.width,stride,roi.y*stride+roi.x\n")
        if path in snap.MAIN_ONLY:
            exceptions[path] = snap.blob_id(main[path])
        a, b = snap.blob_id(original), snap.blob_id(merged)
        raw[a], raw[b] = original, merged
        refs[path] = (count, a, b, b)
        patches[path] = diff(original, merged)
    return main, refs, exceptions, raw, patches


def archive(entries, link=False):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:") as output:
        folder = tarfile.TarInfo("engine/")
        folder.type = tarfile.DIRTYPE
        output.addfile(folder)
        for name, data in entries:
            item = tarfile.TarInfo(name)
            item.size = len(data)
            if link:
                item.type = tarfile.SYMTYPE
            output.addfile(item, io.BytesIO(data))
    return stream.getvalue()


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        guard = patch.object(snap, "git", side_effect=AssertionError("unexpected Git access"))
        guard.start()
        self.addCleanup(guard.stop)

    def test_exact_reversible_and_missing_hunks(self):
        old = b"".join(b"row %d\n" % i for i in range(24))
        new = old.replace(b"row 5\n", b"inserted\nrow 5\n").replace(b"row 17\n", b"")
        delta = diff(old, new)
        chunks = snap.blocks(old, new, delta, 2)
        self.assertEqual(snap.reversible(b"extra\n" + old, chunks)[0], b"extra\n" + new)
        for bad in (delta + delta, delta[:-2], delta.replace(b"+inserted", b"+other"),
                    delta[delta.index(b"@@", delta.index(b"\n@@") + 4) + 2:]):
            with self.assertRaises(ValueError):
                snap.blocks(old, new, bad, 2)
        self.assertRaises(ValueError, snap.blocks, old, new + b"hidden\n", delta, 2)
        self.assertRaises(ValueError, snap.apply, old, list(reversed(chunks)))
        self.assertRaises(ValueError, snap.apply, old, chunks * 2)

    def test_missing_ambiguous_and_false_inverse(self):
        chunk = [(b"foo\n", b"bar\n")]
        for source in (b"prefix foo\n", b"foo\nfoo\n", b"foo\nbar\n", b"foo\r\n"):
            self.assertRaises(ValueError, snap.reversible, source, chunk)
        self.assertRaises(ValueError, snap.position, b"X\nX\nX\n", b"X\nX\n")
        self.assertRaises(ValueError, snap.apply, b"X\n", [(b"X\n", b"Y\n"), (b"Y\n", b"Z\n")])

    def test_only_one_known_comment(self):
        base = b"f\n" * 251 + snap.comment(snap.OLD)
        final = base.replace(snap.OLD, snap.NEW)
        main = base.replace(snap.OLD, snap.KEPT)
        first = snap.comment(snap.OLD), snap.comment(snap.NEW)
        self.assertEqual(snap.skip_comment(main, base, final, first)["main_line"], 252)
        for args in ((base, base, final, first), (main, b"\n" + base, final, first),
                     (main, base, final, (first[0], first[1] + b"invoke();\n")),
                     (main + main, base, final, first), (main, base, base, first)):
            self.assertRaises(ValueError, snap.skip_comment, *args)

    def test_full_synthetic_transplant_and_guards(self):
        main, refs, exceptions, raw, patches = fake_input()
        with patch.object(snap, "PATCHES", refs), patch.object(snap, "MAIN_ONLY", exceptions), \
                patch.object(snap, "blobs", return_value=raw), \
                patch.object(snap, "git", side_effect=lambda *args: patches[args[-1]]):
            changed, ledger = snap.overlays(main)
            self.assertEqual(sum(v["applied"] for v in ledger.values()), 23)
            self.assertEqual(set(changed), set(refs))
            self.assertIn(snap.KEPT, changed[snap.LOCAL])
            self.assertIn(b"original cpu\n", changed[snap.LOCAL])
            for key, token in ((snap.LOCAL, b"original cpu"), (snap.LOCAL, b"context"),
                               (snap.VIEW, b"viewport"), (snap.PROCESS, b"roi.width")):
                self.assertRaises(ValueError, snap.protect, key, main[key],
                                  changed[key].replace(token, b"bad"))
            modified = dict(main)
            modified[snap.PROCESS] += b"\n"
            self.assertRaises(ValueError, snap.overlays, modified)

    def test_plain_blob_and_path_rules(self):
        data = b"hello\n"
        oid = snap.blob_id(data)
        reply = oid.encode() + b" blob 6\n" + data + b"\n"
        with patch.object(snap, "git", return_value=reply):
            self.assertEqual(snap.blobs([oid]), {oid: data})
        for bad in (reply[:-1], reply + b"x", reply.replace(b"hello", b"hEllo")):
            with patch.object(snap, "git", return_value=bad):
                self.assertRaises(ValueError, snap.blobs, [oid])
        row = f"100644 blob {oid}\tengine/test.cpp\0".encode()
        self.assertEqual(snap.catalog(row), {"engine/test.cpp": ("100644", oid)})
        for invalid in (row + row, row.replace(b"100644", b"120000"), row[:-1],
                        row + row.replace(b"test.cpp", b"TEST.CPP")):
            self.assertRaises(ValueError, snap.catalog, invalid)
        for name in ("../engine/a", "/engine/x", "desktop/a", "engine//x", "assets\\out",
                     "engine/.git/config", "engine/../x", "assets/a:stream", "CMakeLists.txt/f"):
            self.assertFalse(snap.valid_name(name))

    def test_filter_policy(self):
        ps = "engine/build-windows.ps1"
        files = {ps: b"one\ntwo\n", snap.MODEL: b"pointer\n", "assets/x": b"abc"}
        rows = list(files.items())
        self.assertEqual(snap.compare_archive(archive(rows), files), {})
        crlf = [(ps, b"one\r\ntwo\r\n"), *rows[1:]]
        self.assertEqual(set(snap.compare_archive(archive(crlf), files)), {ps})
        for bad in (rows[:-1], rows + rows, [(ps, b"other\r\n"), *rows[1:]],
                    [rows[0], (snap.MODEL, b"expanded model"), rows[2]],
                    [*rows[:2], ("assets/x", b"abcd")]):
            self.assertRaises(ValueError, snap.compare_archive, archive(bad), files)
        self.assertRaises(ValueError, snap.compare_archive, archive(rows, True), files)

    def test_external_writes_readback_and_no_overwrite(self):
        with tempfile.TemporaryDirectory(prefix="subject-snapshot-unit-") as tmp:
            base = Path(tmp).resolve()
            root = base / "new"
            old = {p: b"old" for p in snap.PATCHES}
            old["assets/fake"] = b"same"
            changed = {p: b"new" for p in snap.PATCHES}
            probes = {"M": b"test M", "R": b"test R"}
            snap.publish(root, old, changed, set(), probes, {})
            before, after = [json.loads((root / "sources.json").read_bytes())[k] for k in ("M", "R")]
            self.assertEqual({k for k in before if before[k] != after[k]}, set(changed))
            self.assertRaises(ValueError, snap.destination, root)
            self.assertRaises(ValueError, snap.destination, base / ".." / "other")
            self.assertRaises(ValueError, snap.publish, base / "bad", old, {}, set(), probes, {})
            (root / "M/src/assets/fake").write_bytes(b"changed")
            self.assertRaises(ValueError, snap.verify_disk, root / "M/src", before, set())
            (base / ".git").write_bytes(b"mock worktree")
            self.assertRaises(ValueError, snap.destination, base / "blocked")


if __name__ == "__main__":
    unittest.main()
