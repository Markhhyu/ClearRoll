"""Minilab profile identity is stable across Git's line ending conversions."""
import unittest

from minilab_catalog_check import fnv1a64, profile_hash_matches


class MinilabProfilePinTests(unittest.TestCase):
    def test_accepts_the_other_uniform_line_ending_encoding(self):
        lf = b'{\n  "data": [1, 2, 3]\n}\n'
        crlf = lf.replace(b"\n", b"\r\n")
        self.assertTrue(profile_hash_matches(lf, fnv1a64(crlf)))
        self.assertTrue(profile_hash_matches(crlf, fnv1a64(lf)))

    def test_still_rejects_changed_content_and_mixed_conversion(self):
        lf = b'{\n  "data": [1, 2, 3]\n}\n'
        crlf_pin = fnv1a64(lf.replace(b"\n", b"\r\n"))
        self.assertFalse(profile_hash_matches(lf.replace(b"1,", b"4,"), crlf_pin))
        self.assertFalse(profile_hash_matches(lf.replace(b"\n", b"\r\n", 1), crlf_pin))
