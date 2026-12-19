"""Source-overlay self-tests for the CLEARROLL_RESEARCH_ARM overlay.

Offline only: no Vulkan driver, compiler, GPU or network.  Synthetic fixtures
and source-level checks cover arm selection, refusals, fallbacks, counters,
the CRVK audit line and the exclusive external output directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import raw_overlay as overlay

TARGET_REL = overlay.SOURCE_REL.as_posix()
TREE_FILES = [TARGET_REL, "scripts/vulkan-study/raw_overlay.py"]
OVERLAY_SHA256 = "2f8f5fe13511074499a4b594a4ca9c08cb0b742f1e1f015bc3950f76bc356e7c"
OVERLAY_BYTES = 155644
CRVK_KEYS = [
    "arm",
    "loader",
    "api",
    "device_api",
    "vendor",
    "device",
    "driver",
    "feature",
    "limit",
    "entry",
    "enabled",
    "pools",
    "allocs",
    "updates",
    "binds",
    "pushes",
    "dispatches",
    "submits",
    "max_bindings",
    "layouts",
    "push_layouts",
    "resets",
]


def baseline_text() -> str:
    return overlay.normalize_lf((ROOT / overlay.SOURCE_REL).read_bytes())


def make_fixture(base: Path, source: bytes | None = None) -> Path:
    """Create a synthetic repository tree with the real script and a source."""
    tree = base / "repo"
    script_dir = tree / "scripts" / "vulkan-study"
    script_dir.mkdir(parents=True)
    shutil.copyfile(HERE / "raw_overlay.py", script_dir / "raw_overlay.py")
    target = tree / overlay.SOURCE_REL
    target.parent.mkdir(parents=True)
    target.write_bytes((ROOT / overlay.SOURCE_REL).read_bytes() if source is None else source)
    return tree


def run_cli(tree: Path, args: list[str], cwd: Path | None = None):
    script = tree / "scripts" / "vulkan-study" / "raw_overlay.py"
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("CLEARROLL_RESEARCH_ARM", None)
    return subprocess.run(
        [sys.executable, "-B", str(script), *args],
        cwd=str(cwd or tree),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )


def files_under(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def make_dir_link(link: Path, target: Path) -> bool:
    """Create a directory symlink, or a Windows junction as a fallback."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        finished = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        return finished.returncode == 0 and link.exists()
    return False


def sanitize_cpp(text: str) -> str:
    """Blank comments and string/char literals while preserving offsets/newlines."""
    out = list(text)
    i, n = 0, len(text)
    state = "code"
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "code":
            if ch == "/" and nxt in ("/", "*"):
                state = "line" if nxt == "/" else "block"
                continue
            if ch in "\"'":
                state = "string" if ch == '"' else "char"
                continue
            i += 1
        elif state == "line":
            if ch == "\n":
                state = "code"
            else:
                out[i] = " "
            i += 1
        elif state == "block":
            if ch == "*" and nxt == "/":
                out[i] = out[i + 1] = " "
                i += 2
                state = "code"
            else:
                out[i] = "\n" if ch == "\n" else " "
                i += 1
        else:
            quote = '"' if state == "string" else "'"
            if ch == "\\" and i + 1 < n:
                out[i] = "\n" if ch == "\n" else " "
                out[i + 1] = "\n" if text[i + 1] == "\n" else " "
                i += 2
                continue
            if ch == quote:
                state = "code"
            elif ch != "\n":
                out[i] = " "
            i += 1
    return "".join(out)


def check_delimiters(text: str) -> None:
    pairs = {"(": ")", "{": "}", "[": "]"}
    closing = {v: k for k, v in pairs.items()}
    stack: list[str] = []
    for index, ch in enumerate(sanitize_cpp(text)):
        if ch in pairs:
            stack.append(ch)
        elif ch in closing and (not stack or stack.pop() != closing[ch]):
            raise AssertionError(f"unbalanced {ch!r} at offset {index}")
    if stack:
        raise AssertionError(f"unclosed delimiters: {stack}")


def brace_block(text: str, start_marker: str) -> str:
    sanitized = sanitize_cpp(text)
    start = text.index(start_marker)
    open_at = sanitized.index("{", start + len(start_marker) - 1)
    depth = 0
    for index in range(open_at, len(sanitized)):
        if sanitized[index] == "{":
            depth += 1
        elif sanitized[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    raise AssertionError(f"unclosed block for {start_marker!r}")


def extract_crvk_format(text: str) -> str:
    start = text.index('"CRVK {')
    end = text.index(");", start)
    raw = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', text[start:end]))
    return raw.replace('\\"', '"').replace("\\n", "\n")


class OverlayCase(unittest.TestCase):
    def assert_files(self, root: Path, expected: list[str]) -> None:
        self.assertEqual(files_under(root), expected)

    def assert_order(self, text: str, first: str, second: str) -> None:
        self.assertLess(text.index(first), text.index(second), f"{first!r} must precede {second!r}")

    def assert_tokens(self, text: str, *tokens: str) -> None:
        for token in tokens:
            with self.subTest(token=token):
                self.assertIn(token, text)

    def assert_no_tokens(self, text: str, *tokens: str) -> None:
        for token in tokens:
            with self.subTest(token=token):
                self.assertNotIn(token, text)

    def assert_counts(self, text: str, expected: dict[str, int]) -> None:
        for token, count in expected.items():
            with self.subTest(token=token):
                self.assertEqual(text.count(token), count)

    def assert_refused(self, tree: Path, out: Path, needle: str, marker: str, base: Path):
        result = run_cli(tree, ["--output", str(out)])
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn(needle, result.stderr)
        self.assertNotIn(marker, result.stdout + result.stderr)
        self.assertNotIn(str(base), result.stderr)
        return result


class OverlaySourceTests(OverlayCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = baseline_text()
        cls.overlay, cls.audit = overlay.build_overlay(cls.baseline)

    def test_baseline_hash_is_pinned_and_lf(self):
        raw = (ROOT / overlay.SOURCE_REL).read_bytes()
        self.assertNotIn(b"\r", raw)
        self.assertEqual(overlay.lf_sha256(self.baseline), overlay.SOURCE_LF_SHA256)
        self.assertTrue(self.baseline.endswith("\n"))

    def test_all_replacements_apply_exactly_once_and_are_deterministic(self):
        ids = [name for name, _, _ in overlay.REPLACEMENTS]
        self.assertEqual(self.audit, ids)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(overlay.build_overlay(self.baseline), (self.overlay, ids))
        self.assertNotIn("\r", self.overlay)
        data = self.overlay.encode("utf-8")
        self.assertEqual(len(data), OVERLAY_BYTES)
        self.assertEqual(hashlib.sha256(data).hexdigest(), OVERLAY_SHA256)

    def test_each_anchor_missing_or_duplicated_is_rejected(self):
        for name, old, _ in overlay.REPLACEMENTS:
            for mutated in (self.baseline.replace(old, "", 1), self.baseline + "\n" + old):
                with self.subTest(name=name), self.assertRaises(overlay.OverlayError) as caught:
                    overlay.build_overlay(mutated)
                self.assertIn(name, str(caught.exception))

    def test_arm_contract_and_forced_failures(self):
        self.assert_tokens(
            self.overlay,
            "research_arm_from_env",
            '"CLEARROLL_RESEARCH_ARM"',
            "research_arm_ < 0",
            "research_push_ = research_arm_ == 'B';",
            "research_arm_ && force_legacy",
            "&& require_modern",
            "vkEnumerateInstanceVersion(&loader_version)",
            "loader_version < VK_API_VERSION_1_4",
            "app.apiVersion = VK_API_VERSION_1_4;",
            "loader_version < VK_API_VERSION_1_2",
            "app.apiVersion = VK_API_VERSION_1_2;",
            "properties_.apiVersion < VK_API_VERSION_1_4",
            "properties_.apiVersion < VK_API_VERSION_1_2",
            "!vkGetPhysicalDeviceFeatures2 || !vkGetPhysicalDeviceProperties2",
            "VkPhysicalDeviceVulkan14Features",
            "supported.pNext = &supported14;",
            "research_push_feature_ = supported14.pushDescriptor ? 1u : 0u;",
            "VkPhysicalDeviceVulkan14Properties",
            "research_max_push_descriptors_ = supported_properties.maxPushDescriptors;",
            "research_max_push_descriptors_ < kMaxBindings",
            "requires the Vulkan 1.4 pushDescriptor feature",
            "research_arm_ == 'C' && !modern_",
            "!require_modern && !research_arm_",
            "vkCmdPushDescriptorSet == nullptr",
            'vkGetDeviceProcAddr(device_, "vkCmdPushDescriptorSet")',
            "research_arm_ == 'B') research_push_enabled_ = 1;",
            "? research_api_ : (modern_ ? VK_API_VERSION_1_2 : VK_API_VERSION_1_0);",
            'return "1.4";',
            'return "1.2";',
            "conflicts with SPEKTRAFILM_VULKAN_API=1.0",
            "conflicts with SPEKTRAFILM_VULKAN_API=1.2",
            "requires a Vulkan 1.4 loader",
            "requires a Vulkan 1.4 device",
            "requires a Vulkan 1.2 loader",
            "requires a Vulkan 1.2 device",
            "maxPushDescriptors is below the shader layout",
            "requires the core vkCmdPushDescriptorSet loader entry",
            "requires the core vkCmdPushDescriptorSet device entry",
        )
        self.assert_counts(
            self.overlay,
            {
                "int research_arm_from_env() {": 1,
                "research_arm_ = research_arm_from_env();": 1,
                "if (research_arm_ == 'A' || research_arm_ == 'B') {": 5,
                "enabled14.pushDescriptor = VK_TRUE;": 1,
                "research_push_enabled_ = 1;": 1,
                "research_push_limit_": 0,
            },
        )
        enabled = self.overlay.index("enabled14.pushDescriptor = VK_TRUE;")
        self.assertIn("if (research_arm_ == 'B') {", self.overlay[enabled - 100 : enabled])
        self.assertIn("enabled.pNext = &enabled14;", self.overlay[enabled : enabled + 100])
        recorded = self.overlay.index("research_push_enabled_ = 1;")
        self.assertIn("if (research_arm_ == 'B')", self.overlay[recorded - 60 : recorded])
        self.assertNotIn("research_arm_ == 'A'", self.overlay[recorded - 60 : recorded])

    def test_headers_gate_keeps_older_headers_compilable(self):
        gate = "if (research_arm_ == 'A' || research_arm_ == 'B') {\n#if defined(VK_VERSION_1_4)"
        self.assertGreaterEqual(self.overlay.count(gate), 5)
        self.assertNotIn("#error", self.overlay)
        self.assert_tokens(
            self.overlay, "requires Vulkan 1.4 headers", "requires Vulkan 1.4 headers and loader"
        )
        self.assertGreaterEqual(self.overlay.count("#if defined(VK_VERSION_1_4)"), 7)
        for text in (self.baseline, self.overlay):
            overlay._check_preprocessor_balance(text)
        self.assert_no_tokens(self.overlay, *overlay.FORBIDDEN_OUTPUT)
        self.assertEqual(self.overlay.count("vkCmdPushDescriptorSet("), 1)

    def test_arm_parser_rejects_every_other_value(self):
        fn = brace_block(self.overlay, "int research_arm_from_env() {")
        self.assertIn("if (!value) return 0;", fn)
        self.assertEqual(fn.count("if (std::strcmp(value, "), 3)
        for arm in "ABC":
            self.assertIn(f"if (std::strcmp(value, \"{arm}\") == 0) return '{arm}';", fn)
        self.assertIn("return -1;", fn)
        self.assertIn("if (research_arm_ < 0) {", self.overlay)

    def test_no_wrong_fallback_sites(self):
        self.assert_counts(
            self.overlay,
            {
                "vkCreateInstance(": 2,
                "vkCreateDevice(": 2,
                "app.apiVersion = VK_API_VERSION_1_0;": 1,
                "VK_ERROR_INCOMPATIBLE_DRIVER": 1,
                "VK_ERROR_FEATURE_NOT_PRESENT": 1,
                "            modern_ = false;": 1,
                "!require_modern && !research_arm_) {": 1,
                "if (modern_ && !require_modern && !research_arm_ &&": 1,
            },
        )
        guard = self.overlay.index("!require_modern && !research_arm_) {")
        self.assertLess(
            self.overlay.index("vkCreateInstance(&create", guard),
            self.overlay.index("research_loader_ = loader_version;"),
        )
        guard = self.overlay.index("if (modern_ && !require_modern && !research_arm_ &&")
        self.assertLess(
            self.overlay.index("vkCreateDevice(physical_", guard),
            self.overlay.index("if (research_arm_ == 'A' || research_arm_ == 'B') {", guard),
        )
        self.assertNotIn(
            "app.apiVersion = VK_API_VERSION_1_0;", self.overlay.split("vkCreateInstance(&create")[0]
        )

    def test_b_truly_skips_pool_set_update_and_bind(self):
        start = self.overlay.index("if (research_push_) {\n            // Arm B: one core")
        boundary = self.overlay.index("} else {\n            vkUpdateDescriptorSets", start)
        end = self.overlay.index("if (push)\n            vkCmdPushConstants(", boundary)
        self.assert_tokens(
            self.overlay[start:boundary],
            "vkCmdPushDescriptorSet(",
            "vkCmdBindPipeline(",
            "++research_pushes_;",
            "if (n_writes > 0) {",
        )
        self.assert_no_tokens(
            self.overlay[start:boundary],
            "vkUpdateDescriptorSets(",
            "vkCmdBindDescriptorSets(",
            "vkAllocateDescriptorSets(",
            "vkCreateDescriptorPool(",
            "vkResetDescriptorPool(",
        )
        self.assert_tokens(
            self.overlay[boundary:end],
            "vkUpdateDescriptorSets(",
            "vkCmdBindDescriptorSets(",
            "vkCmdBindPipeline(",
            "++research_updates_;",
            "++research_binds_;",
        )
        self.assertNotIn("vkCmdPushDescriptorSet(", self.overlay[boundary:end])
        self.assert_counts(
            self.overlay,
            {
                "vkCmdBindDescriptorSets(": 1,
                "vkUpdateDescriptorSets(": 1,
                "vkAllocateDescriptorSets(": 1,
                "vkCreateDescriptorPool(": 1,
                "vkResetDescriptorPool(": 1,
                "vkCmdPushDescriptorSet(": 1,
                "vkCmdPushConstants(batch_cb_, pipeline->layout, VK_SHADER_STAGE_COMPUTE_BIT,": 1,
                "VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT": 2,
            },
        )
        start = self.overlay.index("if (!research_push_) {\n            const std::array pool_sizes{")
        end = self.overlay.index('std::fprintf(stderr, "vulkan dispatch:', start)
        pool = self.overlay[start:end]
        self.assert_order(pool, "if (result != VK_SUCCESS)", "++research_pools_;")
        self.assert_tokens(pool, "vkCreateDescriptorPool(", "++research_pools_;")
        self.assert_tokens(
            self.overlay,
            "if (research_push_) desc_create.flags = VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT;",
            "if (desc_create.flags & VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT)",
            "if (research_push_ && uint64_t(bindings.size()) > uint64_t(research_max_push_descriptors_))",
            "if (research_push_ && descriptor_count > research_max_push_descriptors_)",
        )

    def test_b_keeps_logical_descriptor_budget(self):
        budget = brace_block(
            self.overlay, "bool reserve_push_budget(uint32_t bindings, std::string& error) {"
        )
        self.assert_tokens(
            budget,
            "if (batch_sets_ >= kBatchSets || batch_bindings_ + bindings > kBatchBindings) {",
            "if (!finish_batch(error) || !begin_batch(error)) return false;",
            "++batch_sets_;",
            "batch_bindings_ += bindings;",
        )
        self.assert_no_tokens(
            budget,
            "descriptor_pool_",
            "vkAllocateDescriptorSets",
            "vkUpdateDescriptorSets",
            "vkCmdBindDescriptorSets",
        )
        self.assertIn("if (!reserve_push_budget(descriptor_count, error)) return false;", self.overlay)

    def test_untouched_rendering_sync_and_cache_invariants(self):
        self.assert_tokens(
            self.overlay,
            "static constexpr uint32_t kBatchSets = 128;",
            "static constexpr uint32_t kBatchBindings = 128 * 16;",
            "static constexpr uint32_t kBatchMaxDispatches = 96;",
            "static constexpr uint64_t kBatchMaxPixelWork = 96'000'000ull;",
            "static constexpr uint64_t kBatchInitialPixelWork = 8'000'000ull;",
            "static constexpr uint64_t kBatchMinPixelWork = 1'000'000ull;",
            "static constexpr double kSubmitTargetMs = 1000.0;",
            "static constexpr size_t kMaxBindings = 16;",
            "constexpr uint32_t kMaxPushBytes = 256;",
            "adapt_batch_budget(submit_ms, dispatches);",
            'kPushLayouts[] = {\n#include "vulkan_push_layout.inc"\n};',
            "p.buffer_access.assign(spec.bindings, VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT);",
            "const VkBool32 fused = fused_fma_ != 0;",
            "stage.pSpecializationInfo = &special;",
            "pipeline_create.layout = p.layout;",
            "result = vkCreateComputePipelines(device_, pipeline_cache_, 1, &pipeline_create,",
            "pipeline_cache_dirty_ = true;",
        )
        kernels = self.baseline[self.baseline.index("constexpr KernelSpec kKernels[] = {") :]
        self.assertIn(kernels[: kernels.index("\n};") + 3], self.overlay)
        for marker in (
            "const PushLayout* push_layout(",
            "    void adapt_batch_budget(",
            "    std::filesystem::path resolve_pipeline_cache_path() const {",
            "    bool init_pipeline_cache(std::string& error) {",
            "    void save_pipeline_cache() {",
            "    ComputePipeline* get_pipeline(",
            "    bool probe_math_mode(",
            "    void probe_cpu_storage_range(",
        ):
            with self.subTest(marker=marker):
                self.assertIn(brace_block(self.baseline, marker), self.overlay)
        prepared = self.overlay.replace(
            "            if (result == VK_SUCCESS) ++research_submits_;\n", "", 1
        ).replace(
            "        if (!research_push_ && descriptor_pool_) {\n"
            "            vkResetDescriptorPool(device_, descriptor_pool_, 0);\n"
            "            ++research_resets_;\n"
            "        }\n",
            "        if (descriptor_pool_) vkResetDescriptorPool(device_, descriptor_pool_, 0);\n",
            1,
        )
        self.assertIn(brace_block(self.baseline, "    bool finish_batch("), prepared)

    def test_counters_are_recorded_only_on_success_and_in_position(self):
        for call, counter in (
            (
                "vkCmdDispatch(batch_cb_, uint32_t(groups_x), uint32_t(groups_y), 1);",
                "++research_dispatches_;",
            ),
            (
                "vkCmdPushDescriptorSet(batch_cb_, VK_PIPELINE_BIND_POINT_COMPUTE, pipeline->layout,",
                "++research_pushes_;",
            ),
            ("vkUpdateDescriptorSets(device_, n_writes, writes, 0, nullptr);", "++research_updates_;"),
            (
                "vkCmdBindDescriptorSets(batch_cb_, VK_PIPELINE_BIND_POINT_COMPUTE, pipeline->layout,",
                "++research_binds_;",
            ),
        ):
            with self.subTest(counter=counter):
                self.assert_order(self.overlay, call, counter)
        alloc = brace_block(self.overlay, "bool allocate_set(")
        self.assert_order(alloc, "if (result != VK_SUCCESS) {", "++research_allocs_;")
        self.assert_order(alloc, "++research_allocs_;", "++batch_sets_;")
        submits = [m.start() for m in re.finditer("\\+\\+research_submits_;", self.overlay)]
        self.assertEqual(len(submits), 2)
        for call, position in zip(
            (
                "vkQueueSubmit(queue, 1, &submit, VK_NULL_HANDLE);",
                "vkQueueSubmit(queue_, 1, &submit, batch_fence_);",
            ),
            submits,
        ):
            index = self.overlay.index(call)
            self.assertIn("if (result == VK_SUCCESS)", self.overlay[index:position])
        layout = brace_block(self.overlay, "        result = vkCreateDescriptorSetLayout(")
        for first, second in (
            ("if (result == VK_SUCCESS) {", "++research_layouts_;"),
            (
                "++research_layouts_;",
                "if (desc_create.flags & VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT)",
            ),
            (
                "if (desc_create.flags & VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT)",
                "++research_push_layouts_;",
            ),
            ("++research_push_layouts_;", "research_note_max(research_max_bindings_"),
        ):
            with self.subTest(pair=second):
                self.assert_order(layout, first, second)
        reset = brace_block(self.overlay, "        if (!research_push_ && descriptor_pool_) {")
        self.assert_tokens(
            reset, "vkResetDescriptorPool(device_, descriptor_pool_, 0);", "++research_resets_;"
        )
        self.assert_counts(
            self.overlay,
            {
                "++research_pools_;": 1,
                "++research_allocs_;": 1,
                "++research_updates_;": 1,
                "++research_binds_;": 1,
                "++research_pushes_;": 1,
                "++research_dispatches_;": 1,
                "++research_submits_;": 2,
                "++research_layouts_;": 1,
                "++research_push_layouts_;": 1,
                "++research_resets_;": 1,
                "research_note_max(research_max_bindings_": 1,
            },
        )
        counters = (
            "research_pools_",
            "research_allocs_",
            "research_updates_",
            "research_binds_",
            "research_pushes_",
            "research_dispatches_",
            "research_submits_",
            "research_max_bindings_",
            "research_layouts_",
            "research_push_layouts_",
            "research_resets_",
        )
        self.assert_tokens(self.overlay, *(f"std::atomic<uint64_t> {name}{{0}};" for name in counters))
        self.assert_tokens(self.overlay, *(f"{name}.load(std::memory_order_relaxed)" for name in counters))

    def test_crvk_line_is_compact_json_and_only_printed_for_arms(self):
        fmt = extract_crvk_format(self.overlay)
        self.assertTrue(fmt.startswith("CRVK {") and fmt.endswith("}\n"))
        self.assertEqual(fmt.count("%c"), 1)
        self.assertEqual(len(re.findall(r"%u", fmt)), 10)
        self.assertEqual(len(re.findall(r"%llu", fmt)), 11)
        sample = fmt.replace("%c", "B").replace("%llu", "9").replace("%u", "7")
        self.assertTrue(sample.startswith("CRVK "))
        payload = sample[len("CRVK ") :].strip()
        parsed = json.loads(payload)
        self.assertEqual(list(parsed), CRVK_KEYS)
        self.assertEqual(parsed["arm"], "B")
        for key in CRVK_KEYS[1:]:
            self.assertIs(type(parsed[key]), int)
            self.assertGreaterEqual(parsed[key], 0)
        self.assertNotIn(" ", payload)
        self.assertEqual(self.overlay.count('"CRVK {'), 1)
        self.assertEqual(self.overlay.count("CRVK"), 1)
        # CRVK is emitted only at the start of device_heap_capacity_bytes(),
        # never from pool_stats(), so trim_idle_for_phase cannot trigger it.
        fn = brace_block(self.overlay, "    uint64_t device_heap_capacity_bytes() const override {")
        start = self.overlay.index(fn)
        early = "        if (properties_.deviceType != VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) return 0;"
        guard = fn.index("        if (research_arm_) {\n            // One compact audit line")
        crvk = fn.index('"CRVK {')
        flush = fn.index("std::fflush(stderr);", crvk)
        self.assertTrue(0 < guard < crvk < flush < fn.index(early))
        self.assertTrue(
            fn.startswith(
                "    uint64_t device_heap_capacity_bytes() const override {\n        if (research_arm_) {"
            )
        )
        self.assertIn("std::fprintf(stderr,", fn[guard:crvk])
        self.assertTrue(start <= self.overlay.index("CRVK") < start + len(fn))
        baseline_fn = brace_block(
            self.baseline, "    uint64_t device_heap_capacity_bytes() const override {"
        )
        self.assertEqual(fn[fn.index(early) :], baseline_fn[baseline_fn.index(early) :])
        stats = brace_block(self.baseline, "    PoolStats pool_stats() const override {")
        self.assertIn(stats, self.overlay)
        self.assert_no_tokens(stats, "CRVK", "fprintf", "fflush")
        self.assert_tokens(
            self.overlay,
            "research_push_feature_, research_max_push_descriptors_, research_push_entry_,",
            '\\"limit\\":%u',
            '\\"enabled\\":%u',
        )
        dispatch = self.overlay[
            self.overlay.index(
                "    bool dispatch(const char* kernel, const std::vector<Arg>& args,"
            ) : self.overlay.index("    bool node_barrier(std::string& error) override {")
        ]
        self.assert_no_tokens(dispatch, "CRVK", "fprintf", "fflush")

    def test_lightweight_cpp_syntax_balance(self):
        for name, text in (("baseline", self.baseline), ("overlay", self.overlay)):
            with self.subTest(name=name):
                check_delimiters(text)
                overlay._check_preprocessor_balance(text)


class OverlayCliTests(OverlayCase):
    def setUp(self):
        self.baseline = baseline_text()

    def test_cli_writes_only_the_relative_target_and_reports_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            out = base / "out"
            result = run_cli(tree, ["--output", str(out)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            lines = result.stdout.strip().splitlines()
            self.assertEqual(len(lines), 1)
            report = json.loads(lines[0])
            self.assertEqual(
                list(report),
                ["source", "source_lf_sha256", "output", "output_sha256", "output_bytes", "replacements"],
            )
            self.assertEqual(report["source"], TARGET_REL)
            self.assertEqual(report["output"], TARGET_REL)
            self.assertEqual(report["source_lf_sha256"], overlay.SOURCE_LF_SHA256)
            self.assertNotIn(str(base), result.stdout + result.stderr)
            data = (out / overlay.SOURCE_REL).read_bytes()
            self.assertEqual(report["output_sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(report["output_bytes"], len(data))
            self.assertEqual(report["replacements"], [name for name, _, _ in overlay.REPLACEMENTS])
            expected, _ = overlay.build_overlay(self.baseline)
            self.assertEqual(data, expected.encode("utf-8"))
            self.assert_files(out, [TARGET_REL])
            self.assert_files(tree, TREE_FILES)
            out2 = base / "out2"
            again = run_cli(tree, ["--output", str(out2)])
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual((out2 / overlay.SOURCE_REL).read_bytes(), data)

    def test_cli_refuses_any_existing_output_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            empty = base / "MARKER-EXISTING-EMPTY"
            empty.mkdir()
            self.assert_refused(tree, empty, "already exists", "MARKER-EXISTING-EMPTY", base)
            self.assert_files(empty, [])
            archive = base / "MARKER-EXISTING-ARCHIVE"
            (archive / "engine" / "src" / "gpu").mkdir(parents=True)
            self.assert_refused(tree, archive, "already exists", "MARKER-EXISTING-ARCHIVE", base)
            self.assert_files(archive, [])
            full = base / "MARKER-EXISTING-FULL"
            target = full / overlay.SOURCE_REL
            target.parent.mkdir(parents=True)
            target.write_bytes(b"sentinel")
            self.assert_refused(tree, full, "already exists", "MARKER-EXISTING-FULL", base)
            self.assertEqual(target.read_bytes(), b"sentinel")
            self.assert_files(full, [TARGET_REL])
            file_out = base / "MARKER-EXISTING-FILE"
            file_out.write_bytes(b"x")
            self.assert_refused(tree, file_out, "already exists", "MARKER-EXISTING-FILE", base)
            self.assertEqual(file_out.read_bytes(), b"x")
            fresh = base / "once"
            overlay.write_overlay(tree, fresh)
            with self.assertRaises(overlay.OverlayError) as caught:
                overlay.write_overlay(tree, fresh)
            self.assertIn("already exists", str(caught.exception))
            self.assert_files(fresh, [TARGET_REL])

    def test_cli_refuses_in_tree_output_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            marker = "MARKER-IN-TREE-OUT"
            for out in (tree / marker, tree, tree / "engine" / "src" / "gpu"):
                with self.subTest(out=str(out)):
                    self.assert_refused(tree, out, "outside the source tree", marker, base)
                    self.assert_files(tree, TREE_FILES)
                    self.assertFalse((tree / marker).exists())
            with self.assertRaises(overlay.OverlayError) as caught:
                overlay.write_overlay(ROOT, ROOT / "__overlay_must_not_exist__")
            self.assertNotIn("__overlay_must_not_exist__", str(caught.exception))
            self.assertFalse((ROOT / "__overlay_must_not_exist__").exists())

    def test_cli_refuses_source_drift_and_missing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            drifted = self.baseline.replace("ClearRoll headless", "ClearRoll drifted", 1).encode("utf-8")
            tree = make_fixture(base / "drift", drifted)
            marker = "MARKER-DRIFT-OUT"
            result = self.assert_refused(tree, base / marker, "drifted", marker, base)
            self.assertIn(overlay.SOURCE_LF_SHA256, result.stderr)
            self.assertFalse((base / marker).exists())
            empty = base / "empty"
            script_dir = empty / "scripts" / "vulkan-study"
            script_dir.mkdir(parents=True)
            shutil.copyfile(HERE / "raw_overlay.py", script_dir / "raw_overlay.py")
            marker = "MARKER-MISSING-OUT"
            self.assert_refused(empty, base / marker, "missing baseline source", marker, base)
            self.assertFalse((base / marker).exists())

    def test_cli_accepts_crlf_checkout_and_emits_lf(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            crlf = self.baseline.replace("\n", "\r\n").encode("utf-8")
            tree = make_fixture(base, crlf)
            out = base / "out"
            result = run_cli(tree, ["--output", str(out)])
            self.assertEqual(result.returncode, 0, result.stderr)
            data = (out / overlay.SOURCE_REL).read_bytes()
            self.assertNotIn(b"\r", data)
            expected, _ = overlay.build_overlay(self.baseline)
            self.assertEqual(data, expected.encode("utf-8"))

    def test_cli_refuses_bad_output_and_bad_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            blocker = base / "MARKER-BLOCKER"
            blocker.write_bytes(b"x")
            self.assert_refused(
                tree,
                blocker / "child",
                "cannot create the output directory or write the overlay file",
                "MARKER-BLOCKER",
                base,
            )
            self.assertEqual(blocker.read_bytes(), b"x")
            self.assert_files(tree, TREE_FILES)
            arg_marker = "MARKER-ARG"
            bad_args = ([], ["--output"], ["--unknown", "x"], ["--output", str(base / arg_marker), "extra"])
            for args in bad_args:
                with self.subTest(args=args):
                    result = run_cli(tree, args)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("usage:", result.stderr.lower())
                    self.assertNotIn(arg_marker, result.stderr)
                    self.assertNotIn(str(base), result.stderr)
            self.assertFalse((base / arg_marker).exists())

    def test_write_overlay_on_real_tree_into_external_temp(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            report = overlay.write_overlay(ROOT, out)
            target = out / overlay.SOURCE_REL
            self.assertEqual(report["source_lf_sha256"], overlay.SOURCE_LF_SHA256)
            self.assertEqual(report["output"], TARGET_REL)
            self.assertNotIn(tmp, json.dumps(report))
            self.assert_files(out, [TARGET_REL])
            expected, _ = overlay.build_overlay(self.baseline)
            self.assertEqual(target.read_bytes(), expected.encode("utf-8"))
            self.assertEqual(report["output_sha256"], hashlib.sha256(target.read_bytes()).hexdigest())

    def test_cli_never_echoes_external_output_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            marker = "MARKER-SECRET-OUTPUT-9f31"
            out = base / marker
            result = run_cli(tree, ["--output", str(out)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(marker, result.stdout + result.stderr)
            self.assertNotIn(str(base), result.stdout + result.stderr)
            result = run_cli(tree, ["--output", str(out)])
            self.assertEqual(result.returncode, 1)
            self.assertNotIn(marker, result.stdout + result.stderr)
            self.assertNotIn(str(base), result.stderr)

    def test_cli_refuses_symlinked_output_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tree = make_fixture(base)
            outside = base / "outside"
            outside.mkdir()
            link_outside = base / "link-outside"
            link_tree = base / "link-tree"
            if not (make_dir_link(link_outside, outside) and make_dir_link(link_tree, tree)):
                self.skipTest("directory links are not available")
            self.assert_refused(tree, link_outside, "already exists", "link-outside", base)
            self.assert_files(outside, [])
            self.assert_refused(tree, link_tree, "outside the source tree", "link-tree", base)
            self.assert_files(tree, TREE_FILES)
            link_escape = base / "link-escape"
            try:
                os.symlink(tree / "MARKER-ESCAPE", link_escape, target_is_directory=True)
            except (OSError, NotImplementedError):
                return
            result = self.assert_refused(
                tree, link_escape, "outside the source tree", "MARKER-ESCAPE", base
            )
            self.assertNotIn("link-escape", result.stderr)
            self.assertFalse((tree / "MARKER-ESCAPE").exists())
            self.assert_files(tree, TREE_FILES)

    def test_normalize_lf_rejects_invalid_utf8(self):
        with self.assertRaises(overlay.OverlayError):
            overlay.normalize_lf(b"\xff\xfe\x00")


if __name__ == "__main__":
    unittest.main()
