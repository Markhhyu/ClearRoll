"""Pure-memory declaration oracle for the RAW-02-D sidecar revision contract.

This mirrors the acceptance rules implemented in
desktop/src-tauri/src/workspace.rs (the only production file changed by
CR-RAW02-D). It is deliberately independent of Rust, files, clocks, environment
and subprocesses; it only checks synthetic content identifiers so reviewers can
reason about A-B-A, stale snapshots, external edits and reopen transitions
without touching real user data.
"""

MISSING = "missing"
MAX_READER = (1 << 53) - 1


class RevisionError(ValueError):
    """The token itself is malformed or from another process generation."""


class ConflictError(RuntimeError):
    """The snapshot cannot replace the current disk content."""


def _hex64(value):
    return isinstance(value, str) and len(value) == 64 and all(
        character in "0123456789abcdef" for character in value.lower()
    )


def validate_token(token, issued):
    """Return (reader, base) for a token accepted by the current process."""
    if not isinstance(token, dict):
        raise RevisionError("Invalid sidecar revision")
    reader = token.get("reader")
    base = token.get("base")
    if type(reader) is not int or reader <= 0 or reader > issued:
        raise RevisionError("Invalid sidecar revision")
    if not _hex64(base):
        raise RevisionError("Invalid sidecar revision")
    return reader, base


def accepts(writer, reader, base, disk):
    """Mirror Versions::accepts for one sidecar key."""
    if writer is not None:
        if writer["owner"] == reader:
            return writer["base"] == base and writer["expected"] == disk
        if reader <= writer["issued_at_save"]:
            return (reader == 0 and writer["owner"] is None
                    and disk == MISSING and base == disk)
    return base == disk


class WorkspaceModel:
    """Synthetic process-local workspace revision state."""

    def __init__(self):
        self.issued = 0
        self.writers = {}

    def load(self, key, content):
        """Return a snapshot with an opaque reader token, or None when absent."""
        if content is None:
            return None
        if self.issued >= MAX_READER:
            raise RevisionError("Sidecar read id exhausted")
        self.issued += 1
        return {"content": content, "token": {"key": key, "base": content, "reader": self.issued}}

    def save(self, key, draft, disk, token=None):
        """Apply a draft or raise ConflictError/RevisionError; never mutate disk."""
        if token is None:
            reader, base = 0, MISSING
        else:
            reader, base = validate_token(token, self.issued)
            if token.get("key") != key:
                if disk == MISSING:
                    reader, base = 0, MISSING
                else:
                    raise ConflictError("EXTERNAL_EDIT_CONFLICT")
        if not accepts(self.writers.get(key), reader, base, disk):
            raise ConflictError("EXTERNAL_EDIT_CONFLICT")
        self.writers[key] = {
            "owner": reader,
            "base": base,
            "expected": draft,
            "issued_at_save": self.issued,
        }
        return draft
