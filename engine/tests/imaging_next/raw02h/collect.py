"""Single gated, synthetic-only RAW-02H Windows batch. See RAW02H.md."""
import argparse
import json
import os
from pathlib import Path
import sys

import numpy as np
import tifffile

from raw02h_capture import sibling

CASES = (("r", "chart", 0.), ("k", "chart", .5), ("l", "chart", -.5),
         ("u", "uniform_0", 0.))
PARAMS = dict(product_defaults=True, film_stock="kodak_portra_400",
              print_stock="kodak_portra_endura", film_format_mm=35, grain_seed=211,
              auto_exposure=False, grain_active=False, halation_active=False,
              glare_active=False, digital_intermediate=False, scanner_unsharp_amount=0,
              print_grain_amount=0, print_exposure=1, scan_film=False)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def exact_pair(pair):
    names = {"view_1.u16", "view_3.u16", "view.u16", "proof_2.bin", "export_4.tif", "export_5.tif"}
    return (pair["exact"] and pair["files_compared"] == len(names) and
            set(pair["surfaces"]) == names and
            all(s["exact"] and s["pixels"] == 768*512 and s["differing_channels"] == 0
                for s in pair["surfaces"].values()))


def check_fixture(path, key):
    gen = sibling("h_fixture", "raw02g/fixture.py")
    require(key in ("chart", "uniform_0") and path.name == key + ".tif", "fixture name")
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        require(len(tif.pages) == 1 and page.shape == (512, 768, 3) and
                page.dtype == np.uint16 and page.tags[34675].value == gen.ICC.read_bytes()
                and page.tags[274].value == 1 and page.photometric == 2, "fixture format")
        require(np.array_equal(page.asarray(), gen.render(gen.description(key))), "fixture data")


def audit(driver, record, work, trace):
    require(record["status"] == "ok" and record["watch"]["ok"] and record["host_exit"] == 0
            and record["vulkan_dispatch_sync"] and record["pixel_consistency"]["ok"]
            and record["first_request_full"], "host or quality gate")
    require(len(record["surface_checks"]) == 5 and
            all((s["width"], s["height"]) == (768, 512) for s in record["surface_checks"]),
            "unexpected dimensions")
    exports = [v for v in record["calls"] if v["method"] == "export_frame"]
    require(len(exports) == 2 and all(v["tiff_ok"] and v["icc_bytes"] for v in exports)
            and len({(v["rgb_sha256"], v["icc_sha256"]) for v in exports}) == 1, "repeat export")
    if not trace:
        return {}
    heaps = driver.parse_heap_log(work / "heaps")
    events = [json.loads(v) for v in (work / "events").read_text().splitlines()]
    end = [e for e in events if e.get("event") == "end"]
    mr = record["memory_report"]
    require(0 < heaps["device_peak_mib"] <= 1536 and 0 <= heaps["nonlocal_peak_mib"] <= 7168
            and end and all(e["success"] for e in end) and not any(e.get("audit_faults") for e in events)
            and mr["audit_faults"] == mr["pending_bytes"] == 0, "heap audit")
    return heaps


def main(root, fixtures, out):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "raw03d"))
    import raw03d_run as driver

    active = Path.home() / ".agents/orca-experiments/active.json"
    _, _, _, owns, guard = driver._monitor_modules()
    require(owns(active) and not out.exists(), "fresh measure child required")
    out.mkdir()
    driver.preflight(out, {"min_free_gib": 6.0})
    job = guard.attach_private_job()
    hosts = {}
    for role in ("X", "H"):
        engine = root / ("build" + role) / "engine"
        hosts[role] = dict(name=role, exe=str(engine / "host/clearroll-host.exe"),
                           resources=str(engine / "resources"), binding=str(root / f"bind{role}.json"))
    before = {r: driver.verify_binding(cfg) for r, cfg in hosts.items()}
    xres, hres = (Path(hosts[key]["resources"]) for key in ("X", "H"))
    for file in xres.rglob("*"):
        if file.is_file():
            require(driver.sha256_file(file) == driver.sha256_file(hres / file.relative_to(xres)),
                    "control resource or production SPIR-V drift")
    rows = {}
    pairs = []
    for mode, fixture, ev in CASES:
        path = fixtures / (fixture + ".tif")
        check_fixture(path, fixture)
        for arm in ("X", "U", "H"):
            role = "X" if arm == "X" else "H"
            label = mode + arm
            work = out / label
            env = {key: str(work / key) for key in
                   ("USERPROFILE", "HOME", "WEBVIEW2_USER_DATA_FOLDER")}
            if role == "H":
                env.update(RAW01D_HEAPS=str(work / "heaps"), RAW01D_STAGES=str(work / "events"),
                           SPEKTRAFILM_MEMORY_ESTIMATE="1")
            if arm == "H":
                env["RAW02E_OUT"] = str(work)
            run = dict(label=label, host=role, dng=str(path), no_film=False, stage=False,
                       process_version=2, sequence=["view", "proof", "view", "export", "export"],
                       open_params=dict(PARAMS, exposure_compensation_ev=ev), extra_env=env)
            require(owns(active) and guard.clear_of_known_jobs(), "exclusive")
            record = driver.run_one(run, hosts, out, os.environ["ORCA_EXPERIMENT_ACTIVE"], 60,
                                    exclusive=True, clear=True, job_handle=job, batch_idle=not rows)
            heaps = audit(driver, record, work, role == "H")
            if arm == "H":
                from raw02h_evidence import load
                load(work, hres, mode, ev)
            rows[label] = dict(watch=record["watch"], heaps=heaps)
            if arm != "X":
                pair = dict(control=mode + "X", probe=label, kind="trace" if arm == "H" else "off")
                result = driver.compare_plan_pairs({"exact_pairs": [pair]}, out)
                require(result["ok"] and exact_pair(result["pairs"][0]), "surfaces")
                require(driver.parse_tiff_rgb(work / "export_4.tif")["icc"] ==
                        driver.parse_tiff_rgb(out / (mode + "X") / "export_4.tif")["icc"],
                        "ICC drift")
                pairs.append(result["pairs"][0])
    require(before == {r: driver.verify_binding(cfg) for r, cfg in hosts.items()}, "binding drift")
    (out / "completed.json").write_text(json.dumps(dict(rows=rows, pairs=pairs,
                                                        bindings=before)), encoding="utf8")
    print("RAW02H", len(rows), "processes,", len(pairs), "pairs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "fixtures", "out"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    main(args.root.resolve(), args.fixtures.resolve(), args.out.resolve())
