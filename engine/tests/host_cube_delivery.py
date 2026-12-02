#!/usr/bin/env python3
"""Host E2E: export_cube writes a cube, manifest and OCIO NamedTransform."""
from __future__ import annotations
import argparse, json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools" / "film_assessment"))
from hostclient import Engine  # noqa: E402

def fnv(data: bytes) -> str:
    h = 14695981039346656037
    for b in data:
        h = ((h ^ b) * 1099511628211) & ((1 << 64) - 1)
    return f"{h:016x}"

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", required=True)
    ap.add_argument("--resources", required=True)
    args = ap.parse_args()
    # The host writes partial files beside the target; Windows' system temp
    # can be unavailable to the child process, so keep the fixture local.
    with tempfile.TemporaryDirectory(prefix="spk-cube-", dir=str(Path.cwd())) as tmp:
        out = Path(tmp) / "kodak_portra_endura.cube"
        e = Engine(args.host, args.resources)
        try:
            result, _ = e.send("export_cube", {
                "print_stock": "kodak_portra_endura", "path": str(out), "overwrite": True,
            })
        finally:
            e.close()
        cube = out.read_bytes()
        manifest_path = Path(result["manifest_path"])
        ocio_path = Path(result["ocio_path"])
        assert result["path"] == str(out)
        assert cube.startswith(b"TITLE "), cube[:40]
        assert b"LUT_3D_SIZE 33" in cube[:200]
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["schema"] == 1
        assert manifest["print_stock"] == "kodak_portra_endura"
        assert manifest["lut_size"] == 33
        assert manifest["lut_fnv1a64"] == fnv(cube)
        assert manifest["output_color_space"] == "Display P3"
        assert manifest["ocio"] == ocio_path.name
        assert len(manifest["profile_fnv1a64"]) == 16
        ocio = ocio_path.read_text(encoding="utf-8")
        assert "NamedTransform" in ocio
        assert "SpektraLab Print kodak_portra_endura" in ocio
        assert "FileTransform" in ocio
        assert 'src: "kodak_portra_endura.cube"' in ocio
        try:
            import PyOpenColorIO as ocio_py
        except ImportError:
            print("host cube delivery: OCIO text checks passed (PyOpenColorIO unavailable)")
            return 0
        cfg = ocio_py.Config.CreateFromFile(str(ocio_path))
        nt = cfg.getNamedTransform("SpektraLab Print kodak_portra_endura")
        cfg.getProcessor(nt, ocio_py.TRANSFORM_DIR_FORWARD).getDefaultCPUProcessor()
        print("host cube delivery: manifest, cube and OCIO NamedTransform passed")
        return 0

if __name__ == "__main__":
    raise SystemExit(main())
