"""Exercise the public changelog format without contacting GitHub."""

from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import release_notes


class ReleaseNotesTests(unittest.TestCase):
    def test_nested_headings_survive_but_internal_notes_do_not(self):
        source = """## History

### v1.0.0 — Example

### 中文

摘要

#### 新增功能

##### &emsp;选片和修图

- 选片

### English

Summary

#### New features

##### &emsp;Photo selection

- Pick

#### Bug fixes

##### &emsp;Export

- Last fix

### Technical notes

Private details
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "RELEASES.md"
            path.write_text(source, encoding="utf-8")
            with patch.object(release_notes, "RELEASES", path):
                output = release_notes.notes_for("1.0.0")
        self.assertEqual(output, source[source.index("### 中文"):source.index("### Technical")].strip() + "\n")

    def test_released_versions_keep_both_languages_and_all_prs(self):
        for version, count in [("4.0.0", 215), ("4.0.1", 10)]:
            with self.subTest(version=version):
                chinese, english = release_notes.notes_for(version).split("### English")
                groups = []
                for section in (chinese, english):
                    self.assertEqual(len(re.findall(r"^#### ", section, re.M)), 4)
                    for title in re.findall(r"^##### (.*)$", section, re.M):
                        self.assertRegex(title, r"^&emsp;(?!&emsp;)\S")
                    ordered = []
                    for category in re.split(r"^#### .+$", section, flags=re.M)[1:]:
                        intro, *areas = re.split(r"^##### .+$", category, flags=re.M)
                        self.assertNotIn("- ", intro)
                        self.assertTrue(areas)
                        topics = []
                        for area in areas:
                            entries = []
                            for item in area.splitlines():
                                if item.startswith("- "):
                                    links = re.findall(r"/pull/(\d+)\)", item)
                                    self.assertTrue(links and item.endswith("))"), item)
                                    entries.append(links)
                            self.assertTrue(entries)
                            topics.append(entries)
                        ordered.append(topics)
                    groups.append(ordered)
                    self.assertEqual(len(set(re.findall(r"/pull/(\d+)", section))), count)
                self.assertEqual(*groups)
