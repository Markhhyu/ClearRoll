"""Build a separate Windows Release host with a single local-dispatch query pair."""

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3] / "src/gpu/vulkan_gpu.cpp"
MAIN = SOURCE.parents[2] / "host/main.cpp"
DISPATCH = "vkCmdDispatch(batch_cb_, uint32_t(groups_x), uint32_t(groups_y), 1);"

BEGIN = """
        const bool measure = std::strcmp(kernel, "spk_view_local_linear") == 0;
        if (measure) {
            if (probe_pixels_) std::abort(); // ambiguous batch
            if (!probe_) {
                VkQueryPoolCreateInfo ci{};
                ci.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO;
                ci.queryType = VK_QUERY_TYPE_TIMESTAMP;
                ci.queryCount = 2;
                if (vkCreateQueryPool(device_, &ci, nullptr, &probe_) != VK_SUCCESS) std::abort();
            }
            probe_pixels_ = n_threads;
            probe_id_ = ::overlap_id;
            vkCmdResetQueryPool(batch_cb_, probe_, 0, 2);
            vkCmdWriteTimestamp(batch_cb_, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, probe_, 0);
        }
"""
END = """
        if (measure)
            vkCmdWriteTimestamp(batch_cb_, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, probe_, 1);
"""
READ = """
        if (probe_pixels_ && result == VK_SUCCESS) {
            uint64_t t[4]{};
            if (vkGetQueryPoolResults(device_, probe_, 0, 2, sizeof(t), t, 16,
                VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WITH_AVAILABILITY_BIT |
                VK_QUERY_RESULT_WAIT_BIT) != VK_SUCCESS || t[1] != 1 || t[3] != 1) std::abort();
            uint32_t n = 0;
            vkGetPhysicalDeviceQueueFamilyProperties(physical_, &n, nullptr);
            std::vector<VkQueueFamilyProperties> props(n);
            vkGetPhysicalDeviceQueueFamilyProperties(physical_, &n, props.data());
            VkPhysicalDeviceProperties p{};
            vkGetPhysicalDeviceProperties(physical_, &p);
            std::ofstream out(std::filesystem::path(std::getenv("LOCALAPPDATA")) / "ticks",
                              std::ios::app);
            out.precision(17);
            out << probe_id_ << ' ' << probe_pixels_ << ' ' << props.at(queue_family_).timestampValidBits << ' '
                << p.limits.timestampPeriod << ' ' << t[0] << ' ' << t[2] << ' '
                << p.vendorID << ' ' << p.deviceID << std::endl;
            if (!out) std::abort();
        }
"""


def overlay():
    src = SOURCE.read_text(encoding="utf8")
    digest = hashlib.sha1(b"blob %d\0" % len(src.encode()) + src.encode()).hexdigest()
    if digest != "b8974fe6910b89a1c79986a2b387c5db594436b9":
        raise ValueError("review Vulkan source drift")
    for anchor, addition, after in (
        (
            "VkDevice device_ = VK_NULL_HANDLE;",
            "\n    VkQueryPool probe_{};\n    size_t probe_pixels_{};\n    unsigned long probe_id_{};",
            True,
        ),
        (
            "vkDestroyDevice(device_, nullptr);",
            "if (probe_) vkDestroyQueryPool(device_, probe_, nullptr);\n            ",
            False,
        ),
        ("        abandon();\n        if (descriptor_pool_)", READ, False),
        ("auto abandon = [&]() {", "\n            probe_pixels_ = probe_id_ = 0;", True),
        (DISPATCH, BEGIN + "        ", False),
        (DISPATCH, END, True),
    ):
        if src.count(anchor) != 1:
            raise ValueError("probe anchor")
        src = src.replace(anchor, anchor + addition if after else addition + anchor)
    return "extern thread_local unsigned long overlap_id;\n" + src


def host_overlay():
    src = MAIN.read_text(encoding="utf8")
    digest = hashlib.sha1(b"blob %d\0" % len(src.encode()) + src.encode()).hexdigest()
    anchor = "    if (!spk::view::render(s->handle, req, v, error)) {"
    if (
        digest
        # LF-normalized. RAW-02B changes two pickers and render_source only.
        not in {
            "fd88d4bbd9de0f7d6b935f5fa6a1f23460cad46e",
            "94f77f7295f10077ce14e7307e21208b9140c79f",
            "2a493ef315dc2be19021699ca420a2aeb674674d",
        }
        or src.count(anchor) != 1
    ):
        raise ValueError("review host source drift")
    tag = """
    const auto probe_trace = optional_string(q.params, "trace_id", "");
    struct Marker { ~Marker() { ::overlap_id = 0; } } marker;
    ::overlap_id = probe_trace.starts_with("view-") ? std::stoul(probe_trace.substr(5)) : 0;
"""
    return "thread_local unsigned long overlap_id{};\n" + src.replace(anchor, tag + anchor)


def build_probe(build, target, *, gpu=overlay, host=host_overlay, rpc=None):
    # Only the audited B0 MinGW/Ninja layout with unquoted arguments.
    commands = subprocess.check_output(
        ["ninja", "-t", "commands", "clearroll-host"], cwd=build, text=True, timeout=30
    ).splitlines()
    (compile_line,) = [s for s in commands if " -c " in s and s.endswith("/vulkan_gpu.cpp")]
    (link_line,) = [s for s in commands if " -o engine\\host\\clearroll-host.exe " in s]
    cc = compile_line.split(" -MD ")[0].split()
    link = link_line.split(" && ")[1].split()
    if link[0] != cc[0] or "-O3" not in cc or "-DNDEBUG" not in cc or '"' in compile_line:
        raise ValueError("unexpected toolchain")
    target.mkdir()
    source = target / "probe.cpp"
    source.write_text(gpu(), encoding="utf8")
    obj = str(target / "probe.obj")
    subprocess.run(
        [*cc, "-I" + str(SOURCE.parent), "-c", str(source), "-o", obj],
        cwd=build,
        check=True,
        timeout=180,
    )
    # Resolve the Vulkan implementation before looking in the static engine archive.
    i = link.index("-o")
    if not link[i + 2].startswith("-Wl,--out-implib,"):
        raise ValueError("unexpected link")
    link[i : i + 3] = [obj, "-o", str(target / "clearroll-host.exe")]
    main = target / "main.cpp"
    main.write_text(host(), encoding="utf8")
    (command,) = [s for s in commands if " -c " in s and s.endswith("/host/main.cpp")]
    flags = command.split(" -MD ")[0].split()
    if flags[0] != cc[0] or "-O3" not in flags:
        raise ValueError("unexpected main")
    main_obj = str(target / "main.obj")
    subprocess.run(
        [*flags, "-I" + str(MAIN.parent), "-c", str(main), "-o", main_obj],
        cwd=build,
        check=True,
        timeout=180,
    )
    link[link.index("engine/host/CMakeFiles/clearroll-host.dir/main.cpp.obj")] = main_obj
    if rpc:
        src = target / "rpc_transport.cpp"
        src.write_text(rpc(), encoding="utf8")
        original = "engine/host/CMakeFiles/clearroll-host.dir/rpc_transport.cpp.obj"
        (command,) = [s for s in commands if " -c " in s and original in s and s.endswith("/rpc_transport.cpp")]
        flags = command.split(" -MD ")[0].split()
        if flags[0] != cc[0] or "-O3" not in flags:
            raise ValueError("unexpected rpc")
        output = str(target / "rpc.obj")
        subprocess.run([*flags, "-I" + str(MAIN.parent), "-c", str(src), "-o", output],
                       cwd=build, check=True, timeout=180)
        link[link.index(original)] = output
    subprocess.run(link, cwd=build, check=True, timeout=180)
    shutil.copytree(build / "engine/resources", target / "engine")


if __name__ == "__main__":
    build_probe(*(Path(s).resolve() for s in sys.argv[1:]))
