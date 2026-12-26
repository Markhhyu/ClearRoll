import unittest
from unittest.mock import Mock

import reliable11 as rel


def fixture():
    h = Mock(sid=1)
    p = h.proc
    p.poll.side_effect = lambda: p.returncode
    p.returncode = None

    def wait(timeout):
        p.returncode = 0
        return 0

    p.wait.side_effect = wait
    for t in h.reader, h.watch:
        t.is_alive.return_value = False
    p.stdout.read.return_value = b""
    for s in p.stdin, p.stdout, p.stderr:
        s.closed = True
    return h


class SafeTest(unittest.TestCase):
    def test_success(self):
        h = fixture()
        rel.host_exit(h, None, None, None)
        self.assertEqual([c.args[0] for c in h.rpc.call_args_list], ["close", "shutdown"])
        h.proc.kill.assert_not_called()
        h.proc.wait.assert_called_once_with(timeout=10)

    def test_error_chain(self):
        for body in (False, True):
            h = fixture()
            first = RuntimeError("registration")
            after = [OSError("stdin"), OSError("stdout")]
            h.proc.stdin.close.side_effect, h.proc.stdout.close.side_effect = after
            h.rpc.side_effect = first
            with self.assertRaises(RuntimeError) as caught:
                if body:
                    with SimpleHost(h):
                        raise first
                else:
                    rel.host_exit(h, None, None, None)
            self.assertIs(caught.exception, first)
            self.assertEqual(first.secondary, tuple(after))
            self.assertFalse(first.quarantine)
            h.proc.kill.assert_called_once()
            h.proc.wait.assert_called_once_with(timeout=5)
            h.reader.join.assert_called_once()
            h.watch.join.assert_called_once()
            h.proc.stderr.close.assert_called_once()

    def test_uncertain(self):
        h = fixture()
        h.proc.wait.side_effect = TimeoutError()
        h.proc.kill.side_effect = OSError()
        h.reader.is_alive.return_value = True
        with self.assertRaises(TimeoutError) as caught:
            rel.host_exit(h, None, None, None)
        self.assertTrue(caught.exception.quarantine)
        self.assertEqual(h.proc.wait.call_count, 2)
        self.assertEqual(len(caught.exception.secondary), 3)
        h.proc.stderr.close.assert_called_once()

    def test_close_only(self):
        h = fixture()
        h.proc.stdin.close.side_effect = OSError()
        with self.assertRaises(OSError):
            rel.host_exit(h, None, None, None)
        h.proc.stderr.close.assert_called_once()

    def test_sampler(self):
        obs = Mock(failure=ValueError("budget"))
        obs.thread.is_alive.return_value = True
        broken = OSError()
        with self.assertRaises(ValueError) as caught:
            rel.sampler_exit(obs, OSError, broken, None)
        self.assertIs(caught.exception, obs.failure)
        self.assertIs(obs.failure.secondary[0], broken)
        self.assertTrue(obs.failure.quarantine)
        obs.failure = None
        rel.sampler_exit(obs, OSError, broken, None)
        self.assertTrue(broken.quarantine)

    def test_first_point(self):
        missing = [(1.1, "no-instance", []), (1.2, "no-positive-local", [])]
        for stamp, expected in ((2, "on-time"), (2.00001, "late"), (4, "absent")):
            result = rel.registration(missing+[(stamp, None, [])], 1, 3,
                                      (stamp-1)*1000 if stamp <= 3 else None)
            self.assertEqual(result["state"], expected)
            self.assertEqual(list(result["before"].values()), [1, 1])
            self.assertEqual(result["firstMs"] is None, stamp == 4)


    def test_attribute_raises(self):
        from unittest.mock import PropertyMock
        h = fixture()
        first = RuntimeError("registration")
        type(h.proc.stdin).closed = PropertyMock(side_effect=OSError())
        rel.host_exit(h, RuntimeError, first, None)
        self.assertTrue(first.quarantine)
        self.assertIsInstance(first.secondary[0], OSError)
        h.proc.stderr.close.assert_called_once()

    def test_late_after_decision(self):
        stamps = [(1.2, "no-instance", []), (3.1, "no-positive-local", []), (3.2, None, [])]
        result = rel.registration(stamps, 1, 3, None)
        self.assertEqual((result["state"], result["firstMs"]), ("absent", None))
        self.assertEqual(sum(result["before"].values()), 1)
        for stamp in (0, 1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                rel.registration([(stamp, None, [])], 1, 3, None)


    def test_snapshot_mismatch_does_not_replace_primary(self):
        for stamps, decision in (([(3.000001, None, [])], 2000.001), ([], 900)):
            err = RuntimeError("registration")
            err.quarantine = True
            with self.assertRaises(RuntimeError) as caught:
                try:
                    raise err
                finally:
                    snap = rel.record_snapshot(stamps, 1, 3, decision)
            self.assertIs(caught.exception, err)
            self.assertTrue(err.quarantine)
            self.assertIsInstance(err.secondary[0], ValueError)
            self.assertFalse(snap["matched"])
            self.assertEqual(snap["firstMs"], decision)
            with self.assertRaises(ValueError):
                rel.record_snapshot(stamps, 1, 3, decision)


class SimpleHost:
    def __init__(self, h):
        self.h = h

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return rel.host_exit(self.h, *args)
