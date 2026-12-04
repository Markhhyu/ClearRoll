#!/usr/bin/env python3
"""Print the release notes for one version of this repository.

RELEASES.md is the single source of truth for what changed in each release.
The GitHub release title is "ClearRoll X.Y.Z"; the tag stays vX.Y.Z. The page
body is the short bilingual block, Chinese first:

    ### 中文
    - ...

    ### English
    - ...

Three to six bullets a user would notice. Technical detail stays in History
after that block, or in the pull request; this script does not print it.
Entries that predate the block have neither heading, and the whole History
entry is still printed, with heading levels lowered by one so the page is not
nested under "## History".

Usage:
    python scripts/release_notes.py 3.0.0 > notes.md
    gh release create v3.0.0 --title "ClearRoll 3.0.0" --notes-file notes.md
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

RELEASES = Path(__file__).resolve().parent.parent / "RELEASES.md"


def notes_for(version: str) -> str:
    wanted = version if version.startswith("v") else f"v{version}"
    text = RELEASES.read_text(encoding="utf-8")
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.startswith("## History"))
    except StopIteration:
        raise SystemExit("RELEASES.md has no '## History' section")

    heading = f"### {wanted} — "
    body: list[str] = []
    inside = False
    for line in lines[start + 1 :]:
        if line.startswith("### v"):
            if inside:
                break
            inside = line.startswith(heading)
            continue
        if inside:
            body.append(line)

    if not body:
        raise SystemExit(f"RELEASES.md has no entry for {wanted}")

    # The release page is a top-level document, so its sections render one
    # level higher than the same sections inside the changelog.
    out = "\n".join(body).strip("\n")
    out = out.replace('<h4 id="', '<h3 id="').replace("</h4>", "</h3>")
    out = re.sub(r"^#### ", "### ", out, flags=re.M)
    out = release_page(out)
    return out + "\n"


def release_page(text: str) -> str:
    """Keep the bilingual user-facing block when the entry has one.

    History may continue with technical notes after ``### English``. Those
    stay in RELEASES.md and off the GitHub release page. An entry with only
    one of the two headings is a mistake. Entries written before this shape
    have neither heading and are returned unchanged.
    """
    chinese = "### 中文"
    english = "### English"
    start = _heading_at(text, chinese)
    if start is None:
        if _heading_at(text, english) is not None:
            raise SystemExit("release notes have ### English but no ### 中文 before it")
        return text
    english_at = _heading_at(text, english, start)
    if english_at is None:
        raise SystemExit("release notes have ### 中文 but no ### English after it")
    # Drop the next heading after the English bullets. Bullets are not headings.
    end = len(text)
    for match in re.finditer(r"(?m)^#{1,6} ", text[english_at + len(english):]):
        end = english_at + len(english) + match.start()
        break
    return text[start:end].strip("\n")


def _heading_at(text: str, heading: str, start: int = 0) -> int | None:
    marker = re.search(rf"(?m)^{re.escape(heading)}[ \t]*$", text[start:])
    if marker is None:
        return None
    return start + marker.start()


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        print("usage: release_notes.py <version>", file=sys.stderr)
        return 2
    # Write bytes: the notes are UTF-8 and a redirect on Windows would otherwise
    # encode them with the console code page and mangle every Chinese character.
    sys.stdout.buffer.write(notes_for(argv[1]).encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
