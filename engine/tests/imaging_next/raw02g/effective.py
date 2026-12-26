"""Add effective pipeline configuration to an existing off-tree RAW-02E probe."""
import argparse
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
REL = Path("engine/src/pipeline/pipeline.cpp")
ANCHOR = '    const unsigned active[] = {unsigned(scene_latitude_wanted()), unsigned(scene_curve_wanted()), unsigned(minilab_active_ && !dodge_burn_active_)};'
FIELDS = ("schema", "camera.auto_exposure", "camera.exposure_compensation_ev",
          "camera.exposure_baseline_ev", "enlarger.print_exposure_compensation",
          "enlarger.normalize_print_exposure", "enlarger.print_exposure",
          "minilab_active", "dodge_burn_active", "minilab_executed",
          "digital_intermediate_active", "io.scan_film", "meter_center_weighted")
BOOL_FIELDS = (1, 4, 5, 7, 8, 9, 10, 11, 12)
EXTRA = """
    // RAW02G_EFFECTIVE_V1: actual Pipeline params, not request defaults.
    if (raw02e::full(cur)) {
        const double raw02g_effective[] = {
            1.0,
            double(params_.camera.auto_exposure),
            params_.camera.exposure_compensation_ev,
            params_.camera.exposure_baseline_ev,
            double(params_.enlarger.print_exposure_compensation),
            double(params_.enlarger.normalize_print_exposure),
            params_.enlarger.print_exposure,
            double(minilab_active_),
            double(dodge_burn_active_),
            double(minilab_active_ && !dodge_burn_active_),
            double(di_active_),
            double(params_.io.scan_film),
            double(params_.camera.auto_exposure_method == "center_weighted")
        };
        if (!raw02e::record("effective_config", raw02g_effective, 13, error)) return false;
    }
"""


def modify(text):
    if "RAW02G_EFFECTIVE_V1" in text or "raw02g_effective" in text:
        raise ValueError("duplicate RAW02G instrumentation")
    if '#include "trace_default.hpp"' not in text or text.count(ANCHOR) != 1:
        raise ValueError("requires exact RAW02E instrumented pipeline")
    return text.replace(ANCHOR, ANCHOR + EXTRA)


def apply(root):
    spec = importlib.util.spec_from_file_location(
        "raw02g_instrument_safety", HERE.parent / "raw03c/raw03c_instrument.py")
    safety = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(safety)
    root = Path(root).absolute()
    safety._reject_reparse_ancestors(root)
    safety._reject_git_worktree(root)
    source = root / REL
    safety._reject_reparse_ancestors(source)
    if (source.is_symlink() or not source.is_file() or source.stat().st_nlink != 1):
        raise ValueError("unsafe source")
    old = source.read_text(encoding="utf8")
    new = modify(old)
    source.write_text(new, encoding="utf8", newline="\n")


def read_effective(path):
    import numpy as np
    path = Path(path)
    if path.stat().st_size != 8 * len(FIELDS):
        raise ValueError("effective config length")
    a = np.fromfile(path, dtype="<f8")
    if not np.isfinite(a).all() or a[0] != 1:
        raise ValueError("effective config schema or values")
    if any(a[i] not in (0, 1) for i in BOOL_FIELDS) or a[6] <= 0:
        raise ValueError("effective config flag or exposure")
    if a[9] != float(bool(a[7]) and not bool(a[8])):
        raise ValueError("effective minilab consistency")
    return {name: (bool(a[i]) if i in BOOL_FIELDS else float(a[i]))
            for i, name in enumerate(FIELDS)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("probe", type=Path)
    apply(parser.parse_args().probe)
    print("added effective pipeline config to off-tree probe")
