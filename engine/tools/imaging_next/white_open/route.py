"""Validate the two installed #416 versions and bind the observed PV1 open route.

Only read approved, completed white_route probe outputs. Never use a path
supplied by JSON to select a local input file or an executable.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

MAIN = "824f5f5e1537ef818a9e60650aadca6e0f5cb97d"
PACK = "org.example.white-route"
STOCKS = {"film_stock": "custom", "print_stock": "kodak_2383"}
VERSIONS = {"A": ("1.0.0", "D55"), "B": ("2.0.0", "D65")}
RUNS = ("A", "B", "AA", "BB", "ABA", "BAB")
PAYLOADS = {
    "A": "7fc421c1698b5e5d40b140377a7179b3bb6b640fcd7daabccd4c7b3d9b667593",
    "B": "a6a044c40c72481d135cde23d85fa73aadb0081d6b6d084ff01cb5ea7fb0d015",
}
MIB = 1024 * 1024
LIMIT = 12 * MIB


def need(ok, label):
    if not ok:
        raise ValueError(label)


def unique(items):
    obj = dict(items)
    need(len(obj) == len(items), "duplicate key")
    return obj


def parse(raw):
    obj = json.loads(raw, object_pairs_hook=unique)
    json.dumps(obj, allow_nan=False)
    return obj


def save(path, obj):
    with path.open("x", encoding="utf8") as stream:
        json.dump(obj, stream, allow_nan=False, indent=2)


def local(path: Path):
    need(not str(path).startswith(("//", "\\\\")) and ".." not in path.parts, "local path")
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        need(not part.is_symlink() and not getattr(part, "is_junction", lambda: False)(), "link")
        if part.exists():
            need(not getattr(part.lstat(), "st_file_attributes", 0) & 0x400, "reparse point")
    return path


def regular(path):
    need(local(path).is_file() and 0 < path.stat().st_size <= LIMIT, "bounded file")
    return path


def load(path):
    return parse(regular(path).read_bytes())


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def evidence(folder, prefix, expected):
    target = regular(folder / (prefix + "evidence.json"))
    receipt = load(folder / (prefix + "receipt.json"))
    need(receipt["checks_passed"] is True and receipt["supported_path_fully_established"] is False,
         "prior receipt")
    need(digest(target) == receipt["evidence_sha256"] == expected, "unbound evidence")
    doc = load(target)
    need(doc["mainline"] == MAIN and doc["supported_path_fully_established"] is False,
         "fixed product reference")
    return doc


def dispatch(obs, root, letter):
    version, white = VERSIONS[letter]
    n = "1" if letter == "A" else "2"
    photo = f"photo{n}"
    pin = {"id": PACK, "version": version}
    stored = obs[f"saved_{photo}"]
    need(stored["packs"]["film"] == pin and
         (stored["params"]["filmStock"], stored["params"]["printStock"]) ==
         (STOCKS["film_stock"], STOCKS["print_stock"]), "saved version")
    row = obs[f"open_{photo}_{letter}"]
    profile = row["profile_at_root"]
    need(row["sidecar_pin"] == pin and profile["sha256"] == PAYLOADS[letter] and
         profile["reference_illuminant"] == white and profile["stock"] == "custom" and
         profile["path"] == str(root / "custom.json"), "dispatch identity")
    roots, opened = row["dispatched"]
    need(roots == {"kind": "setProfileRoots", "roots": [str(root)]}, "root dispatch")
    need(opened["kind"] == "open" and opened["path"] == f"/owned/{photo}.dng" and
         opened["params"] == STOCKS and opened["roots"] == roots["roots"] and
         type(opened["processVersion"]) is int and opened["processVersion"] == 1,
         "PV1 open")
    events = obs["host_events_initial"]
    indexes = [i for i, event in enumerate(events) if event == opened]
    need(len(indexes) == 1, "ambiguous open")
    at = indexes[0]
    need(2 <= at < len(events)-1 and events[at-2]["kind"] == "close" and
         events[at-2]["session"] != opened["session"] and events[at-1] == roots and
         events[at+1] == {"kind": "renderView", "roots": roots["roots"],
                          "session": opened["session"], "tier": "live", "process_version": 1},
         "event order")
    return {**opened, "at": at, "version": version, "white": white,
            "sha256": profile["sha256"]}


def materials(front, back, front_sha, back_sha):
    first = evidence(front, "frontend-", front_sha)
    other = evidence(back, "", back_sha)
    key = other["probes"]["key"]
    need(key["key_A"] == key["key_B"] and key["same_key_when_only_reference_differs"] is True,
         "prior key observation")
    obs = first["observations"]
    base = front / "packs-root"
    catalog = load(base / "index.json")["packs"][PACK]
    need(catalog["active"] == "2.0.0" and
         [x["version"] for x in catalog["installed"]] == ["2.0.0", "1.0.0"], "registry")
    routes = {}
    for letter, (version, white) in VERSIONS.items():
        root = base / PACK / version / "files"
        row = dispatch(obs, root, letter)
        resolved = other["installed"]["resolved"][letter]
        need(resolved["manifest_version"] == version and resolved["profile_sha256"] == row["sha256"]
             and resolved["reference_illuminant"] == white, "independent install")
        manifest_path = regular(root.parent / "manifest.json")
        manifest = load(manifest_path)
        entry, = [e for e in catalog["installed"] if e["version"] == version]
        need(entry["manifestSha256"] == digest(manifest_path) and
             (manifest["kind"], manifest["id"], manifest["version"]) == ("profile", PACK, version),
             "manifest")
        file = regular(root / "custom.json")
        need(set(root.iterdir()) == {file} and digest(file) == row["sha256"] and
             manifest["files"] == [{"path": "files/custom.json", "sha256": row["sha256"],
                                    "size": file.stat().st_size}], "installed payload")
        cfg = load(file)["info"]
        need(cfg["stock"] == "custom" and cfg["reference_illuminant"] == white, "profile")
        routes[letter] = row
    a, b = routes.values()
    need(a["at"] + 4 == b["at"] and
         obs["host_events_initial"][b["at"]-2]["session"] == a["session"], "consecutive opens")
    return routes


def inventory(host):
    exe, res = host / "clearroll-host.exe", host / "engine"
    local(exe)
    need(exe.is_file() and set(host.iterdir()) == {exe, res}, "isolated host")
    sha = hashlib.sha256()
    count = 0
    for p in sorted(local(res).rglob("*")):
        local(p)
        if p.is_file():
            need(p.resolve().is_relative_to(res.resolve()), "escaped resources")
            with p.open("rb") as stream:
                sha.update(p.relative_to(res).as_posix().encode() + b"\0" +
                           hashlib.file_digest(stream, "sha256").digest())
            count += 1
    return {"exe": digest(exe), "resources": sha.hexdigest(), "files": count}


def verify_copy(folder, plan):
    for rel, expected in plan["copies"].items():
        path = regular(folder / rel)
        need(digest(path) == expected, "material/input drift")
    need(inventory(folder / "host") == plan["identity"], "host drift")


def prepare(args):
    out = local(args.out)
    need(not out.exists() and out.parent.is_dir() and
         not any((p / ".git").exists() for p in out.parents), "fresh output outside Git")
    front, back, host = (local(p) for p in (args.front, args.back, args.host))
    need(not any(out.is_relative_to(p) for p in (front, back, host)), "overlap")
    routes = materials(front, back, args.front_sha, args.back_sha)
    identity = {"exe": args.exe_sha, "resources": args.resources_sha, "files": 338}
    need(inventory(host) == identity, "unexpected executable or resources")
    need(shutil.disk_usage(out.parent).free >= 2 * 1024 * MIB, "disk")
    out.mkdir()
    shutil.copytree(host, out / "host")
    from frame_wire import make_png
    png = make_png()
    copies = {}
    for letter, row in routes.items():
        target = out / "packs" / PACK / row["version"]
        (target / "files").mkdir(parents=True)
        for name in ("manifest.json", "files/custom.json"):
            original = front / "packs-root" / PACK / row["version"] / name
            shutil.copyfile(original, target / name)
            copies[(target / name).relative_to(out).as_posix()] = digest(original)
        row["root_copy"] = str(target / "files")
        path = out / (letter + ".png")
        path.write_bytes(png)
        copies[path.name] = hashlib.sha256(png).hexdigest()
    shutil.copyfile(front / "packs-root/index.json", out / "packs/index.json")
    copies["packs/index.json"] = digest(front / "packs-root/index.json")
    plan = {"mainline": MAIN, "identity": identity, "routes": routes, "copies": copies,
            "front_sha": args.front_sha, "back_sha": args.back_sha, "runs": RUNS}
    verify_copy(out, plan)
    need(materials(front, back, args.front_sha, args.back_sha) ==
         {k: {n: v for n, v in x.items() if n != "root_copy"} for k, x in routes.items()},
         "source drift")
    save(out / "plan.json", plan)
    return out, plan
