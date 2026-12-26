"""No live hardware. Faults must not be silently marked unsupported."""
import ctypes
from types import SimpleNamespace
import unittest

from system09c1 import read_gpu


class Sensors(unittest.TestCase):
    def test_availability(self):
        device = SimpleNamespace(handle=1, dll=SimpleNamespace())
        self.assertEqual(read_gpu(device), [None,None])

        def query(*args):
            ctypes.cast(args[-1], ctypes.POINTER(ctypes.c_uint))[0] = 837
            return 0

        device.dll.nvmlDeviceGetClockInfo = query
        device.dll.nvmlDeviceGetPowerUsage = lambda *a: 3
        self.assertEqual(read_gpu(device), [837,None])
        device.dll.nvmlDeviceGetPowerUsage = lambda *a: 0
        self.assertEqual(read_gpu(device), [837,None])
        for code in (1,2,4,15,999):
            device.dll.nvmlDeviceGetPowerUsage = lambda *a: code
            with self.assertRaises(ValueError):
                read_gpu(device)
