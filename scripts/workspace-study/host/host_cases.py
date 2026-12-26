"""M-Q3: one session protocol for capture, fixture tests and offline replay."""

import hashlib
import json
import math
import struct
import sys
import zlib
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path.cwd() / "engine/tests/imaging_next/baseline"))
from composition import tiff16

W, H = 128, 96
STAGES = ("initial", "repeat", "manual", "zero", "restored", "rebuild", "other", "return")
EXPORTS = ("repeat", "manual", "zero", "restored", "rebuild", "return")
ORDER = tuple(a + scene for a in ("M", "R") for scene in ("C0", "P", "W", "C1"))
ORIGINAL, MANUAL, ZERO, OTHER = (0.40, -0.30), (0.25, -0.15), (0.0, 0.0), (0.65, -0.35)
PARAMS = {
    "film_stock": "kodak_vision3_50d",
    "print_stock": "kodak_2383",
    "scan_film": False,
    "auto_exposure": True,
    "auto_exposure_method": "balanced",
    "grain_seed": 12403,
    "grain_active": False,
    "glare_active": False,
    "print_grain_amount": 0,
    "halation_active": False,
    "contrast_mask_active": False,
    "scanner_unsharp_amount": 0,
    "scanner_lens_blur": 0,
    "overscan_active": False,
    "date_imprint_active": False,
    "preview_long_edge": 1600,
    "filter_shift_scale": 40,
}
TOL = 0.000001


def check(value, why):
    if not value:
        raise ValueError(why)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode("ascii")


def same(a, b, label):
    check(encoded(a) == encoded(b), label)


def number(x):
    return type(x) in (float, int) and math.isfinite(x)


def make_png(variant):
    check(variant in ("A", "B"), "image")
    y, x = np.indices((H, W))
    luma = 1800 + (x * 285 + y * 175)
    patch = ((x // 8) ^ (y // 6)) % 2
    rgb = np.stack([luma + 9800 * patch, luma + 2100 * (1 - patch), luma + 4600 * (1 - patch)], axis=-1)
    rgb[6:30, 13:38] = [59500, 50100, 48200]
    if variant == "B":
        rgb = np.flip(rgb, axis=1)[..., [2, 0, 1]] // 2
    check(rgb.min() > 0 and rgb.max() < 65535, "fixture range")
    payload = b"".join(b"\0" + row.tobytes() for row in rgb.astype(">u2"))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    ihdr = struct.pack(">IIBBBBB", W, H, 16, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(payload, 0))
        + chunk(b"IEND", b"")
    )


def shifts(pair):
    return dict(zip(("y_filter_shift", "m_filter_shift"), pair, strict=True))


# Both kFields snapshots, grouped by native type. Floats can serialize as integers.
FIELDS = {
    "B": (
        "antihalation_removed",
        "auto_exposure",
        "contrast_mask_active",
        "date_imprint_active",
        "development_active",
        "diffusion_filter_active",
        "digital_intermediate",
        "digital_intermediate_blue_compensation",
        "dir_couplers_active",
        "extended_dynamic_range",
        "geometry_flip_h",
        "geometry_flip_v",
        "glare_active",
        "grain_active",
        "grain_sublayers_active",
        "halation_active",
        "halation_renormalize",
        "input_cctf_decoding",
        "lens_aberrations_active",
        "output_cctf_encoding",
        "overscan_active",
        "overscan_pair",
        "scan_film",
        "scanner_black_correction",
        "scanner_white_correction",
        "scene_latitude_active",
        "scene_latitude_b_active",
        "striped",
    ),
    "I": (
        "geometry_quarter_turns",
        "grain_seed",
        "overscan_camera_seed",
        "overscan_frame_number",
        "overscan_frame_seed",
        "preview_long_edge",
        "strip_budget_bytes",
        "strip_rows",
        "trix_d76_minutes",
    ),
    "F": (
        "c_filter_neutral",
        "contrast_mask_core",
        "contrast_mask_highlights",
        "contrast_mask_scale",
        "contrast_mask_shadows",
        "date_imprint_ev",
        "date_imprint_inset_x",
        "date_imprint_inset_y",
        "date_imprint_size",
        "density_curve_gamma",
        "development_push_stops",
        "development_temperature_c",
        "diffusion_filter_bloom_intensity",
        "diffusion_filter_bloom_size",
        "diffusion_filter_core_intensity",
        "diffusion_filter_core_size",
        "diffusion_filter_halo_intensity",
        "diffusion_filter_halo_size",
        "diffusion_filter_halo_warmth",
        "diffusion_filter_spatial_scale",
        "diffusion_filter_strength",
        "dir_couplers_amount",
        "enlarger_callier_q",
        "enlarger_lens_blur",
        "exposure_baseline_ev",
        "exposure_compensation_ev",
        "exposure_time_s",
        "film_format_mm",
        "filter_shift_scale",
        "geometry_crop_h",
        "geometry_crop_w",
        "geometry_crop_x",
        "geometry_crop_y",
        "geometry_rotation_deg",
        "glare_amount",
        "grain_amount",
        "halation_amount",
        "halation_boost_ev",
        "halation_headroom_ev",
        "halation_scatter_amount",
        "lens_astigmatism_um",
        "lens_blur_um",
        "lens_coma_um",
        "lens_field_curvature_um",
        "lens_field_exponent",
        "lens_lateral_ca_b",
        "lens_lateral_ca_r",
        "lens_loca_highlight_gate",
        "lens_loca_um",
        "lens_sharp_radius",
        "lens_spherical_amount",
        "lens_spherical_um",
        "m_filter_neutral",
        "m_filter_shift",
        "overscan_f_number",
        "overscan_falloff",
        "overscan_fog",
        "overscan_leaks",
        "preflash_exposure",
        "print_exposure",
        "print_grain_amount",
        "scanner_amount",
        "scanner_lens_blur",
        "scanner_unsharp_amount",
        "scanner_unsharp_sigma",
        "scene_latitude_b_highlight_knee",
        "scene_latitude_b_highlight_room",
        "scene_latitude_b_shadow_knee",
        "scene_latitude_b_shadow_room",
        "scene_latitude_highlight_knee",
        "scene_latitude_highlight_room",
        "scene_latitude_max_lift",
        "scene_latitude_rolloff",
        "scene_latitude_shadow_knee",
        "scene_latitude_shadow_room",
        "scene_latitude_split",
        "y_filter_neutral",
        "y_filter_shift",
    ),
    "S": (
        "auto_exposure_method",
        "bw_silver_tone",
        "camera_filter",
        "camera_ssf_profile",
        "contrast_mask_scheme",
        "date_imprint_corner",
        "date_imprint_data_text",
        "date_imprint_placement",
        "date_imprint_style",
        "date_imprint_text",
        "date_imprint_text_b",
        "diffusion_filter_family",
        "enlarger_dichroics",
        "enlarger_illuminant",
        "film_stock",
        "fuji_fourth_layer",
        "glare_model",
        "grain_model",
        "halation_base_material",
        "input_color_space",
        "lens_loca_sign",
        "output_color_space",
        "overscan_carrier",
        "overscan_edge_text",
        "overscan_format",
        "overscan_gate",
        "overscan_holes",
        "overscan_mode",
        "paper_surface",
        "print_stock",
        "scan_illuminant",
        "scanner_model",
        "scene_curve",
        "scene_latitude_norm",
        "viewing_illuminant",
    ),
}
SRGB = "f869f25625302eef46cd74fe56ec11adbfa7cf20db6f70b8efdddcbeec4323a0"


def check_schema(values):
    valid_keys = {name for keys in FIELDS.values() for name in keys}
    check(type(values) is dict and len(valid_keys) == 150 and set(values) == valid_keys, "parameter schema")
    types = {
        "F": number,
        "S": lambda x: type(x) is str,
        "I": lambda x: type(x) is int,
        "B": lambda x: type(x) is bool,
    }
    for k, fields in FIELDS.items():
        for key in fields:
            check(types[k](values[key]), "parameter type " + key)


def applied_range(group):
    check(len(group) > 0 and len({test.role[0] for test in group}) == 1, "meter cohort")
    a, b = [], []
    for test in group:
        a.extend(value for key, value in test.ev.items() if key != "view-other")
        b.append(test.ev["view-other"])
        if test.meter is not None:
            a.extend([test.meter[0], test.meter[5]])  # balanced, exposure_compensation_ev
    span = [max(a) - min(a), max(b) - min(b)]
    check(max(span) <= TOL, "meter range")
    check(max(min(b) - max(a), min(a) - max(b)) >= 0.01, "indistinct meter control")
    return span


def selected(values, expected):
    check_schema(values)
    for k, value in {**PARAMS, **shifts(expected)}.items():
        actual = values[k]
        if number(value):
            check(number(actual) and abs(value - actual) <= TOL, "parameter " + k)
        else:
            same(actual, value, "parameter " + k)


def meter(reply):
    same(sorted(reply), ["exposure_ev_by_method", "solved_params"], "solve reply")
    evs = reply["exposure_ev_by_method"]
    solved = reply["solved_params"]
    same(sorted(evs), ["balanced", "center", "protect_highlights", "protect_shadows"], "meter")
    same(
        sorted(solved),
        ["c_filter_neutral", "exposure_compensation_ev", "m_filter_neutral", "y_filter_neutral"],
        "filter",
    )
    values = [obj[k] for obj in (evs, solved) for k in sorted(obj)]
    check(all(number(n) for n in values), "nonfinite solution")
    check(abs(evs["balanced"] - solved["exposure_compensation_ev"]) <= TOL, "wrong active meter")
    return values


def delta(a, b):
    check(a.dtype == b.dtype == np.uint16 and a.shape == b.shape == (H, W, 3), "image dimensions")
    gap = np.abs(a.astype(np.int32) - b.astype(np.int32))
    return [int(np.any(gap, axis=2).sum()), int(np.count_nonzero(gap)), int(gap.max())]


def exact(a, b, why):
    same(delta(a, b), [0, 0, 0], why)


def detect(a, b, why):
    result = delta(a, b)
    check(result[0] >= math.ceil(W * H * 0.01) and result[-1] >= 2, why)
    return result


def view(reply, data, generation):
    image = reply["image"]
    same(
        [reply["generation"], reply["tier"], reply["process_version"]],
        [generation, "full", 2],
        "view state",
    )
    check(type(reply["print_cached"]) is bool, "cache evidence")
    same(
        [image[k] for k in ("format", "color_space", "width", "height", "row_bytes", "processed")],
        ["rgba16", "sRGB", W, H, W * 8, True],
        "view format",
    )
    same([image[k] for k in ("source_width", "source_height", "geometry")], [W, H, {}], "source grid")
    check(len(data) == W * H * 8, "view size")
    rgba = np.frombuffer(data, dtype="<u2").reshape(H, W, 4)
    check(np.all(rgba[..., 3] == 65535), "alpha")
    return rgba[..., :3].copy()


def scan(reply, raw, generation, path):
    same(reply["path"], path, "wrong export destination")
    same(
        [reply[k] for k in ("generation", "color_space", "width", "height", "bytes")],
        [generation, "sRGB", W, H, len(raw)],
        "file state",
    )
    data, icc = tiff16(raw)
    check(data.dtype == np.uint16 and data.shape == (H, W, 3), "TIFF size")
    same(icc, SRGB, "wrong profile")
    return data, icc


def backend(hello, device, resources):
    check(
        {"open", "close", "solve", "progress", "render_view", "get_params", "set_params", "export_frame"}
        <= set(hello["methods"]),
        "methods",
    )
    same(hello["process_versions"], [1, 2], "process versions")
    engine = hello["backend"]
    same(
        [engine[k] for k in ("available", "device_name", "api", "render_core")],
        [True, device, "vulkan", "native-vulkan"],
        "backend",
    )
    check(engine["math_mode"].startswith("Vulkan probe passed"), "GPU math")
    same(hello["capabilities"]["backend"]["vulkan_api_version"], "1.2", "Vulkan")
    check(Path(hello["resources_dir"]).resolve() == resources, "resources")
    return engine


class Session:
    def __init__(self, role, transport, picture, export, resources, device):
        check(role in ORDER, "role")
        self.role = role
        self.transport = transport
        self.picture = picture
        self.export = export
        self.key = None
        self.serial = 0
        self.generation = 0
        self.meter = None
        self.params = {}
        self.seen = []
        self.views = {}
        self.scans = {}
        self.icc = None
        self.cache = {}
        self.idle = set()
        self.ev = {}
        self.neutral_difference = None
        self.checks = 0
        self.gpu = backend(self.ask("hello"), device, resources)

    def ask(self, method, **fields):
        self.serial += 1
        if self.key is not None:
            fields = dict(session=self.key, **fields)
        request = {"id": self.serial, "method": method, "params": fields}
        reply, data = self.transport(request)
        same(sorted(reply), ["id", "ok", "result"], "unexpected reply " + method)
        same([reply["id"], reply["ok"]], [self.serial, True], "response identity")
        check(type(reply["result"]) is dict and type(data) is bytes, "response")
        if method == "render_view":
            return reply["result"], data
        check(not data, "unexpected image")
        return reply["result"]

    def read(self, pair):
        self.checks += 1
        p = self.ask("get_params")["params"]
        selected(p, pair)
        name = (
            "other"
            if pair == OTHER
            else "original"
            if pair == ORIGINAL
            else "manual"
            if pair == MANUAL
            else "zero"
        )
        same(p, self.params.setdefault(name, p), "readback drift " + name)
        initial = self.params["original"]
        for k in initial:
            if k not in ("y_filter_shift", "m_filter_shift"):
                same(p[k], initial[k], "unexpected parameter change " + k)
        return p

    def open(self, variant, pair):
        check(self.key is None, "interleaved opens")
        r = self.ask(
            "open", path=self.picture(variant), process_version=2, params={**PARAMS, **shifts(pair)}
        )
        same([r["width"], r["height"], r["process_version"]], [W, H, 2], "open")
        same([r["kind"], r["full_resolution"]], ["png", True], "wrong decode")
        sid = r["session"]
        check(type(sid) is str and sid and sid not in self.seen, "session identity")
        self.key = sid
        self.seen.append(sid)
        same(r["params"], self.read(pair), "open and get_params")

    def close(self):
        same(self.ask("close"), {}, "close")
        self.key = None

    def solve(self):
        check(self.meter is None, "unexpected repeat")
        reply = self.ask("solve", target="both")
        self.meter = meter(reply)
        keys = ("c_filter_neutral", "m_filter_neutral", "y_filter_neutral")
        self.neutral_difference = [reply["solved_params"][k] - self.params["original"][k] for k in keys]
        self.read(ORIGINAL)

    def set(self, pair, *, rebuild=False):
        command = shifts(pair)
        if rebuild:
            command = {**PARAMS, **command}
        reply = self.ask("set_params", delta=command)
        same(reply["invalidated"], "shoot" if rebuild else "print", "invalidation")
        same(self.read(pair), reply["params"], "stale acknowledgement")

    def progress(self, key, reply):
        row = self.ask("progress")
        pid = row["progress_id"]
        check(type(pid) is str and pid and pid not in self.idle, "duplicate progress")
        self.idle.add(pid)
        check(
            type(row["pct"]) in (int, float)
            and row["pct"] == 100
            and row["memory_pressure_critical"] is False,
            "incomplete or pressure",
        )
        ev = row["auto_exposure_ev"]
        check(number(ev), "missing applied EV")
        self.ev[key] = ev
        check("source" not in reply["timings_ms"], "private re-open")
        check(type(reply["print_cached"]) is bool, "unknown cache")
        self.cache[key] = reply["print_cached"]

    def measure(self, name, pair):
        fields = {
            "process_version": 2,
            "geometry": {},
            "adjustments": {},
            "tier": "full",
            "display": "srgb",
            "long_edge": 0,
        }
        first_export = name in ("repeat", "restored")

        def render():
            self.generation += 1
            frame, data = self.ask(
                "render_view", **fields, generation=self.generation, format="rgba16", export_intent=False
            )
            self.views[name] = view(frame, data, self.generation)
            self.progress("view-" + name, frame)
            self.read(pair)

        def export():
            self.generation += 1
            path, load = self.export(name)
            r = self.ask(
                "export_frame",
                **fields,
                path=path,
                generation=self.generation,
                format="tiff16",
                color_space="sRGB",
                tiff_compression="none",
            )
            self.scans[name], icc = scan(r, load(), self.generation, path)
            self.progress("tiff-" + name, r)
            if self.icc is None:
                self.icc = icc
            same(icc, self.icc, "ICC changed")
            self.read(pair)

        if first_export:
            export()
        render()
        if name in EXPORTS and not first_export:
            export()
        same(self.cache["view-" + name], first_export, "unexpected view cache " + name)
        if name in EXPORTS:
            same(self.cache["tiff-" + name], name != "restored", "unexpected TIFF cache " + name)

    def exposure(self):
        check(len(self.ev) == len(self.idle) == 14, "progress count")
        applied_range([self])

    def run(self):
        self.open("A", ORIGINAL)
        if self.role[1:] == "P":
            self.solve()
        self.measure("initial", ORIGINAL)
        if self.role[1:] == "W":
            self.solve()
        self.measure("repeat", ORIGINAL)
        exact(self.views["initial"], self.views["repeat"], "repeat drift")
        for key, value in (("manual", MANUAL), ("zero", ZERO), ("restored", MANUAL), ("rebuild", MANUAL)):
            self.set(value, rebuild=key == "rebuild")
            self.measure(key, value)
            if key in ("restored", "rebuild"):
                for images in (self.views, self.scans):
                    exact(images["manual"], images[key], "failed to restore " + key)
        self.close()
        self.open("B", OTHER)
        self.measure("other", OTHER)
        self.close()
        self.open("A", ORIGINAL)
        self.measure("return", ORIGINAL)
        self.close()
        exact(self.views["initial"], self.views["return"], "reopen drift")
        check(tuple(self.views) == STAGES and tuple(self.scans) == EXPORTS, "missing frame")
        exact(self.scans["repeat"], self.scans["return"], "reopen export drift")
        self.exposure()
        calls = int(self.role[1:] in ("P", "W"))
        check(calls == int(self.meter is not None), "solver ownership")
        check(self.checks == 21 + calls and self.serial == 60 + 2 * calls, "request count")
        contrast = {
            "edit": detect(self.views["initial"], self.views["manual"], "edit control"),
            "export_edit": detect(self.scans["repeat"], self.scans["manual"], "export edit control"),
            "reset": detect(self.views["manual"], self.views["zero"], "stale view control"),
            "export": detect(self.scans["manual"], self.scans["zero"], "stale TIFF control"),
            "other": detect(self.views["initial"], self.views["other"], "other input"),
        }
        return {
            "role": self.role,
            "requests": self.serial,
            "readbacks": self.checks,
            "generation": self.generation,
            "meter": self.meter,
            "neutral_difference": self.neutral_difference,
            "ev": self.ev,
            "cache": self.cache,
            "controls": contrast,
            "parameters": len(self.params["original"]),
        }


def pair(reference, trial):
    check(
        reference.role[0] == trial.role[0]
        and reference.role.endswith("C0")
        and trial.role != reference.role,
        "comparison",
    )
    same(reference.gpu, trial.gpu, "backend changed")
    same(reference.params, trial.params, "parameter drift")
    same(reference.icc, trial.icc, "profile drift")
    same(reference.cache, trial.cache, "different cache state")
    applied_range([reference, trial])
    same(reference.seen, trial.seen, "session numbering")
    for ref, other, sequence in (
        (reference.views, trial.views, STAGES),
        (reference.scans, trial.scans, EXPORTS),
    ):
        for name in sequence:
            exact(ref[name], other[name], "between-process " + name)


def cold_warm(cold, warm):
    check(
        cold.role[0] == warm.role[0] and cold.role.endswith("P") and warm.role.endswith("W"), "wrong pair"
    )
    gap = max(abs(a - b) for a, b in zip(cold.meter, warm.meter, strict=True))
    check(gap <= TOL, "meter drift")
    return gap
