"""Offline checks of the generated patch. Requires product Git objects, no build."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cross_probe as probe


class SourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        product = "1340567bb2bf1bd35ad4178f71be42344105ffc3"
        names = ("engine.cpp", "pipeline.cpp", "pipeline.hpp", "view_process.cpp", "vulkan_gpu.cpp")
        cls.source = {
            name: subprocess.check_output(
                ["git", "show", f"{product}:engine/src/{'gpu' if name == 'vulkan_gpu.cpp' else 'pipeline'}/{name}"],
                cwd=Path(__file__).parent, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
            for name in names
        }
        cls.generated = probe.instrument(cls.source)

    def ordered(self, name, *anchors):
        text = self.generated[name]
        start = 0
        for anchor in anchors:
            found = text.find(anchor, start)
            self.assertNotEqual(found, -1, anchor)
            start = found + len(anchor)

    def test_scope_and_reproducibility(self):
        self.assertEqual(set(self.generated), {*self.source, "r05_cross.hpp"})
        crlf = {n: v.replace(b"\n", b"\r\n") for n, v in self.source.items()}
        self.assertEqual(self.generated, probe.instrument(crlf))
        mixed = self.source["engine.cpp"].replace(b"\n", b"\r\n", 1)
        with self.assertRaisesRegex(ValueError, "expected product"):
            probe.instrument({**self.source, "engine.cpp": mixed})
        for name in self.source:
            if name.endswith(".cpp"):
                self.assertEqual(self.generated[name].count('r05_cross.hpp"'), 1)
        self.assertNotIn("R05_", self.generated["pipeline.hpp"])

    def test_drift_precedes_all_writes(self):
        for name in self.source:
            damaged = {**self.source, name: self.source[name] + b" "}
            with self.subTest(name=name), patch.object(probe, "isolated_directory", return_value=Path(".")), \
                 patch.object(Path, "read_bytes", lambda p: damaged[p.name]), patch.object(Path, "open") as opened:
                with self.assertRaisesRegex(ValueError, "expected product"):
                    probe.patch(Path("."))
                opened.assert_not_called()
        for changed in ("", "hit hit"):
            with self.assertRaises(ValueError):
                probe.once(changed, "hit", "replacement")

    def test_dispatch_and_binding_before_cache(self):
        self.ordered("pipeline.cpp", "gpu_->upload_lut_3d(table.values.data()", "if (!minilab_table_)",
                     "r05_binding_ = minilab_table_.get()", "fingerprint(table.values.data()",
                     "bool Pipeline::node_minilab(", '"spk_minilab_image" : "spk_minilab"',
                     "gpu::Arg::buf(minilab_table_)", "if (!gpu_->dispatch(kernel, r05_args",
                     "r05_args[9].buffer != r05_binding_", "obs->print.kernel = kernel")
        self.ordered("engine.cpp", "r05.begin(session, request.export_intent)", "!run_print_for(session",
                     'dispatch("spk_to_rgba16"', "!gpu->flush(error)", "state.view_print = print;",
                     "r05.print.buffer = print.buf.get()", "r05.print.origin = r05.seq",
                     "state.r05_print = r05.print", "print = state.view_print", "r05.seq != 2",
                     "state.r05_print.origin != 1", "state.r05_print.buffer != print.buf.get()",
                     "r05.print = state.r05_print")
        self.ordered("r05_cross.hpp", "seq = ++sequence", "++session->r05_seq != seq",
                     "session->r05_export != exporting", "active = this")

    def test_record_after_vulkan_variant_selection_and_dispatch(self):
        self.ordered("vulkan_gpu.cpp", 'find_kernel("spk_minilab_image_linear")',
                     "push_layout(*spec, args,", "variant = push ? push->variant : spec->name",
                     "get_pipeline(*spec, push, error)", "vkCmdBindPipeline(batch_cb_",
                     "vkCmdDispatch(batch_cb_", "r05->recorded(kernel, variant, args)")
        self.ordered("r05_cross.hpp", "remember(print.variant)", "table_binding = args[9].buffer",
                     "if (!output) return", "remember(decode_variant)", "remember(matrix_variant)",
                     "remember(cam_variant)", "remember(pack_variant)", "duplicate || !print.variant",
                     "cam != bool(cam_variant)")
        self.ordered("pipeline.cpp", "obs->table_binding != r05_binding_", "obs->print.kernel = kernel")
        self.ordered("view_process.cpp", "r05->output = true", "if(!convert(transform,r05")

    def test_force_changes_both_gates_and_preserves_endpoint(self):
        self.ordered("engine.cpp", "r05.seq ? r05.delivery : (request.export_intent || working_linear)",
                     'lightness_compression_active\\":false', "spk_output_transform(session->engine",
                     'else if (!display_transform("ProPhoto RGB"', "Request final_request = request")
        self.ordered("view_process.cpp", "convert(transform,r05 ? r05->delivery",
                     "uint32_t pm[]={w*h,encode_mode,bits,output_channels", 'dispatch("spk_view_pack"',
                     "if(!gpu->flush(error))", "if(!gpu->read(packed.get()", "result.pixel_bytes=bytes;",
                     "r05->emit(req.export_intent, result.print_cached")
        writes = re.compile(r"\w+\.export_intent\s*=[^=].*")
        for name in ("engine.cpp", "view_process.cpp"):
            self.assertEqual(writes.findall(self.generated[name]), writes.findall(self.source[name].decode()))

    def test_compare_before_compression(self):
        self.ordered("view_process.cpp", 'dispatch("spk_cctf_decode_matmul3"', 'dispatch("spk_cctf_decode"',
                     'dispatch("spk_matmul3"', "r05->matrix = cross_r05::words(transpose.data(), 9)",
                     "r05->compare(gpu, current, error)", "if(apply_gamut)", "gpu->upload(cmax,",
                     '"spk_cam16ucs_compress",args,count,error)', "!gpu->node_barrier(error)",
                     "meta[3] || args[3].buffer != cb.get()", "r05->cam = true",
                     "words(k.data(), 22)", "fingerprint(meta + 1, 8)", "fingerprint(mx.data(), 36",
                     "fingerprint(mr.data(), 36", "fingerprint(cmax, size_t(cmax_count)*4")
        self.ordered("r05_cross.hpp", "data.c != 3", "gpu->flush(error)", "offset<data.elements()",
                     "gpu->read(data.buf.get(), offset*4", "finite32(raw[i])", "std::fwrite(raw.data()",
                     "std::fread(ref.data()", "std::memcmp(raw.data(), ref.data(), count*4)",
                     "offset += count", "std::fgetc(file.get()) != EOF", "linear = true")

    def test_jsonl_contract(self):
        literal = self.generated["r05_cross.hpp"].split("std::fprintf(file,", 1)[1].split(",\n            tag,", 1)[0]
        template = "".join(json.loads(s.strip()) for s in literal.splitlines() if s.strip())
        example = template % ("job-B", 2, "off", 1, 7, 5, 3, 16, 1, 1, "spk_minilab",
                              "spk_minilab_push", "spk_cctf_decode_matmul3_push", "", "", "spk_view_pack_push",
                              "123456789abcdef0", 65, "[1,2,3,4,5,6,7,8,9]", 1, 0, 0, 0, "[]", "", "equal")
        self.assertTrue(example.endswith("\n"))
        self.assertEqual(json.loads(example), dict(
            tag="job-B", seq=2, arm="off", export=1, w=7, h=5, channels=3, bits=16,
            cached=1, origin=1, kernel="spk_minilab", table="123456789abcdef0", side=65,
            variant="spk_minilab_push", matrix_variant="spk_cctf_decode_matmul3_push",
            decode_variant="", cam_variant="", pack_variant="spk_view_pack_push",
            matrix=list(range(1, 10)), src=1, dst=0, cam=0, shoulder=0, k=[], cam_table="", linear="equal"))


class IsolationTest(unittest.TestCase):
    def test_invalid_roots(self):
        for root in (Path("relative"), Path.cwd() / "..", Path(__file__).resolve().parents[2]):
            with self.subTest(root=root), self.assertRaises(ValueError):
                probe.isolated_directory(root)

    def test_linked_files_and_existing_probe(self):
        root = Path.cwd().anchor
        for issue in ("hardlink", "junction", "symbolic", "already_patched", "nested_git"):
            def info(p):
                source = p.name in probe.BLOBS
                return SimpleNamespace(
                    st_mode=(stat.S_IFLNK if source and issue == "symbolic" else
                             stat.S_IFREG if source else stat.S_IFDIR),
                    st_nlink=2 if source and issue == "hardlink" else 1,
                    st_file_attributes=1024 if p.name == "src" and issue == "junction" else 0)

            def exists(p):
                return ((p.name == "r05_cross.hpp" and issue == "already_patched") or
                        (p.name == ".git" and p.parent.name == "engine" and issue == "nested_git"))

            with self.subTest(issue=issue), patch.object(Path, "lstat", info), \
                 patch.object(os.path, "lexists", exists), self.assertRaises(ValueError):
                probe.isolated_directory(Path(root) / "export")


if __name__ == "__main__":
    unittest.main()
