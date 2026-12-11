#!/usr/bin/env python3
"""Build or verify a static ClearRoll v1 pack index (Python 3.9+, OpenSSL 3)."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

MAX_PACK = 2 << 30
MAX_MODEL = 2 << 30
MAX_MODEL_BIN = 128 << 20
MAX_TOTAL = MAX_PACK + (256 << 20)
MAX_INDEX = 4 << 20

MODEL_RUNTIME_DLLS = {
    "files/onnxruntime.dll",
    "files/directml.dll",
    "files/msvcp140.dll",
    "files/msvcp140_1.dll",
    "files/vcruntime140.dll",
    "files/vcruntime140_1.dll",
    "files/stable-diffusion.dll",
    "files/ggml.dll",
    "files/ggml-base.dll",
    "files/ggml-vulkan.dll",
    "files/ggml-cpu.dll",
    "files/ggml-cuda.dll",
    "files/libstable-diffusion.so",
    "files/libggml.so",
    "files/libggml-base.so",
    "files/libggml-vulkan.so",
    "files/libggml-cpu.so",
    "files/libwebp.dll",
    "files/libwebpdemux.dll",
    "files/libwebpmux.dll",
    "files/libsharpyuv.dll",
    "files/webm.dll",
}
SMART_CLI_NAMES = {"sd-cli.exe", "sd.exe", "sd-cli", "sd"}


def is_model_weight(path):
    low = path.lower()
    return low.endswith((".onnx", ".gguf", ".safetensors"))


def is_model_binary(path):
    low = path.lower()
    if low in MODEL_RUNTIME_DLLS:
        return True
    if not low.startswith("files/"):
        return False
    name = low[len("files/"):]
    return "/" not in name and (
        name in SMART_CLI_NAMES or (name.startswith(("ggml-cpu-", "libggml-cpu-")) and name.endswith((".dll", ".so")))
    )
ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*(?:\.[a-z0-9]+(?:-[a-z0-9]+)*)*")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:\+[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?")
APP_RANGE = re.compile(r"(?:(?:[<>]=?|=)?(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){0,2})(?: (?:(?:[<>]=?|=)?(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){0,2}))*")
FILE = re.compile(r"[A-Za-z0-9_.-]+")
URL_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.zip")
KINDS = {"profile", "preset", "border", "watermark-template", "lut", "model"}
LICENSES = {"CC-BY-SA-4.0", "CC-BY-4.0", "CC0-1.0", "MIT", "Apache-2.0", "GPL-3.0-or-later", "GPL-3.0-only"}
STATUSES = {"measured", "estimated", "community", "unsourced"}
ED25519_SPKI = bytes.fromhex("302a300506032b6570032100")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bounded_read(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, f"{path.name}: exceeds {limit} bytes")
    return data


def json_decode(data):
    def no_duplicates(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"duplicate JSON key: {key}")
            result[key] = value
        return result
    return json.loads(data.decode("utf-8"), object_pairs_hook=no_duplicates)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sha_stream(stream, limit=None):
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(256 * 1024):
        size += len(chunk)
        if limit is not None and size > limit:
            raise ValueError(f"stream exceeds {limit} bytes")
        digest.update(chunk)
    return digest.hexdigest(), size


def sha_file(path, limit):
    with path.open("rb") as stream:
        digest, size = sha_stream(stream, limit=limit)
    return digest, size


def field(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else None
    require(isinstance(value, str) and value.strip(), f"manifest: invalid {key}")
    return value


def safe_payload(name):
    if not name.startswith("files/") or len(name) > 180:
        return False
    parts = name.split("/")[1:]
    return len(parts) <= 4 and all(
        FILE.fullmatch(p) and not p.endswith(".")
        and not re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", p.split(".")[0], re.I)
        for p in parts
    )


def archive_record(path, url_prefix="packs/", explicit_url=None):
    archive_sha, archive_size = sha_file(path, MAX_PACK)
    with ZipFile(path) as archive:
        entries = archive.infolist()
        require(not archive.comment and len(entries) <= 128, "invalid ZIP layout")
        seen, names = set(), {}
        for entry in entries:
            name = entry.filename
            require(entry.orig_filename == name, "invalid ZIP member name")
            key = name.rstrip("/").lower()
            require(key not in seen, f"duplicate ZIP member: {name}")
            seen.add(key)
            mode = stat.S_IFMT(entry.external_attr >> 16) if entry.create_system == 3 else 0
            require(mode in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG),
                    f"special ZIP member: {name}")
            require(not (entry.flag_bits & 1) and entry.compress_type in (ZIP_STORED, ZIP_DEFLATED),
                    f"unsupported ZIP member: {name}")
            require(entry.file_size <= entry.compress_size * 100, f"compression ratio exceeds 100:1: {name}")
            if entry.is_dir():
                require(entry.file_size == 0 and (name == "files/" or safe_payload(name[:-1])),
                        f"unexpected ZIP directory: {name}")
            else:
                require(name == "manifest.json" or safe_payload(name), f"unexpected ZIP member: {name}")
                names[name] = entry
        require("manifest.json" in names, "missing manifest.json")
        require(names["manifest.json"].file_size <= (256 << 10), "manifest exceeds 256 KiB")
        manifest = json_decode(archive.read(names.pop("manifest.json")))
        require(isinstance(manifest, dict) and type(manifest.get("schemaVersion")) is int
                and manifest["schemaVersion"] == 1, "unsupported manifest schemaVersion")
        pack_id, version = field(manifest, "id"), field(manifest, "version")
        ver = VERSION.fullmatch(version)
        require(3 <= len(pack_id) <= 128 and ID.fullmatch(pack_id), "invalid pack id")
        require(len(version) <= 128 and ver, "repository requires a stable SemVer version")
        precedence = tuple(map(int, ver.groups()))
        require(all(n < 2**64 for n in precedence), "SemVer component exceeds 64 bits")
        kind, name, app, license_ = (field(manifest, k) for k in ("kind", "name", "app", "license"))
        require(kind in KINDS and len(name) <= 80, "invalid pack kind or name")
        require(len(app) <= 120 and all(APP_RANGE.fullmatch(part) for part in app.split(" || "))
                and all(int(n) < 2**64 for n in re.findall(r"[0-9]+", app)), "invalid app range")
        require(license_ in LICENSES or license_.startswith("LicenseRef-"), "unsupported license")
        author = field(manifest.get("author"), "name")
        provenance = manifest.get("provenance")
        status = field(provenance, "status")
        source = field(provenance, "source")
        field(provenance, "method")
        field(manifest, "description")
        require(status in STATUSES and (status != "unsourced" or source == "none" and kind not in {"profile", "lut"}),
                "invalid provenance")
        files = manifest.get("files")
        require(isinstance(files, list) and 1 <= len(files) <= 64, "manifest needs 1–64 payloads")
        require(sum(entry.file_size for entry in entries) <= MAX_TOTAL, "uncompressed ZIP exceeds 2.25 GiB")
        license_file = manifest.get("licenseFile")
        if license_.startswith("LicenseRef-") or "licenseFile" in manifest:
            require(isinstance(license_file, str) and license_file in names, "missing licenseFile payload")
        for item in files:
            item_path = field(item, "path")
            require(item_path in names, f"unlisted, missing or duplicate payload: {item_path}")
            entry = names.pop(item_path)
            limit = (MAX_MODEL if kind == "model" and is_model_weight(item_path) else
                     MAX_MODEL_BIN if kind == "model" and is_model_binary(item_path) else
                     4 << 20 if kind == "profile" and item_path.endswith(".json") else
                     1 << 20 if kind == "border" and item_path == "files/preview.png" else 32 << 20)
            size = item.get("size")
            require(type(size) is int and entry.file_size == size <= limit, f"invalid payload size: {item_path}")
            with archive.open(entry) as member_stream:
                actual_sha, actual_size = sha_stream(member_stream, limit=limit)
            require(actual_size == size and actual_sha == field(item, "sha256"), f"payload SHA-256 mismatch: {item_path}")
        require(not names, "ZIP contains payloads missing from the manifest")
    return (pack_id, precedence), {
        "id": pack_id, "name": name, "version": version, "kind": kind, "app": app,
        "license": license_, "author": author, "provenance": status, "status": "active",
        "sha256": archive_sha, "size": archive_size, "url": explicit_url or (url_prefix + quote(path.name)),
    }


def semver_precedence(version):
    ver = VERSION.fullmatch(version)
    require(ver is not None, f"invalid SemVer version: {version}")
    return tuple(map(int, ver.groups()))


def records(root, url_prefix="packs/", extra_packs=()):
    directory = root / "packs"
    found = {}
    names = set()
    if directory.exists():
        require(directory.is_dir() and not directory.is_symlink(), "expected a packs directory")
        for path in sorted(directory.iterdir()):
            if path.suffix.lower() != ".zip":
                continue
            require(path.is_file() and not path.is_symlink() and URL_FILE.fullmatch(path.name),
                    f"unsafe archive name: {path.name}")
            require(path.name.lower() not in names, f"duplicate archive name: {path.name}")
            names.add(path.name.lower())
            try:
                key, record = archive_record(path, url_prefix=url_prefix)
            except (ValueError, BadZipFile, RuntimeError, OSError) as err:
                raise ValueError(f"{path.name}: {err}") from err
            require(key not in found, f"duplicate compatible version: {record['id']} {record['version']}")
            found[key] = record
            require(len(found) <= 4096, "repository has more than 4096 versions")
    for pack_path, url in extra_packs:
        path = Path(pack_path).resolve()
        require(path.is_file() and not path.is_symlink() and URL_FILE.fullmatch(path.name),
                f"unsafe archive name: {path.name}")
        try:
            key, record = archive_record(path, explicit_url=url)
        except (ValueError, BadZipFile, RuntimeError, OSError) as err:
            raise ValueError(f"{path.name}: {err}") from err
        require(key not in found, f"duplicate compatible version: {record['id']} {record['version']}")
        found[key] = record
        require(len(found) <= 4096, "repository has more than 4096 versions")
    require(found or extra_packs, "no pack ZIPs found in packs/")
    return [found[key] for key in sorted(found)]


def find_openssl():
    exe = shutil.which("openssl")
    if exe:
        return exe
    if sys.platform == "win32":
        git_exe = shutil.which("git")
        if git_exe:
            candidate = Path(git_exe).resolve().parents[1] / "usr" / "bin" / "openssl.exe"
            if candidate.is_file():
                return str(candidate)
    return "openssl"


def openssl(*args):
    result = subprocess.run([find_openssl(), *map(str, args)], check=False, capture_output=True)
    require(result.returncode == 0,
            f"OpenSSL {args[0]} failed: " + (result.stderr or result.stdout).decode(errors="replace").strip())
    return result.stdout


def signature_verify(index, signature, public_key):
    require(len(bounded_read(signature, 64)) == 64, "signature must be 64 bytes")
    try:
        openssl("pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", public_key,
                "-in", index, "-sigfile", signature)
    except ValueError as err:
        raise ValueError(f"signature verification failed: {err}") from err


def verified_bytes(index, signature, public_key):
    raw, detached = bounded_read(index, MAX_INDEX), bounded_read(signature, 64)
    with TemporaryDirectory(prefix="clearroll-verify-") as temp:
        temp = Path(temp)
        snapshot, sig = temp / "index.json", temp / "index.json.sig"
        snapshot.write_bytes(raw)
        sig.write_bytes(detached)
        signature_verify(snapshot, sig, public_key)
    return raw


def ed25519_bytes(der):
    require(len(der) == len(ED25519_SPKI) + 32 and der.startswith(ED25519_SPKI), "key must be Ed25519")
    return der[len(ED25519_SPKI):]


def index_bytes(packs):
    data = (json.dumps({"schemaVersion": 1, "packs": packs}, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    require(len(data) <= MAX_INDEX, "index exceeds 4 MiB")
    return data


def build(root, private, url_prefix="packs/", extra_packs=(), preserve_existing=False):
    require(root not in private.parents, "signing key must be outside the published directory")
    key = ed25519_bytes(openssl("pkey", "-in", private, "-pubout", "-outform", "DER"))
    index, sig = root / "index.json", root / "index.json.sig"
    require(not index.is_symlink() and not sig.is_symlink(), "index paths must not be symbolic links")
    new_packs = records(root, url_prefix=url_prefix, extra_packs=extra_packs) if ((root / "packs").exists() or extra_packs) else []
    merged = {(row["id"], semver_precedence(row["version"])): row for row in new_packs}
    with TemporaryDirectory(prefix=".pack-index-", dir=root) as temp:
        temp = Path(temp)
        public = temp / "public.pem"
        public.write_bytes(openssl("pkey", "-in", private, "-pubout"))
        if index.exists() or sig.exists():
            require(index.exists() and sig.exists(), "previous publication is missing its index or signature")
            previous = json_decode(verified_bytes(index, sig, public))
            for row in previous["packs"]:
                k = (row["id"], semver_precedence(row["version"]))
                if preserve_existing and k not in merged:
                    merged[k] = row
                else:
                    require(row == merged.get(k),
                            f"published version is immutable: {row['id']} {row['version']}")
        packs = [merged[k] for k in sorted(merged)]
        require(packs, "no pack records found")
        next_index, next_sig = temp / "index.json", temp / "index.json.sig"
        next_index.write_bytes(index_bytes(packs))
        openssl("pkeyutl", "-sign", "-rawin", "-inkey", private, "-in", next_index, "-out", next_sig)
        signature_verify(next_index, next_sig, public)
        next_index.replace(index)
        next_sig.replace(sig)
    print(f"CLEARROLL_PACK_INDEX_PUBLIC_KEY={key.hex()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command, option in (("build", "--signing-key"), ("verify", "--public-key")):
        action = commands.add_parser(command)
        action.add_argument("root", type=Path, help="static publish root containing packs/*.zip")
        action.add_argument(option, type=Path, required=True, help="Ed25519 PEM key")
        action.add_argument("--url-prefix", default="packs/", help="URL prefix prepended to each archive filename")
        if command == "build":
            action.add_argument("--pack", nargs=2, metavar=("ZIP", "URL"), action="append", default=[],
                                help="Verify and include an archive hosted at an explicit URL")
            action.add_argument("--preserve-existing", action="store_true",
                                help="Retain verified entries from the existing signed index alongside --pack archives")
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        if args.command == "build":
            build(root, args.signing_key.resolve(), url_prefix=args.url_prefix,
                  extra_packs=args.pack, preserve_existing=args.preserve_existing)
        else:
            ed25519_bytes(openssl("pkey", "-pubin", "-in", args.public_key, "-pubout", "-outform", "DER"))
            raw = verified_bytes(root / "index.json", root / "index.json.sig", args.public_key)
            require(index_bytes(records(root, url_prefix=args.url_prefix)) == raw, "signed index does not match the archive files")
            print("Signature, archive metadata and payload hashes verified.")
    except (OSError, BadZipFile, ValueError, KeyError, TypeError) as err:
        parser.exit(1, f"{err}\n")


if __name__ == "__main__":
    main()
