"""Pure-memory tests for the RAW-02-D revision oracle; no I/O or subprocesses."""

import hashlib
import unittest

from flow_contract import (
    ConflictError,
    MISSING,
    RevisionError,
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
        disk = workspace.save(KEY, content("b"), disk, token_of(a))
        b = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("a"), disk, token_of(b))
        fresh = workspace.load(KEY, disk)
        self.assertEqual(fresh["content"], a["content"])
        self.assertGreater(fresh["token"]["reader"], b["token"]["reader"])
        self.assertEqual(fresh["token"]["base"], a["token"]["base"])
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale"), disk, token_of(a))
        self.assertEqual(disk, content("a"))
        disk = workspace.save(KEY, content("c"), disk, token_of(fresh))
        self.assertEqual(disk, content("c"))

    def test_competing_snapshot_is_rejected_and_live_chain_continues(self):
        disk = content("a")
        workspace = WorkspaceModel()
        owner = workspace.load(KEY, disk)
        rival = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(owner))
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale"), disk, token_of(rival))
        self.assertEqual(disk, content("b"))
        replacement = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("c"), disk, token_of(replacement))
        disk = workspace.save(KEY, content("d"), disk, token_of(replacement))
        self.assertEqual(disk, content("d"))
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale"), disk, token_of(owner))

    def test_external_edit_rejects_unsaved_snapshot_and_fresh_read_recovers(self):
        disk = content("a")
        workspace = WorkspaceModel()
        current = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(current))
        disk = content("external")
        restored = workspace.load(KEY, disk)
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("unsaved"), disk, token_of(current))
        self.assertEqual(disk, content("external"))
        disk = workspace.save(KEY, content("recovered"), disk, token_of(restored))
        disk = workspace.save(KEY, content("next"), disk, token_of(restored))
        self.assertEqual(disk, content("next"))

    def test_independent_old_b_is_rejected_across_aba_after_an_intervening_save(self):
        disk = content("a")
        workspace = WorkspaceModel()
        a = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(a))
        b = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("a"), disk, token_of(b))
        fresh = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("c"), disk, token_of(fresh))
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale-b"), disk, token_of(b))
        self.assertEqual(disk, content("c"))
        self.assertEqual(workspace.load(KEY, disk)["content"], content("c"))

    def test_thumbnail_style_read_does_not_retire_the_current_writer(self):
        disk = content("a")
        workspace = WorkspaceModel()
        owner = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(owner))
        background = workspace.load(KEY, disk)
        self.assertGreater(background["token"]["reader"], owner["token"]["reader"])
        disk = workspace.save(KEY, content("c"), disk, token_of(owner))
        self.assertEqual(disk, content("c"))
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("stale"), disk, token_of(background))

    def test_same_live_writer_token_can_recommit_old_content_limitation(self):
        """Documented limitation: this data-safety case is not covered by the fix."""
        disk = content("a")
        workspace = WorkspaceModel()
        a = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("b"), disk, token_of(a))
        b = workspace.load(KEY, disk)
        disk = workspace.save(KEY, content("a"), disk, token_of(b))
        # B is the last successful writer; its old-content token can overwrite A.
        committed = workspace.save(KEY, content("old-b-edited"), disk, token_of(b))
        self.assertEqual(committed, content("old-b-edited"))

    def test_reopen_requires_a_fresh_read_and_rejects_old_process_tokens(self):
        disk = content("a")
        first = WorkspaceModel()
        snapshot = first.load(KEY, disk)
        disk = first.save(KEY, content("b"), disk, token_of(snapshot))
        second = first.load(KEY, disk)
        disk = first.save(KEY, content("c"), disk, token_of(second))
        old_process_token = token_of(second)
        reopened = WorkspaceModel()
        fresh = reopened.load(KEY, disk)
        with self.assertRaises(RevisionError):
            reopened.save(KEY, content("stale"), disk, old_process_token)
        self.assertEqual(disk, content("c"))
        disk = reopened.save(KEY, content("d"), disk, token_of(fresh))
        disk = content("external")
        with self.assertRaises(ConflictError):
            reopened.save(KEY, content("stale"), disk, token_of(fresh))
        self.assertEqual(disk, content("external"))
        recovered = reopened.load(KEY, disk)
        self.assertEqual(reopened.save(KEY, content("e"), disk, token_of(recovered)), content("e"))

    def test_untokened_save_cannot_replace_existing_content(self):
        workspace = WorkspaceModel()
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("new"), content("existing"))
        self.assertEqual(workspace.save(KEY, content("new"), MISSING), content("new"))

    def test_malformed_tokens_and_foreign_keys_are_rejected(self):
        workspace = WorkspaceModel()
        workspace.load(KEY, content("a"))
        for token in (
            {},
            {"key": KEY, "base": content("a")},
            {"key": KEY, "base": content("a"), "reader": 0},
            {"key": KEY, "base": content("a"), "reader": 2},
            {"key": KEY, "base": "short", "reader": 1},
            {"key": KEY, "base": content("a"), "reader": True},
        ):
            with self.assertRaises(RevisionError):
                validate_token(token, workspace.issued)
        self.assertEqual(workspace.save(KEY, content("b"), MISSING,
                                       {"key": "other", "base": content("a"), "reader": 1}),
                         content("b"))
        with self.assertRaises(ConflictError):
            workspace.save(KEY, content("c"), content("b"),
                           {"key": "other", "base": content("a"), "reader": 1})

    def test_accepts_missing_document_only_after_portrait_restore(self):
        writer = {"owner": None, "base": "", "expected": MISSING, "issued_at_save": 3}
        self.assertTrue(accepts(writer, 0, MISSING, MISSING))
        self.assertFalse(accepts(writer, 0, MISSING, content("a")))
        self.assertFalse(accepts({**writer, "owner": 2}, 0, MISSING, MISSING))
        self.assertTrue(accepts(None, 0, MISSING, MISSING))


if __name__ == "__main__":
    unittest.main()
