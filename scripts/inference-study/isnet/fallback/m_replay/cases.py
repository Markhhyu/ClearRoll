"""Pure synthetic mask-preview experiment. Does not open files or launch a host."""

from __future__ import annotations

import hashlib
import json
import math
import re
import struct
from array import array
from sys import byteorder

A = ("AM", "AR")
B = ("BM1", "BM2", "BR1", "BR2")
AREA = 256 * 256
TASK = "subject-segmentation"
CONTRACT = {
    "version": 1,
    "device_min": -1,
    "device_max": 15,
    "allow_cpu_fallback": True,
    "pv2_allow_heuristic": True,
}
NAV = {
    "viewport_roi": "render_view.full: {x,y,width,height} native display pixels",
    "progress_id": "open, redecode, thumbnail, render_view: unique string",
}
NEGATIVE = (
    {"device_id": 65535},
    {"device_id": -2},
    {"device_id": 0.5},
    {"device_id": "1"},
    {"device_id": False},
    {"ep_preference": "invalid"},
    {"idle_timeout_secs": -1},
    {"smart_worker_path": 5},
    {"intra_threads": 257},
)
MISSING = "model_missing"
BROKEN = "model_load_failed"
MALFORMED = b"malformed synthetic model"


def require(ok, what):
    if not ok:
        raise ValueError(what)


def same(got, want, what):
    """JSON equality, including the distinction between true and 1."""
    require(
        json.dumps(got, sort_keys=True, allow_nan=False)
        == json.dumps(want, sort_keys=True, allow_nan=False),
        what,
    )


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tiff():
    tags = [
        (256, 4, 1, 256),
        (257, 4, 1, 256),
        (258, 3, 3, 146),
        (259, 3, 1, 1),
        (262, 3, 1, 2),
        (273, 4, 1, 158),
        (277, 3, 1, 3),
        (278, 4, 1, 256),
        (279, 4, 1, 3 * AREA),
        (284, 3, 1, 1),
        (339, 3, 3, 152),
    ]
    ifd = b"".join(struct.pack("<HHII", *entry) for entry in tags)
    raw = b"".join(
        bytes((220, 180, 150)) if (x - 92) ** 2 + (y - 128) ** 2 < 64**2 else bytes((30, 45, 60))
        for y in range(256)
        for x in range(256)
    )
    return (
        b"II" + struct.pack("<HIH", 42, 8, len(tags)) + ifd + struct.pack("<I6H", 0, 8, 8, 8, 1, 1, 1) + raw
    )


def verify_tiff(data):
    require(len(data) == 196766 and data[:10] == b"II*\0\x08\0\0\0\x0b\0", "TIFF size or IFD")
    tags = {}
    for offset in range(10, 142, 12):
        tag, kind, n, value = struct.unpack_from("<HHII", data, offset)
        require(tag not in tags, "duplicate TIFF tag")
        tags[tag] = (kind, n, value)
    require(data[142:158] == bytes.fromhex("00000000080008000800010001000100"), "RGB8 arrays")
    require(
        tags[273] == (4, 1, 158)
        and tags[279] == (4, 1, 196608)
        and tags[273][2] + tags[279][2] == len(data),
        "strip extent",
    )
    require(data == tiff(), "unexpected tag or synthetic pixel")


def coverage(data):
    require(type(data) is bytes and len(data) == AREA, "coverage size")
    fg = union = conjunction = asymmetry = 0
    for i, u in enumerate(data):
        y, x = divmod(i, 256)
        inside = ((x + 0.5 - 128) / 76.8) ** 2 + ((y + 0.5 - 128) / 97.28) ** 2 <= 1
        on = u >= 128
        fg += on
        union += on or inside
        conjunction += on and inside
        asymmetry += on != (data[i ^ 255] >= 128)
    require(0 < fg < AREA and asymmetry > 0, "symmetric or trivial coverage")
    require(100 * conjunction < 98 * union, "centre ellipse")
    return {
        "sha": digest(data),
        "foreground": fg,
        "mirror_changes": asymmetry,
        "intersection": conjunction,
        "union": union,
    }


def response(request, reply, data):
    require(type(reply) is dict and type(reply.get("ok")) is bool, "envelope")
    same(reply.get("id"), request["id"], "request ID")
    key = "result" if reply["ok"] else "error"
    require(set(reply) == {"id", "ok", key} and type(reply[key]) is dict, "reply fields")
    require(type(data) is bytes, "reply payload")
    if reply["ok"] and request["method"] == "mask_preview":
        same(reply[key]["width"], 256, "mask width")
        same(reply[key]["height"], 256, "mask height")
        require(len(data) == AREA, "mask size")
    else:
        require(not data, "unexpected payload")
    if not reply["ok"]:
        error = reply[key]
        require(
            set(error) in ({"code", "message"}, {"code", "message", "subject_ai"})
            and type(error["message"]) is str
            and 0 < len(error["message"]) <= 256
            and "\n" not in error["message"]
            and "\r" not in error["message"],
            "error message",
        )
    return reply[key]


def metadata(phase, reason, cached):
    real = phase == "ai"
    return {
        "source": phase,
        "inferred": real and cached == "none",
        "cache": cached,
        "model": "isnet" if real else "custom",
        "provider": "DirectML" if real else None,
        "requested_ep": "dml" if real else "auto",
        "requested_device": 0,
        "device": 0 if real else None,
        "cpu_fallback": False,
        "reason": reason,
    }


def validate_device(arm, hello, schema, device):
    require(
        {
            "mask_preview",
            "open",
            "close",
            "params_schema",
            "configure_ai_runtime",
            "ai_runtime_status",
            "set_segmentation_model",
            "shutdown",
        }
        <= set(hello["methods"]),
        "methods",
    )
    same(hello["process_versions"], [1, 2], "process versions")
    same(
        hello["view_options"],
        ["no_film", "export_intent", "optical_dodge_burn", "viewport_roi"],
        "view options",
    )
    backend = hello["backend"]
    caps = hello["capabilities"]
    inner = caps["backend"]
    require(
        backend["api"] == "vulkan"
        and backend["available"] is True
        and backend["device_name"] == device == inner["gpu"]
        and backend["math_mode"] == inner["math_mode"]
        and inner["math_mode"].startswith("Vulkan probe passed")
        and inner["vulkan_api_version"] == "1.2"
        and backend["render_core"] == inner["render_core"] == "native-vulkan"
        and inner["working_precision"] == "float32",
        "backend",
    )
    nav = caps["raw_navigation_v2"]
    require(nav is True and "navigation_options" in schema, "navigation capability")
    same(schema["navigation_options"], NAV, "navigation options")
    for obj in (caps, schema):
        if arm == "R":
            same(obj["subject_ai"], CONTRACT, "subject contract")
        else:
            require("subject_ai" not in obj, "unexpected M capability")
    return {
        "navigation": nav,
        "contract": arm == "R",
        "math": inner["math_mode"],
        "core": inner["render_core"],
    }


def run(role, call, device, photo, models):
    """The caller transports each frame or replays the exact request/reply pair.

    A runs both faults; B runs either the initial warm-up or disk reload.
    Never make the fallback observed on M a permissible outcome on R.
    """
    require(role in A + B, "role")
    arm = role[1]
    errors = []
    masks = []
    radial = []
    identifier = 0

    def ask(method, params=None, failure=None, expected_ai=None, optional_legacy=False):
        nonlocal identifier
        identifier += 1
        request = {"id": identifier, "method": method, "params": {} if params is None else params}
        reply, data = call(request)
        record = response(request, reply, data)
        if reply["ok"]:
            require(failure is None or optional_legacy, "accepted invalid request")
        else:
            require(failure is not None and record["code"] == failure, "wrong error")
            if failure == "engine_error":
                require(record["message"] == "subject mask is unavailable", "subject error")
            else:
                fields = [k for k in params if k != "idle_timeout_secs" or params[k] != 21]
                require(len(fields) == 1 and record["message"] == "invalid " + fields[0], "config error")
            errors.append((identifier, failure, record["message"]))
        if expected_ai is None:
            require("subject_ai" not in record, "unexpected subject metadata")
        else:
            same(record["subject_ai"], expected_ai, "outcome")
        return record, data

    def status():
        return ask("ai_runtime_status")[0]

    h = ask("hello")[0]
    schema = ask("params_schema", expected_ai=CONTRACT if arm == "R" else None)[0]
    info = validate_device(arm, h, schema, device)
    before = status()
    require(before["ep_preference"] == "auto", "initial ep")
    same(before["device_id"], 0, "initial device")
    if role in A:
        result, _ = ask("configure_ai_runtime", {"device_id": 65535}, "bad_request" if arm == "R" else None)
        if arm == "M":
            same(result["ai"], before, "M invalid runtime applied")
        same(status(), before, "atomic runtime")
        if arm == "R":
            for patch in NEGATIVE:
                ask("configure_ai_runtime", {"idle_timeout_secs": 21, **patch}, "bad_request")
                same(status(), before, "partial runtime write")
    else:
        config = {"device_id": 0, "ep_preference": "dml"}
        result, _ = ask("configure_ai_runtime", config)
        active = status()
        same(result["ai"], active, "configure/readback")
        same({k: active[k] for k in config}, config, "DML request")
    opened, _ = ask("open", {"path": photo, "process_version": 2})
    session = opened["session"]
    require(isinstance(session, str) and session, "session")
    same([opened[k] for k in ("width", "height", "process_version")], [256, 256, 2], "input")
    summaries = []
    stats = None
    for reason in (MISSING, BROKEN) if role in A else ("none",):
        ask("set_segmentation_model", {"path": models[reason]})
        legacy = 0
        for index, pv in enumerate((1, 2, 2, 1, None) if role in A else (2, 2, None)):
            ordinary = pv is None
            layer = {
                "kind": "radial" if ordinary else "subject",
                "invert": False,
                "feather": 0.35,
                "exposure": 1.0,
            }
            params = {
                "session": session,
                "width": 256,
                "height": 256,
                "no_film": True,
                "process_version": pv or 2,
                "adjustments": {"localAdjustments": [layer]},
            }
            kind = "ai" if role in B else "failed" if pv == 1 else "colour"
            cache = (
                ("mask" if index == 1 else "prediction" if role.endswith("2") else "none")
                if role in B
                else "none"
            )
            expected = metadata(kind, reason, cache) if not ordinary and arm == "R" else None
            _record, data = ask(
                "mask_preview",
                params,
                "engine_error" if pv == 1 else None,
                expected,
                optional_legacy=arm == "M" and pv == 1 and (index != 0 or reason != MISSING),
            )
            if ordinary:
                require(data[0] == 0 and data[128 * 256 + 128] == 255, "radial control")
                radial.append(data)
            elif data:
                if pv == 1:
                    legacy += 1
                else:
                    if stats is None:
                        stats = coverage(data)
                    masks.append(data)
                require(masks and data == masks[0], "different same-input coverage")
        current = status()
        task = current["tasks"][TASK]
        require(
            task["configured"] is True
            and task["loaded"] is False
            and task["available"] is False
            and task["backend"] == "onnx"
            and task["model_path"] == models[reason],
            "task release or model",
        )
        same(current["device_id"], 0, "device drift")
        require(current["ep_preference"] == ("auto" if role in A else "dml"), "preference drift")
        if arm == "R" or role in B:
            require(task["provider"] == "none", "stale provider")
        if role in B and role.endswith("1"):
            require(
                current["ort_loaded"] is True and "DmlExecutionProvider" in current["available_providers"],
                "DML unavailable",
            )
        summaries.append(
            {
                "reason": reason,
                "legacy_successes": legacy,
                "reported_provider": task["provider"],
                "runtime": current.get("ort_version"),
                "loaded": current["ort_loaded"],
            }
        )
    require(all(v == radial[0] for v in radial), "radial drift")
    ask("close", {"session": session})
    ask("shutdown")
    return (
        {
            "role": role,
            "device": info,
            "rows": summaries,
            "coverage": stats,
            "requests": identifier,
            "radial": digest(radial[0]),
            "errors": errors,
        },
        masks,
        radial,
    )


def fnv(content):
    value = 14695981039346656037
    for v in content:
        value = ((value ^ v) * 1099511628211) & ((1 << 64) - 1)
    return value


def grid(arm, key, data):
    """Decode only this experiment's two formats. Bind the header and FP32 payload."""
    require(arm in ("M", "R") and re.fullmatch("[a-f0-9]{32}", key), "key")
    prefix = 8 if arm == "M" else 192
    require(type(data) is bytes and len(data) == prefix + 4194304, "cache size")
    layout = data[:prefix]
    content = data[prefix:]
    name = key.encode("ascii")
    checksum = fnv(struct.pack("<I", 32) + name + content)
    if arm == "M":
        require(layout == struct.pack("<Q", checksum), "M checksum")
    else:
        expected = bytearray(192)
        struct.pack_into(
            "<8s6I3Q", expected, 0, b"CRSPV2\0\0", 2, 192, 1048576, 1, 0, 0, checksum, 0, fnv(name)
        )
        for offset, item in (
            (60, b"ai"),
            (76, b"none"),
            (92, b"isnet"),
            (108, b"DirectML"),
            (132, b"dml"),
            (156, b"none"),
        ):
            expected[offset : offset + len(item)] = item
        struct.pack_into("<Q", expected, 40, fnv(expected))
        require(layout == expected, "R identity, flags or checksum")
    values = array("f")
    values.frombytes(content)
    if byteorder != "little":
        values.byteswap()
    require(len(values) == 1048576 and all(0 <= x <= 1 for x in values), "probability range")
    return values


def paired(x, y):
    require(len(x) == len(y) == 1048576, "grid length")

    def differences():
        for a, b in zip(x, y, strict=True):
            require(0 <= a <= 1 and 0 <= b <= 1, "range")
            yield abs(a - b)

    maximum = max(differences())
    mean = math.fsum(differences()) / len(x)
    require(maximum <= 1e-4 and mean <= 1e-5, "probability drift")
    return {"maximum": maximum, "mean": mean}


def associate(role, log, offsets, requests):
    """The native log at both ends of each RPC brackets the first subject request."""
    require(role in B and requests == 13 and len(offsets) == requests, "request anchors")
    last = 0
    for i, (start, end) in enumerate(offsets, 1):
        require(
            type(start) is int and type(end) is int and last <= start <= end <= len(log), "request offsets"
        )
        if i == 8:
            part = log[start:end]
            if role.endswith("1"):
                expected = (b"subject segmenter:", b"subject provider=", b"subject prediction cache stored")
            else:
                expected = (b"subject prediction cache hit",)
            require(all(part.count(x) == log.count(x) == 1 for x in expected), "wrong execution request")
            order = [part.index(x) for x in expected]
            require(sorted(order) == order, "execution order")
        last = end


def execution(result, log, missing, malformed):
    """Only expected RPC rejections and both intentional model faults are exempt."""
    expected = [
        f"clearroll-host error: request #{k} failed: {code}: {msg}" for k, code, msg in result["errors"]
    ]
    role = result["role"]
    require(role in A + B, "unknown execution")
    rejected = []
    warnings = []
    calls = []
    stored = hits = started = stopped = ready = 0
    for line in log.decode("utf-8", errors="strict").splitlines():
        require(
            not re.search(
                r"lost|fatal|abort(ed)?|out[_\s-]+((host|device)[_\s-]+)?memory|vk_error\w*|VUID-|SYNC-HAZARD-|(?:vk[_\s-]*)?result[^\r\n\d-]*-[1-9]\d*\b",
                line,
                re.IGNORECASE,
            ),
            "device fault",
        )
        if line.startswith("clearroll-host error:"):
            rejected.append(line)
            continue
        match = re.fullmatch(
            r"clearroll-host warn: subject model unavailable: (.+) \(falling back to colour matte\)", line
        )
        if match:
            error = match[1]
            if error == "ONNX model not found: " + missing:
                warnings.append(MISSING)
            elif re.fullmatch(
                r"Load model from " + re.escape(malformed) + r" failed: ?[Pp]rotobuf parsing failed\.?",
                error,
            ):
                warnings.append(BROKEN)
            else:
                raise ValueError("unexpected warning")
            continue
        require(
            not re.search(
                r"\b(errors?|fail(ed|ures?)?|warn(ing)?|lost|fatal|abort(ed)?|device[_\s-]+lost|out[_\s-]+((host|device)[_\s-]+)?memory|vk_error\w*)\b|VUID-|SYNC-HAZARD-|(?:vk[_\s-]*)?result[^\r\n\d-]*-[1-9]\d*\b",
                line,
                re.IGNORECASE,
            ),
            "native warning or error",
        )
        if line.startswith("clearroll-host info: subject provider="):
            match = re.fullmatch(
                r"clearroll-host info: subject provider=DirectML prepare_ms=(\d+\.\d) inference_ms=(\d+\.\d) release_ms=(\d+\.\d)",
                line,
            )
            require(
                match and all(0 < float(x) < 105000 for x in match.groups()),
                "DirectML execution or release",
            )
            calls.append("DirectML")
        elif line == "clearroll-host info: subject prediction cache stored":
            stored += 1
        elif line == "clearroll-host info: subject prediction cache hit":
            hits += 1
        elif line.startswith("clearroll-host info: subject segmenter: "):
            require(
                re.fullmatch(
                    r"clearroll-host info: subject segmenter: isnet-general-use\.onnx ready \(DirectML, [1-9]\d* intra-op threads\)",
                    line,
                ),
                "segmenter model",
            )
            ready += 1
        elif line.startswith("clearroll-host info: engine up in "):
            require("Vulkan probe passed" in line, "device math diagnostic")
            started += 1
        elif line == "clearroll-host info: shutdown requested":
            stopped += 1
        elif "subject" in line.lower():
            raise ValueError("unknown subject log")
    require(started == stopped == 1 and rejected == expected, "process or RPC errors")
    require(warnings == ([MISSING, BROKEN] if role in A else []), "fault sequence")
    initial = int(role.endswith("1"))
    require(
        len(calls) == stored == ready == initial and hits == int(role.endswith("2")),
        "Run or cache evidence",
    )
    return {
        "missing": warnings.count(MISSING),
        "broken": warnings.count(BROKEN),
        "runs": len(calls),
        "hits": hits,
        "stores": stored,
        "rejected": len(rejected),
    }
