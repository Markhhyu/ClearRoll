#!/usr/bin/env python3
"""Generate the native export test's Bayer DNG using the host smoke fixture."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine" / "tests"))
from host_smoke import write_dng_without_preview  # noqa: E402


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    write_dng_without_preview(parser.parse_args().output)
