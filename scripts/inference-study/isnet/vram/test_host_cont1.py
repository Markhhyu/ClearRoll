"""Reject forged, extra or exited PID exceptions without opening a device."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from capture_cont1 import Basic
from host_cont1 import Owner


class Ownership(unittest.TestCase):
    def setUp(self):
        self.probe = Mock(return_value=0)
        self.standard = Mock()
        self.basic = SimpleNamespace(plain=Mock(), probe=self.probe, validate=Basic.validate)
        self.path = Path("study/clearroll-host.exe")
        self.identify = Mock(return_value=42)
        self.owner = Owner(self.basic, self.standard, self.path, self.identify)
        self.proc = SimpleNamespace(pid=42, poll=Mock(return_value=None), args=[self.path])

    def test_scope(self):
        self.owner.guard()
        self.standard.assert_called_once_with()
        self.basic.plain.assert_called_once_with()
        with self.assertRaises(RuntimeError):
            self.owner.guard(42)
        self.owner.child = self.proc
        for args in ((42, 42), (41,), (True,), (42.0,), (0,), (-1,)):
            with self.assertRaises(RuntimeError):
                self.owner.guard(*args)
        self.probe.assert_not_called()
        self.owner.guard(42)
        self.probe.assert_called_once_with(42, None)
        self.assertEqual(self.owner.count, 1)

    def test_handle_and_exit(self):
        self.owner.child = self.proc
        self.proc.args = ["clearroll-host.exe"]
        with self.assertRaises(RuntimeError):
            self.owner.guard(42)
        self.proc.args = [self.path]
        self.identify.return_value = 43
        with self.assertRaises(RuntimeError):
            self.owner.guard(42)
        self.identify.return_value = 42
        self.proc.poll.side_effect = [None, 0]
        with self.assertRaises(RuntimeError):
            self.owner.guard(42)
        self.assertEqual(self.owner.count, 0)

    def test_blocker(self):
        self.owner.child = self.proc
        for status in (-1, 1):
            self.probe.return_value = status
            with self.assertRaises(RuntimeError):
                self.owner.guard(42)
        self.assertEqual(self.owner.count, 0)
