"""Synthetic parser faults. Executing on Linux is a separate prerequisite."""

import copy
import sys
import unittest
from pathlib import Path

from build_pair import FILE, check_variant, provenance
from diagnostics import ORDER, classify
from validate import environment

POSITIVE = """SYNC-HAZARD-READ-AFTER-WRITE(ERROR / SPEC): msgNum: -5 - Validation Error: [ SYNC-HAZARD-READ-AFTER-WRITE ] Object 0: handle = 0x12, type = VK_OBJECT_TYPE_BUFFER; | MessageID = 0xe | vkCmdDispatch():  Hazard READ_AFTER_WRITE for VkBuffer 0x12[] in VkCommandBuffer 0x4[], VkPipeline 0x5[], and VkDescriptorSet 0x6[], type: VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, binding #0 index 0. Access info (usage: SYNC_COMPUTE_SHADER_SHADER_STORAGE_READ, prior_usage: SYNC_COPY_TRANSFER_WRITE, write_barriers: 0, command: vkCmdFillBuffer, seq_no: 3, reset_no: 105).
    Objects: 1
        [0] 0x12, type: 9, name: NULL
"""
PROGRAMS = {"main": {"exe": "a", "resources": "q"}, "delta": {"exe": "b", "resources": "q"}}


def samples():
    result = []
    for i, (program, mode) in enumerate(ORDER):
        folder = Path("unique" + str(i))
        layer = f"""WARNING-CreateInstance-status-message(INFO / SPEC): msgNum: 9 - Validation Information: [ WARNING-CreateInstance-status-message ] Object 0: handle = 0x20, type = VK_OBJECT_TYPE_INSTANCE; | MessageID = 0x10 | vkCreateInstance():  Khronos Validation Layer Active:
    Settings File: Found at {folder}\\vk_layer_settings.txt specified by default location (current working directory).
    Current Enables: VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION.
    Current Disables: None.

    Objects: 1
        [0] 0x20, type: 1, name: NULL
WARNING-cache-file-error(INFO / SPEC): msgNum: -3 - Validation Information: [ WARNING-cache-file-error ] | MessageID = 0xb | vkCreateDevice():  Cannot open shader validation cache at {folder}/shader_validation_cache-1001.bin for reading (it may not exist yet)
    Objects: 0
"""
        err = f"vulkan dispatch: {mode}\n" + "snapshot begin\nsnapshot end\n" * 4
        result.append(
            {
                "program": program,
                "mode": mode,
                "folder": str(folder),
                "identity": PROGRAMS[program].copy(),
                "exit": 0,
                "stdout": b"",
                "stderr": err.encode(),
                "layer": (layer + (POSITIVE if i == 0 else "")).encode(),
            }
        )
    return result


class FourArmTest(unittest.TestCase):
    def test_build_graph(self):
        root = (Path.cwd() / "src").resolve()
        build = (Path.cwd() / "build").resolve()
        exe = "m_fill.exe" if sys.platform == "win32" else "m_fill"
        compiler = (Path.cwd() / "tools/c++").resolve().as_posix()
        rows = []
        steps = []
        objects = ["CMakeFiles/m_fill.dir/smoke.cpp.o", "engine/CMakeFiles/engine.dir/vulkan_gpu.cpp.o"]
        for source, output in zip(("smoke.cpp", FILE), objects, strict=True):
            file = (root / source).as_posix()
            flags = f'"{compiler}" -O3 -DNDEBUG -std=gnu++20 -msse4.2 -ffp-contract=off'
            cmd = f'{flags} -o {output} -c "{file}"'
            rows.append(
                {
                    "file": file,
                    "directory": str(build),
                    "command": cmd,
                    "output": str(build / output) if rows else output,
                }
            )
            steps.append(cmd)
        lib = "engine/libspektralab_engine.a"
        steps.append(f": && ar qc {lib} {objects[1]} && :")
        steps.append(
            f': && "{compiler}" -O3 -DNDEBUG {objects[0]} -o {exe} {lib} engine/libspektralab_core.a engine/libspk_volk.a -ldl && :'
        )
        actions = "\n".join(steps)
        provenance(root, build, rows, actions)
        for before, after in (
            (lib, "../control/build/" + lib),
            (lib, "/elsewhere/" + lib),
            (f"-o {exe} ", f"-o {exe}-foreign "),
            (" -o ", " -ffp-contract=fast -o "),
            (f" -o {exe} ", f" -Wl,--dependency-file=unregistered.d -o {exe} "),
            ("-std=gnu++20", "-std=gnu++20 -std=gnu++17"),
            (objects[0], "../../other/build/placeholder.o"),
            ((root / FILE).as_posix(), (build / FILE).as_posix()),
            (objects[1], "../outside/" + objects[1]),
        ):
            mutated = copy.deepcopy(rows)
            for row in mutated:
                row["command"] = row["command"].replace(before, after)
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                provenance(root, build, mutated, actions.replace(before, after))
        for key, value in (("directory", str(root)), ("output", "wrong"), ("file", "wrong")):
            mutated = copy.deepcopy(rows)
            mutated[0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                provenance(root, build, mutated, actions)
        with self.assertRaises(ValueError):
            provenance(root, build, rows, actions.replace(" -o ", " -O0 -o "))

    def test_provenance(self):
        check_variant({FILE: "v", "other": 2}, {FILE: "fix", "other": 2})
        for x in ({FILE: "v", "other": 2}, {FILE: "fix"}, {FILE: "fix", "other": 1}):
            with self.assertRaises(ValueError):
                check_variant({FILE: "v", "other": 2}, x)
        self.assertNotIn("SPEKTRAFILM_VULKAN_SYNC_DISPATCH", environment("x", "i", "batched"))
        self.assertEqual(environment("x", "i", "sync")["SPEKTRAFILM_VULKAN_SYNC_DISPATCH"], "1")

    def test_classify(self):
        r = samples()
        self.assertEqual(classify(r, PROGRAMS)["verdict"], "reproduced_and_removed")
        r[0]["layer"] += POSITIVE.encode()
        self.assertEqual(classify(r, PROGRAMS)["hazards"], 2)
        r[0]["layer"] = r[0]["layer"].split(b"SYNC-HAZARD-")[0]
        self.assertEqual(classify(r, PROGRAMS)["verdict"], "not_reproduced")
        for i in (1, 2, 3):
            q = samples()
            q[i]["layer"] += POSITIVE.encode()
            with self.assertRaises(ValueError):
                classify(q, PROGRAMS)

    def test_roster(self):
        rows = samples()
        for r in (rows[:-1], rows[::-1], [rows[0]] * 4):
            with self.assertRaises(ValueError):
                classify(r, PROGRAMS)
        for k, v in [("exe", "a"), ("resources", "new")]:
            programs = copy.deepcopy(PROGRAMS)
            programs["delta"][k] = v
            with self.assertRaises(ValueError):
                classify(rows, programs)

    def test_integrity_each_arm(self):
        for i, row in enumerate(samples()):
            err = row["stderr"]
            layer = row["layer"]
            for key, bad in (
                ("exit", None),
                ("exit", False),
                ("exit", 1),
                ("stdout", b"VUID-x"),
                ("identity", {}),
                ("stderr", err + err),
                ("stderr", err.rsplit(b"snapshot begin", 1)[0]),
                ("stderr", err.replace(row["mode"].encode(), b"other")),
                ("stderr", err + b"VK_ERROR_DEVICE_LOST\n"),
                ("layer", b""),
                ("layer", layer[:-3]),
                ("layer", layer + b"VUID-some\n"),
                ("layer", layer + layer),
                ("layer", layer.replace(b"Current Enables:", b"Current Disables:")),
                ("layer", layer.replace(b"SYNCHRONIZATION_VALIDATION", b"OTHER")),
                ("layer", layer.replace(b"Disables: None.", b"Disables: SYNCHRONIZATION_VALIDATION.")),
                (
                    "layer",
                    layer.replace(b"VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION", b"None"),
                ),
                ("layer", layer.replace(b"Active:", b"disabled:")),
                ("layer", layer.replace(b"INFO", b"WARN")),
                ("layer", layer + b"    failure\n"),
                ("layer", samples()[(i + 1) % 4]["layer"]),
                ("layer", b"Validation Error\n" + layer),
                ("folder", "unknown"),
            ):
                with self.subTest(i=i, key=key), self.assertRaises(ValueError):
                    altered = samples()
                    altered[i][key] = bad
                    classify(altered, PROGRAMS)

    def test_corrupted_hazard(self):
        for a, b in (
            ("READ-AFTER-WRITE", "WRITE-AFTER-READ"),
            ("READ-AFTER-WRITE", "WRITE-AFTER-WRITE"),
            ("vkCmdFillBuffer", "vkCmdCopyBuffer"),
            ("vkCmdDispatch", "vkCmdCopyBuffer"),
            ("binding #0", "binding #1"),
            ("STORAGE_READ", "STORAGE_WRITE"),
            ("0x12[]", "0x55[]"),
            ("write_barriers: 0", "write_barriers: 1"),
            ("type: 9", "type: 1"),
            ("SYNC_COPY_TRANSFER_WRITE", "SYNC_COPY_TRANSFER_READ"),
            ("handle = 0x12", "handle = 0x44"),
            ("command: ", "\ncommand: "),
            ("command: ", "VUID-blah command: "),
            ("VkBuffer", "VkImage"),
            ("type: VK_DESCRIPTOR_TYPE_STORAGE_BUFFER", "type: OTHER"),
        ):
            rows = samples()
            raw = rows[0]["layer"]
            rows[0]["layer"] = raw.replace(a.encode(), b.encode())
            self.assertNotEqual(rows[0]["layer"], raw)
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                classify(rows, PROGRAMS)


if __name__ == "__main__":
    unittest.main()
