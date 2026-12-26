"""Count possible exposure pairs. Never selects a file or certifies a bracket."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from itertools import combinations
from math import comb

FIELDS = ("camera", "lens", "focal_mm", "f_number", "iso", "orientation")
BINS = ("equal", "under_third", "third_to_one", "at_least_one")
REASONS = ("incomplete", "clock_basis", "over_30s", *FIELDS, "comparable")
FLAGS = ("coarse_boundary", "order_unknown", "backwards", "tied", "forward")


@dataclass(frozen=True)
class Capture:
    # Local inventory keys, never emitted. Sequence is optional, never derived from time.
    key: int
    sequence: int | None
    stamp: datetime | None
    quantum: timedelta
    camera: str
    lens: str
    focal_mm: Fraction | None
    f_number: Fraction | None
    iso: int | None
    orientation: int | None
    seconds: Fraction | None

    def complete(self):
        if not all(type(s) is str and s.strip() and s.strip().casefold() not in
                   ("unknown", "n/a", "none", "-", "0") for s in (self.camera, self.lens)):
            return False
        return (isinstance(self.stamp, datetime) and
                isinstance(self.quantum, timedelta) and timedelta(0) < self.quantum <= timedelta(seconds=1)
                and type(self.orientation) is int and self.orientation in (1, 3, 6, 8)
                and type(self.iso) is int and self.iso > 0
                and all(type(q) is Fraction and q > 0 for q in (self.focal_mm, self.f_number, self.seconds)))


def orientation_code(raw, enum_type=None):
    """Unwrap only the reader's exact EXIF orientation class. Reject coercions."""
    if enum_type is not None and type(raw) is enum_type:
        raw = raw.value
    return raw if type(raw) is int and raw in (1, 3, 6, 8) else None


def bucket(a, b):
    if any(type(v) is not Fraction or v <= 0 for v in (a, b)):
        raise ValueError("physical shutter times required")
    ratio = max(a, b) / min(a, b)
    if ratio >= 2:
        return "at_least_one"
    if ratio ** 3 >= 2:
        return "third_to_one"
    return "equal" if ratio == 1 else "under_third"


def classify(a, b):
    """First exclusion wins. Same-zone local timestamps support screening only."""
    if not a.complete() or not b.complete():
        return "incomplete"
    if a.stamp.utcoffset() != b.stamp.utcoffset():
        return "clock_basis"
    if abs(a.stamp - b.stamp) > timedelta(seconds=30):
        return "over_30s"
    for field in FIELDS:
        if getattr(a, field) != getattr(b, field):
            return field
    return "comparable"


def order(a, b):
    if abs(a.stamp - b.stamp) + max(a.quantum, b.quantum) > timedelta(seconds=30):
        return "coarse_boundary"
    if a.stamp == b.stamp:
        return "tied"
    if abs(a.stamp - b.stamp) < max(a.quantum, b.quantum):
        return "order_unknown"
    if a.sequence is None or b.sequence is None or a.sequence == b.sequence:
        return "order_unknown"
    if (a.sequence < b.sequence) != (a.stamp < b.stamp):
        return "backwards"
    return "forward"


def totals(bins):
    return {"any_difference": sum(bins[k] for k in BINS[1:]),
            "one_third_or_more": sum(bins[k] for k in BINS[2:]),
            "one_stop_or_more": bins[BINS[-1]]}


def screen(captures):
    rows = list(captures)
    if (len(rows) < 2 or any(type(a) is not Capture or type(a.key) is not int or
                             (a.sequence is not None and type(a.sequence) is not int) for a in rows)
            or len({a.key for a in rows}) != len(rows)):
        raise ValueError("unique inventory required")
    reasons = Counter(dict.fromkeys(REASONS, 0))
    table = {flag: dict.fromkeys(BINS, 0) for flag in FLAGS}
    for a, b in combinations(rows, 2):
        reason = classify(a, b)
        reasons[reason] += 1
        if reason == "comparable":
            table[order(a, b)][bucket(a.seconds, b.seconds)] += 1
    bins = {k: sum(v[k] for v in table.values()) for k in BINS}
    if sum(bins.values()) != reasons["comparable"] or reasons.total() != comb(len(rows), 2):
        raise ArithmeticError("pair inventory did not close")
    return dict(files=len(rows), pairs=reasons.total(), incomplete_files=sum(not a.complete() for a in rows),
                first_exclusion=dict(reasons), by_order=table, shutter_bins=bins,
                possible=totals(bins), with_order=totals(table["forward"]),
                establishes_unclipped_reference=False, establishes_independence=False)
