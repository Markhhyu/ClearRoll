#!/usr/bin/env python3
"""Exercise rejected edits and frame snapshots against a real PV2 host."""
import argparse
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, TextTestRunner, defaultTestLoader

from host_edit_evidence import EditEvidence
from host_proof import good
from host_smoke import Host, write_png


BASE = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2383",
            auto_exposure=True, auto_exposure_method="protect_highlights",
            exposure_baseline_ev=.25, exposure_compensation_ev=0,
            grain_active=False, halation_active=False, glare_active=False,
            overscan_active=False, output_color_space="ProPhoto RGB", output_cctf_encoding=True)
INVALID = dict(auto_exposure=False, scene_latitude_active=True,
               scene_latitude_highlight_room=1, scene_latitude_shadow_room=1,
               scene_latitude_highlight_knee=0, scene_latitude_shadow_knee=1)
BRUSH = dict(kind="brush", enabled=True, ev=1.5, strokes=[
    dict(points=[[.22, .28], [.26, .30]], radius=.08, feather=.35, erase=False)])


class RejectedEdit(TestCase):
    @contextmanager
    def session(self, **changes):
        params = {**BASE, **changes}
        opened, _ = good(self.host, "open", dict(path=self.photo, params=params, process_version=2))
        sid = opened["session"]
        try:
            self.assertEqual(opened["process_version"], 2)
            self.assertEqual({k: opened["params"][k] for k in params}, params)
            yield sid
        finally:
            good(self.host, "close", dict(session=sid))

    def read(self, sid):
        return good(self.host, "get_params", dict(session=sid))[0]["params"]

    def reject(self, sid, method="set_params", **request):
        reply, data = self.host.call(method, dict(session=sid, **(request or dict(delta=INVALID))))
        self.assertIs(reply["ok"], False)
        self.assertIn("shadow knee must lie below the highlight knee", reply["error"]["message"])
        self.assertFalse(data)

    def view(self, sid, generation, tier="live"):
        reply, pixels = good(self.host, "render_view", dict(
            session=sid, tier=tier, generation=generation, process_version=2,
            format="rgba16", display="srgb", geometry={}, adjustments={}))
        self.assertEqual((reply["tier"], reply["process_version"], reply["generation"]),
                         (tier, 2, generation))
        self.assertTrue(pixels)
        return reply["image"], pixels

    def render(self, sid, space="ProPhoto RGB"):
        # With no display override, rgba16 reports the host's retained output space.
        reply, pixels = good(self.host, "render", dict(session=sid, tier="live", format="rgba16"))
        image = reply["image"]
        self.assertEqual(image["color_space"], space)
        self.assertTrue(pixels)
        self.assertEqual(len(pixels), 8 * image["width"] * image["height"])
        return image, pixels

    def test_next_edit(self):
        with self.session() as clean, self.session() as edited:
            before = self.read(clean)
            self.assertEqual(self.read(edited), before)
            first = self.view(clean, 1)
            self.assertTrue(self.view(edited, 1) == first, "initial live frames differ")
            self.reject(edited)
            after = self.read(edited)
            # Do not render, switch tiers, or resend the recipe before the next delta.
            delta = dict(exposure_baseline_ev=1)
            good(self.host, "set_params", dict(session=clean, delta=delta))
            reply, data = self.host.call("set_params", dict(session=edited, delta=delta))
            changed = [k for k in before.keys() | after.keys() if before.get(k) != after.get(k)]
            self.assertEqual((changed, reply["ok"]), ([], True), reply.get("error"))
            self.assertEqual(after, before)
            self.assertFalse(data)
            expected = self.read(clean)
            self.assertTrue(expected["auto_exposure"])
            self.assertEqual(expected["exposure_baseline_ev"], 1)
            self.assertEqual(reply["result"]["params"], expected)
            self.assertEqual(self.read(edited), expected)
            self.assertTrue(self.view(clean, 2) == first, "auto exposure changed in clean session")
            self.assertTrue(self.view(edited, 2) == first, "auto exposure changed after rejection")
        # A stale frame cannot pass this control.
        with self.session(auto_exposure=False) as clean, self.session(auto_exposure=False) as edited:
            initial = self.view(clean, 1)
            self.assertTrue(self.view(edited, 1) == initial, "initial manual frames differ")
            self.reject(edited)
            for sid in (edited, clean):
                good(self.host, "set_params", dict(session=sid, delta=delta))
            expected = self.view(clean, 2)
            self.assertTrue(initial[1] != expected[1], "manual exposure returned stale pixels")
            self.assertTrue(self.view(edited, 2) == expected, "stale manual image after refusal")

    def test_tier_switch(self):
        with self.session() as clean, self.session() as edited:
            self.assertTrue(self.view(edited, 1) == self.view(clean, 1), "initial live frames differ")
            self.reject(edited)
            for n, tier in enumerate(("live", "preview", "full"), start=2):
                self.assertTrue(self.view(edited, n, tier) == self.view(clean, n, tier), tier)
                self.assertEqual(self.read(edited), self.read(clean))

    def test_snapshot(self):
        request = dict(tier="live", process_version=2, format="rgba16", display="srgb",
                       geometry={}, adjustments=dict(opticalDodgeBurn=[BRUSH]))

        def grid(sid, generation):
            # Omit source_geometry. An explicit retry would mask a host-side mutation.
            result, pixels = good(self.host, "render_view", dict(session=sid, generation=generation, **request))
            self.assertTrue(pixels)
            report = result["optical_dodge_burn"]
            self.assertTrue(report["active"])
            return report["width"], report["height"], pixels

        geometry = dict(flipH=True, crop=dict(x=0, y=0, width=.5, height=1))
        output = dict(output_color_space="sRGB")
        with self.session() as clean, self.session() as edited:
            # Ordinary render cannot consume an active optical map. Check the
            # working space before the first successful brush render.
            self.assertTrue(self.render(edited) == self.render(clean), "initial frames differ")
            self.reject(edited, "render_view", **request, generation=2,
                        params={**INVALID, **output}, source_geometry=geometry)
            self.assertEqual(self.read(edited), self.read(clean))
            self.assertTrue(self.render(edited) == self.render(clean), "working-space frames differ")
            original = grid(clean, 3)
            actual = grid(edited, 3)
            self.assertEqual(actual[:2], original[:2], "rejected geometry leaked into the optical grid")
            self.assertTrue(actual[2] == original[2], "rejected geometry moved the brush")
            # Positive controls are separate: render_view requires encoded ProPhoto.
            good(self.host, "render_view", dict(session=edited, generation=4, **request,
                                                source_geometry=geometry))
            accepted = grid(edited, 5)[:2]
            self.assertNotEqual(accepted, original[:2])
            # Already matching engine parameters must not suppress the host
            # snapshot. The next request omits geometry and relies on it.
            good(self.host, "set_params", dict(session=clean, delta=dict(
                geometry_crop_w=.5, geometry_flip_h=True)))
            good(self.host, "render_view", dict(session=clean, generation=4, **request,
                                                source_geometry=geometry))
            self.assertEqual(grid(clean, 5)[:2], accepted)
        with self.session() as changed:
            good(self.host, "set_params", dict(session=changed, delta=output))
            self.render(changed, space="sRGB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--resources", required=True)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("host protocol assertions require Python without -O")
    with TemporaryDirectory(prefix="clearroll-rejected-edit-") as tmp:
        RejectedEdit.photo = str(Path(tmp) / "gradient.png")
        write_png(RejectedEdit.photo, 192, 128)
        host = RejectedEdit.host = Host([args.host, "--resources", args.resources])
        evidence = EditEvidence()
        try:
            evidence.observe(host)
            suite = defaultTestLoader.loadTestsFromTestCase(RejectedEdit)
            cases = [test.id().split(".")[-1] for test in suite]
            result = TextTestRunner(verbosity=2).run(suite)
            if (not result.wasSuccessful() or result.skipped or result.expectedFailures
                    or not result.testsRun or result.testsRun != len(cases)):
                raise SystemExit(1)
        finally:
            evidence.shutdown(host)
        evidence.report(cases)
