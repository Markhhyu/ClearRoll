"""B5 synthetic B1 directory checks. No DLL, GPU or private input is used."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import cross_device as device
from cross_device import b1


INPUTS = dict(library_sha256="a" * 64, probe_sha256="b" * 64, input_assets_sha256="c" * 64)


def cases(mode):
    result = {}
    for name, (_, _, route) in b1.CASES.items():
        nodes = ["filming.expose.upsample", "filming.develop.curves", "scanning.scan_spectral"]
        if route != "scan":
            nodes.append("printing.minilab" if route == "minilab" and mode == "default"
                         else "printing.develop.print_curves")
        result[name] = dict(params=b1.recipe(name), nodes=sorted(nodes))
    return result


def fixture(root, gpu):
    folders = []
    for api in ("1.2", "1.0"):
        backend = dict(gpu=gpu, vulkan_api_version=api, working_precision="float32", render_core="native-vulkan")
        for status in ("captured", "matched"):
            folder = root / api / status
            folders.append(folder)
            report = dict(version=1, status=status, modes={}, **INPUTS)
            if status == "matched":
                report["differences"] = {}
            for mode in b1.MODES:
                path = folder / mode
                path.mkdir(parents=True)
                dll = dict(backend=backend, cases=cases(mode), ev_restore=True)
                b1.write_json(path / "dll.json", dll)
                b1.write_json(path / "params.json", b1.recipe("50d_2383"))
                for name in b1.FILES:
                    dtype, shape = b1.LAYOUT[Path(name).suffix]
                    array = np.zeros(shape, dtype=dtype)
                    if name == "scene.f32":
                        array = b1.scene()
                    if name.endswith(".u16"):
                        array[..., 3] = 65535
                        array[0, 0, 0] = 42
                    if mode == "optical" and name in ("print_spectral.f32", "50d_2383.u16"):
                        array[0, 0, 0] = 43
                    if gpu == "test B" and api == "1.0" and name == "film_boost.f32":
                        array[3, 4, 2] = -0.125
                    array.tofile(path / name)
                (path / "packed.u16").write_bytes((path / "50d_2383.u16").read_bytes())
                report["modes"][mode] = dict(**dll, model="hanatos2025", probe_matched=True,
                                             files=b1.summarize(path))
            b1.write_json(folder / "report.json", report)
    return folders


class DeviceAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.left = fixture(Path(tmp.name) / "A", "test A")
        cls.right = fixture(Path(tmp.name) / "B", "test B")

    def replace(self, path, data):
        self.addCleanup(path.write_bytes, path.read_bytes())
        path.write_bytes(data)

    def edit(self, folder, change, sync_dll=False):
        path = folder / "report.json"
        report = json.loads(path.read_bytes())
        change(report)
        self.replace(path, json.dumps(report).encode())
        if sync_dll:
            for mode, record in report["modes"].items():
                dll = {k: record[k] for k in ("backend", "cases", "ev_restore")}
                self.replace(folder / mode / "dll.json", json.dumps(dll).encode())

    def test_preflight_is_not_equivalence(self):
        result = device.audit(INPUTS, self.left)
        self.assertEqual(result["scope"], "single_device")
        self.assertEqual(result["equivalence"], "unassessed")
        self.assertNotIn("comparisons", result)
        self.assertEqual(result["left"]["1.0"]["repeat_sha256"], b1.digest(self.left[3] / "report.json"))

    def test_all_modes_and_apis_with_localized_drift(self):
        result = device.audit(INPUTS, self.left, self.right)
        self.assertEqual(result["equivalence"], "unassessed")
        self.assertNotIn("test A", json.dumps(result))
        self.assertEqual(result["arrays_per_api"], 44)
        for mode in b1.MODES:
            self.assertIsNone(result["comparisons"]["1.2"][mode]["first_changed"])
            group = result["comparisons"]["1.0"][mode]
            self.assertEqual(group["first_changed"], "film_boost.f32")
            self.assertEqual(group["first_changed_stage"], "film_boost")
            self.assertEqual(list(group["files"]), b1.FILES)
            change = group["files"]["film_boost.f32"]
            self.assertEqual(change["changed_elements"], 1)
            self.assertEqual(change["index"], [3, 4, 2])
            self.assertEqual(change["max_abs"], 0.125)
            self.assertEqual(change["delta_crop"][1][1][2], -0.125)

    def test_reused_inputs_and_swapped_orders(self):
        with self.assertRaisesRegex(ValueError, "shared evidence"):
            device.audit(INPUTS, self.left, self.left)
        with self.assertRaisesRegex(ValueError, "wrong Vulkan API"):
            device.audit(INPUTS, self.left[2:] + self.left[:2])
        with self.assertRaisesRegex(ValueError, "wrong status"):
            device.audit(INPUTS, self.left[::-1])

    def test_same_label_and_device_mix(self):
        def relabel(report):
            for mode in report["modes"].values():
                mode["backend"]["gpu"] = " TEST  a "
        for folder in self.right[:2]:
            self.edit(folder, relabel, True)
        with self.assertRaisesRegex(ValueError, "GPU changed"):
            device.audit(INPUTS, self.right)
        for folder in self.right[2:]:
            self.edit(folder, relabel, True)
        with self.assertRaisesRegex(ValueError, "same GPU label"):
            device.audit(INPUTS, self.left, self.right)

    def test_wrong_identity_or_incomplete_repeat(self):
        for key in INPUTS:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "build inputs"):
                device.audit({**INPUTS, key: "0" * 64}, self.left)
        self.edit(self.left[1], lambda r: r.update(differences={"default": {}}))
        with self.assertRaisesRegex(ValueError, "wrong status"):
            device.audit(INPUTS, self.left)

    def test_untrusted_json_and_unexecuted_control(self):
        folder = self.left[0]
        self.edit(folder, lambda r: r["modes"]["default"].update(probe_matched=1))
        with self.assertRaisesRegex(ValueError, "missing controls"):
            device.audit(INPUTS, self.left)
        path = folder / "report.json"
        self.replace(path, b'{"version":1,' + path.read_bytes()[1:])
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            device.audit(INPUTS, self.left)

    def test_tampered_dll_and_recipe(self):
        def change(report):
            report["modes"]["default"]["cases"]["portra"]["params"]["grain_active"] = 0
        folder = self.left[0]
        self.edit(folder, change)
        with self.assertRaisesRegex(ValueError, "DLL record mismatch"):
            device.audit(INPUTS, self.left)
        self.edit(folder, change, True)
        with self.assertRaisesRegex(ValueError, "wrong recipe"):
            device.audit(INPUTS, self.left)

    def test_same_device_drift_even_if_resummarized(self):
        folder = self.left[1]
        self.replace(folder / "default/grey_exposure.f64", np.array([0, 0, -0.0], dtype="<f8").tobytes())
        self.replace(folder / "optical/grey_exposure.f64", np.array([0, 0, -0.0], dtype="<f8").tobytes())
        with self.assertRaisesRegex(ValueError, "evidence drift"):
            device.audit(INPUTS, self.left)
        def refresh(report):
            for mode in b1.MODES:
                report["modes"][mode]["files"] = b1.summarize(folder / mode)
        self.edit(folder, refresh)
        with self.assertRaisesRegex(ValueError, "grey_exposure.f64: same-device drift"):
            device.audit(INPUTS, self.left)

    def test_stale_packed_frame(self):
        self.replace(self.left[3] / "optical/packed.u16", b"bad")
        with self.assertRaisesRegex(ValueError, "left Vulkan 1.0 repeat: packed output"):
            device.audit(INPUTS, self.left)

    def test_missing_and_truncated_array_in_late_repeat(self):
        path = self.left[3] / "optical/hp5.u16"
        self.replace(path, path.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, r"left Vulkan 1\.0 repeat: bad size: hp5\.u16"):
            device.audit(INPUTS, self.left)
        path.unlink()
        with self.assertRaisesRegex(ValueError, r"left Vulkan 1\.0 repeat: unreadable hp5\.u16"):
            device.audit(INPUTS, self.left)

    def test_resummarized_scene_mismatch(self):
        folder = self.left[0]
        for mode in b1.MODES:
            path = folder / mode / "scene.f32"
            self.replace(path, bytes(path.stat().st_size))
        def refresh(report):
            for mode in b1.MODES:
                report["modes"][mode]["files"] = b1.summarize(folder / mode)
        self.edit(folder, refresh)
        with self.assertRaisesRegex(ValueError, "wrong B1 scene"):
            device.audit(INPUTS, self.left)

    def test_corrupt_alpha_even_if_resummarized(self):
        folder = self.left[1]
        path = folder / "default/c200.u16"
        frame = b1.read_array(path)
        frame[0, 0, 3] = 0
        self.replace(path, frame.tobytes())
        self.edit(folder, lambda r: r["modes"]["default"].update(files=b1.summarize(folder / "default")))
        with self.assertRaisesRegex(ValueError, "c200: invalid RGBA"):
            device.audit(INPUTS, self.left)

    def test_cli_rejects_swapped_build_without_partial_json(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            for name in ("neutral_print_filters.json", "spektrafilm_constants.bin", "minilab/index.json",
                         "vulkan/mock.spv", "minilab/mock.lut3d", "probe", "library"):
                (path / name).parent.mkdir(exist_ok=True)
                (path / name).write_bytes(b"test")
            (path / "profiles").mkdir()
            for film, paper, _ in b1.CASES.values():
                for stock in (film, paper):
                    (path / "profiles" / (stock + ".json")).write_bytes(b"test")
            command = [sys.executable, "-B", device.__file__, "--library", path / "library",
                       "--resources", path, "--probe", path / "probe", "--left", *self.left]
            process = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(process.returncode, 1)
            self.assertEqual(process.stdout, "")
            self.assertIn("left Vulkan 1.2: wrong build inputs: library_sha256", process.stderr)
            self.assertNotIn("Traceback", process.stderr)

            inputs = dict(library_sha256=b1.digest(path / "library"), probe_sha256=b1.digest(path / "probe"),
                          input_assets_sha256=b1.inputs_digest(path))
            for folder in self.left:
                self.edit(folder, lambda report: report.update(inputs))
            valid = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(valid.returncode, 0, valid.stderr)
            self.assertEqual(json.loads(valid.stdout), device.audit(inputs, self.left))

            def change(report):
                report["modes"]["optical"]["cases"]["e100"]["status"] = "failed"
            self.edit(self.left[-1], change, True)
            late = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(late.returncode, 1)
            self.assertEqual(late.stdout, "")
            self.assertIn("left Vulkan 1.0 repeat: optical/e100: unexpected case fields", late.stderr)
            self.assertNotIn("Traceback", late.stderr)

    def test_inconsistent_effective_parameter_across_devices(self):
        def change(report):
            for mode in b1.MODES:
                report["modes"][mode]["cases"]["e100"]["params"]["extra"] = 1
        for folder in self.right:
            self.edit(folder, change, True)
        with self.assertRaisesRegex(ValueError, "parameter or node drift"):
            device.audit(INPUTS, self.left, self.right)

    def test_consistent_effective_extensions_are_allowed(self):
        def change(report):
            for mode in report["modes"].values():
                for name, case in mode["cases"].items():
                    case["params"].update(exposure_compensation_ev=0 if name == "portra" else 0.0,
                                          extra=True)
        for folder in self.left + self.right:
            self.edit(folder, change, True)
        result = device.audit(INPUTS, self.left, self.right)
        self.assertEqual(result["scope"], "cross_device_diagnostic")
        self.assertEqual(result["equivalence"], "unassessed")

    def test_effective_params_must_match_between_modes(self):
        def change(report):
            for mode in b1.MODES:
                params = report["modes"][mode]["cases"]["portra"]["params"]
                params.update(exposure_compensation_ev=0, extra=(1 if mode == "default" else True))
        for folder in self.left:
            self.edit(folder, change, True)
        with self.assertRaisesRegex(ValueError, "portra: effective parameters"):
            device.audit(INPUTS, self.left)

    def test_consistent_nonzero_ev_cannot_claim_restore(self):
        def change(report):
            for mode in report["modes"].values():
                mode["cases"]["50d_2383"]["params"]["exposure_compensation_ev"] = 1
        for folder in self.left:
            self.edit(folder, change, True)
        with self.assertRaisesRegex(ValueError, "50d_2383: wrong exposure"):
            device.audit(INPUTS, self.left)

    def test_failed_case_even_when_dll_and_replays_agree(self):
        def change(report):
            report["modes"]["optical"]["cases"]["e100"]["status"] = "failed"
        for folder in self.left:
            self.edit(folder, change, True)
        with self.assertRaisesRegex(ValueError, "e100: unexpected case fields"):
            device.audit(INPUTS, self.left)

    def test_empty_node_among_required_nodes(self):
        def change(report):
            report["modes"]["default"]["cases"]["hp5"]["nodes"].insert(0, "")
        for folder in self.left:
            self.edit(folder, change, True)
        with self.assertRaisesRegex(ValueError, "hp5: invalid nodes"):
            device.audit(INPUTS, self.left)

    def test_grey_and_frame_changes_without_stage_drift(self):
        grey = np.array([0, -3, 2], dtype="<f8")
        for folder in self.left[:2]:
            for mode in b1.MODES:
                self.replace(folder / mode / "grey_exposure.f64", grey.tobytes())
                path = folder / mode / "e100.u16"
                frame = b1.read_array(path)
                frame[0, 0, 0] -= 1
                self.replace(path, frame.tobytes())

            def refresh(report, root=folder):
                for name in b1.MODES:
                    report["modes"][name]["files"] = b1.summarize(root / name)
            self.edit(folder, refresh)
        group = device.audit(INPUTS, self.right, self.left)["comparisons"]["1.2"]["default"]
        self.assertEqual(group["first_changed"], "grey_exposure.f64")
        self.assertIsNone(group["first_changed_stage"])
        self.assertAlmostEqual(group["files"]["grey_exposure.f64"]["p95_abs"], 2.9)
        self.assertEqual(group["files"]["e100.u16"]["changed_elements"], 1)
        self.assertEqual(group["files"]["e100.u16"]["over_one_code"], 0)

    def test_incomplete_or_invalid_reference_digests(self):
        partial = INPUTS.copy()
        del partial["probe_sha256"]
        for inputs in (partial, {**INPUTS, "probe_sha256": "z" * 64}):
            def change(report, expected=inputs):
                report.pop("probe_sha256", None)
                report.update(expected)
            for folder in self.left:
                self.edit(folder, change)
            with self.subTest(inputs=inputs), self.assertRaisesRegex(ValueError, "invalid build inputs"):
                device.audit(inputs, self.left)

    def test_wrong_path_or_missing_case(self):
        folder = self.left[0]
        self.edit(folder, lambda r: r["modes"]["optical"].update(cases=cases("default")))
        with self.assertRaisesRegex(ValueError, "wrong print path"):
            device.audit(INPUTS, self.left)
        self.edit(folder, lambda r: r["modes"]["default"]["cases"].pop("500t"))
        with self.assertRaisesRegex(ValueError, "incomplete coverage"):
            device.audit(INPUTS, self.left)


class Metrics(unittest.TestCase):
    def test_decreasing_rgb_and_edge_crop(self):
        left = np.array([[[65535, 1, 2, 65535], [0, 0, 0, 65535]]], dtype="<u2")
        right = np.zeros_like(left)
        right[..., 3] = 65535
        result = device.measure(left, right)
        self.assertEqual(result["elements"], 6)
        self.assertEqual(result["changed_elements"], 3)
        self.assertEqual(result["over_one_code"], 2)
        self.assertEqual(result["max_abs"], 65535)
        self.assertEqual(result["mean_abs"], 65538 / 6)
        self.assertEqual(result["p95_abs"], 0.75 * 65535 + 0.25 * 2)
        self.assertEqual(result["delta_crop"], [[[-65535, -1, -2], [0, 0, 0]]])

    def test_signed_zero_grey_probe(self):
        result = device.measure(np.zeros(3), np.array([0., -0., 0.]))
        self.assertEqual(result["max_abs"], 0)
        self.assertEqual(result["changed_elements"], 1)
        self.assertEqual(result["index"], [1])
        self.assertNotIn("delta_crop", result)


if __name__ == "__main__":
    unittest.main()
