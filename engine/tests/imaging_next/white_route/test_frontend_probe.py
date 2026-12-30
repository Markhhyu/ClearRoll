"""Independent assertions over simulated-port frontend observations.

The positive fixture is synthetic; every mutation must be rejected so the
verifier cannot silently pass a missing, swapped, wrong-paper or conflated
event.  Pure Python; no npm or device is required.
"""

from __future__ import annotations

import copy
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / "engine" / "tools" / "imaging_next" / "white_route"
sys.path.insert(0, str(TOOLS))
import white_route as wr  # noqa: E402
import frontend_probe as fp  # noqa: E402


def good_observations():
    a, b = wr.VERSIONS["A"], wr.VERSIONS["B"]
    packs_root = os.path.abspath("packs-root")
    root_a = fp._expected_root(packs_root, a)
    root_b = fp._expected_root(packs_root, b)
    print_stock = wr.PRINT_STOCK
    fixtures = {"print_stock": print_stock, "variants": {
        "A": {"sha256": "a" * 64},
        "B": {"sha256": "b" * 64},
    }}
    pin_a = {"id": wr.PACK_ID, "version": a}
    pin_b = {"id": wr.PACK_ID, "version": b}
    prof_a = {"path": root_a + "/custom.json", "sha256": "a" * 64,
              "stock": wr.STOCK, "reference_illuminant": "D55"}
    prof_b = {"path": root_b + "/custom.json", "sha256": "b" * 64,
              "stock": wr.STOCK, "reference_illuminant": "D65"}

    def roots_event(root):
        return {"kind": "setProfileRoots", "roots": [root]}

    def params_event(root, session="s1", paper=print_stock):
        return {"kind": "setParams", "session": session, "roots": [root],
                "delta": {"film_stock": wr.STOCK, "print_stock": paper}}

    def open_event(photo, root, session="s1", paper=print_stock):
        return {"kind": "open", "path": photo, "session": session, "roots": [root],
                "params": {"film_stock": wr.STOCK, "print_stock": paper}}

    obs = {
        "simulated": {
            "platform": "simulated platform port",
            "host": "simulated recording host port",
            "pack": "harness-backed pack port",
        },
        "preconditions": {
            "list_before_A": {"active": a, "installed": [{"version": a}]},
            "root_A": root_a,
            "profile_A": prof_a,
        },
        "photo1_choose_A": {
            "session_before": "s1", "session_after": "s1",
            "sidecar_pin": pin_a, "saved_sidecar_pin": pin_a, "profile_at_root": prof_a,
            "dispatched": [roots_event(root_a), params_event(root_a, "s1"),
                           {"kind": "renderView", "roots": [root_a]}],
        },
        "photo1_same_session_reload_A": {
            "session_before": "s1", "session_after": "s1",
            "sidecar_pin": pin_a, "profile_at_root": prof_a,
            "dispatched": [roots_event(root_a), params_event(root_a, "s1")],
        },
        "photo2_choose_B": {
            "session_before": "s2", "session_after": "s2",
            "sidecar_pin": pin_b, "saved_sidecar_pin": pin_b, "profile_at_root": prof_b,
            "dispatched": [roots_event(root_b), params_event(root_b, "s2"),
                           {"kind": "renderView", "roots": [root_b]}],
        },
        "open_photo1_A": {
            "sidecar_pin": pin_a, "profile_at_root": prof_a,
            "dispatched": [roots_event(root_a), open_event("/owned/photo1.dng", root_a)],
        },
        "open_photo2_B": {
            "sidecar_pin": pin_b, "profile_at_root": prof_b,
            "dispatched": [roots_event(root_b), open_event("/owned/photo2.dng", root_b, "s2")],
        },
        "reopen_photo1_A": {
            "sidecar_pin": pin_a, "profile_at_root": prof_a,
            "dispatched": [roots_event(root_a), open_event("/owned/photo1.dng", root_a)],
        },
        "reopen_photo2_B": {
            "sidecar_pin": pin_b, "profile_at_root": prof_b,
            "dispatched": [roots_event(root_b), open_event("/owned/photo2.dng", root_b, "s2")],
        },
        "same_name_reselect_photo1": {
            "sidecar_pin": pin_a, "saved_sidecar_pin": pin_a, "dispatched": [],
        },
        "adjust_photo1": {
            "sidecar_pin": pin_a, "saved_sidecar_pin": pin_a,
            "dispatched": [{"kind": "renderView", "roots": [root_a]}],
        },
        "photo2_same_session_reload_B": {
            "session_before": "s2", "session_after": "s2",
            "sidecar_pin": pin_b, "profile_at_root": prof_b,
            "dispatched": [roots_event(root_b), params_event(root_b, "s2")],
        },
        "final_list": {"packs": [{"id": wr.PACK_ID, "active": b,
                                  "installed": [{"version": b}, {"version": a}]}]},
        "saved_photo1": {"packs": {"film": pin_a}},
        "saved_photo2": {"packs": {"film": pin_b}},
        "reopen_after_restart": {
            "catalog_pack_after_restart": pin_b,
            "saved_photo1_pin": pin_a,
        },
        "host_events_initial": [
            roots_event(root_a), open_event("/owned/photo1.dng", root_a),
            params_event(root_a, "s1"), roots_event(root_b),
            params_event(root_b, "s2"), open_event("/owned/photo2.dng", root_b, "s2"),
            {"kind": "renderView", "roots": [root_a]},
        ],
        "host_events_restarted": [
            open_event("/owned/photo1.dng", root_a),
            open_event("/owned/photo2.dng", root_b, "s2"),
            params_event(root_b, "s2"),
        ],
    }
    return obs, packs_root, fixtures


class FrontendObservationTests(unittest.TestCase):
    def test_positive_observations_pass(self):
        obs, packs_root, fixtures = good_observations()
        result = fp.verify_observations(obs, packs_root, fixtures)
        self.assertTrue(result["all_assertions_passed"])
        self.assertIn("host_events_root_and_paper_consistency", result["checks"])

    def test_mutations_are_rejected(self):
        cases = []

        def add(name, mutate):
            cases.append((name, mutate))

        add("open_A_uses_root_B", lambda o: o["open_photo1_A"].update(
            dispatched=[{"kind": "setProfileRoots", "roots": [o["preconditions"]["root_A"].replace("1.0.0", "2.0.0")]},
                        {"kind": "open", "path": "/owned/photo1.dng",
                         "session": "s1", "roots": [o["preconditions"]["root_A"].replace("1.0.0", "2.0.0")],
                         "params": {"film_stock": wr.STOCK, "print_stock": wr.PRINT_STOCK}}]))
        add("open_A_wrong_paper", lambda o: o["open_photo1_A"]["dispatched"][1]["params"].update(
            print_stock="kodak_portra_endura"))
        add("open_B_wrong_paper", lambda o: o["open_photo2_B"]["dispatched"][1]["params"].update(
            print_stock="kodak_portra_endura"))
        add("open_A_roots_after_open", lambda o: o["open_photo1_A"].update(
            dispatched=list(reversed(o["open_photo1_A"]["dispatched"]))))
        add("open_B_has_setParams", lambda o: o["open_photo2_B"]["dispatched"].append(
            {"kind": "setParams", "session": "s2", "roots": [o["preconditions"]["root_A"].replace("1.0.0", "2.0.0")],
             "delta": {"film_stock": wr.STOCK, "print_stock": wr.PRINT_STOCK}}))
        add("reload_A_uses_open", lambda o: o["photo1_same_session_reload_A"]["dispatched"].append(
            {"kind": "open", "path": "/owned/photo1.dng", "session": "s1",
             "roots": [o["preconditions"]["root_A"]],
             "params": {"film_stock": wr.STOCK, "print_stock": wr.PRINT_STOCK}}))
        add("reload_A_missing_params", lambda o: o["photo1_same_session_reload_A"].update(dispatched=[]))
        add("reload_A_roots_after_params", lambda o: o["photo1_same_session_reload_A"].update(
            dispatched=list(reversed(o["photo1_same_session_reload_A"]["dispatched"]))))
        add("reload_A_wrong_paper", lambda o: o["photo1_same_session_reload_A"]["dispatched"][1]["delta"].update(
            print_stock="kodak_portra_endura"))
        add("reload_A_session_changed", lambda o: o["photo1_same_session_reload_A"].update(
            session_after="s9"))
        add("reload_A_pin_B", lambda o: o["photo1_same_session_reload_A"].update(
            sidecar_pin={"id": wr.PACK_ID, "version": wr.VERSIONS["B"]}))
        add("reload_B_session_before_missing", lambda o: o["photo2_same_session_reload_B"].pop("session_before"))
        add("reload_B_session_mismatch", lambda o: o["photo2_same_session_reload_B"].update(
            session_before="s9"))
        add("reload_B_pin_A", lambda o: o["photo2_same_session_reload_B"].update(
            sidecar_pin={"id": wr.PACK_ID, "version": wr.VERSIONS["A"]}))
        add("reload_B_roots_after_params", lambda o: o["photo2_same_session_reload_B"].update(
            dispatched=list(reversed(o["photo2_same_session_reload_B"]["dispatched"]))))
        add("reload_B_missing_roots", lambda o: o["photo2_same_session_reload_B"].update(
            dispatched=[o["photo2_same_session_reload_B"]["dispatched"][1]]))
        add("reload_B_wrong_paper", lambda o: o["photo2_same_session_reload_B"]["dispatched"][1]["delta"].update(
            print_stock="kodak_portra_endura"))
        add("reload_B_missing_print_stock", lambda o: o["photo2_same_session_reload_B"]["dispatched"][1][
            "delta"].update(print_stock=None))
        add("choose_A_wrong_paper", lambda o: o["photo1_choose_A"]["dispatched"][1]["delta"].update(
            print_stock="kodak_portra_endura"))
        add("choose_B_wrong_paper", lambda o: o["photo2_choose_B"]["dispatched"][1]["delta"].update(
            print_stock="kodak_portra_endura"))
        add("choose_A_roots_after_params", lambda o: o["photo1_choose_A"].update(
            dispatched=list(reversed(o["photo1_choose_A"]["dispatched"][:2]))))
        add("choose_A_session_changed", lambda o: o["photo1_choose_A"].update(session_after="s9"))
        add("choose_A_pin_B", lambda o: o["photo1_choose_A"].update(
            sidecar_pin={"id": wr.PACK_ID, "version": wr.VERSIONS["B"]}))
        add("choose_B_profile_D55", lambda o: o["photo2_choose_B"]["profile_at_root"].update(
            reference_illuminant="D55"))
        add("simulated_label_missing", lambda o: o["simulated"].update(platform="real"))
        add("host_event_other_root", lambda o: o["host_events_initial"].append(
            {"kind": "setProfileRoots", "roots": ["/other/root"]}))
        add("host_event_wrong_paper", lambda o: o["host_events_initial"].append(
            {"kind": "setParams", "session": "s1", "roots": [o["preconditions"]["root_A"]],
             "delta": {"film_stock": wr.STOCK, "print_stock": "kodak_portra_endura"}}))
        add("saved_photo2_pin_A", lambda o: o["saved_photo2"]["packs"]["film"].update(
            version=wr.VERSIONS["A"]))
        add("reopen_B_missing_open", lambda o: o["reopen_photo2_B"].update(
            dispatched=[{"kind": "setProfileRoots", "roots": [o["preconditions"]["root_A"].replace("1.0.0", "2.0.0")]}]))
        add("reopen_B_wrong_paper", lambda o: o["reopen_photo2_B"]["dispatched"][1]["params"].update(
            print_stock="kodak_portra_endura"))
        add("precondition_root_wrong", lambda o: o["preconditions"].update(root_A="/wrong/root"))
        add("reselect_opens_B", lambda o: o["same_name_reselect_photo1"].update(
            dispatched=[{"kind": "open", "path": "/owned/photo1.dng", "session": "s1",
                         "roots": [o["preconditions"]["root_A"].replace("1.0.0", "2.0.0")],
                         "params": {"film_stock": wr.STOCK, "print_stock": wr.PRINT_STOCK}}]))
        add("reselect_pin_B", lambda o: o["same_name_reselect_photo1"].update(
            sidecar_pin={"id": wr.PACK_ID, "version": wr.VERSIONS["B"]}))
        add("adjust_roots_B", lambda o: o["adjust_photo1"].update(
            dispatched=[{"kind": "renderView", "roots": [o["preconditions"]["root_A"].replace("1.0.0", "2.0.0")]}]))

        for name, mutate in cases:
            with self.subTest(case=name):
                obs, packs_root, fixtures = good_observations()
                mutate(obs)
                with self.assertRaises(AssertionError, msg=name):
                    fp.verify_observations(obs, packs_root, fixtures)

    def test_positive_fixture_is_independent_copy(self):
        obs, packs_root, fixtures = good_observations()
        mutated = copy.deepcopy(obs)
        mutated["final_list"]["packs"][0]["active"] = wr.VERSIONS["A"]
        with self.assertRaises(AssertionError):
            fp.verify_observations(mutated, packs_root, fixtures)
        self.assertEqual(obs["final_list"]["packs"][0]["active"], wr.VERSIONS["B"])


if __name__ == "__main__":
    unittest.main()
