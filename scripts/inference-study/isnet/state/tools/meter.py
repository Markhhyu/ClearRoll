"""Low-overhead read-only Windows CPU-state meter for CR-65F-CPU-STATE-80D7.

One primed PDH query, reusing the Win32/PDH bindings in
``scripts/inference-study/isnet/decay/diagnostics/observe.py``, collects:

* per-logical-processor ``% Processor Time``, ``Actual Frequency``,
  ``Performance Limit Flags`` and ``% Performance Limit``, grouped by the
  ``EfficiencyClass`` reported by ``GetSystemCpuSetInformation``;
* dynamically enumerated ACPI thermal zones: ``High Precision Temperature``,
  ``Throttle Reasons`` and ``% Passive Limit``;
* ``\\Energy Meter(*)\\Power`` for instance ``RAPL_Package0_PKG`` in milliwatts;
* the active power scheme as a category plus change flags only.

All values are OS/system counters (proxies), not direct hardware reads.  The
meter is read-only: it never writes configuration, never runs workload, and
never returns host names, counter-instance paths, thermal-zone names, power
scheme GUIDs or file paths.  Missing or invalid dynamic values are ``None``.
"""

from __future__ import annotations

import ctypes as c
import importlib.util
import math
import re
import sys
import time
from pathlib import Path
from typing import Any

SCHEMA = "clearroll-isnet-cpu-state-meter/1"
MIN_COLLECT_INTERVAL_S = 0.05

_PROCESSOR_COUNTERS = {
    "percentProcessorTime": r"\Processor Information(*)\% Processor Time",
    "actualFrequencyMhz": r"\Processor Information(*)\Actual Frequency",
    "performanceLimitFlags": r"\Processor Information(*)\Performance Limit Flags",
    "percentPerformanceLimit": r"\Processor Information(*)\% Performance Limit",
}
_PROCESSOR_FIELDS = tuple(_PROCESSOR_COUNTERS)
_THERMAL_COUNTERS = {
    "highPrecisionTemperatureRaw": (
        r"\Thermal Zone Information(*)\High Precision Temperature"
    ),
    "throttleReasons": r"\Thermal Zone Information(*)\Throttle Reasons",
    "percentPassiveLimit": r"\Thermal Zone Information(*)\% Passive Limit",
}
_THERMAL_FIELDS = tuple(_THERMAL_COUNTERS)
_ENERGY_COUNTER = r"\Energy Meter(*)\Power"
_ENERGY_INSTANCE = "rapl_package0_pkg"
_ALL_COUNTERS = {
    **_PROCESSOR_COUNTERS,
    **_THERMAL_COUNTERS,
    "energyPower": _ENERGY_COUNTER,
}
_ENERGY_KEY = "energyPower"

_PDH_MORE_DATA = 0x800007D2
_PROCESSOR_INSTANCE_RE = re.compile(r"^(\d+)(?:,(\d+))?$")
_GUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
# Standard Microsoft power-scheme GUIDs, used only to derive a category.
_POWER_SCHEME_CATEGORIES = {
    "381b4222-f694-41f0-9685-ff5bb260df2e": "balanced",
    "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": "high_performance",
    "a1841308-3541-4fab-bc81-f71556f20b4a": "power_saver",
    "e9a42b02-d5df-448d-aa00-03f14749eb61": "ultimate_performance",
}


class _CpuSetInfo(c.Structure):
    """SYSTEM_CPU_SET_INFORMATION record for Type == CpuSetInformation (x64)."""

    _fields_ = [
        ("Size", c.c_uint32),
        ("Type", c.c_uint32),
        ("Id", c.c_uint32),
        ("Group", c.c_uint16),
        ("LogicalProcessorIndex", c.c_uint8),
        ("CoreIndex", c.c_uint8),
        ("LastLevelCacheIndex", c.c_uint8),
        ("NumaNodeIndex", c.c_uint8),
        ("EfficiencyClass", c.c_uint8),
        ("Flags", c.c_uint8),
        ("Reserved", c.c_uint32),
        ("AllocationTag", c.c_uint64),
    ]


_observe_module: Any = None


def _load_observe() -> Any:
    """Import the decay diagnostics module lazily, keeping its path private."""
    global _observe_module
    if _observe_module is not None:
        return _observe_module
    if sys.platform != "win32":
        raise RuntimeError("Windows only")
    path = (
        Path(__file__).resolve().parents[2] / "decay" / "diagnostics" / "observe.py"
    )
    try:
        spec = importlib.util.spec_from_file_location("_cr65f_decay_observe", path)
        if spec is None or spec.loader is None:
            raise ImportError("observe.py not loadable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as exc:
        raise RuntimeError(
            f"observe bindings unavailable ({type(exc).__name__})"
        ) from None
    _observe_module = module
    return module


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _round(value: float | None, digits: int = 3) -> float | None:
    return None if value is None else round(value, digits)


def _as_flag_int(value: float | None) -> int | None:
    return None if value is None else int(round(value))


def _temperature_celsius(raw_deci_kelvin: float | None) -> float | None:
    if raw_deci_kelvin is None:
        return None
    return round(raw_deci_kelvin / 10.0 - 273.15, 2)


def _normalize_guid(guid: str) -> str:
    return guid.strip().lower().strip("{}")


def _power_scheme_category(guid: Any) -> str | None:
    if not isinstance(guid, str):
        return None
    normalized = _normalize_guid(guid)
    if not _GUID_RE.match(normalized):
        return None
    return _POWER_SCHEME_CATEGORIES.get(normalized, "custom")


def _read_active_power_scheme_guid() -> str:
    if sys.platform != "win32":
        raise RuntimeError("Windows only")
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE,
        r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes",
    ) as key:
        value, _ = winreg.QueryValueEx(key, "ActivePowerScheme")
    return str(value)


def _scheme_error(exc: BaseException) -> str:
    if isinstance(exc, OSError) and getattr(exc, "winerror", None) is not None:
        return f"power scheme read error {exc.winerror}"
    return f"power scheme read error ({type(exc).__name__})"


def _parse_processor_instance(name: str) -> tuple[int, int] | None:
    match = _PROCESSOR_INSTANCE_RE.match(name)
    if match is None:
        return None
    if match.group(2) is None:
        return (0, int(match.group(1)))
    return (int(match.group(1)), int(match.group(2)))


def _summary(values: list[float | int | None]) -> dict[str, float | None]:
    numbers = [float(value) for value in values if value is not None]
    if not numbers:
        return {"mean": None, "min": None, "max": None}
    return {
        "mean": round(sum(numbers) / len(numbers), 3),
        "min": min(numbers),
        "max": max(numbers),
    }


class _PdhQuery:
    """Single primed PDH query holding every wildcard counter used by Meter."""

    def __init__(self, observe: Any):
        self.observe = observe
        self.query: Any = None
        self.counters: dict[str, Any] = {}
        self.errors: dict[str, str] = {}
        self.error: str | None = None
        self.closed = False
        self.prime_error: str | None = None
        self.last_collect = 0.0
        self._fmt = int(observe.PDH_FMT_DOUBLE | observe.PDH_FMT_NOCAP100)
        self._get_array = observe._bind(
            observe.pdh,
            "PdhGetFormattedCounterArrayW",
            c.c_long,
            [
                c.c_void_p,
                c.c_uint32,
                c.POINTER(c.c_uint32),
                c.POINTER(c.c_uint32),
                c.c_void_p,
            ],
        ) if observe.pdh is not None else None

        class _CounterValueItem(c.Structure):
            _fields_ = [
                ("szName", c.c_wchar_p),
                ("FmtValue", observe.PDH_FMT_COUNTERVALUE),
            ]

        self._item_type = _CounterValueItem
        if observe.pdh is None or observe.PdhOpenQueryW is None:
            self.error = "pdh.dll or PdhQuery bindings unavailable"
            return
        if observe.PdhAddEnglishCounterW is None or observe.PdhCollectQueryData is None:
            self.error = "PDH counter bindings unavailable"
            return
        try:
            query = c.c_void_p()
            status = int(observe.PdhOpenQueryW(None, 0, c.byref(query)))
            if status != 0 or not query.value:
                self.error = (
                    f"PdhOpenQueryW PDH_STATUS {observe._pdh_hex(status)}"
                )
                return
            self.query = query
            for key, path in _ALL_COUNTERS.items():
                counter = c.c_void_p()
                status = int(
                    observe.PdhAddEnglishCounterW(
                        query, path, 0, c.byref(counter)
                    )
                )
                if status == 0 and counter.value:
                    self.counters[key] = counter
                else:
                    self.errors[key] = (
                        f"PdhAddEnglishCounterW PDH_STATUS "
                        f"{observe._pdh_hex(status)}"
                    )
            # Prime the query so rate counters have a previous sample on the
            # first sample() call.
            self.prime_error = self.collect()
        except Exception as exc:
            self.error = f"PDH query failed ({type(exc).__name__})"
            self.close()

    def _hex(self, status: int) -> str:
        return self.observe._pdh_hex(status)

    def collect(self) -> str | None:
        if self.query is None or self.closed:
            return self.error or "PDH query unavailable"
        try:
            status = int(self.observe.PdhCollectQueryData(self.query))
        except Exception as exc:
            return f"PdhCollectQueryData failed ({type(exc).__name__})"
        if status != 0:
            return f"PdhCollectQueryData PDH_STATUS {self._hex(status)}"
        self.last_collect = time.monotonic()
        return None

    def elapsed_since_collect(self) -> float:
        return time.monotonic() - self.last_collect

    def read_array(self, key: str) -> tuple[dict[str, float | None], str | None]:
        """Return ``{instanceName: valueOrNone}, errorOrNone`` for one counter."""
        if self.query is None or self.closed:
            return {}, self.error or "PDH query unavailable"
        if self._get_array is None:
            return {}, "PdhGetFormattedCounterArrayW unavailable"
        if key not in self.counters:
            return {}, self.errors.get(key, "counter not added")
        counter = self.counters[key]
        size = c.c_uint32(0)
        count = c.c_uint32(0)
        try:
            for _ in range(4):
                # A retry after PDH_MORE_DATA must query the required size
                # again with a null buffer and zeroed size/count.
                size.value = 0
                count.value = 0
                status = int(
                    self._get_array(
                        counter,
                        self._fmt,
                        c.byref(size),
                        c.byref(count),
                        None,
                    )
                )
                unsigned = status & 0xFFFFFFFF
                if unsigned == _PDH_MORE_DATA:
                    if size.value == 0:
                        return {}, "PdhGetFormattedCounterArrayW empty buffer"
                    buffer = c.create_string_buffer(size.value)
                    status = int(
                        self._get_array(
                            counter,
                            self._fmt,
                            c.byref(size),
                            c.byref(count),
                            c.cast(buffer, c.c_void_p),
                        )
                    )
                    if (status & 0xFFFFFFFF) == _PDH_MORE_DATA:
                        continue
                elif unsigned == 0:
                    if count.value == 0:
                        return {}, None
                    return {}, "PdhGetFormattedCounterArrayW returned no buffer size"
                else:
                    return {}, (
                        f"PdhGetFormattedCounterArrayW PDH_STATUS "
                        f"{self._hex(status)}"
                    )
                if status != 0:
                    return {}, (
                        f"PdhGetFormattedCounterArrayW PDH_STATUS "
                        f"{self._hex(status)}"
                    )
                items = c.cast(buffer, c.POINTER(self._item_type))
                values: dict[str, float | None] = {}
                valid_statuses = (
                    self.observe.PDH_CSTATUS_VALID_DATA,
                    self.observe.PDH_CSTATUS_NEW_DATA,
                )
                for index in range(count.value):
                    item = items[index]
                    name = item.szName
                    if not name:
                        continue
                    value_status = int(item.FmtValue.CStatus)
                    values[str(name)] = (
                        _safe_float(item.FmtValue.doubleValue)
                        if value_status in valid_statuses
                        else None
                    )
                return values, None
            return {}, "PdhGetFormattedCounterArrayW buffer resize limit"
        except Exception as exc:
            return {}, f"PdhGetFormattedCounterArrayW failed ({type(exc).__name__})"

    def close(self) -> None:
        if (
            self.query is not None
            and not self.closed
            and self.observe.PdhCloseQuery is not None
        ):
            try:
                self.observe.PdhCloseQuery(self.query)
            except Exception:
                pass
        self.closed = True
        self.query = None
        self.counters.clear()


class Meter:
    """Read-only CPU-state meter; use ``with Meter() as meter: meter.sample()``."""

    def __init__(self) -> None:
        self._closed = False
        self._observe: Any = None
        self._pdh: _PdhQuery | None = None
        self._init_error: str | None = None
        self._cpu_set: dict[tuple[int, int], int] = {}
        self._topology_error: str | None = None
        self._zone_labels: dict[str, str] = {}
        self._zone_names: set[str] = set()
        self._last_scheme_guid: str | None = None
        self._scheme_changes = 0

        if sys.platform != "win32":
            self._init_error = "Windows only"
            return
        try:
            observe = _load_observe()
        except Exception as exc:
            self._init_error = str(exc)
            return
        self._observe = observe
        self._read_topology(observe)
        try:
            self._pdh = _PdhQuery(observe)
        except Exception as exc:
            self._init_error = f"PDH query failed ({type(exc).__name__})"

    def _read_topology(self, observe: Any) -> None:
        try:
            get_info = observe._bind(
                observe.kernel32,
                "GetSystemCpuSetInformation",
                c.c_int,
                [
                    c.c_void_p,
                    c.c_uint32,
                    c.POINTER(c.c_uint32),
                    c.c_void_p,
                    c.c_uint32,
                ],
            )
            if get_info is None:
                self._topology_error = "GetSystemCpuSetInformation unavailable"
                return
            length = c.c_uint32(0)
            ok = get_info(None, 0, c.byref(length), None, 0)
            if not ok and length.value == 0:
                error = c.get_last_error() & 0xFFFFFFFF
                self._topology_error = (
                    f"GetSystemCpuSetInformation error {error}"
                )
                return
            if length.value == 0:
                self._topology_error = "GetSystemCpuSetInformation empty buffer"
                return
            buffer = c.create_string_buffer(length.value)
            ok = get_info(
                c.cast(buffer, c.c_void_p),
                length.value,
                c.byref(length),
                None,
                0,
            )
            if not ok:
                error = c.get_last_error() & 0xFFFFFFFF
                self._topology_error = (
                    f"GetSystemCpuSetInformation error {error}"
                )
                return
            base = c.addressof(buffer)
            total = min(int(length.value), len(buffer))
            offset = 0
            found: dict[tuple[int, int], int] = {}
            record_size = c.sizeof(_CpuSetInfo)
            while offset + 8 <= total:
                info = _CpuSetInfo.from_address(base + offset)
                size = int(info.Size)
                if size < 8 or offset + size > total:
                    break
                if int(info.Type) == 0 and size >= record_size:
                    key = (
                        int(info.Group),
                        int(info.LogicalProcessorIndex),
                    )
                    found[key] = int(info.EfficiencyClass)
                offset += size
            if not found:
                self._topology_error = (
                    "GetSystemCpuSetInformation returned no processors"
                )
                return
            self._cpu_set = found
        except Exception as exc:
            self._topology_error = (
                f"GetSystemCpuSetInformation failed ({type(exc).__name__})"
            )

    def _pdh_reason(
        self, pdh_open: bool, collect_error: str | None
    ) -> str | None:
        if collect_error:
            return collect_error
        if pdh_open:
            return None
        if self._init_error:
            return self._init_error
        if self._pdh is not None and self._pdh.error:
            return self._pdh.error
        return "PDH query unavailable"

    def _build_processor(
        self,
        arrays: dict[str, dict[str, float | None]],
        read_errors: dict[str, str],
        reason: str | None,
        pdh_open: bool,
        collect_error: str | None,
    ) -> dict[str, Any]:
        metric_values: dict[str, dict[tuple[int, int], float | None]] = {}
        for metric in _PROCESSOR_FIELDS:
            parsed: dict[tuple[int, int], float | None] = {}
            for name, value in (arrays.get(metric) or {}).items():
                key = _parse_processor_instance(name)
                if key is not None:
                    parsed[key] = _safe_float(value)
            metric_values[metric] = parsed

        topology_keys = sorted(self._cpu_set)
        seen = set(topology_keys)
        extras = sorted(
            {
                key
                for parsed in metric_values.values()
                for key in parsed
                if key not in seen
            }
        )
        keys = topology_keys + extras

        grouped: dict[str, dict[str, Any]] = {}
        for ordinal, key in enumerate(keys):
            efficiency_class = self._cpu_set.get(key)
            group_key = (
                str(efficiency_class)
                if efficiency_class is not None
                else "unknown"
            )
            core = {
                "logicalProcessor": ordinal,
                "percentProcessorTime": _round(
                    metric_values["percentProcessorTime"].get(key)
                ),
                "actualFrequencyMhz": _round(
                    metric_values["actualFrequencyMhz"].get(key)
                ),
                "performanceLimitFlags": _as_flag_int(
                    metric_values["performanceLimitFlags"].get(key)
                ),
                "percentPerformanceLimit": _round(
                    metric_values["percentPerformanceLimit"].get(key)
                ),
            }
            bucket = grouped.setdefault(
                group_key, {"efficiencyClass": efficiency_class, "cores": []}
            )
            bucket["cores"].append(core)

        def sort_key(group_key: str) -> tuple[int, int]:
            return (1, 0) if group_key == "unknown" else (0, int(group_key))

        classes: dict[str, Any] = {}
        for group_key in sorted(grouped, key=sort_key):
            bucket = grouped[group_key]
            cores = bucket["cores"]
            classes[group_key] = {
                "efficiencyClass": bucket["efficiencyClass"],
                "logicalProcessorCount": len(cores),
                "summary": {
                    "percentProcessorTime": _summary(
                        [core["percentProcessorTime"] for core in cores]
                    ),
                    "actualFrequencyMhz": _summary(
                        [core["actualFrequencyMhz"] for core in cores]
                    ),
                    "percentPerformanceLimit": _summary(
                        [core["percentPerformanceLimit"] for core in cores]
                    ),
                },
                "cores": cores,
            }

        errors = {
            "efficiencyClass": self._topology_error,
            **{
                metric: read_errors.get(metric) or reason
                for metric in _PROCESSOR_FIELDS
            },
        }
        available = bool(
            pdh_open
            and collect_error is None
            and any(metric not in read_errors for metric in _PROCESSOR_FIELDS)
        )
        return {
            "available": available,
            "efficiencyClassSource": (
                "GetSystemCpuSetInformation" if self._cpu_set else None
            ),
            "classes": classes,
            "errors": errors,
        }

    def _build_thermal(
        self,
        arrays: dict[str, dict[str, float | None]],
        read_errors: dict[str, str],
        reason: str | None,
        pdh_open: bool,
        collect_error: str | None,
    ) -> dict[str, Any]:
        parsed: dict[str, dict[str, float | None]] = {}
        successful: list[str] = []
        current_names: set[str] = set()
        for metric in _THERMAL_FIELDS:
            if metric in arrays and metric not in read_errors:
                successful.append(metric)
                values: dict[str, float | None] = {}
                for name, value in arrays[metric].items():
                    values[name] = _safe_float(value)
                    current_names.add(name)
                parsed[metric] = values
            else:
                parsed[metric] = {}

        if successful:
            names = current_names
            self._zone_names = set(names)
        else:
            names = set(self._zone_names)

        for name in sorted(names):
            if name not in self._zone_labels:
                self._zone_labels[name] = f"z{len(self._zone_labels)}"
        ordered = sorted(names, key=lambda name: int(self._zone_labels[name][1:]))

        zones = []
        for name in ordered:
            raw_temperature = _round(
                parsed["highPrecisionTemperatureRaw"].get(name)
            )
            zones.append(
                {
                    "zone": self._zone_labels[name],
                    "highPrecisionTemperatureRaw": raw_temperature,
                    "temperatureCelsius": _temperature_celsius(
                        raw_temperature
                    ),
                    "throttleReasons": _as_flag_int(
                        parsed["throttleReasons"].get(name)
                    ),
                    "percentPassiveLimit": _round(
                        parsed["percentPassiveLimit"].get(name)
                    ),
                }
            )

        errors = {
            "zones": (
                None
                if successful
                else (reason or "thermal zone counters unavailable")
            ),
            **{
                metric: read_errors.get(metric) or reason
                for metric in _THERMAL_FIELDS
            },
        }
        available = bool(
            pdh_open and collect_error is None and successful
        )
        return {
            "available": available,
            "zones": zones,
            "errors": errors,
        }

    def _sample_power_scheme(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "available": False,
            "category": None,
            "changed": None,
            "changesSinceStart": self._scheme_changes,
            "error": None,
        }
        try:
            guid = _read_active_power_scheme_guid()
        except Exception as exc:
            result["error"] = _scheme_error(exc)
            return result
        category = _power_scheme_category(guid)
        if category is None:
            result["error"] = "active power scheme unavailable"
            return result
        normalized = _normalize_guid(guid)
        changed = (
            self._last_scheme_guid is not None
            and normalized != self._last_scheme_guid
        )
        if changed:
            self._scheme_changes += 1
        self._last_scheme_guid = normalized
        result.update(
            available=True,
            category=category,
            changed=changed,
            changesSinceStart=self._scheme_changes,
            error=None,
        )
        return result

    def _unavailable(self, reason: str) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "processor": {
                "available": False,
                "efficiencyClassSource": None,
                "classes": {},
                "errors": {
                    "efficiencyClass": None,
                    **{metric: reason for metric in _PROCESSOR_FIELDS},
                },
            },
            "thermal": {
                "available": False,
                "zones": [],
                "errors": {
                    "zones": reason,
                    **{metric: reason for metric in _THERMAL_FIELDS},
                },
            },
            "energy": {
                "available": False,
                "powerMilliwatts": None,
                "error": reason,
            },
            "powerScheme": {
                "available": False,
                "category": None,
                "changed": None,
                "changesSinceStart": self._scheme_changes,
                "error": reason,
            },
        }

    def sample(self) -> dict[str, Any]:
        """Return one JSON-compatible snapshot (no timing, AC or total PDH)."""
        if self._closed:
            return self._unavailable("meter closed")

        pdh_open = bool(
            self._pdh is not None
            and self._pdh.query is not None
            and not self._pdh.closed
        )
        collect_error: str | None = None
        arrays: dict[str, dict[str, float | None]] = {}
        read_errors: dict[str, str] = {}

        if pdh_open:
            if self._pdh.elapsed_since_collect() < MIN_COLLECT_INTERVAL_S:
                collect_error = (
                    f"sample interval below {MIN_COLLECT_INTERVAL_S:g} s"
                )
            else:
                collect_error = self._pdh.collect()
            if collect_error is None:
                for key in _ALL_COUNTERS:
                    values, error = self._pdh.read_array(key)
                    arrays[key] = values
                    if error:
                        read_errors[key] = error
        reason = self._pdh_reason(pdh_open, collect_error)

        processor = self._build_processor(
            {key: arrays[key] for key in _PROCESSOR_FIELDS if key in arrays},
            {key: read_errors[key] for key in _PROCESSOR_FIELDS if key in read_errors},
            reason,
            pdh_open,
            collect_error,
        )
        thermal = self._build_thermal(
            {key: arrays[key] for key in _THERMAL_FIELDS if key in arrays},
            {key: read_errors[key] for key in _THERMAL_FIELDS if key in read_errors},
            reason,
            pdh_open,
            collect_error,
        )

        energy_error: str | None = None
        power_milliwatts: float | None = None
        if pdh_open and collect_error is None:
            if _ENERGY_KEY in read_errors:
                energy_error = read_errors[_ENERGY_KEY]
            else:
                values = arrays.get(_ENERGY_KEY, {})
                found = False
                for name, value in values.items():
                    if name.casefold() == _ENERGY_INSTANCE:
                        found = True
                        power_milliwatts = _round(_safe_float(value))
                        break
                if not found:
                    energy_error = f"instance {_ENERGY_INSTANCE} missing"
                elif power_milliwatts is None:
                    energy_error = "instance value unavailable"
        else:
            energy_error = reason

        energy = {
            "available": bool(
                pdh_open and collect_error is None and energy_error is None
            ),
            "powerMilliwatts": power_milliwatts,
            "error": energy_error,
        }

        return {
            "schema": SCHEMA,
            "processor": processor,
            "thermal": thermal,
            "energy": energy,
            "powerScheme": self._sample_power_scheme(),
        }

    def close(self) -> None:
        if self._pdh is not None:
            self._pdh.close()
        self._closed = True

    def __enter__(self) -> "Meter":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        self.close()
        return False
