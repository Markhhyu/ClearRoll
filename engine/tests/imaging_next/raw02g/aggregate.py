"""Validate sanitized RAW-02G summaries and write native-domain CSV tables."""
import argparse
import csv
import importlib.util
import json
import math
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent


def module(name):
    spec = importlib.util.spec_from_file_location("raw02g_aggregate_" + name,
                                                HERE / (name + ".py"))
    out = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(out)
    return out


CONFIG = module("effective")
RESPONSE = module("response")
METRICS = ("pixels", "black", "clip", "p05", "p50", "p95", "iqr", "rg", "bg")
SAMPLES = ("uniform_0", "uniform_m2", "uniform_p2", "chart", "S01", "S09", "S07")
GROUPS = {"S01": "G001", "S09": "G009", "S07": "G002"}
MODE_FIELDS = ("sample", "set", "group", "mode", "width", "height", *METRICS,
               *("effective." + s for s in CONFIG.FIELDS))
STAGE_FIELDS = ("sample", "set", "group", "mode", "stage", "domain",
                "median_r", "median_g", "median_b", "median_y")
PATCH_FIELDS = (*STAGE_FIELDS[:6], "patch", "samples", *STAGE_FIELDS[6:])


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def finite(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("nonfinite or nonnumeric value")
    return value


def integer(value, positive=False):
    finite(value)
    if int(value) != value or value < (1 if positive else 0):
        raise ValueError("invalid count")
    return int(value)


def finite_tree(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("nonfinite JSON")
    if isinstance(value, dict):
        for v in value.values():
            finite_tree(v)
    elif isinstance(value, list):
        for v in value:
            finite_tree(v)


def read(path):
    with Path(path).open(encoding="utf8") as fp:
        result = json.load(fp, object_pairs_hook=unique_object,
                           parse_constant=lambda s: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
    finite_tree(result)
    return result


def identity(sample, mode):
    if sample not in SAMPLES or not isinstance(mode, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", mode):
        raise ValueError("sample or mode")
    return dict(sample=sample, set="seen_exploratory" if sample in GROUPS else "synthetic",
                group=GROUPS.get(sample), mode=mode)


def metric_row(sample, mode, item):
    row = identity(sample, mode)
    w, h = integer(item["width"], True), integer(item["height"], True)
    row.update(width=w, height=h)
    metrics = item["metrics"]
    values = {k: finite(metrics[k]) for k in METRICS}
    for k in ("pixels", "black", "clip"):
        values[k] = integer(values[k], positive=k == "pixels")
    if (values["pixels"] != w * h or values["black"] + values["clip"] > w * h
            or not 0 <= values["p05"] <= values["p50"] <= values["p95"] <= 1
            or not 0 <= values["iqr"] <= values["p95"] - values["p05"] + 1e-10
            or max(abs(values["rg"]), abs(values["bg"])) > 1):
        raise ValueError("metric range or pixel count")
    row.update(values)
    effective = item.get("effective")
    if effective is not None and not isinstance(effective, dict):
        raise ValueError("effective config")
    if effective is not None and effective.get("schema") != 1:
        raise ValueError("effective schema")
    for i, field in enumerate(CONFIG.FIELDS):
        v = None if effective is None else effective.get(field)
        if v is not None:
            if i in CONFIG.BOOL_FIELDS:
                if not isinstance(v, (bool, int, float)) or v not in (0, 1):
                    raise ValueError("effective flag")
                v = int(v)
            else:
                finite(v)
        row["effective." + field] = v
    return row


def stage_row(sample, mode, stage, medians, y=None):
    row = identity(sample, mode)
    if stage not in RESPONSE.DOMAINS or not isinstance(medians, list) or len(medians) != 3:
        raise ValueError("stage or median RGB")
    domain = RESPONSE.DOMAINS[stage]
    rgb = list(map(finite, medians))
    if y is not None:
        finite(y)
        if domain not in RESPONSE.WEIGHTS:
            raise ValueError("luminance in non-RGB domain")
    row.update(stage=stage, domain=domain, median_r=rgb[0], median_g=rgb[1],
               median_b=rgb[2], median_y=y)
    return row


def tables(records, selected_stages=None):
    modes, stages, patches = [], [], []
    seen_samples, seen_stages = set(), set()
    if selected_stages is not None and (not selected_stages or any(s not in RESPONSE.DOMAINS for s in selected_stages)):
        raise ValueError("stage selection")
    for record in records:
        finite_tree(record)
        sample = record["sample"]
        if sample in seen_samples:
            raise ValueError("duplicate sample")
        seen_samples.add(sample)
        variants = record["modes"]
        if not isinstance(variants, dict) or not variants:
            raise ValueError("empty modes")
        for mode, item in variants.items():
            mrow = metric_row(sample, mode, item)
            modes.append(mrow)
            response = item.get("patch_response")
            if response is None:
                continue
            if (sample in GROUPS or response.get("schema") != 1 or response.get("fixture") != sample
                    or (response.get("width"), response.get("height")) != (mrow["width"], mrow["height"])):
                raise ValueError("patch response identity")
            for stage, data in response["stages"].items():
                if stage not in RESPONSE.DOMAINS or data["domain"] != RESPONSE.DOMAINS[stage]:
                    raise ValueError("patch domain")
                for patch, stats in data["patches"].items():
                    if not isinstance(patch, str) or not re.fullmatch(r"[A-Za-z0-9_+-]{1,40}", patch):
                        raise ValueError("patch name")
                    y = stats.get("y")
                    y = None if y is None else y["p50"]
                    row = stage_row(sample, mode, stage, stats["p50"], y)
                    row.update(patch=patch, samples=integer(stats["samples"], True))
                    if selected_stages is None or stage in selected_stages:
                        patches.append(row)
        raw_stages = record.get("stages", [])
        if not isinstance(raw_stages, list):
            raise ValueError("stage rows")
        for item in raw_stages:
            mode, stage = item["mode"], item["stage"]
            if item["sample"] != sample or mode not in variants:
                raise ValueError("stage binding")
            key = sample, mode, stage
            if key in seen_stages:
                raise ValueError("duplicate stage")
            seen_stages.add(key)
            row = stage_row(sample, mode, stage, item["median_rgb"], item.get("median_y"))
            if selected_stages is None or stage in selected_stages:
                stages.append(row)
    if not modes:
        raise ValueError("empty inputs")
    return {"modes": sorted(modes, key=lambda r: (r["sample"], r["mode"])),
            "stages": sorted(stages, key=lambda r: (r["sample"], r["mode"], r["stage"])),
            "patches": sorted(patches, key=lambda r: (r["sample"], r["mode"], r["stage"], r["patch"]))}


def write(directory, data):
    directory = Path(directory)
    if directory.exists():
        raise ValueError("output directory must be new")
    directory.mkdir(parents=True)
    for name, header in (("modes", MODE_FIELDS), ("stages", STAGE_FIELDS), ("patches", PATCH_FIELDS)):
        with (directory / (name + ".csv")).open("x", encoding="utf8", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=header)
            writer.writeheader()
            writer.writerows(data[name])
    seen = sorted({row["sample"] for row in data["modes"] if row["set"] == "seen_exploratory"})
    synth = sorted({row["sample"] for row in data["modes"] if row["set"] == "synthetic"})
    notes = dict(schema=1, rows={k: len(v) for k, v in data.items()},
                 seen_exploratory_frames=seen, seen_exploratory_count=len(seen),
                 synthetic_fixtures=synth, new_independent_samples=0,
                 limitations="Previously seen exploratory frames only. No new independent validation or commercial ranking. Empty fields remain unknown or inapplicable.")
    (directory / "summary.json").write_text(json.dumps(notes, indent=2), encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stages", nargs="+", choices=tuple(RESPONSE.DOMAINS))
    args = parser.parse_args()
    data = tables([read(p) for p in args.inputs], set(args.stages) if args.stages else None)
    write(args.out, data)
    print(json.dumps({k: len(v) for k, v in data.items()}))


if __name__ == "__main__":
    main()
