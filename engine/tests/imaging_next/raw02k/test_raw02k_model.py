"""Derivative, envelope and residual tests. CI never fits a product table."""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from scipy import sparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw02k_table as table
import raw02k_model as model
import raw02k_lp as lp
import raw02k_solve as solver


class Preflight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e, cls.pool = table.evidence()
        cls.obs = model.Observations(cls.e, cls.pool)

    def test_full_envelope(self):
        cert = table.certificate(self.pool, self.e["old"], self.e["constants"])
        self.assertEqual((len(self.pool), cert["cells"], len(self.obs.dense.h)), (226, 400, 192152))
        self.assertGreater(cert["fp32"], 0)
        self.assertTrue(cert["excludes_high"])
        self.assertLess(cert["total"], 3)
        self.assertEqual(table.incident(self.pool).sum(), 8)
        self.assertGreater(self.obs.dense.w.sum(axis=1).min(), 0.)

    def test_missed_high_chroma(self):
        # A 1/8 grid misses a positive-weight high-C point in this *other* support.
        v = np.array([[8, 10, 10]])
        old, k = self.e["old"], self.e["constants"]
        self.assertFalse(table.certificate(v, old, k)["excludes_high"])
        q = table.dense_grid(v)
        lab, _ = model.appearance(self.obs.scanner.xyz(model.Stencil(q, old, v).h))
        self.assertLess(model.norm(lab[:, 1:]).max(), 3.)
        p = model.Stencil([[7+1/32, 11-1/32, 11-1/32]], old, v)
        self.assertEqual(p.w[0, 0], 1/32768)
        self.assertGreater(model.norm(model.appearance(self.obs.scanner.xyz(p.h))[0][:, 1:])[0], 3.)

    def test_scanner_color_derivatives(self):
        scanner = self.obs.scanner
        samples = self.obs.density[::11]
        xyz, d = scanner.differential(samples)
        lab, uv, dl, du = model.appearance(xyz, d)
        np.testing.assert_allclose(lab, table.chroma.prior.lab(xyz), atol=1e-12)
        np.testing.assert_allclose(uv, table.scope.d.chromaticity(xyz), atol=1e-12)
        for i, unit in enumerate(np.eye(3)):
            def f(sign):
                x = scanner.xyz(samples + sign*1.e-5*unit)
                return np.column_stack((x, *model.appearance(x)))

            slope = (f(1)-f(-1))/2.e-5
            analytic = np.column_stack((d[:, :, i], dl[:, :, i], du[:, :, i]))
            np.testing.assert_allclose(analytic, slope, atol=2.e-8, rtol=2.e-7)

    def test_jacobian_columns_and_fixed_contributions(self):
        obs = self.obs
        y, jac = obs.y(obs.local, np.zeros_like(obs.density))
        self.assertEqual(jac.shape, (4590, 678))
        self.assertGreater((abs(jac).sum(axis=1) == 0).sum(), 0)
        worst = int(np.argmin(y[2295:] - y[:2295]))
        self.assertLess(y[2295+worst] - y[worst], -349.)
        for ch in range(3):
            col = int(np.argmax(abs(jac[worst, ch*226:(ch+1)*226].toarray())))
            offset = 1.e-6*obs.local.w[worst, col]*np.eye(3)[ch]
            h = obs.local.h[[worst]]
            a, b = [obs.scanner.xyz(h + sign*offset)[0, 1] for sign in (1, -1)]
            self.assertAlmostEqual((a-b)*1.e6/2.e-6, jac[worst, 226*ch+col], delta=1.e-4)

    def test_reject_baseline_and_assemble_without_solve(self):
        obs = self.obs
        x = np.zeros_like(obs.density)
        peaks, colors = set(), set()
        ready, record = solver.inspect(obs, x, peaks, colors)
        self.assertFalse(ready)
        self.assertLess(record["min_step"], -576.)
        self.assertFalse(colors)
        self.assertTrue(peaks)
        colors.update(range(0, len(obs.old_c), 179))
        program = lp.linearize(obs, x, peaks, colors)
        with patch.object(lp, "linprog") as optimizer:
            program.solve(.35, 1., "highs-ds")
        args, kwargs = optimizer.call_args
        matrix = kwargs["A_ub"]
        self.assertEqual(matrix.shape, (len(kwargs["b_ub"]), len(args[0])))
        self.assertEqual(kwargs["bounds"].shape, (len(args[0]), 2))
        self.assertTrue(np.isfinite(matrix.data).all())
        self.assertTrue(np.isfinite(kwargs["b_ub"]).all())

    def test_abstract_lp_and_support(self):
        # Two abstract groups, only the second is needed. No LUT or old rows.
        p = lp.Program(SimpleNamespace(pool=np.zeros((2, 3))), np.zeros((2, 3)))
        p.ge(sparse.eye(6, format="csr"), np.array([0., -.04, 0., -.05, 0., -.1]))
        p.match(sparse.eye(6, format="csr"), np.zeros(6), .05)
        result, _ = p.solve(.2, 5., "highs-ds")
        self.assertTrue(result.success)
        np.testing.assert_allclose(result.x[:8], [0., .04, 0., .05, 0., .1, 0., .1], atol=1.e-9)
        self.assertEqual(result.x[-1], 0.)

    def test_expired_budget_stops_before_lp(self):
        with patch.object(solver, "linearize", side_effect=AssertionError):
            with patch.object(solver, "inspect", return_value=(False, {})):
                x, state, calls = solver.optimize(self.obs, -solver.LIMIT, lambda event: None)
        self.assertIsNone(x)
        self.assertEqual((state, calls), ("wall_clock", 0))


if __name__ == "__main__":
    unittest.main()
