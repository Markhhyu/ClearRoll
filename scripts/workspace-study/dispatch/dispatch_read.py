"""Read M-Q6b state summaries and check their correspondence to stored documents."""

from __future__ import annotations

import copy
import json

ORDER = [
    "plain",
    "library",
    "sync",
    "paste",
    "live",
    "grade",
    "bypass",
    "defaultH",
    "frame",
    "framePaste",
    "frameLive",
    "frameBypass",
    "legacy",
    "refused",
]


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def exact(a, b):
    return json.dumps(a, allow_nan=False, sort_keys=True) == json.dumps(b, allow_nan=False, sort_keys=True)


def profile(arm, k):
    need(k in ORDER and arm in ("M", "R"), "key")
    legacy = k == "legacy"
    source = "H" if k.startswith("frame") or k == "defaultH" else "-" if k == "plain" else "D"
    before = [1 if legacy else 2, "-", k in ("frameBypass", "bypass")]
    written = source if k not in ("defaultH", "refused", "grade") else "-"
    saved = [before[0], written, before[2]]
    opened = [saved[0], "-" if written == "H" else written, saved[2]]
    last = opened if legacy else before
    early = "blocked" if written == "H" and saved[2] else saved
    return {
        "key": k,
        "arm": arm,
        "source": source,
        "before": before,
        "saved": saved,
        "reopened": opened,
        "final": last,
        "version_allowed": opened[1] != "D",
        "early": early,
        "frozen": early,
        "late": last,
        "opened": opened,
        "chose": k == "live",
        "unchanged": True,
        "rejected": k == "refused",
    }


def classify(rows):
    need(type(rows) is list and len(rows) == 28, "size")
    output = {}
    for row, (arm, k) in zip(rows, [(a, k) for a in "MR" for k in ORDER], strict=True):
        need(exact(row, profile(arm, k)), "unexpected state")
        version, flag, off = row["saved"]
        decision = flag + ("-off" if off else "") if flag != "-" else "clean"
        if row["rejected"]:
            decision = "refused"
        if version == 1:
            decision = "legacy"
        output[arm + "-" + k] = decision
    return output


def state(x):
    need(type(x) is dict and "source" not in x and "_spkRevision" not in x, "metadata")
    p = x["params"]
    need(
        p["filmStock"] == "kodak_vision3_50d"
        and p["printStock"] == "kodak_2383"
        and p["scanFilm"] is False,
        "stock",
    )
    d, h = p["digitalIntermediate"], p["filmEdge"]["pair"]
    need(type(d) is type(h) is bool and not (d and h), "mixed")
    return [x.get("processVersion", 1), "H" if h else "D" if d else "-", x.get("noFilm", False)]


def structure(item, k):
    """Rebuild each full document from the neutral target and the registered field list."""
    base, src = item["target"], item["source"]
    expect = copy.deepcopy(base)
    need(
        base.get("state") == {"processed": {}}
        and exact(base["adjustments"]["exposure"], 0.125)
        and base["params"]["digitalIntermediate"] is False
        and base["params"]["autoExposure"] is False
        and base["params"]["filmEdge"]["active"] is False
        and base["params"]["filmEdge"]["pair"] is False
        and base["params"]["filmEdge"]["format"] == "135"
        and base["params"]["filmEdge"]["edgeText"] == "EASTMAN 5203"
        and ("processVersion" in base) == (k not in ("live", "legacy"))
        and ("noFilm" in base) == (k in ("bypass", "frameBypass")),
        "baseline",
    )
    source = copy.deepcopy(base)
    source.pop("processVersion", None)
    source.pop("noFilm", None)
    source["adjustments"]["exposure"] = 0.75
    if k.startswith("frame") or k == "defaultH":
        source["params"]["filmEdge"].update(pair=True, format="135_half")
    elif k != "plain":
        source["params"]["digitalIntermediate"] = True
    need(exact(src, source), "source document")
    entries = []

    def at(key):
        entries.append({"phase": key, "doc": copy.deepcopy(expect)})

    if k == "live":
        expect["processVersion"] = 2
        at("choose")
    need(exact(item["initial"], expect), "chosen")
    if k != "refused":
        expect["state"] = {"stale": {}}
        if k in ("plain", "library", "paste", "grade", "defaultH", "legacy"):
            expect["adjustments"]["exposure"] = 0.75
        if k.startswith("frame"):
            expect["params"]["filmEdge"].update(pair=True, format="135_half")
        if k in ("library", "sync", "paste", "live", "bypass", "legacy"):
            expect["params"]["digitalIntermediate"] = True
        at("apply")
    need(exact(expect, item["applied"]), "applied document")
    if expect["params"]["filmEdge"]["pair"]:
        expect["params"]["filmEdge"]["pair"] = False
        at("reopen")
    if expect.get("processVersion") == 2 and expect["params"]["digitalIntermediate"]:
        expect["params"]["digitalIntermediate"] = False
        at("recover")
    need(exact(entries, item["saves"]) and exact(item["result"], expect), "write ledger")


def validate(item, arm, k):
    ref = profile(arm, k)
    need(
        set(item)
        == {
            "row",
            "source",
            "origin",
            "target",
            "initial",
            "applied",
            "result",
            "events",
            "saves",
            "calls",
            "rpc",
        },
        "fields",
    )
    need(exact(item["row"], ref) and exact(item["source"], item["origin"]), "identity")
    need(exact(state(item["source"]), [1, ref["source"], False]), "source")
    need(
        exact(state(item["initial"]), ref["before"])
        and exact(state(item["applied"]), ref["saved"])
        and exact(state(item["result"]), ref["final"]),
        "disk state",
    )
    if ref["chose"]:
        need(
            exact(item["initial"], dict(item["target"], processVersion=2))
            and state(item["target"]) == [1, "-", False],
            "select",
        )
    else:
        need(exact(item["initial"], item["target"]), "initial state")
    structure(item, k)
    entry, flag, _off = ref["saved"]
    repair = entry == 2 and flag == "D"
    phases = (
        (["choose"] if ref["chose"] else [])
        + ([] if ref["rejected"] else ["apply"])
        + (["reopen"] if flag == "H" else [])
        + (["recover"] if repair else [])
    )
    need([s["phase"] for s in item["saves"]] == phases, "writes")
    saved = {s["phase"]: s["doc"] for s in item["saves"]}
    need(
        exact(saved.get("apply", item["initial"]), item["applied"])
        and exact(item["saves"][-1]["doc"] if phases else item["target"], item["result"]),
        "persistence",
    )
    if flag == "H":
        need(
            all(v["params"]["filmEdge"]["format"] == "135_half" for v in (item["applied"], item["result"])),
            "half format",
        )
    if ref["rejected"]:
        need(exact(item["applied"], item["target"]), "rejected")
    ops = item["calls"]
    need(
        type(item["rpc"]) is int
        and item["rpc"] == len(ops) + 1
        and set(ops) == {"save", "load", "reopen", "disk"}
        and ops.count("reopen") == 3
        and ops.count("save") == len(phases) + 2
        and ops.count("load") == 7,
        "operation ledger",
    )
    requests = item["events"]
    need(all(m["op"] in ("dispatch", "set", "open", "view") for m in requests), "event")
    sent = [m for m in requests if m["op"] == "dispatch"]
    expected = [(n, ref[n]) for n in ("early", "frozen", "late") if ref[n] != "blocked"]
    need(exact([[m["phase"], m["state"]] for m in sent], [[a, b] for a, b in expected]), "dispatch")
    if len(sent) == 3:
        need(exact(sent[0]["params"], sent[1]["params"]), "frozen request")
    for m in sent:
        p = m["params"]
        need(
            (p.get("digital_intermediate") is (m["state"][1] == "D"))
            and (p.get("overscan_pair") is (m["state"][1] == "H"))
            and p.get("film_stock") == "kodak_vision3_50d"
            and p.get("print_stock") == "kodak_2383"
            and p.get("scan_film") is False
            and p.get("auto_exposure") is False
            and p.get("overscan_active") is False
            and m.get("output") == ["jpeg", "display-p3", "jpeg", "display-p3", "srgb"],
            "effective recipe",
        )
    active = k in ("live", "frameLive")
    order = (
        (["initial"] if active else [])
        + (["choose"] if k == "live" else [])
        + (["apply"] if active else [])
        + (["early"] if k != "frameBypass" else [])
        + ["reopen"]
        + (["recover"] if repair else [])
        + (["frozen"] if k != "frameBypass" else [])
        + ["late"]
    )
    sequence = []
    for event in requests:
        if not sequence or sequence[-1] != event["phase"]:
            sequence.append(event["phase"])
        need((event["op"] == "dispatch") is (event["phase"] in ("early", "frozen", "late")), "endpoint")
    need(sequence == order, "phase order")
    views = [m for m in requests if m["op"] == "view"]
    for m in views:
        version, tag, bypass = m["state"]
        need(
            m["blocked"] is (version == 2 and ((tag == "D" and not bypass) or tag == "H")), "response model"
        )
        need(type(m["generation"]) is int, "generation")
    need(sum(m["op"] == "open" for m in requests) == 1 + int(active), "editor sessions")
    sid = None
    effective = {}
    generation = -1
    for event in requests:
        action = event["op"]
        if action == "dispatch":
            continue
        if action == "open":
            first = sid is None and active
            expected = [1 if k == "live" else 2, "-", False] if first else ref["reopened"]
            sid = "s1" if first or not active else "s2"
            generation = -1
            effective = dict(event["params"])
            need(
                event["phase"] == ("initial" if first else "reopen")
                and exact(event["state"], expected)
                and event["pv"] == expected[0]
                and effective["digital_intermediate"] is (expected[1] == "D")
                and effective["overscan_pair"] is False,
                "open identity",
            )
        need(sid is not None and event["sid"] == sid, "session")
        if action == "set":
            effective.update(event["delta"])
            need(
                effective["digital_intermediate"] is event["di"]
                and effective["overscan_pair"] is event["h"],
                "delta",
            )
        if action == "view":
            _, flag, _ = event["state"]
            need(
                effective["digital_intermediate"] is (flag == "D")
                and effective["overscan_pair"] is (flag == "H")
                and event["generation"] > generation,
                "ordered view",
            )
            generation = event["generation"]
        need(
            effective["scan_film"] is False
            and effective["auto_exposure"] is False
            and effective["overscan_active"] is False
            and effective["film_stock"] == "kodak_vision3_50d"
            and effective["print_stock"] == "kodak_2383",
            "open settings",
        )
    must = {"reopen": ref["reopened"]}
    if repair:
        must["recover"] = ref["final"]
    if active:
        must["apply"] = ref["saved"]
        must["initial"] = [1 if k == "live" else 2, "-", False]
        if k == "live":
            must["choose"] = ref["before"]
    for phase, expected_state in must.items():
        got = [m for m in views if m["phase"] == phase]
        need(got and all(exact(m["state"], expected_state) for m in got), "editor")
        if phase in ("apply", "recover"):
            hits = [
                m
                for m in requests[: requests.index(got[0])]
                if m["op"] == "set" and m["phase"] == phase and m["sid"] == got[0]["sid"]
            ]
            need(
                hits
                and (hits[-1]["di"] is (expected_state[1] == "D"))
                and (hits[-1]["h"] is (expected_state[1] == "H")),
                "change before render",
            )
    return item["row"]
