"""In-memory synthetic records only. No media, private manifests or network."""

import hashlib
import io
import json
import unittest

from check_splits import SPLITS, check


def token(value):
    return f"{value:032x}"


def sample(n, split):
    return dict(sample=token(n), source=token(10 + n), session=token(20 + n),
                family=token(30 + n), subjects=[token(40 + n)], roll=None,
                sha256=hashlib.sha256(token(n).encode()).hexdigest(),
                kind="synthetic", split=split, approved=True, history="unseen", training="excluded")


def manifest(rows):
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.rows = [sample(i, split) for i, split in enumerate(SPLITS, 1)]

    def test_all_splits_with_related_frames(self):
        frame = self.rows[0]
        frame.update(history="selected", training="unknown", kind="film", roll=token(101))
        self.rows.append(dict(frame, kind="scan", sample=token(4), sha256="f" * 64))
        data = manifest(self.rows)
        result = check(io.BytesIO(data))
        self.assertEqual(result["rows"], dict(explore=2, validation=1, sealed=1))
        self.assertEqual(result["manifest_sha256"], hashlib.sha256(data).hexdigest())
        self.assertNotIn(frame["sample"], json.dumps(result))

    def test_every_pair_of_splits(self):
        for i, j in ((0, 1), (1, 2), (0, 2)):
            for key in ("source", "session", "family", "roll", "subjects", "sample", "sha256"):
                with self.subTest(i=i, j=j, key=key):
                    rows = [dict(row) for row in self.rows]
                    if key == "roll":
                        rows[i].update(kind="film", roll=token(201))
                        rows[j].update(kind="scan")
                    rows[j][key] = rows[i][key]
                    with self.assertRaisesRegex(ValueError, "repeated " + ("subject" if key == "subjects" else key)):
                        check(io.BytesIO(manifest(rows)))

    def test_subject_in_group_shot(self):
        self.rows[1]["subjects"].append(self.rows[0]["subjects"][0])
        with self.assertRaisesRegex(ValueError, "repeated subject"):
            check(io.BytesIO(manifest(self.rows)))

    def test_repeated_content_or_id_even_in_same_split(self):
        for key in ("sample", "sha256"):
            extra = sample(4, "explore")
            extra[key] = self.rows[0][key]
            with self.assertRaisesRegex(ValueError, "repeated " + key):
                check(io.BytesIO(manifest(self.rows + [extra])))

    def test_holdouts_require_review(self):
        for i in (1, 2):
            for update in (dict(history="selected"), dict(history="opened"), dict(history="unknown"),
                           dict(training="overlap"), dict(training="unknown")):
                with self.subTest(i=i, update=update):
                    rows = [dict(row) for row in self.rows]
                    rows[i].update(update)
                    with self.assertRaisesRegex(ValueError, "uncertain independence"):
                        check(io.BytesIO(manifest(rows)))

    def test_reject_bad_data_without_echoing_ids(self):
        for update in (dict(approved=False), dict(approved=1), dict(approved="true"), dict(kind="film"),
                       dict(kind="scan"), dict(kind="image"), dict(subjects=[]), dict(subjects=[{}]),
                       dict(subjects=[token(9)] * 2), dict(sha256="0" * 63), dict(source="private"),
                       dict(path="private"), dict(split="test"), dict(history=None), dict(training=[])):
            with self.subTest(update=update):
                rows = [dict(row) for row in self.rows]
                rows[0].update(update)
                with self.assertRaises(ValueError) as caught:
                    check(io.BytesIO(manifest(rows)))
                self.assertNotIn("private", str(caught.exception))

    def test_incomplete_or_malformed_inputs(self):
        for bad in (b"", manifest(self.rows[:2]), b"\xff", b"\n", b"[]", b"{}", b"{"):
            with self.assertRaises(ValueError):
                check(io.BytesIO(bad))
        data = manifest(self.rows).replace(b"{", b'{"approved":false,', 1)
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            check(io.BytesIO(data))


if __name__ == "__main__":
    unittest.main()
