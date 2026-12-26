"""RAW-02F: explicit evidence requirements above the unchanged strict TIFF ledger."""
from dataclasses import dataclass, fields
from math import isfinite

from reference import APPS, BATCHES, IDS, Reject, compare_field, complete, decode, local, observe_default, stems_for


@dataclass(frozen=True)
class Evidence:
    same_capture: bool = False
    settings_recorded: bool = False
    white_balance_matched: bool = False
    neutral_curve_confirmed: bool = False
    corrections_matched: bool = False
    exposure_locked: bool = False
    exposure_offset_ev: float | None = None

    def ready(self):
        ev = self.exposure_offset_ev
        return (type(ev) in (float, int) and isfinite(ev) and ev == 0
                and all(getattr(self, f.name) is True for f in fields(self) if f.name != 'exposure_offset_ev'))


def read_slot(root, app, batch, key):
    """Accept only exact leaf names, even on case-insensitive filesystems."""
    stems = stems_for(app, batch, key)
    names = {stem + ext for stem in stems for ext in ('.tif', '.tiff')}
    folder = local(root / app / batch)
    try:
        hits = [p for p in folder.iterdir() if p.name.lower() in {n.lower() for n in names}]
    except FileNotFoundError:
        hits = []
    if len(hits) != 1:
        raise Reject('duplicate' if hits else 'missing')
    if hits[0].name not in names:
        raise Reject('noncanonical')
    return complete(local(hits[0]))


def assess(data, standard, app, batch, key, reference, evidence=Evidence()):
    """Return native pixels to local caller only. No ranking, registration warp or difference map."""
    if app not in APPS or key not in IDS or batch not in BATCHES:
        raise Reject("slot")
    if type(evidence) is not Evidence:
        raise Reject("evidence")
    try:
        image, info = decode(data, standard)
        strict = 'DEFERRED_EXTERNAL'
    except Reject:
        if batch != 'Default':
            raise
        image, info = observe_default(data, standard, app, reference.shape)
        strict = 'REJECTED_INTAKE'
    field = "different_size"
    if image.shape == reference.shape:
        field = "observation_only"
        if strict == 'DEFERRED_EXTERNAL':
            field = compare_field(reference, image, info['icc'])['field']
    ready = (batch == "Neutral" and strict == "DEFERRED_EXTERNAL" and field == "screened"
             and not info["scale_warning"] and evidence.ready())
    return image, dict(strict=strict, batch=batch, observation="DEFERRED_EXTERNAL",
                       icc=info["icc"], field=field, manual_review_ready=ready,
                       thumbnail=info.get("extra_pages_thumbnail_only", False),
                       orientation_assumed=info.get("orientation_tag_omitted_assumed_1", False),
                       scale_warning=info["scale_warning"], pixel_comparison=False)
