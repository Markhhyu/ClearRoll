"""Pure-memory tests for the RAW-02-D revision oracle; no I/O or subprocesses."""

import hashlib
import unittest

from flow_contract import (
    ConflictError,
    MISSING,
    RevisionError,
    Saved,
    WorkspaceModel,
    accepts,
    validate_token,
)

KEY = "synthetic-sidecar"


def content(label):
    """A deterministic synthetic content hash."""
    return hashlib.sha256(label.encode("ascii")).hexdigest()


def token_of(snapshot):
    return snapshot["token"]


class FlowContractTest(unittest.TestCase):
    def test_aba_fresh_snapshot_saves_and_old_snapshot_is_rejected(self):
        disk = content("a")
        workspace = WorkspaceModel()
        a = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(a)).content
        b = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("a"), disk, token_of(b)).content
        fresh = workspace.load(KEY, disk)
        self.assertEqual(fresh["content"], a["content"])
        self.assertGreater(fresh["token"]["reader"], b["token"]["reader"])
        self.assertEqual(fresh["token"]["base"], a["token"]["base"])
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale"), disk, token_of(a))
        self.assertEqual(disk, content("a"))
        disk = workspace.save(KEY, content("c"), disk, token_of(fresh)).content
        self.assertEqual(disk, content("c"))

    def test_competing_snapshot_is_rejected_and_live_chain_continues(self):
        disk = content("a")
        workspace = WorkspaceModel()
        owner = workspace.load(KEY, disk)
        rival = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(owner)).content
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale"), disk, token_of(rival))
        self.assertEqual(disk, content("b"))
        replacement = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("c"), disk, token_of(replacement)).content
        disk = workspace.save(KEY, content("d"), disk, token_of(replacement)).content
        self.assertEqual(disk, content("d"))
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale"), disk, token_of(owner))

    def test_external_edit_rejects_unsaved_snapshot_and_fresh_read_recovers(self):
        disk = content("a")
        workspace = WorkspaceModel()
        current = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(current)).content
        disk = content("external")
        restored = workspace.load(KEY, disk)
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("unsaved"), disk, token_of(current))
        self.assertEqual(disk, content("external"))
        disk = workspace.save(KEY, content("recovered"), disk, token_of(restored)).content
        disk = workspace.save(KEY, content("next"), disk, token_of(restored)).content
        self.assertEqual(disk, content("next"))

    def test_independent_old_b_is_rejected_across_aba_after_an_intervening_save(self):
        disk = content("a")
        workspace = WorkspaceModel()
        a = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(a)).content
        b = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("a"), disk, token_of(b)).content
        fresh = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("c"), disk, token_of(fresh)).content
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale-b"), disk, token_of(b))
        self.assertEqual(disk, content("c"))
        self.assertEqual(workspace.load(KEY, disk)["content"], content("c"))

    def test_thumbnail_style_read_does_not_retire_the_current_writer(self):
        disk = content("a")
        workspace = WorkspaceModel()
        owner = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(owner)).content
        background = workspace.load(KEY, disk)
        self.assertGreater(background["token"]["reader"], owner["token"]["reader"])
        disk = workspace.save(KEY, content("c"), disk, token_of(owner)).content
        self.assertEqual(disk, content("c"))
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale"), disk, token_of(background))

    def test_same_live_writer_token_can_recommit_old_content_limitation(self):
        """Documented limitation: this data-safety case is not covered by the fix."""
        disk = content("a")
        workspace = WorkspaceModel()
        a = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(a)).content
        b = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("a"), disk, token_of(b)).content
        # B is the last successful writer; its old-content token can overwrite A.
        committed = workspace.save(KEY, content("old-b-edited"), disk, token_of(b)).content
        self.assertEqual(committed, content("old-b-edited"))

    def test_same_reader_number_in_a_new_instance_is_rejected(self):
        disk = content("a")
        first = WorkspaceModel()
        old = first.load(KEY, disk)
        self.assertEqual(old["token"]["reader"], 1)
        second = WorkspaceModel()
        fresh = second.load(KEY, disk)
        self.assertEqual(fresh["token"]["reader"], 1)
        self.assertNotEqual(old["token"]["instance"], fresh["token"]["instance"])
        with self.assertRaises(RevisionError):
            second.save(KEY, content("stale"), disk, token_of(old))
        self.assertEqual(disk, content("a"))
        disk = second.save(KEY, content("b"), disk, token_of(fresh)).content
        self.assertEqual(disk, content("b"))
        with self.assertRaises(RevisionError):
            second.save(KEY, content("stale"), disk, token_of(old))
        self.assertEqual(disk, content("b"))
        disk = second.save(KEY, content("c"), disk, token_of(fresh)).content
        self.assertEqual(disk, content("c"))

    def test_reopen_requires_a_fresh_read_and_rejects_old_process_tokens(self):
        disk = content("a")
        first = WorkspaceModel()
        snapshot = first.load(KEY, disk)
        disk = first.save(KEY, content("b"), disk, token_of(snapshot)).content
        second = first.load(KEY, disk)
        disk = first.save(KEY, content("c"), disk, token_of(second)).content
        old_process_token = token_of(second)
        reopened = WorkspaceModel()
        fresh = reopened.load(KEY, disk)
        with self.assertRaises(RevisionError):
            reopened.save(KEY, content("stale"), disk, old_process_token)
        self.assertEqual(disk, content("c"))
        disk = reopened.save(KEY, content("d"), disk, token_of(fresh)).content
        disk = content("external")
        with self.assertRaises(ConflictError):
            reopened.save(KEY, content("stale"), disk, token_of(fresh))
        self.assertEqual(disk, content("external"))
        recovered = reopened.load(KEY, disk)
        self.assertEqual(reopened.save(KEY, content("e"), disk, token_of(recovered)).content, content("e"))

    def test_tokenless_save_only_creates_and_returns_a_chain_token(self):
        disk = MISSING
        workspace = WorkspaceModel()
        created = workspace.save(KEY, content("a"), disk)
        self.assertIsInstance(created, Saved)
        self.assertIsNotNone(created.token)
        self.assertEqual(created.token["instance"], workspace.instance)
        self.assertEqual(created.token["base"], created.content)
        self.assertEqual(len(created.token["base"]), 64)
        with self.assertRaises(RevisionError):
            validate_token({**created.token, "base": MISSING}, workspace.issued, workspace.instance)
        disk = created.content
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("b"), disk)
        self.assertEqual(disk, content("a"))
        saved = workspace.save(KEY, content("b"), disk, created.token)
        self.assertIsNone(saved.token)
        disk = saved.content
        disk = workspace.save(KEY, content("c"), disk, created.token).content
        self.assertEqual(disk, content("c"))
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("d"), disk)
        self.assertEqual(disk, content("c"))

    def test_cross_key_seed_returns_a_new_token_and_rejects_tokenless_overwrite(self):
        disk = content("source")
        workspace = WorkspaceModel()
        source = workspace.load("source-key", disk)
        other_key = "target-key"
        seeded = workspace.save(other_key, content("copied"), MISSING, token_of(source))
        self.assertIsNotNone(seeded.token)
        self.assertEqual(seeded.token["key"], other_key)
        self.assertEqual(seeded.token["base"], seeded.content)
        disk = seeded.content
        with self.assertRaises(ConflictError):
            workspace.save(other_key, content("tokenless"), disk)
        with self.assertRaises(ConflictError):
            workspace.save(other_key, content("stale-source"), disk, token_of(source))
        disk = workspace.save(other_key, content("next"), disk, seeded.token).content
        self.assertEqual(disk, content("next"))

    def test_untokened_save_cannot_replace_existing_content(self):
        workspace = WorkspaceModel()
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("new"), content("existing"))
        self.assertEqual(workspace.save(KEY, content("new"), MISSING).content, content("new"))

    def test_malformed_tokens_and_foreign_keys_are_rejected(self):
        workspace = WorkspaceModel()
        workspace.load(KEY, content("a"))
        for token in (
            {},
            {"key": KEY, "base": content("a"), "reader": 1},
            {"key": KEY, "base": content("a"), "reader": 0, "instance": workspace.instance},
            {"key": KEY, "base": content("a"), "reader": 2, "instance": workspace.instance},
            {"key": KEY, "base": "short", "reader": 1, "instance": workspace.instance},
            {"key": KEY, "base": MISSING, "reader": 1, "instance": workspace.instance},
            {"key": KEY, "base": content("a"), "reader": True, "instance": workspace.instance},
            {"key": KEY, "base": content("a"), "reader": 1, "instance": "other-instance"},
        ):
            with self.assertRaises(RevisionError):
                validate_token(token, workspace.issued, workspace.instance)
        seeded = workspace.save(KEY, content("b"), MISSING,
                                {"key": "other", "base": content("a"), "reader": 1,
                                 "instance": workspace.instance})
        self.assertIsNotNone(seeded.token)
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("c"), seeded.content,
                           {"key": "other", "base": content("a"), "reader": 1,
                            "instance": workspace.instance})

    def test_accepts_missing_document_only_after_portrait_restore(self):
        writer = {"owner": None, "base": "", "expected": MISSING, "issued_at_save": 3}
        self.assertTrue(accepts(writer, 0, MISSING, MISSING))
        self.assertFalse(accepts(writer, 0, MISSING, content("a")))
        self.assertFalse(accepts({**writer, "owner": 2}, 0, MISSING, MISSING))
        self.assertTrue(accepts(None, 0, MISSING, MISSING))


if __name__ == "__main__":
    unittest.main()
