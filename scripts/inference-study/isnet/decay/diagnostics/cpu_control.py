"""Bounded, non-ORT sustained CPU control for the ISNet decay diagnostics.

Standalone (no probe, no ORT, no third-party packages)::

    python -B diagnostics/cpu_control.py --out <fresh-dir> --seconds <0.1..240> --workers <1..logical-cpus>

The launcher puts itself in a non-inheritable kill-on-close Job (nested inside
any inherited Job; it never breaks away), spawns ``--workers`` pure-Python
CPU-bound worker processes, samples system/worker load every ~0.5 s using the
same six-column row layout as launch.py, enforces wall-clock, working-set,
log-size and AC bounds, and writes ``cpu_control.json`` plus per-worker
``worker-N.json`` / ``worker-N.log`` files into the fresh output directory.

Each worker also creates its own nested kill-on-close Job, so a worker cannot
outlive the launcher even if invoked directly.  No user or system settings are
modified (priority, affinity and power throttling are only observed).
This is a negative/positive sustained-load control; it is not an ISNet run and
does not claim any causal effect.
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

SCHEMA = "clearroll-isnet-decay-cpu-control/1"
WORKER_SCHEMA = "clearroll-isnet-decay-cpu-control-worker/1"
MiB = 1 << 20
MASK64 = (1 << 64) - 1
BATCH_ITERATIONS = 2048
SAMPLE_INTERVAL_S = 0.5
MIN_SECONDS = 0.1
MAX_SECONDS = 240.0
WORKING_SET_BUDGET = 6144 * MiB
LOG_BUDGET = 2 * MiB
MAX_WORKERS_CAP = 256
SAMPLE_COLUMNS = ["ms", "busyPercent", "ownPercent", "peakWorkingSetBytes",
                  "avgCurrentMhz", "acLineStatus"]
BUCKET_INTERVAL_MS = 1000
BUCKET_COLUMNS = ["bucket", "targetMs", "elapsedMs", "processCpuMs", "iterations",
                  "deltaElapsedMs", "deltaCpuMs", "deltaIterations",
                  "iterationsPerCpuSecond", "partial"]
PDH_CSTATUS_VALID_DATA = 0
PDH_CSTATUS_NEW_DATA = 1
PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_PROCESSOR_PERFORMANCE_COUNTER = r"\Processor Information(_Total)\% Processor Performance"
PDH_PROCESSOR_FREQUENCY_COUNTER = r"\Processor Information(_Total)\Processor Frequency"
JobObjectCpuRateControlInformation = 15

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
GetCurrentProcess = _bind(kernel32, "GetCurrentProcess", c.c_void_p, [])
GetProcessTimes = _bind(kernel32, "GetProcessTimes", c.c_int,
                        [c.c_void_p, c.c_void_p, c.c_void_p, c.c_void_p, c.c_void_p])
GetPriorityClass = _bind(kernel32, "GetPriorityClass", c.c_uint32, [c.c_void_p])
GetProcessAffinityMask = _bind(kernel32, "GetProcessAffinityMask", c.c_int,
                               [c.c_void_p, c.POINTER(c.c_size_t), c.POINTER(c.c_size_t)])
GetProcessInformation = _bind(kernel32, "GetProcessInformation", c.c_int,
                              [c.c_void_p, c.c_int, c.c_void_p, c.c_uint32])
GetSystemTimes = _bind(kernel32, "GetSystemTimes", c.c_int, [c.c_void_p, c.c_void_p, c.c_void_p])
GetSystemPowerStatus = _bind(kernel32, "GetSystemPowerStatus", c.c_int, [c.c_void_p])
QueryProcessCycleTime = _bind(kernel32, "QueryProcessCycleTime", c.c_int,
                              [c.c_void_p, c.POINTER(c.c_uint64)])
GlobalMemoryStatusEx = _bind(kernel32, "GlobalMemoryStatusEx", c.c_int, [c.c_void_p])
GetActiveProcessorCount = _bind(kernel32, "GetActiveProcessorCount", c.c_uint32, [c.c_uint16])
GetActiveProcessorGroupCount = _bind(kernel32, "GetActiveProcessorGroupCount", c.c_uint16, [])
CreateToolhelp32Snapshot = _bind(kernel32, "CreateToolhelp32Snapshot", c.c_void_p, [c.c_uint32, c.c_uint32])
Process32FirstW = _bind(kernel32, "Process32FirstW", c.c_int, [c.c_void_p, c.c_void_p])
Process32NextW = _bind(kernel32, "Process32NextW", c.c_int, [c.c_void_p, c.c_void_p])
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
    _fields_ = [("Version", c.c_uint32), ("ControlMask", c.c_uint32), ("StateMask", c.c_uint32)]


class PROCESS_MEMORY_COUNTERS(c.Structure):
    _fields_ = [
        ("cb", c.c_uint32), ("PageFaultCount", c.c_uint32),
        ("PeakWorkingSetSize", c.c_size_t), ("WorkingSetSize", c.c_size_t),
        ("QuotaPeakPagedPoolUsage", c.c_size_t), ("QuotaPagedPoolUsage", c.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", c.c_size_t), ("QuotaNonPagedPoolUsage", c.c_size_t),
        ("PagefileUsage", c.c_size_t), ("PeakPagefileUsage", c.c_size_t),
    ]


class MEMORYSTATUSEX(c.Structure):
    _fields_ = [
        ("dwLength", c.c_uint32), ("dwMemoryLoad", c.c_uint32),
        ("ullTotalPhys", c.c_uint64), ("ullAvailPhys", c.c_uint64),
        ("ullTotalPageFile", c.c_uint64), ("ullAvailPageFile", c.c_uint64),
        ("ullTotalVirtual", c.c_uint64), ("ullAvailVirtual", c.c_uint64),
        ("ullAvailExtendedVirtual", c.c_uint64),
    ]


class SYSTEM_POWER_STATUS(c.Structure):
    _fields_ = [
        ("ACLineStatus", c.c_ubyte), ("BatteryFlag", c.c_ubyte),
        ("BatteryLifePercent", c.c_ubyte), ("SystemStatusFlag", c.c_ubyte),
        ("BatteryLifeTime", c.c_uint32), ("BatteryFullLifeTime", c.c_uint32),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(c.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", c.c_int64), ("PerJobUserTimeLimit", c.c_int64),
        ("LimitFlags", c.c_uint32), ("MinimumWorkingSetSize", c.c_size_t),
        ("MaximumWorkingSetSize", c.c_size_t), ("ActiveProcessLimit", c.c_uint32),
        ("Affinity", c.c_size_t), ("PriorityClass", c.c_uint32), ("SchedulingClass", c.c_uint32),
    ]


class IO_COUNTERS(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(c.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", c.c_size_t), ("JobMemoryLimit", c.c_size_t),
        ("PeakProcessMemoryUsed", c.c_size_t), ("PeakJobMemoryUsed", c.c_size_t),
    ]


class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(c.Structure):
    _fields_ = [
        ("TotalUserTime", c.c_int64), ("TotalKernelTime", c.c_int64),
        ("ThisPeriodTotalUserTime", c.c_int64), ("ThisPeriodTotalKernelTime", c.c_int64),
        ("TotalPageFaultCount", c.c_uint32), ("TotalProcesses", c.c_uint32),
        ("ActiveProcesses", c.c_uint32), ("TotalTerminatedProcesses", c.c_uint32),
    ]


class _CpuRateMinMax(c.Structure):
    _fields_ = [("MinRate", c.c_uint16), ("MaxRate", c.c_uint16)]


class _CpuRateUnion(c.Union):
    _fields_ = [("CpuRate", c.c_uint32), ("Weight", c.c_uint32), ("MinMax", _CpuRateMinMax)]


class JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(c.Structure):
    _fields_ = [("ControlFlags", c.c_uint32), ("u", _CpuRateUnion)]


class PDH_FMT_COUNTERVALUE(c.Structure):
    _fields_ = [("CStatus", c.c_uint32), ("doubleValue", c.c_double)]


class PROCESSENTRY32W(c.Structure):
    _fields_ = [
        ("dwSize", c.c_uint32), ("cntUsage", c.c_uint32),
        ("th32ProcessID", c.c_uint32), ("th32DefaultHeapID", c.c_size_t),
        ("th32ModuleID", c.c_uint32), ("cntThreads", c.c_uint32),
        ("th32ParentProcessID", c.c_uint32), ("pcPriClassBase", c.c_long),
        ("dwFlags", c.c_uint32), ("szExeFile", c.c_wchar * 260),
    ]


PRIORITY_CLASSES = {0x40: "idle", 0x4000: "below_normal", 0x20: "normal",
                    0x8000: "above_normal", 0x80: "high", 0x100: "realtime"}
JOB_OBJECT_LIMIT_NAMES = (
    (0x0001, "WORKINGSET"), (0x0002, "PROCESS_TIME"), (0x0004, "JOB_TIME"),
    (0x0008, "ACTIVE_PROCESS"), (0x0010, "AFFINITY"), (0x0020, "PRIORITY_CLASS"),
    (0x0040, "PRESERVE_JOB_TIME"), (0x0080, "SCHEDULING_CLASS"),
    (0x0100, "PROCESS_MEMORY"), (0x0200, "JOB_MEMORY"),
    (0x0400, "DIE_ON_UNHANDLED_EXCEPTION"), (0x0800, "BREAKAWAY_OK"),
    (0x1000, "SILENT_BREAKAWAY_OK"), (0x2000, "KILL_ON_JOB_CLOSE"),
    (0x4000, "SUBSET_AFFINITY"), (0x8000, "JOB_MEMORY_LOW"),
    (0x10000, "JOB_READ_BYTES"), (0x20000, "JOB_WRITE_BYTES"),
    (0x40000, "CPU_RATE_CONTROL"), (0x80000, "IO_RATE_CONTROL"),
    (0x100000, "NET_RATE_CONTROL"),
)
JOB_OBJECT_LIMIT_KNOWN_MASK = 0x001FFFFF
JOB_OBJECT_LIMIT_CPU_RATE_CONTROL = 0x00040000
JOB_OBJECT_LIMIT_IO_RATE_CONTROL = 0x00080000
JOB_OBJECT_LIMIT_NET_RATE_CONTROL = 0x00100000
CPU_RATE_CONTROL_NAMES = (
    (0x01, "ENABLE"), (0x02, "WEIGHT_BASED"), (0x04, "HARD_CAP"),
    (0x08, "NOTIFY"), (0x10, "MIN_MAX_RATE"),
)
CPU_RATE_CONTROL_VALID_FLAGS = 0x1F
INVALID_HANDLE_VALUE = c.c_void_p(-1).value
_INNER_JOB = None


def _limit_flag_names(flags):
    names = [name for bit, name in JOB_OBJECT_LIMIT_NAMES if flags & bit]
    unknown = int(flags) & ~JOB_OBJECT_LIMIT_KNOWN_MASK
    while unknown:
        lowbit = unknown & -unknown
        names.append(f"UNKNOWN_0x{lowbit:X}")
        unknown ^= lowbit
    return names


def _pdh_hex(status):
    return f"0x{int(status) & 0xFFFFFFFF:08X}"


def query_cpu_rate_control(job_handle):
    """Read JobObjectCpuRateControlInformation (class 15); never infer from LimitFlags."""
    note = (
        "CPU rate control is queried independently with "
        "QueryInformationJobObject(JobObjectCpuRateControlInformation=15); "
        "LimitFlags bit 0x40000 only marks the CPU rate control feature flag and never "
        "encodes rate/hard-cap/weight values; nested outer Job restrictions are not visible "
        "through a NULL Job handle; this function never calls SetInformationJobObject"
    )
    base = {"queriedWith": "QueryInformationJobObject(JobObjectCpuRateControlInformation=15)",
            "validControlFlagsMask": CPU_RATE_CONTROL_VALID_FLAGS, "note": note}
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
        "available": True, "controlFlags": flags, "controlFlagsHex": f"0x{flags:x}",
        "controlFlagNames": names, "unknownControlFlags": unknown_flags,
        "unknownControlFlagsHex": f"0x{unknown_flags:x}", "enabled": enabled,
        "weightBased": weight_based, "hardCap": hard_cap, "notify": notify,
        "minMaxRate": min_max, "mode": mode, "rawUnionValue": raw,
        "cpuRateRaw": rate_raw, "cpuRatePercent": rate_percent, "weight": weight,
        "minRatePercent": min_rate, "maxRatePercent": max_rate,
        "units": {"cpuRateRaw": "1/100 percent (5000 means 50%)",
                  "weight": "relative weight 1..9 expected by Windows docs",
                  "minRatePercent/maxRatePercent": "integer percent 0..100"},
        "error": None,
    }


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
            self.baseline = self._collect_raw()
        except Exception as exc:
            self.error = _exc_text(exc)
            self.close()

    @property
    def available(self):
        return self.query is not None and self.performance_counter is not None

    def info(self):
        return {
            "available": bool(self.available), "source": self.source,
            "counterNames": {"performance": PDH_PROCESSOR_PERFORMANCE_COUNTER,
                             "frequency": PDH_PROCESSOR_FREQUENCY_COUNTER},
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
        reading = {"readingAvailable": False, "percentPerformance": None,
                   "processorFrequencyMhz": None, "effectiveMhz": None,
                   "performanceStatus": None, "processorFrequencyStatus": None,
                   "collectStatus": None, "error": None}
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
            reading["counterError"] = {"performance": perf_error,
                                       "processorFrequency": freq_error}
        return reading

    def collect(self):
        try:
            return self._collect_raw()
        except Exception as exc:
            return {"readingAvailable": False, "percentPerformance": None,
                    "processorFrequencyMhz": None, "effectiveMhz": None,
                    "performanceStatus": None, "processorFrequencyStatus": None,
                    "collectStatus": None, "error": _exc_text(exc)}

    def close(self):
        if self.query is not None and not self.closed and PdhCloseQuery is not None:
            try:
                PdhCloseQuery(self.query)
            except Exception:
                pass
        self.closed = True
        self.query = None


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


class TelemetryError(RuntimeError):
    pass


def checked(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def contain():
    """Non-inheritable kill-on-close Job; nests inside any inherited Job."""
    if c.sizeof(c.c_void_p) != 8:
        raise RuntimeError("requires x64 Python")
    c.set_last_error(0)
    job = CreateJobObjectW(None, None)
    checked(job)
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = 0x2000
    c.set_last_error(0)
    checked(SetInformationJobObject(c.c_void_p(job), 9, c.byref(info), c.sizeof(info)))
    c.set_last_error(0)
    checked(AssignProcessToJobObject(c.c_void_p(job), _pseudo_current()))
    handle = c.c_void_p(job)
    global _INNER_JOB
    _INNER_JOB = handle
    return handle


def _ms(value):
    return round(value / 10000.0, 3)


def process_times(handle):
    times = (c.c_uint64 * 4)()
    c.set_last_error(0)
    ok = GetProcessTimes(handle, c.byref(times, 0), c.byref(times, 8),
                         c.byref(times, 16), c.byref(times, 24))
    if not ok:
        raise TelemetryError(_win_error("GetProcessTimes"))
    return int(times[2]), int(times[3])


def process_cycles(handle):
    cycles = c.c_uint64()
    c.set_last_error(0)
    if not QueryProcessCycleTime(handle, c.byref(cycles)):
        raise TelemetryError(_win_error("QueryProcessCycleTime"))
    return int(cycles.value)


def process_memory_peak(handle):
    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = c.sizeof(counters)
    c.set_last_error(0)
    if not GetProcessMemoryInfo(handle, c.byref(counters), c.sizeof(counters)):
        raise TelemetryError(_win_error("GetProcessMemoryInfo"))
    return {
        "peakWorkingSetBytes": int(counters.PeakWorkingSetSize),
        "workingSetBytes": int(counters.WorkingSetSize),
        "pagefileBytes": int(counters.PagefileUsage),
        "peakPagefileBytes": int(counters.PeakPagefileUsage),
        "pageFaultCount": int(counters.PageFaultCount),
    }


def process_in_job(handle, job_handle=None):
    result = c.c_int()
    c.set_last_error(0)
    if not IsProcessInJob(handle, job_handle, c.byref(result)):
        raise TelemetryError(_win_error("IsProcessInJob"))
    return bool(result.value)


def process_priority(handle):
    c.set_last_error(0)
    value = GetPriorityClass(handle)
    if not value:
        raise TelemetryError(_win_error("GetPriorityClass"))
    return {"value": int(value), "hex": f"0x{value:x}",
            "name": PRIORITY_CLASSES.get(value), "recognized": value in PRIORITY_CLASSES}


def process_affinity(handle):
    pm, sm = c.c_size_t(), c.c_size_t()
    c.set_last_error(0)
    if not GetProcessAffinityMask(handle, c.byref(pm), c.byref(sm)):
        raise TelemetryError(_win_error("GetProcessAffinityMask"))
    return {"processMask": f"0x{int(pm.value):x}", "processorCount": int(pm.value).bit_count(),
            "systemMask": f"0x{int(sm.value):x}", "systemProcessorCount": int(sm.value).bit_count(),
            "scope": "processor group 0 only (GetProcessAffinityMask)"}


def process_power_throttling(handle):
    if GetProcessInformation is None:
        raise TelemetryError("GetProcessInformation unavailable")
    state = PROCESS_POWER_THROTTLING_STATE()
    state.Version = 1
    c.set_last_error(0)
    if not GetProcessInformation(handle, 4, c.byref(state), c.sizeof(state)):
        raise TelemetryError(_win_error("GetProcessInformation(ProcessPowerThrottling)"))
    control, bits = int(state.ControlMask), int(state.StateMask)
    if not control & 1:
        speed = "systemManaged"
    else:
        speed = "enabled" if bits & 1 else "disabled"
    return {"available": True, "version": int(state.Version), "controlMask": control,
            "stateMask": bits, "executionSpeed": speed, "explicitlyControlled": control != 0}


def snapshot_process(handle, include_memory=True):
    errors = {}

    def attempt(name, fn):
        try:
            return fn()
        except Exception as exc:
            errors[name] = _exc_text(exc)
            return None

    result = {
        "available": True,
        "priorityClass": attempt("priorityClass", lambda: process_priority(handle)),
        "affinity": attempt("affinity", lambda: process_affinity(handle)),
        "powerThrottling": attempt("powerThrottling", lambda: process_power_throttling(handle)),
        "inAnyJob": attempt("inAnyJob", lambda: process_in_job(handle, None)),
        "errors": errors,
        "complete": False,
    }
    if include_memory:
        result["memory"] = attempt("memory", lambda: process_memory_peak(handle))
    result["complete"] = not errors
    return result


def snapshot_power():
    try:
        status = SYSTEM_POWER_STATUS()
        c.set_last_error(0)
        if not GetSystemPowerStatus(c.byref(status)):
            raise TelemetryError(_win_error("GetSystemPowerStatus"))
        ac_raw = int(status.ACLineStatus)
        flags = int(status.BatteryFlag)
        percent = int(status.BatteryLifePercent)
        life = int(status.BatteryLifeTime)
        full_life = int(status.BatteryFullLifeTime)
        return {
            "available": True,
            "acLineStatusRaw": ac_raw,
            "acLineStatus": {0: "offline", 1: "online"}.get(ac_raw, "unknown"),
            "acOnline": True if ac_raw == 1 else (False if ac_raw == 0 else None),
            "batteryFlagRaw": flags,
            "batteryLifePercent": None if percent == 255 else percent,
            "batteryLifeTimeSeconds": None if life == 0xFFFFFFFF else life,
            "batteryFullLifeTimeSeconds": None if full_life == 0xFFFFFFFF else full_life,
        }
    except Exception as exc:
        return {"available": False, "error": _exc_text(exc)}


def snapshot_processor_power():
    try:
        count = os.cpu_count()
        if not count or CallNtPowerInformation is None:
            raise TelemetryError("CPU count or CallNtPowerInformation unavailable")
        buf = (c.c_uint32 * (6 * count))()
        c.set_last_error(0)
        status = CallNtPowerInformation(11, None, 0, c.byref(buf), c.sizeof(buf))
        if status != 0:
            raise TelemetryError(f"CallNtPowerInformation(11) NTSTATUS 0x{status & 0xFFFFFFFF:08X}")
        per = []
        for index in range(count):
            base = index * 6
            per.append({"number": int(buf[base]), "maxMhz": int(buf[base + 1]),
                        "currentMhz": int(buf[base + 2]), "mhzLimit": int(buf[base + 3]),
                        "maxIdleState": int(buf[base + 4]), "currentIdleState": int(buf[base + 5])})
        currents = [p["currentMhz"] for p in per]
        limits = [p["mhzLimit"] for p in per]
        maxes = [p["maxMhz"] for p in per]
        ratios = [limit / maxmhz for limit, maxmhz in zip(limits, maxes) if maxmhz > 0]
        return {
            "available": True,
            "source": "CallNtPowerInformation(ProcessorInformation=11)",
            "processorEntries": len(per),
            "avgCurrentMhz": round(statistics.fmean(currents), 2),
            "minCurrentMhz": min(currents), "maxCurrentMhz": max(currents),
            "avgMaxMhz": round(statistics.fmean(maxes), 2),
            "avgMhzLimit": round(statistics.fmean(limits), 2),
            "minLimitRatio": round(min(ratios), 4) if ratios else None,
            "perProcessor": per,
            "note": "OS-reported logical-processor frequency snapshot; not a hardware cycle counter",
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
            "available": True, "memoryLoadPercent": int(status.dwMemoryLoad),
            "totalPhysBytes": int(status.ullTotalPhys), "availPhysBytes": int(status.ullAvailPhys),
            "totalPageFileBytes": int(status.ullTotalPageFile),
            "availPageFileBytes": int(status.ullAvailPageFile),
            "totalVirtualBytes": int(status.ullTotalVirtual),
            "availVirtualBytes": int(status.ullAvailVirtual),
        }
    except Exception as exc:
        return {"available": False, "error": _exc_text(exc)}


def snapshot_system_times():
    try:
        idle, kernel, user = c.c_uint64(), c.c_uint64(), c.c_uint64()
        c.set_last_error(0)
        if not GetSystemTimes(c.byref(idle), c.byref(kernel), c.byref(user)):
            raise TelemetryError(_win_error("GetSystemTimes"))
        return {"available": True, "idle100ns": int(idle.value),
                "kernel100ns": int(kernel.value), "user100ns": int(user.value)}
    except Exception as exc:
        return {"available": False, "error": _exc_text(exc)}


def snapshot_process_counts():
    snap = CreateToolhelp32Snapshot(0x2, 0)
    if snap is None or snap == INVALID_HANDLE_VALUE or snap == 0:
        return {"available": False, "error": _win_error("CreateToolhelp32Snapshot"),
                "processCount": None, "threadCount": None}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = c.sizeof(entry)
        c.set_last_error(0)
        ok = Process32FirstW(c.c_void_p(snap), c.byref(entry))
        if not ok:
            return {"available": False, "error": _win_error("Process32FirstW"),
                    "processCount": None, "threadCount": None}
        count = threads = 0
        while ok:
            count += 1
            threads += int(entry.cntThreads)
            c.set_last_error(0)
            ok = Process32NextW(c.c_void_p(snap), c.byref(entry))
        return {"available": True, "processCount": count, "threadCount": threads}
    finally:
        CloseHandle(c.c_void_p(snap))


def snapshot_environment(moment, t0):
    return {
        "moment": moment,
        "capturedAtElapsedMs": round((time.perf_counter() - t0) * 1000, 3),
        "systemTimes": snapshot_system_times(),
        "power": snapshot_power(),
        "processorPower": snapshot_processor_power(),
        "systemMemory": snapshot_system_memory(),
        "processCounts": snapshot_process_counts(),
    }


def query_job_handle(job_handle, label, t0):
    result = {"label": label, "queriedAtElapsedMs": round((time.perf_counter() - t0) * 1000, 3),
              "queryTarget": "NULL (Job associated with calling process)" if job_handle is None
              else "explicit Job handle", "available": True, "errors": {}}
    extended = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    c.set_last_error(0)
    if QueryInformationJobObject(job_handle, 9, c.byref(extended), c.sizeof(extended), None):
        basic = extended.BasicLimitInformation
        flags = int(basic.LimitFlags)
        result["limits"] = {
            "limitFlags": flags, "limitFlagsHex": f"0x{flags:x}",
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
            "activeProcessLimit": int(basic.ActiveProcessLimit),
            "affinityMask": f"0x{int(basic.Affinity):x}",
            "priorityClassValue": int(basic.PriorityClass),
            "priorityClassName": PRIORITY_CLASSES.get(int(basic.PriorityClass)),
            "schedulingClass": int(basic.SchedulingClass),
            "processMemoryLimitBytes": int(extended.ProcessMemoryLimit),
            "jobMemoryLimitBytes": int(extended.JobMemoryLimit),
            "peakProcessMemoryUsedBytes": int(extended.PeakProcessMemoryUsed),
            "peakJobMemoryUsedBytes": int(extended.PeakJobMemoryUsed),
            "note": ("LimitFlags names only; CPU rate/cap/weight values are not encoded here "
                     "and are queried independently via jobs.*.cpuRateControl (class 15)"),
        }
    else:
        result["errors"]["limits"] = _win_error("QueryInformationJobObject(JobObjectExtendedLimitInformation=9)")
    accounting = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
    c.set_last_error(0)
    if QueryInformationJobObject(job_handle, 1, c.byref(accounting), c.sizeof(accounting), None):
        result["accounting"] = {
            "totalUserTimeMs": _ms(accounting.TotalUserTime),
            "totalKernelTimeMs": _ms(accounting.TotalKernelTime),
            "thisPeriodTotalUserTimeMs": _ms(accounting.ThisPeriodTotalUserTime),
            "thisPeriodTotalKernelTimeMs": _ms(accounting.ThisPeriodTotalKernelTime),
            "totalPageFaultCount": int(accounting.TotalPageFaultCount),
            "totalProcesses": int(accounting.TotalProcesses),
            "activeProcesses": int(accounting.ActiveProcesses),
            "totalTerminatedProcesses": int(accounting.TotalTerminatedProcesses),
        }
    else:
        result["errors"]["accounting"] = _win_error(
            "QueryInformationJobObject(JobObjectBasicAccountingInformation=1)")
    result["cpuRateControl"] = query_cpu_rate_control(job_handle)
    if result["errors"]:
        result["available"] = False
        result["error"] = "; ".join(f"{k}: {v}" for k, v in result["errors"].items())
    return result


def collect_inherited_job(t0):
    try:
        in_job = process_in_job(_pseudo_current(), None)
    except Exception as exc:
        return {"available": False, "queriedBeforeInnerJob": True,
                "queriedAtElapsedMs": round((time.perf_counter() - t0) * 1000, 3),
                "membership": {"available": False, "inAnyJob": None, "error": _exc_text(exc)},
                "limits": None, "accounting": None,
                "cpuRateControl": {"available": False,
                                   "error": "not queried: inherited Job membership check failed"},
                "error": _exc_text(exc)}
    if not in_job:
        return {"available": True, "applicable": False, "queriedBeforeInnerJob": True,
                "queriedAtElapsedMs": round((time.perf_counter() - t0) * 1000, 3),
                "membership": {"available": True, "inAnyJob": False},
                "reason": "calling process is not in a Job; no inherited Job limits exist",
                "limits": None, "accounting": None,
                "cpuRateControl": {"available": True, "applicable": False,
                                   "reason": "not in a Job; CPU rate control does not apply"},
                "scopeNote": "calling process is not in a Job"}
    queried = query_job_handle(None, "inherited", t0)
    queried.update({"queriedBeforeInnerJob": True, "applicable": True,
                    "membership": {"available": True, "inAnyJob": True},
                    "scopeNote": (
                        "QueryInformationJobObject(NULL, ...) targets the Job associated with the "
                        "calling process (innermost inherited Job when nested); outer nested Job "
                        "limits and CPU rate controls are not visible through the NULL handle")})
    return queried


def machine_static():
    result = {"available": True, "platform": sys.platform,
              "arch": "x64" if c.sizeof(c.c_void_p) == 8 else "unknown",
              "pythonVersion": platform.python_version(),
              "windowsBuild": platform.version(), "windowsRelease": platform.release(),
              "cpuCountLogical": os.cpu_count(),
              "activeProcessorCount": None, "processorGroupCount": None, "errors": {}}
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


# ------------------------------------------------------------------- worker

class WorkerArgError(ValueError):
    pass


def validate_worker_args(index, seconds, result_value):
    """Validate direct worker entry before any Job or CPU work."""
    logical = max(1, os.cpu_count() or 1)
    max_workers = min(MAX_WORKERS_CAP, logical)
    if not isinstance(index, int) or index < 0 or index >= max_workers:
        raise WorkerArgError(f"--index must be within [0, {max_workers - 1}]")
    if not math.isfinite(seconds) or seconds < MIN_SECONDS or seconds > MAX_SECONDS:
        raise WorkerArgError(f"--seconds must be within [{MIN_SECONDS}, {MAX_SECONDS}]")
    if not isinstance(result_value, str) or not result_value:
        raise WorkerArgError("--result requires a non-empty path")
    if result_value.endswith(("/", "\\")):
        raise WorkerArgError("--result must name a file, not a directory")
    result_path = Path(result_value)
    if not result_path.name:
        raise WorkerArgError("--result must name a file")
    if os.path.lexists(str(result_path)):
        raise WorkerArgError("--result target already exists or is a link")
    if not result_path.parent.is_dir():
        raise WorkerArgError("--result parent directory does not exist")
    return result_path


def worker_main(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--index", type=int, required=True)
    parser.add_argument("--seconds", type=float, required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args(argv)
    try:
        seconds = float(args.seconds)
        result_path = validate_worker_args(args.index, seconds, args.result)
    except WorkerArgError as exc:
        print(f"invalid worker arguments: {exc}", file=sys.stderr)
        raise SystemExit(2)
    try:
        result_file = result_path.open("x", encoding="utf-8")
    except FileExistsError:
        print("invalid worker arguments: --result target already exists", file=sys.stderr)
        raise SystemExit(2)
    except OSError as exc:
        print(f"invalid worker arguments: cannot create --result target ({type(exc).__name__})",
              file=sys.stderr)
        raise SystemExit(2)

    def write_result(payload):
        try:
            result_file.seek(0)
            result_file.truncate()
            result_file.write(json.dumps(payload) + "\n")
            result_file.flush()
        except Exception:
            pass

    result = {"schema": WORKER_SCHEMA, "index": int(args.index), "status": "error",
              "requestedSeconds": seconds, "error": None}
    try:
        contain()
        result["containedInOwnKillOnCloseJob"] = True
        try:
            result["inAnyJob"] = process_in_job(_pseudo_current(), None)
        except Exception as exc:
            result["inAnyJob"] = None
            result["inAnyJobError"] = _exc_text(exc)
        start_wall_ms = time.time_ns() // 1_000_000
        start_perf = time.perf_counter_ns()
        start_kernel, start_user = process_times(_pseudo_current())
        try:
            start_cycles = process_cycles(_pseudo_current())
            cycles_error = None
        except Exception as exc:
            start_cycles = None
            cycles_error = _exc_text(exc)
        deadline = start_perf + int(seconds * 1_000_000_000)
        iterations = 0
        max_gap_ns = 0
        max_gap_at_ms = None
        last_check = start_perf
        state = (0x9E3779B97F4A7C15 ^ ((int(args.index) + 1) * 0xBF58476D1CE4E5B9)) & MASK64
        buckets = []
        bucket_cursor = {"elapsedMs": 0.0, "cpuMs": 0.0, "iterations": 0, "bucket": 0}
        next_boundary_ms = float(BUCKET_INTERVAL_MS)

        def append_bucket(bucket_index, target_ms, elapsed_ms, cpu_ms, iter_count, partial):
            if len(buckets) >= 1024:
                return
            delta_elapsed = elapsed_ms - bucket_cursor["elapsedMs"]
            delta_cpu = cpu_ms - bucket_cursor["cpuMs"]
            delta_iter = iter_count - bucket_cursor["iterations"]
            rate = (round(delta_iter / (delta_cpu / 1000.0), 1) if delta_cpu > 0 else None)
            buckets.append([
                int(bucket_index), int(target_ms), round(elapsed_ms, 3), round(cpu_ms, 3),
                iter_count, round(delta_elapsed, 3), round(delta_cpu, 3), delta_iter,
                rate, bool(partial),
            ])
            bucket_cursor.update(elapsedMs=elapsed_ms, cpuMs=cpu_ms,
                                 iterations=iter_count, bucket=int(bucket_index))

        while True:
            for _ in range(BATCH_ITERATIONS):
                state ^= (state << 13) & MASK64
                state ^= state >> 7
                state ^= (state << 17) & MASK64
            iterations += BATCH_ITERATIONS
            now = time.perf_counter_ns()
            elapsed_now = (now - start_perf) / 1_000_000.0
            gap = now - last_check
            if gap > max_gap_ns:
                max_gap_ns = gap
                max_gap_at_ms = round(elapsed_now, 3)
            last_check = now
            if elapsed_now >= next_boundary_ms:
                k_now, u_now = process_times(_pseudo_current())
                cpu_now_ms = ((k_now - start_kernel) + (u_now - start_user)) / 10000.0
                bucket_index = max(1, int(elapsed_now // BUCKET_INTERVAL_MS))
                append_bucket(bucket_index, bucket_index * BUCKET_INTERVAL_MS,
                              elapsed_now, cpu_now_ms, iterations, False)
                next_boundary_ms = (bucket_index + 1) * BUCKET_INTERVAL_MS
            if now >= deadline:
                break
        end_perf = time.perf_counter_ns()
        end_wall_ms = time.time_ns() // 1_000_000
        end_kernel, end_user = process_times(_pseudo_current())
        try:
            end_cycles = process_cycles(_pseudo_current())
        except Exception as exc:
            end_cycles = None
            cycles_error = cycles_error or _exc_text(exc)
        elapsed_ms = (end_perf - start_perf) / 1_000_000.0
        user_ms = (end_user - start_user) / 10000.0
        kernel_ms = (end_kernel - start_kernel) / 10000.0
        cpu_ms = user_ms + kernel_ms
        if (elapsed_ms > bucket_cursor["elapsedMs"]
                and (elapsed_ms - bucket_cursor["elapsedMs"] >= 0.5
                     or iterations != bucket_cursor["iterations"]
                     or cpu_ms - bucket_cursor["cpuMs"] > 0.001)):
            next_bucket = bucket_cursor["bucket"] + 1
            append_bucket(next_bucket, next_bucket * BUCKET_INTERVAL_MS,
                          elapsed_ms, cpu_ms, iterations, True)
        cycles_delta = (end_cycles - start_cycles
                        if end_cycles is not None and start_cycles is not None else None)
        result.update({
            "status": "ok",
            "startPerfNs": start_perf,
            "startedAtMs": start_wall_ms,
            "endedAtMs": end_wall_ms,
            "elapsedMs": round(elapsed_ms, 3),
            "iterations": iterations,
            "iterationsPerSecond": round(iterations / (elapsed_ms / 1000.0), 1) if elapsed_ms > 0 else None,
            "processUserMs": round(user_ms, 3),
            "processKernelMs": round(kernel_ms, 3),
            "processCpuMs": round(cpu_ms, 3),
            "iterationsPerCpuSecond": round(iterations / (cpu_ms / 1000.0), 1) if cpu_ms > 0 else None,
            "cyclesDelta": cycles_delta,
            "cyclesPerCpuSecond": (int(round(cycles_delta / (cpu_ms / 1000.0)))
                                   if cycles_delta is not None and cpu_ms > 0 else None),
            "cyclesError": cycles_error,
            "maxLoopCheckGapMs": round(max_gap_ns / 1_000_000.0, 3),
            "maxLoopCheckGapAtMs": max_gap_at_ms,
            "batchIterations": BATCH_ITERATIONS,
            "bucketIntervalMs": BUCKET_INTERVAL_MS,
            "bucketColumns": BUCKET_COLUMNS,
            "bucketCount": len(buckets),
            "buckets": buckets,
            "finalState": hex(state),
            "spin": "xorshift64 arithmetic loop, no sleep/wait/syscall in spin body",
        })
    except BaseException as exc:
        result["status"] = "error"
        result["error"] = _exc_text(exc)
        write_result(result)
        try:
            result_file.close()
        except Exception:
            pass
        raise SystemExit(1)
    write_result(result)
    try:
        result_file.close()
    except Exception:
        pass


# ------------------------------------------------------------------- parent

def _sum_worker_cpu_and_memory(workers):
    cpu_100ns = 0
    peak = 0
    memory_ok = True
    for worker in workers:
        handle = c.c_void_p(worker["process"]._handle)
        try:
            kernel, user = process_times(handle)
            cpu_100ns += kernel + user
        except Exception:
            pass
        try:
            mem = process_memory_peak(handle)
            worker["lastPeakWorkingSetBytes"] = mem["peakWorkingSetBytes"]
            peak += mem["peakWorkingSetBytes"]
        except Exception:
            memory_ok = False
            peak += worker.get("lastPeakWorkingSetBytes", 0)
    return cpu_100ns, peak, memory_ok


def sample_control(workers):
    idle, kernel, user = c.c_uint64(), c.c_uint64(), c.c_uint64()
    c.set_last_error(0)
    checked(GetSystemTimes(c.byref(idle), c.byref(kernel), c.byref(user)))
    workers_cpu, peak_ws, _ = _sum_worker_cpu_and_memory(workers)
    power = SYSTEM_POWER_STATUS()
    ac = power.ACLineStatus if GetSystemPowerStatus(c.byref(power)) else 255
    cpus = os.cpu_count()
    mhz = None
    if cpus and CallNtPowerInformation is not None:
        freq = (c.c_uint32 * (6 * cpus))()
        if CallNtPowerInformation(11, None, 0, c.byref(freq), c.sizeof(freq)) == 0:
            mhz = round(sum(freq[2::6]) / cpus)
    return (time.perf_counter(), kernel.value + user.value, idle.value,
            workers_cpu, peak_ws, mhz, ac)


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
    return {"available": True, "wallMs": wall_ms, "idleMs": _ms(idle),
            "kernelMs": _ms(kernel), "userMs": _ms(user),
            "busyPercent": round(100.0 * (1.0 - idle / total), 2) if total > 0 else None}


def _background_load(rows, pre, post):
    block = {
        "available": bool(rows),
        "sampleCount": len(rows),
        "columns": SAMPLE_COLUMNS,
        "samples": rows,
        "note": "ownPercent sums worker CPU only; launcher sampling CPU is excluded",
        "busyMedianPercent": None, "ownMedianPercent": None,
        "residualMedianPp": None, "residualMaxPp": None,
        "residualSustained10MaxPp": None, "residualSustained10WindowCount": 0,
        "competingLoadRule": {
            "windowSamples": 10, "thresholdPp": 40.0, "exceeded": None,
            "rule": "max 10-sample mean of (busyPercent - ownPercent) >= 40 triggers competing load in #355 diagnostics",
            "note": "interference screen only; does not rule out short contention",
        },
        "acLostObserved": any(row[5] == 0 for row in rows),
        "systemTimesDelta": _system_times_delta(pre, post),
        "processCountStart": (pre or {}).get("processCounts", {}).get("processCount"),
        "threadCountStart": (pre or {}).get("processCounts", {}).get("threadCount"),
        "processCountEnd": (post or {}).get("processCounts", {}).get("processCount"),
        "threadCountEnd": (post or {}).get("processCounts", {}).get("threadCount"),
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


def _public_error(exc):
    if isinstance(exc, OSError):
        return f"{type(exc).__name__} (winerror={getattr(exc, 'winerror', None)}, errno={exc.errno})"
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


def _effective_frequency_document(telemetry):
    query = telemetry.get("pdh")
    error = telemetry.get("pdhError")
    if query is not None:
        info = query.info()
        counter_avail = info.get("counterAvailability", {})
        query_error = error or counter_avail.get("queryError")
    else:
        info = {
            "available": False, "source": PdhProcessorPerformance.source,
            "counterNames": {"performance": PDH_PROCESSOR_PERFORMANCE_COUNTER,
                             "frequency": PDH_PROCESSOR_FREQUENCY_COUNTER},
            "counterAvailability": {
                "performance": False, "frequency": False,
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
        return {"count": len(values), "median": round(statistics.median(values), 4),
                "min": round(min(values), 4), "max": round(max(values), 4)}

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


def parent_main(argv, *, on_sample=None):
    parser = argparse.ArgumentParser(
        description="Bounded non-ORT sustained CPU control (writes cpu_control.json).")
    parser.add_argument("--out", required=True, help="fresh output directory (must not exist)")
    parser.add_argument("--seconds", required=True, type=float,
                        help=f"per-worker bounded duration, {MIN_SECONDS}..{MAX_SECONDS} seconds")
    parser.add_argument("--workers", required=True, type=int,
                        help="number of CPU-bound worker processes (1..logical CPUs)")
    args = parser.parse_args(argv)
    if (not math.isfinite(args.seconds) or args.seconds < MIN_SECONDS
            or args.seconds > MAX_SECONDS):
        parser.error(f"--seconds must be within [{MIN_SECONDS}, {MAX_SECONDS}]")
    logical = max(1, os.cpu_count() or 1)
    max_workers = min(MAX_WORKERS_CAP, logical)
    if args.workers < 1 or args.workers > max_workers:
        parser.error(f"--workers must be within [1, {max_workers}]")
    if c.sizeof(c.c_void_p) != 8:
        raise RuntimeError("requires x64 Python")
    out = Path(args.out)
    if not out.parent.is_dir():
        parser.error("--out parent directory must exist")
    if os.path.lexists(str(out)):
        parser.error("--out directory must not exist")
    out.mkdir()
    t0 = time.perf_counter()
    worker_script = str(Path(__file__).resolve())
    grace_seconds = max(5.0, min(30.0, args.seconds * 0.1))
    hard_wall_ms = (args.seconds + grace_seconds) * 1000.0
    telemetry = {
        "t0": t0, "seconds": args.seconds, "workers": args.workers,
        "began": None, "startedAtMs": None, "outerWallMs": None,
        "graceSeconds": grace_seconds, "hardWallMs": hard_wall_ms,
        "lifecycle": [], "inheritedJob": None, "innerJobStart": None,
        "innerJobEnd": None, "launcherProcess": None, "pre": None, "post": None,
        "pdh": None, "pdhStart": None, "pdhEnd": None, "pdhRows": [], "pdhError": None,
        "rows": [], "workerRecords": [], "failure": None,
        "machine": machine_static(),
    }
    lifecycle = telemetry["lifecycle"]
    workers = []
    failure = None
    try:
        telemetry["inheritedJob"] = collect_inherited_job(t0)
        lifecycle.append("inherited_job_queried_before_inner_job")
        inner_job = contain()
        lifecycle.append("inner_job_created_and_launcher_assigned")
        telemetry["innerJobStart"] = query_job_handle(inner_job, "inner", t0)
        telemetry["launcherProcess"] = snapshot_process(_pseudo_current())
        try:
            telemetry["pdh"] = PdhProcessorPerformance()
            telemetry["pdhStart"] = telemetry["pdh"].baseline
        except Exception as exc:
            telemetry["pdhError"] = _exc_text(exc)
        telemetry["pre"] = snapshot_environment("pre", t0)
        telemetry["startedAtMs"] = time.time_ns() // 1_000_000
        begin = time.perf_counter()
        telemetry["began"] = begin
        for index in range(args.workers):
            log_path = out / f"worker-{index}.log"
            result_path = out / f"worker-{index}.json"
            if os.path.lexists(str(log_path)) or os.path.lexists(str(result_path)):
                raise RuntimeError("worker output path already exists")
            if not (0 <= index < min(MAX_WORKERS_CAP, max(1, os.cpu_count() or 1))):
                raise RuntimeError("worker index outside validated bounds")
            with log_path.open("xb") as log_file:
                proc = subprocess.Popen(
                    [sys.executable, "-B", worker_script, "--worker",
                     "--index", str(index), "--seconds", repr(float(args.seconds)),
                     "--result", str(result_path)],
                    cwd=out, stdout=log_file, stderr=subprocess.STDOUT)
            spawned_ms = round((time.perf_counter() - begin) * 1000, 3)
            handle = c.c_void_p(proc._handle)
            try:
                member = process_in_job(handle, inner_job)
                member_error = None
            except Exception as exc:
                member = None
                member_error = _exc_text(exc)
            worker = {
                "index": index, "token": f"w{index}", "process": proc,
                "spawnedAtMs": spawned_ms, "innerJobMember": member,
                "innerJobMemberError": member_error, "killedByLauncher": False,
                "exitCode": None, "endedAtMs": None, "lastPeakWorkingSetBytes": 0,
                "resultFile": f"worker-{index}.json", "logFile": f"worker-{index}.log",
                "result": None, "resultError": None,
            }
            workers.append(worker)
            if member is not True:
                raise RuntimeError(f"worker {index} not confirmed inside inner Job")
        lifecycle.append("workers_spawned")
        rows = telemetry["rows"]
        prev = sample_control(workers)
        while True:
            alive = [w for w in workers if w["process"].poll() is None]
            if not alive:
                break
            try:
                alive[0]["process"].wait(timeout=SAMPLE_INTERVAL_S)
            except subprocess.TimeoutExpired:
                pass
            cur = sample_control(workers)
            ms = round((cur[0] - begin) * 1000, 3)
            dt = cur[1] - prev[1]
            if dt > 0:
                busy = 100 * (1 - (cur[2] - prev[2]) / dt)
                own = 100 * (cur[3] - prev[3]) / dt
                rows.append([ms, round(busy, 2), round(own, 2), cur[4], cur[5], cur[6]])
                if telemetry.get("pdh") is not None:
                    try:
                        reading = telemetry["pdh"].collect()
                        if len(telemetry["pdhRows"]) < 1000:
                            telemetry["pdhRows"].append([
                                ms,
                                reading.get("percentPerformance"),
                                reading.get("processorFrequencyMhz"),
                                reading.get("effectiveMhz"),
                                reading.get("performanceStatus"),
                                reading.get("processorFrequencyStatus"),
                            ])
                    except Exception as exc:
                        telemetry["pdhError"] = telemetry.get("pdhError") or _exc_text(exc)
            if on_sample:
                on_sample(begin, rows, cur)
                if any(w["process"].poll() not in (None, 0) for w in workers):
                    raise RuntimeError("worker failed during control")
            if ms > hard_wall_ms:
                raise RuntimeError("worker overrun: hard wall bound exceeded")
            if cur[4] > WORKING_SET_BUDGET:
                raise RuntimeError("worker memory budget exceeded")
            log_bytes = sum((out / w["logFile"]).stat().st_size for w in workers
                            if (out / w["logFile"]).exists())
            if log_bytes > LOG_BUDGET:
                raise RuntimeError("worker log budget exceeded")
            if prev[6] == 0 or cur[6] == 0:
                raise RuntimeError("AC lost")
            prev = cur
        lifecycle.append("samples_collected")
    except BaseException as exc:
        failure = exc
    finally:
        begin = telemetry["began"]
        for worker in workers:
            proc = worker["process"]
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
                worker["killedByLauncher"] = True
            worker["exitCode"] = proc.returncode
            if begin is not None:
                worker["endedAtMs"] = round((time.perf_counter() - begin) * 1000, 3)
        for worker in workers:
            path = out / worker["resultFile"]
            if not path.exists():
                worker["resultError"] = "result file not written"
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or data.get("schema") != WORKER_SCHEMA:
                    raise ValueError("unexpected worker result schema")
                if data.get("index") != worker["index"]:
                    raise ValueError("worker result index mismatch")
                worker["result"] = data
                if data.get("status") != "ok":
                    worker["resultError"] = data.get("error") or "worker result status not ok"
            except Exception as exc:
                worker["resultError"] = _exc_text(exc)
        if failure is None:
            for worker in workers:
                if worker["resultError"]:
                    failure = RuntimeError(
                        f"worker {worker['index']} failed: {worker['resultError']}")
                    break
                if worker["exitCode"] != 0:
                    failure = RuntimeError(
                        f"worker {worker['index']} exit {worker['exitCode']}")
                    break
        if begin is not None and telemetry["outerWallMs"] is None:
            telemetry["outerWallMs"] = round((time.perf_counter() - begin) * 1000, 3)
        try:
            telemetry["post"] = snapshot_environment("post", t0)
        except Exception as exc:
            telemetry["postError"] = _exc_text(exc)
        try:
            telemetry["innerJobEnd"] = query_job_handle(_INNER_JOB, "inner", t0)
        except Exception as exc:
            telemetry["innerJobEnd"] = {"available": False, "error": _exc_text(exc)}
        if telemetry.get("pdh") is not None and telemetry.get("pdhEnd") is None:
            try:
                telemetry["pdhEnd"] = telemetry["pdh"].collect()
            except Exception as exc:
                telemetry["pdhEnd"] = {"readingAvailable": False, "error": _exc_text(exc)}
        if failure is not None:
            telemetry["failure"] = failure
        try:
            report = build_report(telemetry, workers, out)
            (out / "cpu_control.json").write_text(
                json.dumps(report, ensure_ascii=True, indent=1) + "\n", encoding="utf-8")
        except Exception as exc:  # report write failure should not hide the primary failure
            if failure is None:
                failure = exc
        finally:
            if telemetry.get("pdh") is not None:
                telemetry["pdh"].close()
    if failure is not None:
        raise failure


def build_report(telemetry, workers, out):
    pre = telemetry.get("pre")
    post = telemetry.get("post")
    rows = telemetry["rows"]
    failure = telemetry.get("failure")
    status = "ok" if failure is None else "error"
    worker_list = []
    for worker in workers:
        entry = {key: worker[key] for key in (
            "index", "token", "spawnedAtMs", "endedAtMs", "exitCode",
            "innerJobMember", "innerJobMemberError", "killedByLauncher",
            "resultFile", "logFile", "resultError")}
        entry["result"] = worker.get("result")
        worker_list.append(entry)
    results = [w["result"] for w in workers
               if isinstance(w.get("result"), dict) and w["result"].get("status") == "ok"]
    total_iterations = sum(r.get("iterations", 0) for r in results) if results else 0
    total_cpu_ms = sum(r.get("processCpuMs", 0.0) for r in results) if results else 0.0
    cycles_values = [r.get("cyclesDelta") for r in results
                     if r.get("cyclesDelta") is not None]
    total_cycles = sum(cycles_values) if cycles_values else None
    cycle_proxy = {
        "available": bool(results) and len(cycles_values) == len(results),
        "kind": "cycleCounterProxy",
        "isEffectiveFrequency": False,
        "source": "per-worker QueryProcessCycleTime delta divided by worker process CPU time",
        "totalCyclesDelta": total_cycles,
        "cyclesPerCpuSecondAggregate": (
            int(round(total_cycles / (total_cpu_ms / 1000.0)))
            if total_cycles is not None and total_cpu_ms > 0 else None),
        "perWorker": [
            {"index": r.get("index"), "cyclesDelta": r.get("cyclesDelta"),
             "cyclesPerCpuSecond": r.get("cyclesPerCpuSecond"),
             "iterationsPerCpuSecond": r.get("iterationsPerCpuSecond")}
            for r in results
        ],
        "interpretation": (
            "machine-local cycle-count proxy from QueryProcessCycleTime divided by process CPU "
            "time; NOT an effective frequency, not an OS core-clock reading and not calibrated; "
            "see top-level effectiveFrequency for the separate read-only PDH diagnostic"
        ),
    }
    if not cycle_proxy["available"] and results:
        cycle_proxy["error"] = "cycle counter unavailable for at least one worker"
    return {
        "schema": SCHEMA,
        "status": status,
        "error": _public_error(failure) if failure is not None else None,
        "params": {"seconds": telemetry["seconds"], "workers": telemetry["workers"],
                   "sampleIntervalMs": round(SAMPLE_INTERVAL_S * 1000, 3),
                   "batchIterations": BATCH_ITERATIONS,
                   "bucketIntervalMs": BUCKET_INTERVAL_MS},
        "bounds": {
            "requestedSeconds": telemetry["seconds"],
            "graceSeconds": telemetry["graceSeconds"],
            "hardWallMs": round(telemetry["hardWallMs"], 3),
            "workingSetBytesLimit": WORKING_SET_BUDGET,
            "logBytesLimit": LOG_BUDGET,
            "maxWorkers": min(MAX_WORKERS_CAP, max(1, os.cpu_count() or 1)),
            "scope": "hard wall, working set and log sizes enforced in launcher loop; worker self-stops at deadline",
        },
        "startedAtMs": telemetry["startedAtMs"],
        "outerWallMs": telemetry["outerWallMs"],
        "lifecycle": telemetry["lifecycle"],
        "machine": telemetry.get("machine") or {"available": False, "error": "not collected"},
        "jobs": {
            "inherited": telemetry.get("inheritedJob") or {"available": False, "error": "not collected"},
            "inner": {
                "createdByLauncher": True, "nonInheritable": True, "killOnJobClose": True,
                "requestedLimitFlags": 0x2000, "requestedLimitFlagNames": ["KILL_ON_JOB_CLOSE"],
                "start": telemetry.get("innerJobStart") or {"available": False, "error": "not collected"},
                "end": telemetry.get("innerJobEnd") or {"available": False, "error": "not collected"},
            },
            "visibilityNote": (
                "inherited Job query uses the NULL handle (Job associated with calling process; "
                "innermost inherited Job when nested); outer nested Job limits and CPU rate "
                "controls are not visible through NULL; CPU rate control is queried separately "
                "via JobObjectCpuRateControlInformation(15)"
            ),
        },
        "launcher": {
            "platform": sys.platform,
            "arch": "x64" if c.sizeof(c.c_void_p) == 8 else "unknown",
            "pythonVersion": platform.python_version(),
            "windowsBuild": platform.version(),
            "cpuCount": os.cpu_count(),
            "process": telemetry.get("launcherProcess") or {"available": False, "error": "not collected"},
        },
        "workers": worker_list,
        "aggregate": {
            "completedWorkers": len(results),
            "totalIterations": total_iterations,
            "totalProcessCpuMs": round(total_cpu_ms, 3),
            "totalCyclesDelta": total_cycles,
            "maxLoopCheckGapMs": (max((r.get("maxLoopCheckGapMs", 0.0) for r in results), default=None)
                                  if results else None),
        },
        "cycleProxy": cycle_proxy,
        "effectiveFrequency": _effective_frequency_document(telemetry),
        "power": {
            "start": (pre or {}).get("power", {"available": False, "error": "pre snapshot unavailable"}),
            "end": (post or {}).get("power", {"available": False, "error": "post snapshot unavailable"}),
            "temperature": {
                "available": False, "value": None,
                "reason": "not sampled: no documented unprivileged user-mode Windows CPU temperature API is used; unknown",
            },
            "packagePower": {
                "available": False, "value": None,
                "reason": "not sampled: no documented unprivileged user-mode Windows CPU package power API is used; unknown",
            },
            "frequencyLimitProxy": {
                "available": bool(pre and post and pre.get("processorPower", {}).get("available")
                                  and post.get("processorPower", {}).get("available")),
                "source": "CallNtPowerInformation(ProcessorInformation=11): MhzLimit, MaxMhz, CurrentMhz",
                "start": (pre or {}).get("processorPower"),
                "end": (post or {}).get("processorPower"),
                "note": "OS-reported frequency cap/current-Mhz proxy; not a temperature or package-power measurement",
            },
        },
        "backgroundLoad": _background_load(rows, pre, post),
        "systemMemory": {
            "start": (pre or {}).get("systemMemory", {"available": False, "error": "pre snapshot unavailable"}),
            "end": (post or {}).get("systemMemory", {"available": False, "error": "post snapshot unavailable"}),
        },
        "result": {
            "status": status,
            "error": _public_error(failure) if failure is not None else None,
            "allWorkersExitedCleanly": bool(workers) and all(
                w["exitCode"] == 0 and not w["resultError"] and not w["killedByLauncher"]
                for w in workers),
            "workerExitCodes": [w["exitCode"] for w in workers],
            "outerWallMs": telemetry["outerWallMs"],
            "killedByLauncher": [w["index"] for w in workers if w["killedByLauncher"]],
            "reportFile": "cpu_control.json",
        },
    }


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--worker" in argv:
        worker_main(argv)
    else:
        parent_main(argv)


if __name__ == "__main__":
    main()
