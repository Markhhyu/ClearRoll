"""Drop-in diagnostic replacement for ``scripts/inference-study/isnet/launch.py``.

Usage (identical 8 positional arguments as launch.py)::

    python -B diagnostics/observe.py <exe> <ort> <model> <inputs> <output> <order> <mode> <arm>

Optional switch (default off, child process only, restored at the end)::

    python -B diagnostics/observe.py --disable-execution-speed <same 8 arguments>

The launcher keeps launch.py's isolation, environment scrubbing, non-inheritable
kill-on-close Job, sampling, 240 s / 6 GiB / 2 MiB budgets and ``launch.json``
schema byte-for-byte compatible.  It additionally writes ``env.json`` in the
same output directory with anonymized process-chain, Job, affinity, priority,
QoS/throttling, cycle-counter frequency proxy, power/AC, background-load and
memory telemetry.  Unknown or unavailable values stay ``null`` and are marked
with ``available: false`` plus an ``error``/``reason``; they are never guessed.

Windows x64 only.  No ORT bindings and no third-party packages are imported.
This module never changes user or system settings and never breaks away from a
Job.
"""

from __future__ import annotations

import argparse
import ctypes as c
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

SCHEMA = "clearroll-isnet-decay-env/1"
MiB = 1 << 20

# Budgets copied from launch.py.  They are module globals so the isolated
# selftest can shorten the wall budget without exposing a production CLI knob.
BUDGET_MS = 240000
WORKING_SET_BUDGET = 6144 * MiB
LOG_BUDGET = 2 * MiB
SAMPLE_INTERVAL_S = 0.5
MAX_CHAIN_DEPTH = 32

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE_VALUE = c.c_void_p(-1).value

JOB_OBJECT_LIMIT_NAMES = (
    (0x0001, "WORKINGSET"),
    (0x0002, "PROCESS_TIME"),
    (0x0004, "JOB_TIME"),
    (0x0008, "ACTIVE_PROCESS"),
    (0x0010, "AFFINITY"),
    (0x0020, "PRIORITY_CLASS"),
    (0x0040, "PRESERVE_JOB_TIME"),
    (0x0080, "SCHEDULING_CLASS"),
    (0x0100, "PROCESS_MEMORY"),
    (0x0200, "JOB_MEMORY"),
    (0x0400, "DIE_ON_UNHANDLED_EXCEPTION"),
    (0x0800, "BREAKAWAY_OK"),
    (0x1000, "SILENT_BREAKAWAY_OK"),
    (0x2000, "KILL_ON_JOB_CLOSE"),
    (0x4000, "SUBSET_AFFINITY"),
    (0x8000, "JOB_MEMORY_LOW"),
    (0x10000, "JOB_READ_BYTES"),
    (0x20000, "JOB_WRITE_BYTES"),
    (0x40000, "CPU_RATE_CONTROL"),
    (0x80000, "IO_RATE_CONTROL"),
    (0x100000, "NET_RATE_CONTROL"),
)
JOB_OBJECT_LIMIT_KNOWN_MASK = 0x001FFFFF
JOB_OBJECT_LIMIT_CPU_RATE_CONTROL = 0x00040000  # alias RATE_CONTROL in winnt.h
JOB_OBJECT_LIMIT_IO_RATE_CONTROL = 0x00080000
JOB_OBJECT_LIMIT_NET_RATE_CONTROL = 0x00100000

# JOB_OBJECT_CPU_RATE_CONTROL_* from the local g++ winnt.h (valid flags 0x1f).
CPU_RATE_CONTROL_NAMES = (
    (0x01, "ENABLE"),
    (0x02, "WEIGHT_BASED"),
    (0x04, "HARD_CAP"),
    (0x08, "NOTIFY"),
    (0x10, "MIN_MAX_RATE"),
)
CPU_RATE_CONTROL_VALID_FLAGS = 0x1F
JobObjectCpuRateControlInformation = 15

PDH_CSTATUS_VALID_DATA = 0
PDH_CSTATUS_NEW_DATA = 1
PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_PROCESSOR_PERFORMANCE_COUNTER = r"\Processor Information(_Total)\% Processor Performance"
PDH_PROCESSOR_FREQUENCY_COUNTER = r"\Processor Information(_Total)\Processor Frequency"

PRIORITY_CLASSES = {
    0x40: "idle",
    0x4000: "below_normal",
    0x20: "normal",
    0x8000: "above_normal",
    0x80: "high",
    0x100: "realtime",
}

# Anonymized image classes.  Raw executable names, paths, command lines and
# PIDs never leave this module; anything not in the allowlist becomes "other".
IMAGE_CLASSES = {
    "python": "python",
    "pythonw": "python",
    "py": "python",
    "python3": "python",
    "node": "node",
    "dsh": "dsh",
    "orca": "orca",
    "antigravity": "antigravity",
    "pwsh": "shell",
    "powershell": "shell",
    "cmd": "shell",
    "bash": "shell",
    "sh": "shell",
    "wsl": "shell",
    "windowsterminal": "terminal",
    "openconsole": "terminal",
    "conhost": "terminal",
    "explorer": "explorer",
    "code": "editor",
    "cursor": "editor",
    "msedgewebview2": "webview",
    "msedge": "browser",
    "chrome": "browser",
    "firefox": "browser",
    "brave": "browser",
    "system": "system",
    "idle": "system",
    "registry": "system",
    "memcompression": "system",
    "smss": "system",
    "csrss": "system",
    "wininit": "system",
    "winlogon": "system",
    "services": "system",
    "lsass": "system",
    "svchost": "system",
    "dwm": "system",
    "fontdrvhost": "system",
    "sihost": "system",
    "taskhostw": "system",
    "searchhost": "system",
    "startmenuexperiencehost": "system",
    "shellexperiencehost": "system",
    "textinputhost": "system",
    "ctfmon": "system",
    "audiodg": "system",
    "spoolsv": "system",
}

# ---------------------------------------------------------------- Win32 ABI

kernel32 = c.WinDLL("kernel32", use_last_error=True)
psapi = c.WinDLL("psapi", use_last_error=True)
powrprof = c.WinDLL("powrprof", use_last_error=True)
try:
    pdh = c.WinDLL("pdh", use_last_error=True)
except OSError:
    pdh = None


def _bind(dll, name, restype, argtypes):
    try:
        fn = getattr(dll, name)
    except AttributeError:
        return None
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


CreateJobObjectW = _bind(kernel32, "CreateJobObjectW", c.c_void_p, [c.c_void_p, c.c_wchar_p])
SetInformationJobObject = _bind(kernel32, "SetInformationJobObject", c.c_int,
                                [c.c_void_p, c.c_int, c.c_void_p, c.c_uint32])
AssignProcessToJobObject = _bind(kernel32, "AssignProcessToJobObject", c.c_int, [c.c_void_p, c.c_void_p])
QueryInformationJobObject = _bind(kernel32, "QueryInformationJobObject", c.c_int,
                                  [c.c_void_p, c.c_int, c.c_void_p, c.c_uint32, c.c_void_p])
IsProcessInJob = _bind(kernel32, "IsProcessInJob", c.c_int, [c.c_void_p, c.c_void_p, c.POINTER(c.c_int)])
CloseHandle = _bind(kernel32, "CloseHandle", c.c_int, [c.c_void_p])
OpenProcess = _bind(kernel32, "OpenProcess", c.c_void_p, [c.c_uint32, c.c_int, c.c_uint32])
GetCurrentProcess = _bind(kernel32, "GetCurrentProcess", c.c_void_p, [])
GetCurrentProcessId = _bind(kernel32, "GetCurrentProcessId", c.c_uint32, [])
GetProcessTimes = _bind(kernel32, "GetProcessTimes", c.c_int,
                        [c.c_void_p, c.c_void_p, c.c_void_p, c.c_void_p, c.c_void_p])
GetPriorityClass = _bind(kernel32, "GetPriorityClass", c.c_uint32, [c.c_void_p])
GetProcessAffinityMask = _bind(kernel32, "GetProcessAffinityMask", c.c_int,
                               [c.c_void_p, c.POINTER(c.c_size_t), c.POINTER(c.c_size_t)])
GetProcessInformation = _bind(kernel32, "GetProcessInformation", c.c_int,
                              [c.c_void_p, c.c_int, c.c_void_p, c.c_uint32])
SetProcessInformation = _bind(kernel32, "SetProcessInformation", c.c_int,
                              [c.c_void_p, c.c_int, c.c_void_p, c.c_uint32])
GetSystemTimes = _bind(kernel32, "GetSystemTimes", c.c_int, [c.c_void_p, c.c_void_p, c.c_void_p])
GetSystemPowerStatus = _bind(kernel32, "GetSystemPowerStatus", c.c_int, [c.c_void_p])
QueryProcessCycleTime = _bind(kernel32, "QueryProcessCycleTime", c.c_int,
                              [c.c_void_p, c.POINTER(c.c_uint64)])
GetSystemTimeAsFileTime = _bind(kernel32, "GetSystemTimeAsFileTime", None, [c.c_void_p])
GlobalMemoryStatusEx = _bind(kernel32, "GlobalMemoryStatusEx", c.c_int, [c.c_void_p])
GetActiveProcessorCount = _bind(kernel32, "GetActiveProcessorCount", c.c_uint32, [c.c_uint16])
GetActiveProcessorGroupCount = _bind(kernel32, "GetActiveProcessorGroupCount", c.c_uint16, [])
CreateToolhelp32Snapshot = _bind(kernel32, "CreateToolhelp32Snapshot", c.c_void_p, [c.c_uint32, c.c_uint32])
Process32FirstW = _bind(kernel32, "Process32FirstW", c.c_int, [c.c_void_p, c.c_void_p])
Process32NextW = _bind(kernel32, "Process32NextW", c.c_int, [c.c_void_p, c.c_void_p])
ProcessIdToSessionId = _bind(kernel32, "ProcessIdToSessionId", c.c_int, [c.c_uint32, c.POINTER(c.c_uint32)])
GetProcessMemoryInfo = _bind(psapi, "GetProcessMemoryInfo", c.c_int, [c.c_void_p, c.c_void_p, c.c_uint32])
CallNtPowerInformation = _bind(powrprof, "CallNtPowerInformation", c.c_long,
                               [c.c_int, c.c_void_p, c.c_uint32, c.c_void_p, c.c_uint32])
PdhOpenQueryW = _bind(pdh, "PdhOpenQueryW", c.c_long,
                      [c.c_wchar_p, c.c_size_t, c.POINTER(c.c_void_p)]) if pdh else None
PdhAddEnglishCounterW = _bind(pdh, "PdhAddEnglishCounterW", c.c_long,
                              [c.c_void_p, c.c_wchar_p, c.c_size_t, c.POINTER(c.c_void_p)]) if pdh else None
PdhCollectQueryData = _bind(pdh, "PdhCollectQueryData", c.c_long, [c.c_void_p]) if pdh else None
PdhGetFormattedCounterValue = _bind(pdh, "PdhGetFormattedCounterValue", c.c_long,
                                    [c.c_void_p, c.c_uint32, c.POINTER(c.c_uint32), c.c_void_p]) if pdh else None
PdhCloseQuery = _bind(pdh, "PdhCloseQuery", c.c_long, [c.c_void_p]) if pdh else None


class PROCESS_POWER_THROTTLING_STATE(c.Structure):
    _fields_ = [
        ("Version", c.c_uint32),
        ("ControlMask", c.c_uint32),
        ("StateMask", c.c_uint32),
    ]


PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION = 0x4
ProcessPowerThrottling = 4


class PROCESS_MEMORY_COUNTERS(c.Structure):
    _fields_ = [
        ("cb", c.c_uint32),
        ("PageFaultCount", c.c_uint32),
        ("PeakWorkingSetSize", c.c_size_t),
        ("WorkingSetSize", c.c_size_t),
        ("QuotaPeakPagedPoolUsage", c.c_size_t),
        ("QuotaPagedPoolUsage", c.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", c.c_size_t),
        ("QuotaNonPagedPoolUsage", c.c_size_t),
        ("PagefileUsage", c.c_size_t),
        ("PeakPagefileUsage", c.c_size_t),
    ]


class MEMORYSTATUSEX(c.Structure):
    _fields_ = [
        ("dwLength", c.c_uint32),
        ("dwMemoryLoad", c.c_uint32),
        ("ullTotalPhys", c.c_uint64),
        ("ullAvailPhys", c.c_uint64),
        ("ullTotalPageFile", c.c_uint64),
        ("ullAvailPageFile", c.c_uint64),
        ("ullTotalVirtual", c.c_uint64),
        ("ullAvailVirtual", c.c_uint64),
        ("ullAvailExtendedVirtual", c.c_uint64),
    ]


class SYSTEM_POWER_STATUS(c.Structure):
    _fields_ = [
        ("ACLineStatus", c.c_ubyte),
        ("BatteryFlag", c.c_ubyte),
        ("BatteryLifePercent", c.c_ubyte),
        ("SystemStatusFlag", c.c_ubyte),
        ("BatteryLifeTime", c.c_uint32),
        ("BatteryFullLifeTime", c.c_uint32),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(c.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", c.c_int64),
        ("PerJobUserTimeLimit", c.c_int64),
        ("LimitFlags", c.c_uint32),
        ("MinimumWorkingSetSize", c.c_size_t),
        ("MaximumWorkingSetSize", c.c_size_t),
        ("ActiveProcessLimit", c.c_uint32),
        ("Affinity", c.c_size_t),
        ("PriorityClass", c.c_uint32),
        ("SchedulingClass", c.c_uint32),
    ]


class IO_COUNTERS(c.Structure):
    _fields_ = [
        ("ReadOperationCount", c.c_uint64),
        ("WriteOperationCount", c.c_uint64),
        ("OtherOperationCount", c.c_uint64),
        ("ReadTransferCount", c.c_uint64),
        ("WriteTransferCount", c.c_uint64),
        ("OtherTransferCount", c.c_uint64),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(c.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", c.c_size_t),
        ("JobMemoryLimit", c.c_size_t),
        ("PeakProcessMemoryUsed", c.c_size_t),
        ("PeakJobMemoryUsed", c.c_size_t),
    ]


class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(c.Structure):
    _fields_ = [
        ("TotalUserTime", c.c_int64),
        ("TotalKernelTime", c.c_int64),
        ("ThisPeriodTotalUserTime", c.c_int64),
        ("ThisPeriodTotalKernelTime", c.c_int64),
        ("TotalPageFaultCount", c.c_uint32),
        ("TotalProcesses", c.c_uint32),
        ("ActiveProcesses", c.c_uint32),
        ("TotalTerminatedProcesses", c.c_uint32),
    ]


class _CpuRateMinMax(c.Structure):
    _fields_ = [("MinRate", c.c_uint16), ("MaxRate", c.c_uint16)]


class _CpuRateUnion(c.Union):
    _fields_ = [
        ("CpuRate", c.c_uint32),
        ("Weight", c.c_uint32),
        ("MinMax", _CpuRateMinMax),
    ]


class JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(c.Structure):
    _fields_ = [("ControlFlags", c.c_uint32), ("u", _CpuRateUnion)]


class PDH_FMT_COUNTERVALUE(c.Structure):
    _fields_ = [("CStatus", c.c_uint32), ("doubleValue", c.c_double)]


class PROCESSENTRY32W(c.Structure):
    _fields_ = [
        ("dwSize", c.c_uint32),
        ("cntUsage", c.c_uint32),
        ("th32ProcessID", c.c_uint32),
        ("th32DefaultHeapID", c.c_size_t),
        ("th32ModuleID", c.c_uint32),
        ("cntThreads", c.c_uint32),
        ("th32ParentProcessID", c.c_uint32),
        ("pcPriClassBase", c.c_long),
        ("dwFlags", c.c_uint32),
        ("szExeFile", c.c_wchar * 260),
    ]


# --------------------------------------------------------------- utilities

class TelemetryError(RuntimeError):
    """A read-only telemetry query failed; the message never contains paths."""


def _pseudo_current():
    return c.c_void_p(GetCurrentProcess())


def _win_error(prefix=None):
    code = c.get_last_error()
    try:
        message = c.FormatError(code).strip()
    except Exception:
        message = ""
    text = f"WinError {code}: {message or 'unknown error'}"
    return f"{prefix}: {text}" if prefix else text


def _exc_text(exc):
    if isinstance(exc, OSError) and getattr(exc, "winerror", None) is not None:
        return f"WinError {exc.winerror}: {getattr(exc, 'strerror', '') or exc}"
    if isinstance(exc, OSError):
        return f"{type(exc).__name__}: winerror={getattr(exc, 'winerror', None)} errno={exc.errno} {exc.strerror or ''}".strip()
    return f"{type(exc).__name__}: {exc}"


def checked(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def contain():
    """Same non-inheritable kill-on-close Job as launch.py.

    If the launcher is already in an inherited Job, Windows 8+ nests this new
    Job inside it; no breakaway flag is ever set.
    """
    if c.sizeof(c.c_void_p) != 8:
        raise RuntimeError("requires x64 Python")
    c.set_last_error(0)
    job = CreateJobObjectW(None, None)
    checked(job)
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    c.set_last_error(0)
    checked(SetInformationJobObject(c.c_void_p(job), 9, c.byref(info), c.sizeof(info)))
    c.set_last_error(0)
    checked(AssignProcessToJobObject(c.c_void_p(job), _pseudo_current()))
    handle = c.c_void_p(job)
    global _INNER_JOB
    _INNER_JOB = handle
    return handle


def _classify_image(exe_name):
    if not exe_name:
        return None
    stem = exe_name.strip().lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    return IMAGE_CLASSES.get(stem, "other")


def _file_time_now():
    ft = c.c_uint64()
    GetSystemTimeAsFileTime(c.byref(ft))
    return ft.value


def _safe_env_value(value):
    if value is None:
        return None
    text = str(value)
    if len(text) > 32 or any(ch in text for ch in ("\\", "/", ":")):
        return "<redacted>"
    return text


def _limit_flag_names(flags):
    names = [name for bit, name in JOB_OBJECT_LIMIT_NAMES if flags & bit]
    unknown = int(flags) & ~JOB_OBJECT_LIMIT_KNOWN_MASK
    while unknown:
        lowbit = unknown & -unknown
        names.append(f"UNKNOWN_0x{lowbit:X}")
        unknown ^= lowbit
    return names


def query_cpu_rate_control(job_handle):
    """Read JobObjectCpuRateControlInformation (class 15); never infer from LimitFlags."""
    note = (
        "CPU rate control is queried independently with "
        "QueryInformationJobObject(JobObjectCpuRateControlInformation=15); "
        "LimitFlags bit 0x40000 only marks the CPU rate control feature flag and never "
        "encodes rate/hard-cap/weight values; nested outer Job restrictions are not visible "
        "through a NULL Job handle; this function never calls SetInformationJobObject"
    )
    base = {
        "queriedWith": "QueryInformationJobObject(JobObjectCpuRateControlInformation=15)",
        "validControlFlagsMask": CPU_RATE_CONTROL_VALID_FLAGS,
        "note": note,
    }
    if QueryInformationJobObject is None:
        return {**base, "available": False, "error": "QueryInformationJobObject unavailable"}
    info = JOBOBJECT_CPU_RATE_CONTROL_INFORMATION()
    c.set_last_error(0)
    if not QueryInformationJobObject(job_handle, JobObjectCpuRateControlInformation,
                                     c.byref(info), c.sizeof(info), None):
        return {**base, "available": False,
                "error": _win_error("QueryInformationJobObject(JobObjectCpuRateControlInformation=15)")}
    flags = int(info.ControlFlags)
    raw = int(info.u.CpuRate)
    names = [name for bit, name in CPU_RATE_CONTROL_NAMES if flags & bit]
    unknown_flags = flags & ~CPU_RATE_CONTROL_VALID_FLAGS
    unknown_bits = unknown_flags
    while unknown_bits:
        lowbit = unknown_bits & -unknown_bits
        names.append(f"UNKNOWN_0x{lowbit:X}")
        unknown_bits ^= lowbit
    enabled = bool(flags & 0x01)
    weight_based = bool(flags & 0x02)
    hard_cap = bool(flags & 0x04)
    notify = bool(flags & 0x08)
    min_max = bool(flags & 0x10)
    if not enabled:
        mode = "disabled"
    elif min_max:
        mode = "min_max_rate"
    elif weight_based:
        mode = "weight"
    else:
        mode = "rate"
    rate_raw = rate_percent = weight = min_rate = max_rate = None
    if mode == "min_max_rate":
        min_rate = int(info.u.MinMax.MinRate)
        max_rate = int(info.u.MinMax.MaxRate)
    elif mode == "weight":
        weight = raw
    elif mode == "rate":
        rate_raw = raw
        rate_percent = round(raw / 100.0, 3)
    return {
        **base,
        "available": True,
        "controlFlags": flags,
        "controlFlagsHex": f"0x{flags:x}",
        "controlFlagNames": names,
        "unknownControlFlags": unknown_flags,
        "unknownControlFlagsHex": f"0x{unknown_flags:x}",
        "enabled": enabled,
        "weightBased": weight_based,
        "hardCap": hard_cap,
        "notify": notify,
        "minMaxRate": min_max,
        "mode": mode,
        "rawUnionValue": raw,
        "cpuRateRaw": rate_raw,
        "cpuRatePercent": rate_percent,
        "weight": weight,
        "minRatePercent": min_rate,
        "maxRatePercent": max_rate,
        "units": {
            "cpuRateRaw": "1/100 percent (5000 means 50%)",
            "weight": "relative weight 1..9 expected by Windows docs",
            "minRatePercent/maxRatePercent": "integer percent 0..100",
        },
        "error": None,
    }


def _pdh_hex(status):
    return f"0x{int(status) & 0xFFFFFFFF:08X}"


class PdhProcessorPerformance:
    """Read-only PDH English counters for system % Processor Performance."""

    source = (
        "Windows PDH English counters via PdhAddEnglishCounterW: "
        r"\Processor Information(_Total)\% Processor Performance with PDH_FMT_DOUBLE|PDH_FMT_NOCAP100"
    )

    def __init__(self):
        self.query = None
        self.performance_counter = None
        self.frequency_counter = None
        self.error = None
        self.performance_error = None
        self.frequency_error = None
        self.closed = False
        self.baseline = None
        if pdh is None or PdhOpenQueryW is None:
            self.error = "pdh.dll or PdhOpenQueryW unavailable"
            return
        try:
            query = c.c_void_p()
            status = int(PdhOpenQueryW(None, 0, c.byref(query)))
            if status != 0:
                self.error = f"PdhOpenQueryW PDH_STATUS {_pdh_hex(status)}"
                return
            self.query = query
            perf = c.c_void_p()
            status = int(PdhAddEnglishCounterW(query, PDH_PROCESSOR_PERFORMANCE_COUNTER, 0, c.byref(perf)))
            if status == 0 and perf.value:
                self.performance_counter = perf
            else:
                self.performance_error = f"PdhAddEnglishCounterW(% Processor Performance) PDH_STATUS {_pdh_hex(status)}"
            freq = c.c_void_p()
            status = int(PdhAddEnglishCounterW(query, PDH_PROCESSOR_FREQUENCY_COUNTER, 0, c.byref(freq)))
            if status == 0 and freq.value:
                self.frequency_counter = freq
            else:
                self.frequency_error = f"PdhAddEnglishCounterW(Processor Frequency) PDH_STATUS {_pdh_hex(status)}"
            if self.performance_counter is None:
                self.error = self.performance_error or "performance counter unavailable"
            # First collect establishes the PDH sample baseline; rate counters may be
            # PDH_INVALID_DATA until a second collect.
            self.baseline = self._collect_raw()
        except Exception as exc:
            self.error = _exc_text(exc)
            self.close()

    @property
    def available(self):
        return self.query is not None and self.performance_counter is not None

    def info(self):
        return {
            "available": bool(self.available),
            "source": self.source,
            "counterNames": {
                "performance": PDH_PROCESSOR_PERFORMANCE_COUNTER,
                "frequency": PDH_PROCESSOR_FREQUENCY_COUNTER,
            },
            "counterAvailability": {
                "performance": self.performance_counter is not None,
                "frequency": self.frequency_counter is not None,
                "performanceError": self.performance_error,
                "frequencyError": self.frequency_error,
                "queryError": self.error,
            },
        }

    def _read_counter(self, counter):
        if counter is None:
            return None, None, "counter not added"
        value = PDH_FMT_COUNTERVALUE()
        value_type = c.c_uint32()
        status = int(PdhGetFormattedCounterValue(
            counter, PDH_FMT_DOUBLE | PDH_FMT_NOCAP100, c.byref(value_type), c.byref(value)))
        cstatus = int(value.CStatus)
        if status != 0:
            return None, _pdh_hex(status), f"PdhGetFormattedCounterValue PDH_STATUS {_pdh_hex(status)}"
        if cstatus not in (PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA):
            return None, _pdh_hex(cstatus), f"PDH counter status {_pdh_hex(cstatus)} (sample not yet valid)"
        number = float(value.doubleValue)
        if not math.isfinite(number):
            return None, _pdh_hex(cstatus), "non-finite PDH counter value"
        return number, _pdh_hex(cstatus), None

    def _collect_raw(self):
        reading = {
            "readingAvailable": False,
            "percentPerformance": None,
            "processorFrequencyMhz": None,
            "effectiveMhz": None,
            "performanceStatus": None,
            "processorFrequencyStatus": None,
            "collectStatus": None,
            "error": None,
        }
        if self.query is None:
            reading["error"] = self.error or "PDH query unavailable"
            return reading
        status = int(PdhCollectQueryData(self.query))
        reading["collectStatus"] = _pdh_hex(status)
        if status != 0:
            reading["error"] = f"PdhCollectQueryData PDH_STATUS {_pdh_hex(status)}"
            return reading
        perf, perf_status, perf_error = self._read_counter(self.performance_counter)
        freq, freq_status, freq_error = self._read_counter(self.frequency_counter)
        reading["percentPerformance"] = round(perf, 4) if perf is not None else None
        reading["processorFrequencyMhz"] = round(freq, 4) if freq is not None else None
        reading["performanceStatus"] = perf_status
        reading["processorFrequencyStatus"] = freq_status
        if perf is not None and freq is not None and freq > 0:
            reading["effectiveMhz"] = round(freq * perf / 100.0, 3)
        if perf is not None:
            reading["readingAvailable"] = True
            reading["error"] = None
        else:
            reading["error"] = perf_error or "percent performance unavailable"
        if perf_error or freq_error:
            reading["counterError"] = {
                "performance": perf_error,
                "processorFrequency": freq_error,
            }
        return reading

    def collect(self):
        try:
            return self._collect_raw()
        except Exception as exc:
            return {
                "readingAvailable": False,
                "percentPerformance": None,
                "processorFrequencyMhz": None,
                "effectiveMhz": None,
                "performanceStatus": None,
                "processorFrequencyStatus": None,
                "collectStatus": None,
                "error": _exc_text(exc),
            }

    def close(self):
        if self.query is not None and not self.closed and PdhCloseQuery is not None:
            try:
                PdhCloseQuery(self.query)
            except Exception:
                pass
        self.closed = True
        self.query = None


def _ms_from_100ns(value):
    return round(value / 10000.0, 3)


# --------------------------------------------------------- low-level readers

def process_times(handle):
    times = (c.c_uint64 * 4)()
    c.set_last_error(0)
    ok = GetProcessTimes(handle, c.byref(times, 0), c.byref(times, 8),
                         c.byref(times, 16), c.byref(times, 24))
    if not ok:
        raise TelemetryError(_win_error("GetProcessTimes"))
    kernel, user = times[2], times[3]
    return {
        "creationFileTime": int(times[0]),
        "exitFileTime": int(times[1]),
        "kernelTime100ns": int(kernel),
        "userTime100ns": int(user),
        "kernelMs": _ms_from_100ns(kernel),
        "userMs": _ms_from_100ns(user),
        "cpuMs": _ms_from_100ns(kernel + user),
    }


def process_cycles(handle):
    cycles = c.c_uint64()
    c.set_last_error(0)
    if not QueryProcessCycleTime(handle, c.byref(cycles)):
        raise TelemetryError(_win_error("QueryProcessCycleTime"))
    return int(cycles.value)


def process_memory(handle):
    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = c.sizeof(counters)
    c.set_last_error(0)
    if not GetProcessMemoryInfo(handle, c.byref(counters), c.sizeof(counters)):
        raise TelemetryError(_win_error("GetProcessMemoryInfo"))
    return {
        "pageFaultCount": int(counters.PageFaultCount),
        "peakWorkingSetBytes": int(counters.PeakWorkingSetSize),
        "workingSetBytes": int(counters.WorkingSetSize),
        "quotaPeakPagedPoolBytes": int(counters.QuotaPeakPagedPoolUsage),
        "quotaPagedPoolBytes": int(counters.QuotaPagedPoolUsage),
        "quotaPeakNonPagedPoolBytes": int(counters.QuotaPeakNonPagedPoolUsage),
        "quotaNonPagedPoolBytes": int(counters.QuotaNonPagedPoolUsage),
        "pagefileBytes": int(counters.PagefileUsage),
        "peakPagefileBytes": int(counters.PeakPagefileUsage),
    }


def process_priority(handle):
    c.set_last_error(0)
    value = GetPriorityClass(handle)
    if not value:
        raise TelemetryError(_win_error("GetPriorityClass"))
    name = PRIORITY_CLASSES.get(value)
    return {
        "value": int(value),
        "hex": f"0x{value:x}",
        "name": name,
        "recognized": name is not None,
    }


def process_affinity(handle):
    process_mask = c.c_size_t()
    system_mask = c.c_size_t()
    c.set_last_error(0)
    if not GetProcessAffinityMask(handle, c.byref(process_mask), c.byref(system_mask)):
        raise TelemetryError(_win_error("GetProcessAffinityMask"))
    pm, sm = int(process_mask.value), int(system_mask.value)
    return {
        "processMask": f"0x{pm:x}",
        "processMaskValue": pm,
        "processorCount": pm.bit_count(),
        "systemMask": f"0x{sm:x}",
        "systemMaskValue": sm,
        "systemProcessorCount": sm.bit_count(),
        "scope": "processor group 0 only (GetProcessAffinityMask)",
    }


def process_power_throttling(handle):
    if GetProcessInformation is None:
        raise TelemetryError("GetProcessInformation is unavailable on this Windows build")
    state = PROCESS_POWER_THROTTLING_STATE()
    state.Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION
    c.set_last_error(0)
    if not GetProcessInformation(handle, ProcessPowerThrottling, c.byref(state), c.sizeof(state)):
        raise TelemetryError(_win_error("GetProcessInformation(ProcessPowerThrottling)"))
    control, bits = int(state.ControlMask), int(state.StateMask)
    speed_controlled = bool(control & PROCESS_POWER_THROTTLING_EXECUTION_SPEED)
    timer_controlled = bool(control & PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION)
    if not speed_controlled:
        execution_speed = "systemManaged"
    else:
        execution_speed = "enabled" if bits & PROCESS_POWER_THROTTLING_EXECUTION_SPEED else "disabled"
    return {
        "available": True,
        "version": int(state.Version),
        "controlMask": control,
        "stateMask": bits,
        "controlBits": {
            "executionSpeed": speed_controlled,
            "ignoreTimerResolution": timer_controlled,
        },
        "stateBits": {
            "executionSpeed": (bool(bits & PROCESS_POWER_THROTTLING_EXECUTION_SPEED)
                               if speed_controlled else None),
            "ignoreTimerResolution": (bool(bits & PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION)
                                      if timer_controlled else None),
        },
        "executionSpeed": execution_speed,
        "explicitlyControlled": control != 0,
    }


def write_power_throttling(handle, version, control_mask, state_mask):
    """Set ProcessPowerThrottling on an explicit handle; never raises."""
    if SetProcessInformation is None:
        return {"ok": False, "error": "SetProcessInformation is unavailable on this Windows build"}
    try:
        state = PROCESS_POWER_THROTTLING_STATE(int(version), int(control_mask), int(state_mask))
        c.set_last_error(0)
        if not SetProcessInformation(handle, ProcessPowerThrottling, c.byref(state), c.sizeof(state)):
            return {"ok": False, "error": _win_error("SetProcessInformation(ProcessPowerThrottling)")}
        return {
            "ok": True,
            "requested": {
                "version": int(version),
                "controlMask": int(control_mask),
                "stateMask": int(state_mask),
            },
        }
    except Exception as exc:  # ctypes argument or platform failures
        return {"ok": False, "error": _exc_text(exc)}


def process_in_job(handle, job_handle=None):
    result = c.c_int()
    c.set_last_error(0)
    if not IsProcessInJob(handle, job_handle, c.byref(result)):
        raise TelemetryError(_win_error("IsProcessInJob"))
    return bool(result.value)


def session_id(pid):
    sid = c.c_uint32()
    c.set_last_error(0)
    if not ProcessIdToSessionId(pid, c.byref(sid)):
        raise TelemetryError(_win_error("ProcessIdToSessionId"))
    return int(sid.value)


def snapshot_process(handle, pid=None, include_memory=True, include_cycles=True):
    errors = {}

    def attempt(name, fn):
        try:
            return fn()
        except Exception as exc:
            errors[name] = _exc_text(exc)
            return None

    result = {
        "available": True,
        "times": attempt("times", lambda: process_times(handle)),
        "priorityClass": attempt("priorityClass", lambda: process_priority(handle)),
        "affinity": attempt("affinity", lambda: process_affinity(handle)),
        "powerThrottling": attempt("powerThrottling", lambda: process_power_throttling(handle)),
        "inAnyJob": attempt("inAnyJob", lambda: process_in_job(handle, None)),
        "errors": errors,
        "complete": False,
    }
    if include_memory:
        result["memory"] = attempt("memory", lambda: process_memory(handle))
    if include_cycles:
        result["cycles"] = attempt("cycles", lambda: process_cycles(handle))
    if pid is not None:
        result["sessionId"] = attempt("sessionId", lambda: session_id(pid))
    result["complete"] = not errors
    return result


def _unavailable_process(reason):
    return {"available": False, "error": reason}


# ------------------------------------------------------------- system blocks

def snapshot_system_times():
    try:
        idle, kernel, user = c.c_uint64(), c.c_uint64(), c.c_uint64()
        c.set_last_error(0)
        if not GetSystemTimes(c.byref(idle), c.byref(kernel), c.byref(user)):
            raise TelemetryError(_win_error("GetSystemTimes"))
        return {
            "available": True,
            "idle100ns": int(idle.value),
            "kernel100ns": int(kernel.value),
            "user100ns": int(user.value),
        }
    except Exception as exc:
        return {"available": False, "error": _exc_text(exc)}


def snapshot_system_memory():
    try:
        status = MEMORYSTATUSEX()
        status.dwLength = c.sizeof(status)
        c.set_last_error(0)
        if not GlobalMemoryStatusEx(c.byref(status)):
            raise TelemetryError(_win_error("GlobalMemoryStatusEx"))
        return {
            "available": True,
            "memoryLoadPercent": int(status.dwMemoryLoad),
            "totalPhysBytes": int(status.ullTotalPhys),
            "availPhysBytes": int(status.ullAvailPhys),
            "totalPageFileBytes": int(status.ullTotalPageFile),
            "availPageFileBytes": int(status.ullAvailPageFile),
            "totalVirtualBytes": int(status.ullTotalVirtual),
            "availVirtualBytes": int(status.ullAvailVirtual),
            "availExtendedVirtualBytes": int(status.ullAvailExtendedVirtual),
        }
    except Exception as exc:
        return {"available": False, "error": _exc_text(exc)}


def snapshot_power():
    try:
        status = SYSTEM_POWER_STATUS()
        c.set_last_error(0)
        if not GetSystemPowerStatus(c.byref(status)):
            raise TelemetryError(_win_error("GetSystemPowerStatus"))
        ac_raw = int(status.ACLineStatus)
        flags = int(status.BatteryFlag)
        if flags == 255:
            flag_names = None
        else:
            names = []
            for bit, name in ((1, "high"), (2, "low"), (4, "critical"),
                              (8, "charging"), (128, "no_system_battery")):
                if flags & bit:
                    names.append(name)
            flag_names = names or (["unknown"] if flags == 0 else [])
        percent = int(status.BatteryLifePercent)
        life = int(status.BatteryLifeTime)
        full_life = int(status.BatteryFullLifeTime)
        return {
            "available": True,
            "acLineStatusRaw": ac_raw,
            "acLineStatus": {0: "offline", 1: "online"}.get(ac_raw, "unknown"),
            "acOnline": True if ac_raw == 1 else (False if ac_raw == 0 else None),
            "batteryFlagRaw": flags,
            "batteryFlagNames": flag_names,
            "batteryLifePercent": None if percent == 255 else percent,
            "systemStatusFlag": int(status.SystemStatusFlag),
            "batteryLifeTimeSeconds": None if life == 0xFFFFFFFF else life,
            "batteryFullLifeTimeSeconds": None if full_life == 0xFFFFFFFF else full_life,
        }
    except Exception as exc:
        return {"available": False, "error": _exc_text(exc)}


def snapshot_processor_power():
    try:
        count = os.cpu_count()
        if not count or count <= 0:
            raise TelemetryError("os.cpu_count() unavailable")
        if CallNtPowerInformation is None:
            raise TelemetryError("CallNtPowerInformation unavailable")
        buf = (c.c_uint32 * (6 * count))()
        c.set_last_error(0)
        status = CallNtPowerInformation(11, None, 0, c.byref(buf), c.sizeof(buf))
        if status != 0:
            raise TelemetryError(f"CallNtPowerInformation(11) NTSTATUS 0x{status & 0xFFFFFFFF:08X}")
        per = []
        for index in range(count):
            base = index * 6
            per.append({
                "number": int(buf[base]),
                "maxMhz": int(buf[base + 1]),
                "currentMhz": int(buf[base + 2]),
                "mhzLimit": int(buf[base + 3]),
                "maxIdleState": int(buf[base + 4]),
                "currentIdleState": int(buf[base + 5]),
            })
        currents = [p["currentMhz"] for p in per]
        maxes = [p["maxMhz"] for p in per]
        limits = [p["mhzLimit"] for p in per]
        ratios = [limit / maxmhz for limit, maxmhz in zip(limits, maxes) if maxmhz > 0]
        return {
            "available": True,
            "source": "CallNtPowerInformation(ProcessorInformation=11)",
            "processorEntries": len(per),
            "avgCurrentMhz": round(statistics.fmean(currents), 2),
            "minCurrentMhz": min(currents),
            "maxCurrentMhz": max(currents),
            "avgMaxMhz": round(statistics.fmean(maxes), 2),
            "avgMhzLimit": round(statistics.fmean(limits), 2),
            "minMhzLimit": min(limits),
            "minLimitRatio": round(min(ratios), 4) if ratios else None,
            "perProcessor": per,
            "note": "OS-reported logical-processor frequency snapshot; not a hardware cycle counter",
        }
    except Exception as exc:
        return {"available": False, "error": _exc_text(exc)}


def snapshot_process_table():
    snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot is None or snapshot == INVALID_HANDLE_VALUE or snapshot == 0:
        return {"available": False, "error": _win_error("CreateToolhelp32Snapshot"),
                "processes": {}, "processCount": None, "threadCount": None}
    processes = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = c.sizeof(entry)
        c.set_last_error(0)
        ok = Process32FirstW(c.c_void_p(snapshot), c.byref(entry))
        if not ok:
            return {"available": False, "error": _win_error("Process32FirstW"),
                    "processes": {}, "processCount": None, "threadCount": None}
        while ok:
            processes[int(entry.th32ProcessID)] = {
                "ppid": int(entry.th32ParentProcessID),
                "threads": int(entry.cntThreads),
                "category": _classify_image(entry.szExeFile),
            }
            c.set_last_error(0)
            ok = Process32NextW(c.c_void_p(snapshot), c.byref(entry))
        return {
            "available": True,
            "processes": processes,
            "processCount": len(processes),
            "threadCount": sum(p["threads"] for p in processes.values()),
        }
    finally:
        CloseHandle(c.c_void_p(snapshot))


def snapshot_power_environment(moment, t0):
    return {
        "moment": moment,
        "capturedAtElapsedMs": round((time.perf_counter() - t0) * 1000, 3),
        "systemTimes": snapshot_system_times(),
        "power": snapshot_power(),
        "processorPower": snapshot_processor_power(),
        "systemMemory": snapshot_system_memory(),
    }


# ------------------------------------------------------------ Job telemetry

def query_job_handle(job_handle, label, t0):
    """Query limits/accounting for an explicit Job handle or NULL (calling job)."""
    result = {
        "label": label,
        "queriedAtElapsedMs": round((time.perf_counter() - t0) * 1000, 3),
        "queryTarget": "NULL (Job associated with calling process)" if job_handle is None else "explicit Job handle",
        "available": True,
        "errors": {},
    }
    errors = result["errors"]

    extended = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    c.set_last_error(0)
    if QueryInformationJobObject(job_handle, 9, c.byref(extended), c.sizeof(extended), None):
        basic = extended.BasicLimitInformation
        flags = int(basic.LimitFlags)
        result["limits"] = {
            "limitFlags": flags,
            "limitFlagsHex": f"0x{flags:x}",
            "limitFlagNames": _limit_flag_names(flags),
            "knownLimitFlagsMask": f"0x{JOB_OBJECT_LIMIT_KNOWN_MASK:x}",
            "unknownLimitFlags": flags & ~JOB_OBJECT_LIMIT_KNOWN_MASK,
            "unknownLimitFlagsHex": f"0x{flags & ~JOB_OBJECT_LIMIT_KNOWN_MASK:x}",
            "killOnJobClose": bool(flags & 0x2000),
            "breakawayOk": bool(flags & 0x0800),
            "silentBreakawayOk": bool(flags & 0x1000),
            "dieOnUnhandledException": bool(flags & 0x0400),
            "activeProcess": bool(flags & 0x0008),
            "affinity": bool(flags & 0x0010),
            "priorityClass": bool(flags & 0x0020),
            "preserveJobTime": bool(flags & 0x0040),
            "schedulingClass": bool(flags & 0x0080),
            "processMemory": bool(flags & 0x0100),
            "jobMemory": bool(flags & 0x0200),
            "jobTime": bool(flags & 0x0004),
            "processTime": bool(flags & 0x0002),
            "workingset": bool(flags & 0x0001),
            "subsetAffinity": bool(flags & 0x4000),
            "jobMemoryLow": bool(flags & 0x8000),
            "jobReadBytes": bool(flags & 0x10000),
            "jobWriteBytes": bool(flags & 0x20000),
            "cpuRateControlFlag": bool(flags & JOB_OBJECT_LIMIT_CPU_RATE_CONTROL),
            "ioRateControlFlag": bool(flags & JOB_OBJECT_LIMIT_IO_RATE_CONTROL),
            "netRateControlFlag": bool(flags & JOB_OBJECT_LIMIT_NET_RATE_CONTROL),
            "perProcessUserTimeLimit100ns": int(basic.PerProcessUserTimeLimit),
            "perJobUserTimeLimit100ns": int(basic.PerJobUserTimeLimit),
            "minimumWorkingSetSizeBytes": int(basic.MinimumWorkingSetSize),
            "maximumWorkingSetSizeBytes": int(basic.MaximumWorkingSetSize),
            "activeProcessLimit": int(basic.ActiveProcessLimit),
            "affinityMask": f"0x{int(basic.Affinity):x}",
            "affinityMaskValue": int(basic.Affinity),
            "priorityClassValue": int(basic.PriorityClass),
            "priorityClassName": PRIORITY_CLASSES.get(int(basic.PriorityClass)),
            "priorityClassHex": f"0x{int(basic.PriorityClass):x}",
            "schedulingClass": int(basic.SchedulingClass),
            "processMemoryLimitBytes": int(extended.ProcessMemoryLimit),
            "jobMemoryLimitBytes": int(extended.JobMemoryLimit),
            "peakProcessMemoryUsedBytes": int(extended.PeakProcessMemoryUsed),
            "peakJobMemoryUsedBytes": int(extended.PeakJobMemoryUsed),
            "ioCounters": {
                "readOperationCount": int(extended.IoInfo.ReadOperationCount),
                "writeOperationCount": int(extended.IoInfo.WriteOperationCount),
                "otherOperationCount": int(extended.IoInfo.OtherOperationCount),
                "readTransferCount": int(extended.IoInfo.ReadTransferCount),
                "writeTransferCount": int(extended.IoInfo.WriteTransferCount),
                "otherTransferCount": int(extended.IoInfo.OtherTransferCount),
            },
            "note": (
                "LimitFlags names only; CPU rate/cap/weight values are not encoded here and "
                "are queried independently via jobs.*.cpuRateControl (class 15)"
            ),
        }
    else:
        errors["limits"] = _win_error("QueryInformationJobObject(JobObjectExtendedLimitInformation=9)")

    accounting = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
    c.set_last_error(0)
    if QueryInformationJobObject(job_handle, 1, c.byref(accounting), c.sizeof(accounting), None):
        result["accounting"] = {
            "totalUserTimeMs": _ms_from_100ns(accounting.TotalUserTime),
            "totalKernelTimeMs": _ms_from_100ns(accounting.TotalKernelTime),
            "thisPeriodTotalUserTimeMs": _ms_from_100ns(accounting.ThisPeriodTotalUserTime),
            "thisPeriodTotalKernelTimeMs": _ms_from_100ns(accounting.ThisPeriodTotalKernelTime),
            "totalPageFaultCount": int(accounting.TotalPageFaultCount),
            "totalProcesses": int(accounting.TotalProcesses),
            "activeProcesses": int(accounting.ActiveProcesses),
            "totalTerminatedProcesses": int(accounting.TotalTerminatedProcesses),
        }
    else:
        errors["accounting"] = _win_error("QueryInformationJobObject(JobObjectBasicAccountingInformation=1)")

    result["cpuRateControl"] = query_cpu_rate_control(job_handle)

    if errors:
        result["available"] = False
        if len(errors) == 1:
            result["error"] = next(iter(errors.values()))
    return result


def collect_inherited_job(t0):
    """Must be called before contain() creates/assigns the inner Job."""
    handle = _pseudo_current()
    result = {
        "queriedBeforeInnerJob": True,
        "queriedAtElapsedMs": round((time.perf_counter() - t0) * 1000, 3),
        "queryTarget": "NULL (Job associated with calling process)",
        "membership": None,
    }
    try:
        in_job = process_in_job(handle, None)
        result["membership"] = {"available": True, "inAnyJob": in_job}
    except Exception as exc:
        result["membership"] = {"available": False, "inAnyJob": None, "error": _exc_text(exc)}
        result.update({"available": False, "error": result["membership"]["error"],
                       "limits": None, "accounting": None,
                       "cpuRateControl": {"available": False,
                                          "error": "not queried: inherited Job membership check failed"}})
        return result
    if not in_job:
        result.update({
            "available": True,
            "applicable": False,
            "reason": "calling process is not in a Job; no inherited Job limits exist",
            "limits": None,
            "accounting": None,
            "cpuRateControl": {"available": True, "applicable": False,
                               "reason": "not in a Job; CPU rate control does not apply"},
            "scopeNote": "calling process is not in a Job",
        })
        return result
    queried = query_job_handle(None, "inherited", t0)
    result.update(queried)
    result["queriedBeforeInnerJob"] = True
    result["applicable"] = True
    result["scopeNote"] = (
        "QueryInformationJobObject(NULL, ...) targets the Job associated with the calling "
        "process (innermost inherited Job when nested); outer nested Job limits and CPU rate "
        "controls are not visible through the NULL handle; only the calling process's own "
        "inherited Job is reported"
    )
    if not queried.get("available"):
        errors = queried.get("errors", {})
        result["error"] = "; ".join(f"{k}: {v}" for k, v in errors.items()) or queried.get("error")
    return result


# ------------------------------------------------------------ process chain

def build_process_chain(child_pid, child_handle, t0):
    launcher_pid = int(GetCurrentProcessId())
    launcher_handle = _pseudo_current()
    table_result = snapshot_process_table()
    table = table_result.get("processes", {}) if table_result.get("available") else {}
    entries_spec = [(child_pid, "child", child_handle, False)]
    if launcher_pid != child_pid:
        entries_spec.append((launcher_pid, "launcher", launcher_handle, False))
    termination = None
    truncated = False
    if not table_result.get("available"):
        termination = "process table unavailable"
    else:
        launcher_info = table.get(launcher_pid)
        if launcher_info is None:
            termination = "launcher pid missing from process table"
        else:
            next_pid = launcher_info["ppid"]
            seen = {child_pid, launcher_pid}
            depth = 0
            while True:
                if next_pid == 0:
                    termination = "pid 0 (root)"
                    break
                if next_pid in seen:
                    termination = "cycle or repeated pid"
                    break
                info = table.get(next_pid)
                if info is None:
                    termination = "parent pid not present in process table"
                    break
                if depth >= MAX_CHAIN_DEPTH:
                    termination = "maximum ancestor depth reached"
                    truncated = True
                    break
                depth += 1
                seen.add(next_pid)
                entries_spec.append((next_pid, f"ancestor-{depth}", None, True))
                next_pid = info["ppid"]
    now_ft = _file_time_now()
    entries = []
    for index, (pid, relation, handle, owned) in enumerate(entries_spec):
        errors = {}
        opened = handle
        if opened is None:
            c.set_last_error(0)
            raw = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if raw:
                opened = c.c_void_p(raw)
                owned = True
            else:
                errors["openProcess"] = _win_error(f"OpenProcess({relation})")
        info = table.get(pid, {})
        category = info.get("category")
        if category is None and table_result.get("available"):
            errors["category"] = "image name unavailable from process table"
        snapshot = snapshot_process(opened, pid=pid, include_memory=False,
                                    include_cycles=False) if opened is not None else {
            "available": False,
            "error": errors.get("openProcess", "handle unavailable"),
            "errors": {},
        }
        for key, value in snapshot.get("errors", {}).items():
            errors[key] = value
        if not snapshot.get("available"):
            errors["process"] = snapshot.get("error")
        times = snapshot.get("times") if snapshot.get("available") else None
        age_ms = None
        if times and now_ft >= times["creationFileTime"]:
            age_ms = round((now_ft - times["creationFileTime"]) / 10000.0, 3)
        token = f"p{index}"
        parent_token = f"p{index + 1}" if index + 1 < len(entries_spec) else None
        entry = {
            "token": token,
            "relation": relation,
            "parentToken": parent_token,
            "category": category,
            "ageMsAtObservation": age_ms,
            "threadCount": info.get("threads"),
            "sessionId": snapshot.get("sessionId") if snapshot.get("available") else None,
            "priorityClass": snapshot.get("priorityClass") if snapshot.get("available") else None,
            "affinity": snapshot.get("affinity") if snapshot.get("available") else None,
            "powerThrottling": snapshot.get("powerThrottling") if snapshot.get("available") else None,
            "inAnyJob": snapshot.get("inAnyJob") if snapshot.get("available") else None,
            "errors": errors,
            "complete": not errors,
        }
        if relation == "child":
            try:
                entry["inInnerJob"] = process_in_job(opened, _INNER_JOB) if opened is not None else None
            except Exception as exc:
                entry["inInnerJob"] = None
                errors["inInnerJob"] = _exc_text(exc)
                entry["complete"] = False
        elif relation == "launcher":
            try:
                entry["inInnerJob"] = process_in_job(opened, _INNER_JOB) if opened is not None else None
            except Exception as exc:
                entry["inInnerJob"] = None
                errors["inInnerJob"] = _exc_text(exc)
                entry["complete"] = False
        entries.append(entry)
        if owned and opened is not None:
            CloseHandle(opened)
    return {
        "available": True,
        "anonymization": (
            "PIDs are replaced by tokens p0..pN; executable names are reduced to the "
            "allowlisted coarse category (or other); paths, command lines, user names "
            "and window titles are never recorded"
        ),
        "entries": entries,
        "entryCount": len(entries),
        "chainTermination": termination,
        "truncated": truncated,
        "processCountStart": table_result.get("processCount"),
        "threadCountStart": table_result.get("threadCount"),
        "processTableError": table_result.get("error") if not table_result.get("available") else None,
    }


# ----------------------------------------------------- launch.py sample loop

def sample(process):
    """Exact sampling semantics of launch.py (rows and budgets stay unchanged).

    ``cur[4]`` is PeakWorkingSetSize, matching launch.py's raw buffer index
    ``memory[1]`` on x64.  The original code passed an 80-byte zeroed buffer;
    here the struct is populated with cb/sizeof so the same fields are filled.
    """
    handle = c.c_void_p(process._handle)
    idle, kernel, user = [c.c_uint64() for _ in range(3)]
    checked(GetSystemTimes(c.byref(idle), c.byref(kernel), c.byref(user)))
    times = (c.c_uint64 * 4)()
    checked(GetProcessTimes(handle, c.byref(times, 0), c.byref(times, 8),
                            c.byref(times, 16), c.byref(times, 24)))
    memory = PROCESS_MEMORY_COUNTERS()
    memory.cb = c.sizeof(memory)
    checked(GetProcessMemoryInfo(handle, c.byref(memory), c.sizeof(memory)))
    power = SYSTEM_POWER_STATUS()
    ac = power.ACLineStatus if GetSystemPowerStatus(c.byref(power)) else 255
    cpus = os.cpu_count()
    mhz = None
    if cpus and CallNtPowerInformation is not None:
        freq = (c.c_uint32 * (6 * cpus))()
        if CallNtPowerInformation(11, None, 0, c.byref(freq), c.sizeof(freq)) == 0:
            mhz = round(sum(freq[2::6]) / cpus)
    return (time.perf_counter(), kernel.value + user.value, idle.value,
            times[2] + times[3], int(memory.PeakWorkingSetSize), mhz, ac)


# -------------------------------------------------- ExecutionSpeed switch

def plan_execution_speed_disable(requested, before_state):
    if not requested:
        return {"apply": False, "reason": "not_requested"}
    if not isinstance(before_state, dict) or not before_state.get("available"):
        error = before_state.get("error") if isinstance(before_state, dict) else "pre-state unavailable"
        return {"apply": False, "reason": f"pre_state_unavailable: {error}"}
    return {"apply": True, "reason": None}


def base_intervention_record(requested):
    return {
        "name": "disable_execution_speed_throttle",
        "switch": "--disable-execution-speed",
        "requested": bool(requested),
        "target": "child process only (Popen handle); launcher and ancestors untouched",
        "policy": (
            "default is no write; when requested, refuse unless read-only pre-state succeeds "
            "and child membership in the inner kill-on-close Job is confirmed; restore saved "
            "state in finally before releasing the child handle"
        ),
        "semantics": {
            "appliesAfterPopen": True,
            "preSpawnNotAffected": True,
            "targetScope": "child process handle only; launcher and ancestors are never modified",
            "clearedOnProcessExit": True,
            "liveRestore": (
                "in finally, saved pre-state is written back before termination when the child "
                "is still alive and verified by readback"
            ),
            "postExitRestore": (
                "if the child already exited, Windows has already cleared this per-process "
                "state; restore is still attempted and read back, and the pre-restore state is "
                "recorded to distinguish exit-clear from live restore"
            ),
        },
        "available": True,
        "applied": False,
        "refused": False,
        "reason": None,
        "before": {"available": False, "error": "child not spawned yet"},
        "plan": None,
        "applyCall": None,
        "afterApply": None,
        "verified": None,
        "appliedAtMs": None,
        "childAliveAtApply": None,
        "savedState": None,
        "restore": None,
        "reversible": None,
    }


def apply_intervention(record, child_handle, membership_ok, begin):
    """Query child QoS and optionally request ExecutionSpeed disable (child only)."""
    try:
        record["before"] = process_power_throttling(child_handle)
    except Exception as exc:
        record["before"] = {"available": False, "error": _exc_text(exc)}
    if not record["requested"]:
        record["reason"] = "not_requested"
        return record
    if membership_ok is not True:
        record["refused"] = True
        record["reason"] = "child membership in inner Job was not confirmed"
        return record
    plan = plan_execution_speed_disable(True, record["before"])
    record["plan"] = plan
    if not plan["apply"]:
        record["refused"] = True
        record["reason"] = plan["reason"]
        return record
    before = record["before"]
    saved = {
        "version": int(before.get("version", PROCESS_POWER_THROTTLING_CURRENT_VERSION)),
        "controlMask": int(before["controlMask"]),
        "stateMask": int(before["stateMask"]),
    }
    record["savedState"] = saved
    apply_call = write_power_throttling(
        child_handle, PROCESS_POWER_THROTTLING_CURRENT_VERSION,
        PROCESS_POWER_THROTTLING_EXECUTION_SPEED, 0)
    record["applyCall"] = apply_call
    if not apply_call.get("ok"):
        record["refused"] = True
        record["reason"] = f"OS rejected SetProcessInformation: {apply_call.get('error')}"
        return record
    record["applied"] = True
    record["appliedAtMs"] = round((time.perf_counter() - begin) * 1000, 3)
    try:
        after = process_power_throttling(child_handle)
    except Exception as exc:
        after = {"available": False, "error": _exc_text(exc)}
    record["afterApply"] = after
    record["verified"] = bool(after.get("available") and after.get("executionSpeed") == "disabled")
    if not record["verified"]:
        record["verificationWarning"] = "SetProcessInformation succeeded but readback did not verify executionSpeed=disabled"
    return record


def restore_intervention(record, child_handle, child_alive, begin):
    if not record.get("applied"):
        return
    if record.get("restore") is not None:
        return
    saved = record.get("savedState")
    if not saved:
        record["restore"] = {"attempted": False, "reason": "saved pre-state missing"}
        record["reversible"] = False
        return
    at_ms = round((time.perf_counter() - begin) * 1000, 3) if begin is not None else None
    try:
        state_before_restore = process_power_throttling(child_handle)
    except Exception as exc:
        state_before_restore = {"available": False, "error": _exc_text(exc)}
    call = write_power_throttling(child_handle, saved["version"],
                                  saved["controlMask"], saved["stateMask"])
    try:
        after = process_power_throttling(child_handle)
    except Exception as exc:
        after = {"available": False, "error": _exc_text(exc)}
    matches = bool(
        after.get("available")
        and after.get("controlMask") == saved["controlMask"]
        and after.get("stateMask") == saved["stateMask"]
    )
    exit_cleared = None
    if not child_alive and state_before_restore.get("available"):
        exit_cleared = state_before_restore.get("executionSpeed") != "disabled"
    record["restore"] = {
        "attempted": True,
        "atMs": at_ms,
        "childAliveAtRestore": bool(child_alive),
        "restoreMode": "live" if child_alive else "post_exit",
        "stateBeforeRestore": state_before_restore,
        "exitClearedStateObserved": exit_cleared,
        "call": call,
        "stateAfter": after,
        "matchesBefore": matches,
    }
    record["reversible"] = bool(call.get("ok") and matches)


# ----------------------------------------------------------- telemetry loop

def init_child_telemetry(telemetry, child, child_pid, begin, t0):
    handle = c.c_void_p(child._handle)
    telemetry["childStart"] = snapshot_process(handle, pid=child_pid)
    try:
        membership_ok = process_in_job(handle, _INNER_JOB)
    except Exception as exc:
        membership_ok = None
        telemetry["childMembership"] = {"available": False, "inInnerJob": None,
                                        "error": _exc_text(exc)}
    else:
        telemetry["childMembership"] = {"available": True, "inInnerJob": membership_ok,
                                        "checkedAtMs": round((time.perf_counter() - begin) * 1000, 3)}
    telemetry["lifecycle"].append("child_membership_checked")
    apply_intervention(telemetry["intervention"], handle, membership_ok, begin)
    if telemetry["intervention"].get("applied"):
        try:
            telemetry["intervention"]["childAliveAtApply"] = child.poll() is None
        except Exception:
            telemetry["intervention"]["childAliveAtApply"] = None
    if telemetry["intervention"]["requested"]:
        if telemetry["intervention"]["applied"]:
            telemetry["lifecycle"].append("execution_speed_disable_applied")
        elif telemetry["intervention"]["refused"]:
            telemetry["lifecycle"].append("execution_speed_disable_refused")
        else:
            telemetry["lifecycle"].append("execution_speed_disable_not_applied")
    else:
        telemetry["lifecycle"].append("execution_speed_disable_not_requested")
    try:
        chain = build_process_chain(child_pid, handle, t0)
    except Exception as exc:
        chain = {"available": False, "error": _exc_text(exc),
                 "entries": [], "entryCount": 0,
                 "processCountStart": None, "threadCountStart": None}
    telemetry["chain"] = chain
    telemetry["lifecycle"].append("process_chain_collected")
    start = telemetry["childStart"]
    cycles = start.get("cycles") if isinstance(start, dict) and start.get("available") else None
    times = start.get("times") if isinstance(start, dict) and start.get("available") else None
    telemetry["cycle"] = {
        "available": cycles is not None,
        "start": cycles,
        "end": None,
        "delta": None,
        "startCpu100ns": times["kernelTime100ns"] + times["userTime100ns"] if times else None,
        "endCpu100ns": None,
        "error": start.get("errors", {}).get("cycles") if isinstance(start, dict) else None,
        "prevCycles": cycles,
        "prevCpu100ns": (times["kernelTime100ns"] + times["userTime100ns"]) if times else None,
    }
    return handle


def observe_loop_sample(telemetry, child_handle, ms, cur):
    """One read-only cycle-counter and PDH read per launch.py sample; never raises."""
    query = telemetry.get("pdh")
    if query is not None:
        try:
            reading = query.collect()
            rows = telemetry["pdhRows"]
            if len(rows) < 2000:
                rows.append([
                    ms,
                    reading.get("percentPerformance"),
                    reading.get("processorFrequencyMhz"),
                    reading.get("effectiveMhz"),
                    reading.get("performanceStatus"),
                    reading.get("processorFrequencyStatus"),
                ])
        except Exception as exc:
            if len(telemetry["pdhRows"]) < 2000:
                telemetry["pdhRows"].append([ms, None, None, None, None, None])
            telemetry["pdhError"] = telemetry.get("pdhError") or _exc_text(exc)
    cycle = telemetry["cycle"]
    series = telemetry["cycleSamples"]
    try:
        cycles = process_cycles(child_handle)
    except Exception as exc:
        if cycle.get("error") is None:
            cycle["error"] = _exc_text(exc)
        cycle["available"] = False
        if len(series["errors"]) < 8:
            series["errors"].append({"ms": ms, "error": _exc_text(exc)})
        return
    if not cycle.get("available"):
        # First successful read after an earlier failure: start a new baseline.
        cycle.update({"available": True, "start": cycles,
                      "startCpu100ns": int(cur[3])})
        cycle["prevCycles"] = cycles
        cycle["prevCpu100ns"] = int(cur[3])
        return
    prev_cycles = cycle.get("prevCycles")
    prev_cpu = cycle.get("prevCpu100ns")
    cpu_now = int(cur[3])
    delta = None
    cpu_delta_ms = None
    cycles_per_cpu_second = None
    if prev_cycles is not None:
        delta = int(cycles) - int(prev_cycles)
        if prev_cpu is not None:
            cpu_delta_100ns = cpu_now - int(prev_cpu)
            cpu_delta_ms = round(cpu_delta_100ns / 10000.0, 3)
            if cpu_delta_100ns > 0 and delta >= 0:
                cycles_per_cpu_second = int(round(delta / (cpu_delta_100ns / 10_000_000.0)))
                # 100ns -> seconds: cpu_delta_100ns / 10^7
    series["rows"].append([
        ms,
        delta,
        cpu_delta_ms,
        cycles_per_cpu_second,
        int(cur[4]),
    ])
    cycle["prevCycles"] = int(cycles)
    cycle["prevCpu100ns"] = cpu_now
    cycle["last"] = int(cycles)


def finalize_child_telemetry(telemetry, child, child_pid, begin):
    handle = c.c_void_p(child._handle)
    telemetry["childEnd"] = snapshot_process(handle, pid=child_pid)
    cycle = telemetry["cycle"]
    cycle["wallMs"] = telemetry.get("outerWallMs")
    end = telemetry["childEnd"]
    if end.get("available") and end.get("cycles") is not None:
        cycle["end"] = end["cycles"]
        if cycle.get("start") is not None:
            cycle["delta"] = end["cycles"] - cycle["start"]
            cycle["available"] = True
            times = end.get("times")
            if times:
                end_cpu = times["kernelTime100ns"] + times["userTime100ns"]
                cycle["endCpu100ns"] = end_cpu
                start_cpu = cycle.get("startCpu100ns")
                if start_cpu is not None and cycle.get("delta") is not None:
                    cpu_delta = end_cpu - start_cpu
                    cycle["cpuDeltaMs"] = round(cpu_delta / 10000.0, 3)
                    if cpu_delta > 0:
                        cycle["cyclesPerCpuSecond"] = int(
                            round(cycle["delta"] / (cpu_delta / 10_000_000.0)))
                    wall_seconds = (cycle.get("wallMs") or 0) / 1000.0
                    if wall_seconds > 0:
                        cycle["cyclesPerWallSecond"] = int(round(cycle["delta"] / wall_seconds))
        else:
            cycle["error"] = cycle.get("error") or "start cycle counter unavailable"
            cycle["available"] = False
    else:
        errors = end.get("errors", {}) if isinstance(end, dict) else {}
        cycle["error"] = cycle.get("error") or errors.get("cycles") or "end cycle counter unavailable"
        cycle["available"] = False
    telemetry["post"] = snapshot_power_environment("post", telemetry["runT0"])
    if telemetry.get("pdh") is not None and telemetry.get("pdhEnd") is None:
        try:
            telemetry["pdhEnd"] = telemetry["pdh"].collect()
        except Exception as exc:
            telemetry["pdhEnd"] = {"readingAvailable": False, "error": _exc_text(exc)}
    table_end = snapshot_process_table()
    telemetry["processTableEnd"] = {
        "available": table_end.get("available"),
        "processCount": table_end.get("processCount"),
        "threadCount": table_end.get("threadCount"),
        "error": table_end.get("error"),
    }
    try:  # inner Job final state while handle is still alive
        telemetry["innerJobEnd"] = query_job_handle(
            _INNER_JOB, "inner", telemetry["runT0"])
    except Exception as exc:
        telemetry["innerJobEnd"] = {"available": False, "error": _exc_text(exc)}
    telemetry["lifecycle"].append("telemetry_finalized")


# ------------------------------------------------------------- env document

def _system_times_delta(pre, post):
    st0 = pre.get("systemTimes") if pre else None
    st1 = post.get("systemTimes") if post else None
    if not st0 or not st0.get("available") or not st1 or not st1.get("available"):
        return {"available": False, "error": "system times snapshot unavailable"}
    idle = st1["idle100ns"] - st0["idle100ns"]
    kernel = st1["kernel100ns"] - st0["kernel100ns"]
    user = st1["user100ns"] - st0["user100ns"]
    total = kernel + user
    wall_ms = None
    if pre.get("capturedAtElapsedMs") is not None and post.get("capturedAtElapsedMs") is not None:
        wall_ms = round(post["capturedAtElapsedMs"] - pre["capturedAtElapsedMs"], 3)
    return {
        "available": True,
        "wallMs": wall_ms,
        "idleMs": _ms_from_100ns(idle),
        "kernelMs": _ms_from_100ns(kernel),
        "userMs": _ms_from_100ns(user),
        "busyPercent": round(100.0 * (1.0 - idle / total), 2) if total > 0 else None,
    }


def _power_summary(pre, post):
    start = pre.get("power") if pre else None
    end = post.get("power") if post else None
    return {
        "start": start if start is not None else {"available": False, "error": "pre snapshot unavailable"},
        "end": end if end is not None else {"available": False, "error": "post snapshot unavailable"},
        "temperature": {
            "available": False,
            "value": None,
            "reason": "not sampled: no documented unprivileged user-mode Windows CPU temperature API is used by this module; unknown",
        },
        "packagePower": {
            "available": False,
            "value": None,
            "reason": "not sampled: no documented unprivileged user-mode Windows CPU package power API is used by this module; unknown",
        },
        "frequencyLimitProxy": {
            "available": bool(
                pre and pre.get("processorPower", {}).get("available")
                and post and post.get("processorPower", {}).get("available")),
            "source": "CallNtPowerInformation(ProcessorInformation=11): MhzLimit, MaxMhz, CurrentMhz",
            "start": pre.get("processorPower") if pre else None,
            "end": post.get("processorPower") if post else None,
            "note": "OS-reported frequency cap/current-Mhz proxy; not a temperature or package-power measurement",
        },
    }


def _effective_frequency_document(telemetry):
    query = telemetry.get("pdh")
    error = telemetry.get("pdhError")
    if query is not None:
        info = query.info()
        counter_avail = info.get("counterAvailability", {})
        query_error = error or counter_avail.get("queryError")
    else:
        info = {
            "available": False,
            "source": PdhProcessorPerformance.source,
            "counterNames": {
                "performance": PDH_PROCESSOR_PERFORMANCE_COUNTER,
                "frequency": PDH_PROCESSOR_FREQUENCY_COUNTER,
            },
            "counterAvailability": {
                "performance": False,
                "frequency": False,
                "performanceError": error or "PDH query not initialized",
                "frequencyError": None,
                "queryError": error or "PDH query not initialized",
            },
        }
        counter_avail = info["counterAvailability"]
        query_error = error or "PDH query not initialized"
    start = telemetry.get("pdhStart") or {
        "readingAvailable": False, "percentPerformance": None,
        "processorFrequencyMhz": None, "effectiveMhz": None,
        "error": error or "start reading not collected"}
    end = telemetry.get("pdhEnd") or {
        "readingAvailable": False, "percentPerformance": None,
        "processorFrequencyMhz": None, "effectiveMhz": None,
        "error": error or "end reading not collected"}
    rows = telemetry.get("pdhRows") or []
    percents, freqs, effective = [], [], []
    for reading in (start, end):
        if reading.get("percentPerformance") is not None:
            percents.append(float(reading["percentPerformance"]))
        if reading.get("processorFrequencyMhz") is not None:
            freqs.append(float(reading["processorFrequencyMhz"]))
        if reading.get("effectiveMhz") is not None:
            effective.append(float(reading["effectiveMhz"]))
    for row in rows:
        if len(row) >= 4:
            if row[1] is not None:
                percents.append(float(row[1]))
            if row[2] is not None:
                freqs.append(float(row[2]))
            if row[3] is not None:
                effective.append(float(row[3]))
    available = bool(percents)
    if not available and error is None:
        error = (counter_avail.get("performanceError") or query_error
                 or end.get("error") or start.get("error")
                 or "no valid % Processor Performance reading (PDH rate counters need two collects)")
    def stats(values):
        if not values:
            return {"count": 0, "median": None, "min": None, "max": None}
        return {
            "count": len(values),
            "median": round(statistics.median(values), 4),
            "min": round(min(values), 4),
            "max": round(max(values), 4),
        }
    return {
        "available": available,
        "kind": "systemPdhProcessorPerformance",
        "source": PdhProcessorPerformance.source,
        "counterNames": info.get("counterNames"),
        "counterAvailability": counter_avail,
        "queryError": query_error,
        "start": start,
        "end": end,
        "samples": {
            "columns": ["ms", "percentPerformance", "processorFrequencyMhz",
                        "effectiveMhz", "performanceStatus", "processorFrequencyStatus"],
            "rows": rows,
            "rowCount": len(rows),
        },
        "summary": {
            "percentPerformance": stats(percents),
            "processorFrequencyMhz": stats(freqs),
            "effectiveMhz": stats(effective),
        },
        "error": None if available else error,
        "note": (
            "PDH % Processor Performance is an OS performance-counter estimate relative to "
            "nominal; Processor Frequency is an OS-reported MHz counter; effectiveMhz is derived "
            "only when both are valid (processorFrequencyMhz * percentPerformance / 100); none "
            "is a hardware clock/temperature/package-power measurement; QueryProcessCycleTime / "
            "CPU-time ratios stay cycle proxies, not effective frequency; read-only PDH query, "
            "no PDH or system settings are modified"
        ),
    }


def _background_load(telemetry):
    rows = telemetry.get("sampleRows") or []
    pre = telemetry.get("pre")
    post = telemetry.get("post")
    chain = telemetry.get("chain") or {}
    block = {
        "available": bool(rows),
        "sampleCount": len(rows),
        "samples": rows,
        "columns": ["ms", "busyPercent", "ownPercent", "peakWorkingSetBytes", "avgCurrentMhz", "acLineStatus"],
        "busyMedianPercent": None,
        "ownMedianPercent": None,
        "residualMedianPp": None,
        "residualMaxPp": None,
        "residualSustained10MaxPp": None,
        "residualSustained10WindowCount": 0,
        "competingLoadRule": {
            "windowSamples": 10,
            "thresholdPp": 40.0,
            "exceeded": None,
            "rule": "max 10-sample mean of (busyPercent - ownPercent) >= 40 triggers competing load in #355 diagnostics",
            "note": "interference screen only; does not rule out short contention",
        },
        "acLostObserved": any(row[5] == 0 for row in rows),
        "systemTimesDelta": _system_times_delta(pre, post),
        "processCountStart": chain.get("processCountStart"),
        "threadCountStart": chain.get("threadCountStart"),
        "processCountEnd": (telemetry.get("processTableEnd") or {}).get("processCount"),
        "threadCountEnd": (telemetry.get("processTableEnd") or {}).get("threadCount"),
    }
    if not rows:
        block["reason"] = "no samples were collected"
        return block
    busy = [row[1] for row in rows]
    own = [row[2] for row in rows]
    residual = [b - o for b, o in zip(busy, own)]
    block["busyMedianPercent"] = round(statistics.median(busy), 2)
    block["ownMedianPercent"] = round(statistics.median(own), 2)
    block["residualMedianPp"] = round(statistics.median(residual), 2)
    block["residualMaxPp"] = round(max(residual), 2)
    windows = [sum(residual[i - 9:i + 1]) / 10.0 for i in range(9, len(residual))]
    if windows:
        block["residualSustained10WindowCount"] = len(windows)
        block["residualSustained10MaxPp"] = round(max(windows), 2)
        block["competingLoadRule"]["exceeded"] = any(w >= 40.0 for w in windows)
    else:
        block["competingLoadRule"]["reason"] = "fewer than 10 samples"
    return block


def build_env_document(telemetry):
    pre = telemetry.get("pre")
    post = telemetry.get("post")
    child_start = telemetry.get("childStart") or {"available": False, "error": "not collected"}
    child_end = telemetry.get("childEnd") or {"available": False, "error": "not collected"}
    cycle = telemetry.get("cycle") or {"available": False, "error": "not collected"}
    cycle_public = {
        "available": bool(cycle.get("available")),
        "kind": "cycleCounterProxy",
        "isEffectiveFrequency": False,
        "start": cycle.get("start"),
        "end": cycle.get("end"),
        "delta": cycle.get("delta"),
        "cpuDeltaMs": cycle.get("cpuDeltaMs"),
        "wallMs": telemetry.get("outerWallMs"),
        "cyclesPerCpuSecond": cycle.get("cyclesPerCpuSecond"),
        "cyclesPerWallSecond": cycle.get("cyclesPerWallSecond"),
        "error": cycle.get("error"),
        "interpretation": (
            "QueryProcessCycleTime delta divided by process CPU time; a machine-local "
            "cycle-count proxy for the same process, NOT an effective frequency and not an OS "
            "core-clock reading; see top-level effectiveFrequency for the separate read-only "
            "PDH % Processor Performance diagnostic"
        ),
    }
    if not cycle_public["available"] and cycle_public.get("error") is None:
        cycle_public["error"] = "cycle counter unavailable"
    series = telemetry.get("cycleSamples") or {}
    launch = telemetry.get("launch") or {}
    launcher_process = telemetry.get("launcherProcess") or {"available": False, "error": "not collected"}
    launcher_process = dict(launcher_process)
    launcher_process["token"] = "p1" if (telemetry.get("chain") or {}).get("entryCount", 0) >= 2 else None
    chain = telemetry.get("chain") or {"available": False, "error": "not collected", "entries": []}
    env_doc = {
        "schema": SCHEMA,
        "status": telemetry.get("status", "error"),
        "error": telemetry.get("runError"),
        "args": {"order": telemetry.get("order"), "mode": telemetry.get("mode"),
                 "arm": telemetry.get("arm")},
        "lifecycle": telemetry.get("lifecycle", []),
        "machine": telemetry.get("machine") or {"available": False, "error": "not collected"},
        "launcher": {
            "platform": sys.platform,
            "arch": "x64" if c.sizeof(c.c_void_p) == 8 else "unknown",
            "pythonVersion": platform.python_version(),
            "windowsBuild": platform.version(),
            "cpuCount": os.cpu_count(),
            "runWallMs": telemetry.get("runWallMs"),
            "startedAtMs": telemetry.get("startedAtMs"),
            "outerWallMs": telemetry.get("outerWallMs"),
            "exitCode": telemetry.get("exitCode"),
            "cpuMs": telemetry.get("cpuMs"),
            "env": telemetry.get("envInfo") or {"available": False, "error": "environment setup not completed"},
            "process": launcher_process,
            "budget": {
                "wallMsLimit": BUDGET_MS,
                "peakWorkingSetBytesLimit": WORKING_SET_BUDGET,
                "logBytesLimit": LOG_BUDGET,
                "sampleIntervalMs": round(SAMPLE_INTERVAL_S * 1000, 3),
                "scope": "enforced by launcher in the 0.5 s sampling loop, same as launch.py",
                "budgetExceeded": telemetry.get("budgetExceeded", False),
                "acLostDetected": telemetry.get("acLostDetected", False),
            },
        },
        "processChain": chain,
        "jobs": {
            "inherited": telemetry.get("inheritedJob") or {"available": False, "error": "not collected"},
            "inner": {
                "createdByLauncher": True,
                "nonInheritable": True,
                "killOnJobClose": True,
                "requestedLimitFlags": 0x2000,
                "requestedLimitFlagNames": ["KILL_ON_JOB_CLOSE"],
                "start": telemetry.get("innerJobStart") or {"available": False, "error": "not collected"},
                "end": telemetry.get("innerJobEnd") or {"available": False, "error": "not collected"},
            },
            "childMembership": telemetry.get("childMembership") or {"available": False, "error": "not checked"},
            "visibilityNote": (
                "inherited Job query uses the NULL handle (Job associated with calling process; "
                "innermost inherited Job when nested); outer nested Job limits and CPU rate "
                "controls are not visible through NULL; CPU rate control is queried separately "
                "via JobObjectCpuRateControlInformation(15) and is never inferred from LimitFlags"
            ),
        },
        "interventions": {
            "executionSpeedThrottleDisable": telemetry.get("intervention") or base_intervention_record(False),
        },
        "child": {
            "processToken": "p0",
            "start": child_start,
            "end": child_end,
            "cycles": cycle_public,
            "cycleSamples": {
                "columns": ["ms", "cycleDelta", "cpuDeltaMs", "cyclesPerCpuSecond", "peakWorkingSetBytes"],
                "rows": series.get("rows", []),
                "rowCount": len(series.get("rows", [])),
                "errors": series.get("errors", []),
            },
            "memory": {
                "start": child_start.get("memory") if isinstance(child_start, dict) else None,
                "end": child_end.get("memory") if isinstance(child_end, dict) else None,
            },
        },
        "power": _power_summary(pre, post),
        "effectiveFrequency": _effective_frequency_document(telemetry),
        "backgroundLoad": _background_load(telemetry),
        "systemMemory": {
            "start": pre.get("systemMemory") if pre else {"available": False, "error": "pre snapshot unavailable"},
            "end": post.get("systemMemory") if post else {"available": False, "error": "post snapshot unavailable"},
        },
        "result": {
            "status": telemetry.get("status", "error"),
            "error": telemetry.get("runError"),
            "exitCode": telemetry.get("exitCode"),
            "outerWallMs": telemetry.get("outerWallMs"),
            "cpuMs": telemetry.get("cpuMs"),
            "launchJsonWritten": bool(telemetry.get("launchJsonWritten")),
            "budgetExceeded": bool(telemetry.get("budgetExceeded")),
            "acLostDetected": bool(telemetry.get("acLostDetected")),
        },
    }
    return env_doc


def machine_static():
    result = {
        "available": True,
        "platform": sys.platform,
        "arch": "x64" if c.sizeof(c.c_void_p) == 8 else "unknown",
        "pythonVersion": platform.python_version(),
        "pythonImplementation": platform.python_implementation(),
        "windowsBuild": platform.version(),
        "windowsRelease": platform.release(),
        "cpuCountLogical": os.cpu_count(),
        "activeProcessorCount": None,
        "processorGroupCount": None,
        "errors": {},
    }
    try:
        if GetActiveProcessorCount is not None:
            result["activeProcessorCount"] = int(GetActiveProcessorCount(0xFFFF))
    except Exception as exc:
        result["errors"]["activeProcessorCount"] = _exc_text(exc)
    try:
        if GetActiveProcessorGroupCount is not None:
            result["processorGroupCount"] = int(GetActiveProcessorGroupCount())
    except Exception as exc:
        result["errors"]["processorGroupCount"] = _exc_text(exc)
    if result["errors"]:
        result["available"] = False
        result["error"] = "; ".join(f"{k}: {v}" for k, v in result["errors"].items())
    return result


def _env_report(applied_env):
    isolated_keys = ("CLEARROLL_TEST_DATA_DIR", "APPDATA", "LOCALAPPDATA",
                     "WEBVIEW2_USER_DATA_FOLDER", "TEMP", "TMP")
    removed_keys = ("CLEARROLL_RETOUCH_CACHE_DIR", "CLEARROLL_ORT_DIR", "SPEKTRALAB_ORT_DIR",
                    "CLEARROLL_SEGMENTATION_MODEL", "SPEKTRALAB_SEGMENTATION_MODEL",
                    "CLEARROLL_ORT_EP", "SPEKTRALAB_ORT_EP")
    inherited = {
        key: _safe_env_value(os.environ.get(key))
        for key in ("CLEARROLL_ORT_THREADS", "SPEKTRALAB_ORT_THREADS", "CLEARROLL_ORT_OPT_LEVEL")
    }
    child_env = {
        key: _safe_env_value(applied_env.get(key))
        for key in ("CLEARROLL_ORT_THREADS", "SPEKTRALAB_ORT_THREADS", "CLEARROLL_ORT_OPT_LEVEL",
                    "CLEARROLL_ORT_EP", "SPEKTRALAB_ORT_EP")
    }
    return {
        "available": True,
        "inheritedOrtKnobs": inherited,
        "childAppliedOrtKnobs": child_env,
        "isolatedDirectoryKeys": list(isolated_keys),
        "removedKeys": list(removed_keys),
        "note": "only ORT knob values are recorded; no environment paths or unrelated variables are stored",
    }


def _public_error(exc, redactions):
    if isinstance(exc, OSError):
        winerror = getattr(exc, "winerror", None)
        errno = getattr(exc, "errno", None)
        text = f"{type(exc).__name__} (winerror={winerror}, errno={errno}): {exc.strerror or ''}".strip()
    elif isinstance(exc, RuntimeError) and str(exc):
        text = str(exc)
    else:
        text = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    for token in redactions:
        if token:
            text = text.replace(token, "<redacted>")
            text = text.replace(token.replace("\\", "/"), "<redacted>")
    return text


# -------------------------------------------------------------------- run

_INNER_JOB = None


def run(exe, ort, model, inputs, output, order, mode, arm, disable_execution_speed=False,
        *, on_sample=None):
    if c.sizeof(c.c_void_p) != 8:
        raise RuntimeError("requires x64 Python")
    t0 = time.perf_counter()
    telemetry = {
        "runT0": t0,
        "order": order,
        "mode": mode,
        "arm": arm,
        "lifecycle": [],
        "status": "error",
        "runError": None,
        "inheritedJob": None,
        "innerJobStart": None,
        "innerJobEnd": None,
        "childMembership": None,
        "machine": machine_static(),
        "launcherProcess": None,
        "envInfo": None,
        "pre": None,
        "post": None,
        "childStart": None,
        "childEnd": None,
        "chain": None,
        "intervention": base_intervention_record(disable_execution_speed),
        "cycle": {"available": False, "error": "not started"},
        "cycleSamples": {
            "columns": ["ms", "cycleDelta", "cpuDeltaMs", "cyclesPerCpuSecond", "peakWorkingSetBytes"],
            "rows": [],
            "errors": [],
        },
        "sampleRows": [],
        "pdh": None,
        "pdhStart": None,
        "pdhEnd": None,
        "pdhRows": [],
        "pdhError": None,
        "processTableEnd": None,
        "startedAtMs": None,
        "outerWallMs": None,
        "exitCode": None,
        "cpuMs": None,
        "launchJsonWritten": False,
        "budgetExceeded": False,
        "acLostDetected": False,
    }
    lifecycle = telemetry["lifecycle"]
    # 1. Inherited Job must be queried before the inner Job exists/changes NULL.
    telemetry["inheritedJob"] = collect_inherited_job(t0)
    lifecycle.append("inherited_job_queried_before_inner_job")
    # 2. Same non-inheritable kill-on-close inner Job as launch.py.
    inner_job = contain()
    lifecycle.append("inner_job_created_and_launcher_assigned")
    telemetry["innerJobStart"] = query_job_handle(inner_job, "inner", t0)
    work = Path(output)
    data = work / "data"
    data.mkdir()
    redactions = [str(work), str(Path.home())]
    child = None
    begin = None
    rows = telemetry["sampleRows"]
    prev = None
    try:
        env = os.environ.copy()
        for key in ("CLEARROLL_TEST_DATA_DIR", "APPDATA", "LOCALAPPDATA",
                    "WEBVIEW2_USER_DATA_FOLDER", "TEMP", "TMP"):
            dest = work / key
            dest.mkdir()
            env[key] = str(dest)
        for key in ("CLEARROLL_RETOUCH_CACHE_DIR", "CLEARROLL_ORT_DIR", "SPEKTRALAB_ORT_DIR",
                    "CLEARROLL_SEGMENTATION_MODEL", "SPEKTRALAB_SEGMENTATION_MODEL",
                    "CLEARROLL_ORT_EP", "SPEKTRALAB_ORT_EP"):
            env.pop(key, None)
        if env.get("CLEARROLL_ORT_OPT_LEVEL") not in (None, "", "basic"):
            raise RuntimeError("requires production BASIC")
        env["CLEARROLL_ORT_EP"] = "cpu"
        if arm != "A":
            env["CLEARROLL_ORT_THREADS"] = {"A24": "24", "B": "12"}[arm]
        telemetry["envInfo"] = _env_report(env)
        lifecycle.append("environment_isolated")
        try:
            telemetry["launcherProcess"] = snapshot_process(_pseudo_current(),
                                                             pid=int(GetCurrentProcessId()))
        except Exception as exc:
            telemetry["launcherProcess"] = _unavailable_process(_exc_text(exc))
        try:
            telemetry["pdh"] = PdhProcessorPerformance()
            telemetry["pdhStart"] = telemetry["pdh"].baseline
        except Exception as exc:
            telemetry["pdhError"] = _exc_text(exc)
        telemetry["pre"] = snapshot_power_environment("pre", t0)
        lifecycle.append("pre_launch_snapshot")
        with (work / "native.log").open("xb") as log:
            started = time.time_ns() // 1_000_000
            begin = time.perf_counter()
            child = subprocess.Popen(
                [exe, ort, model, inputs, str(data), order, mode],
                cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT)
            telemetry["startedAtMs"] = started
            lifecycle.append("child_spawned")
            child_pid = int(child.pid)
            try:
                child_handle = init_child_telemetry(telemetry, child, child_pid, begin, t0)
            except Exception as exc:
                lifecycle.append("child_telemetry_init_failed")
                telemetry["cycle"]["error"] = _exc_text(exc)
                child_handle = c.c_void_p(child._handle)
            try:
                prev = sample(child)
                while child.poll() is None:
                    try:
                        child.wait(timeout=SAMPLE_INTERVAL_S)
                    except subprocess.TimeoutExpired:
                        pass
                    cur = sample(child)
                    ms = round((cur[0] - begin) * 1000, 3)
                    dt = cur[1] - prev[1]
                    if dt > 0:
                        busy = 100 * (1 - (cur[2] - prev[2]) / dt)
                        own = 100 * (cur[3] - prev[3]) / dt
                        rows.append([ms, round(busy, 2), round(own, 2), cur[4], cur[5], cur[6]])
                        try:
                            observe_loop_sample(telemetry, child_handle, ms, cur)
                        except Exception as exc:
                            errors = telemetry["cycleSamples"]["errors"]
                            if len(errors) < 8:
                                errors.append({"ms": ms, "error": _exc_text(exc)})
                    if on_sample:
                        on_sample(begin, rows, cur)
                    if ms > BUDGET_MS or cur[4] > WORKING_SET_BUDGET or log.tell() > LOG_BUDGET:
                        telemetry["budgetExceeded"] = True
                        raise RuntimeError("process budget exceeded")
                    if prev[6] == 0 or cur[6] == 0:
                        telemetry["acLostDetected"] = True
                        raise RuntimeError("AC lost")
                    prev = cur
                lifecycle.append("samples_collected")
                if child.returncode:
                    raise RuntimeError(f"probe exit {child.returncode}, see native.log")
            finally:
                elapsed = (time.perf_counter() - begin) * 1000
                telemetry["outerWallMs"] = elapsed
                record = telemetry["intervention"]
                try:
                    alive = child.poll() is None
                except Exception:
                    alive = False
                restore_intervention(record, c.c_void_p(child._handle), alive, begin)
                if record.get("applied"):
                    lifecycle.append("execution_speed_restore_attempted")
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
                    lifecycle.append("child_killed_by_launcher")
                else:
                    lifecycle.append("child_exited")
                record = dict(
                    startedAtMs=started,
                    outerWallMs=elapsed,
                    exitCode=child.returncode,
                    cpuMs=prev[3] / 10000 if rows else None,
                    samples=rows,
                )
                (work / "launch.json").write_text(json.dumps(record), encoding="utf-8")
                telemetry["launchJsonWritten"] = True
                telemetry["exitCode"] = child.returncode
                telemetry["cpuMs"] = record["cpuMs"]
                lifecycle.append("launch_json_written")
                try:
                    finalize_child_telemetry(telemetry, child, child_pid, begin)
                except Exception as exc:
                    telemetry["finalizeError"] = _exc_text(exc)
        telemetry["status"] = "ok"
    except BaseException as exc:
        telemetry["runError"] = _public_error(exc, redactions)
        telemetry["status"] = "error"
        if isinstance(exc, RuntimeError) and str(exc) == "process budget exceeded":
            telemetry["budgetExceeded"] = True
        if isinstance(exc, RuntimeError) and str(exc) == "AC lost":
            telemetry["acLostDetected"] = True
        error_to_raise = exc
    else:
        error_to_raise = None
    finally:
        telemetry["runWallMs"] = round((time.perf_counter() - t0) * 1000, 3)
        if telemetry.get("innerJobEnd") is None and _INNER_JOB is not None:
            try:
                telemetry["innerJobEnd"] = query_job_handle(_INNER_JOB, "inner", t0)
            except Exception:
                pass
        # Child end snapshot if the probe finished before the inner finally ran.
        if child is not None and telemetry.get("childEnd") is None and begin is not None:
            try:
                intervention = telemetry["intervention"]
                restore_intervention(intervention, c.c_void_p(child._handle),
                                     child.poll() is None, begin)
                finalize_child_telemetry(telemetry, child, int(child.pid), begin)
            except Exception as exc:
                telemetry["finalizeError"] = _exc_text(exc)
        if begin is not None and telemetry.get("outerWallMs") is None:
            telemetry["outerWallMs"] = round((time.perf_counter() - begin) * 1000, 3)
        if telemetry.get("pdh") is not None and telemetry.get("pdhEnd") is None:
            try:
                telemetry["pdhEnd"] = telemetry["pdh"].collect()
            except Exception as exc:
                telemetry["pdhEnd"] = {"readingAvailable": False, "error": _exc_text(exc)}
        doc = build_env_document(telemetry)
        try:
            (work / "env.json").write_text(
                json.dumps(doc, ensure_ascii=True, indent=1) + "\n", encoding="utf-8")
        finally:
            if telemetry.get("pdh") is not None:
                telemetry["pdh"].close()
    if error_to_raise is not None:
        raise error_to_raise


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Diagnostic drop-in replacement for launch.py with env.json telemetry.")
    parser.add_argument("exe", help="probe executable")
    parser.add_argument("ort", help="ORT DLL directory")
    parser.add_argument("model", help="ISNet ONNX model path")
    parser.add_argument("inputs", help="two synthetic .f32 inputs directory")
    parser.add_argument("output", help="fresh output directory (must already exist)")
    parser.add_argument("order", help="12-char input order string")
    parser.add_argument("mode", help="probe mode")
    parser.add_argument("arm", help="arm A, A24 or B")
    parser.add_argument(
        "--disable-execution-speed", action="store_true",
        help="opt-in: request PROCESS_POWER_THROTTLING_EXECUTION_SPEED disable on the "
             "child only, verified by readback and restored from the saved pre-state")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    run(args.exe, args.ort, args.model, args.inputs, args.output,
        args.order, args.mode, args.arm, disable_execution_speed=args.disable_execution_speed)
