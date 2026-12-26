#!/usr/bin/env python3
"""DIR-23 isolated iir18 512x512 exact device-diagnostic source generator.

Static generation and validation only.  Reads the read-only iir18 host and
applies the existing iir21 strict-anchor instrumentation plus fixed DIR-23
transforms; it never modifies iir18/19/20, compiles, loads a device, runs a
process, reads private material or raw logs, or writes files.  The coordinator
compiles and runs the generated source under the gate and locks.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent

try:
    from . import diag23  # noqa: E402
except ImportError:
    _spec = importlib.util.spec_from_file_location(
        "_diag23_local", _HERE / "diag23.py")
    if _spec is None or _spec.loader is None:
        raise RuntimeError("cannot load diag23")
    _module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_module)
    diag23 = _module

iir21 = diag23.iir22.iir21

SCHEMA = "diag23-device-source-v1"
SOURCE_NAME = "iir18_diag23_vulkan.cpp"
CONTENTION_BYTES = 1024 * 1024
OVERLAP_ERROR_NS = 100000
FIXED_WIDTH = 512
FIXED_HEIGHT = 512
FIXED_STRIP_ROWS = 85
FIXED_OUTPUT_BYTES = 3 * 512 * 512 * 4
FIXED_OUTPUT_WORDS = 3 * 512 * 512
CAP_BYTES = 256 * 1024 * 1024
FENCE_TIMEOUT_NS = 30 * 1000 * 1000 * 1000
HANDSHAKE = ("DIR10_READY", "G", "DIR10_DRAINED", "X")


def _apply(text, anchor, replacement, label):
    count = text.count(anchor)
    if count != 1:
        raise ValueError(
            "DIR23 device anchor %s count %d != 1" % (label, count))
    return text.replace(anchor, replacement, 1)


_FUNCS_ANCHOR = """    X(vkCmdCopyBuffer) \\
    X(vkCmdPipelineBarrier) \\
"""

_FUNCS_REPLACEMENT = """    X(vkCmdCopyBuffer) \\
    X(vkCmdFillBuffer) \\
    X(vkCmdPipelineBarrier) \\
    X(vkCreateQueryPool) \\
    X(vkDestroyQueryPool) \\
    X(vkCmdResetQueryPool) \\
    X(vkCmdWriteTimestamp) \\
    X(vkGetQueryPoolResults) \\
"""

_CONSTANTS_ANCHOR = "constexpr uint32_t kTileY = 85u;\n"

_CONSTANTS_REPLACEMENT = """constexpr uint32_t kTileY = 85u;
constexpr uint64_t kDiag23ContentionBytes = 1024ULL * 1024ULL;
constexpr uint64_t kDiag23OverlapErrorNs = 100000ULL;
constexpr uint64_t kDiag23FixedOutputBytes = 3ULL * 512ULL * 512ULL * 4ULL;
constexpr uint64_t kDiag23FixedOutputWords = 3ULL * 512ULL * 512ULL;
inline uint64_t diag23_now_ns() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count());
}
inline double diag23_floor_ns(double value) {
    return value > 0.0 ? std::floor(value) : 0.0;
}
inline bool diag23_half_range_ok(int64_t delta, uint32_t valid_bits) {
    if (valid_bits == 0u) return false;
    if (valid_bits >= 64u) {
        return delta > -(1LL << 62) && delta < (1LL << 62);
    }
    const uint64_t half = 1ULL << (valid_bits - 1u);
    return delta > -static_cast<int64_t>(half) &&
           delta < static_cast<int64_t>(half);
}
inline int64_t diag23_rel_ticks(uint64_t tick, uint64_t ref,
                                uint32_t valid_bits) {
    if (valid_bits == 0u) return 0;
    if (valid_bits >= 64u) {
        return static_cast<int64_t>(tick - ref);
    }
    const uint64_t mask = (1ULL << valid_bits) - 1ULL;
    const uint64_t modulus = 1ULL << valid_bits;
    const uint64_t d = ((tick & mask) - (ref & mask)) & mask;
    if (d > (modulus >> 1)) {
        return -static_cast<int64_t>(modulus - d);
    }
    return static_cast<int64_t>(d);
}
"""

_ARGS_ANCHOR = """struct Args {
    std::string mode;
    std::string input;
    std::string output;
    std::string spv_dir = ".";
    std::string stats;
    bool reset_x = false;
    bool reset_y = false;
};
"""

_ARGS_REPLACEMENT = """struct Args {
    std::string mode;
    std::string input;
    std::string output;
    std::string spv_dir = ".";
    std::string stats;
    bool reset_x = false;
    bool reset_y = false;
    bool diag_contention = false;
};
"""

_PARSE_ANCHOR = """        } else if (flag == "-h" || flag == "--help") {
            throw std::runtime_error("help");
        } else {
            throw std::runtime_error("unknown argument: " + flag);
        }
"""

_PARSE_REPLACEMENT = """        } else if (flag == "--diag-contention") {
            args.diag_contention = true;
        } else if (flag == "--diag-no-contention") {
            args.diag_contention = false;
        } else if (flag == "-h" || flag == "--help") {
            throw std::runtime_error("help");
        } else {
            throw std::runtime_error("unknown argument: " + flag);
        }
"""

_MEMBERS_ANCHOR = """    VkFence fence_ = VK_NULL_HANDLE;
    VkDescriptorPool desc_pool_ = VK_NULL_HANDLE;
"""

_MEMBERS_REPLACEMENT = """    VkFence fence_ = VK_NULL_HANDLE;
    VkQueue diag_queue_ = VK_NULL_HANDLE;
    VkCommandBuffer diag_cmd_ = VK_NULL_HANDLE;
    VkFence diag_fence_ = VK_NULL_HANDLE;
    VkQueryPool diag_fg_pool_ = VK_NULL_HANDLE;
    VkQueryPool diag_contention_pool_ = VK_NULL_HANDLE;
    std::vector<GpuBuffer> diag_buffers_;
    uint64_t diag_allocated_bytes_ = 0;
    uint64_t diag_combined_peak_bytes_ = 0;
    bool diag_contention_enabled_ = false;
    bool diag_same_family_two_queues_ = false;
    uint32_t diag_family_queue_count_ = 0;
    uint32_t diag_contention_submission_count_ = 0;
    bool diag_timestamps_available_ = false;
    double diag_timestamp_period_ns_ = 0.0;
    uint32_t diag_timestamp_valid_bits_ = 0;
    bool diag_gpu_timestamps_available_ = false;
    bool diag_gpu_contention_available_ = false;
    uint64_t diag_host_origin_ns_ = 0;
    double diag_gpu_fg_start_ns_ = 0.0;
    double diag_gpu_fg_end_ns_ = 0.0;
    double diag_gpu_contention_start_ns_ = 0.0;
    double diag_gpu_contention_end_ns_ = 0.0;
    uint64_t diag_fg_submit_start_ns_ = 0;
    uint64_t diag_fg_submit_end_ns_ = 0;
    uint64_t diag_fg_fence_end_ns_ = 0;
    uint64_t diag_contention_submit_start_ns_ = 0;
    uint64_t diag_contention_submit_end_ns_ = 0;
    uint64_t diag_contention_fence_end_ns_ = 0;
    double diag_contention_wait_ms_ = 0.0;
    double diag_fg_idle_ms_ = 0.0;
    double diag_contention_idle_ms_ = 0.0;
    double diag_reclaim_ms_ = 0.0;
    bool diag_contention_reclaimed_ = false;
    bool diag_fences_ok_ = false;
    bool diag_drain_ok_ = false;
    uint64_t diag_overlap_ns_ = 0;
    std::string diag_overlap_source_ = "none";
    bool diag_overlap_actual_ = false;
    VkDescriptorPool desc_pool_ = VK_NULL_HANDLE;
"""

_DECL_ANCHOR = """    void cmd_dispatch(size_t pipeline_index, const void* push_data,
                      uint32_t push_size, uint32_t invocations);
"""

_DECL_REPLACEMENT = """    void cmd_dispatch(size_t pipeline_index, const void* push_data,
                      uint32_t push_size, uint32_t invocations);
    size_t create_diag_buffer(uint64_t requested_bytes,
                              VkBufferUsageFlags usage,
                              VkMemoryPropertyFlags memory_flags,
                              const std::string& purpose);
    void create_diag_resources();
    void record_diag_overlap();
    void release_diag_resources();
"""

_DESTRUCTOR_WAIT_ANCHOR = """        if (queue_ != VK_NULL_HANDLE && api_.vkQueueWaitIdle) {
            (void)api_.vkQueueWaitIdle(queue_);
        }
"""

_DESTRUCTOR_WAIT_REPLACEMENT = """        if (queue_ != VK_NULL_HANDLE && api_.vkQueueWaitIdle) {
            (void)api_.vkQueueWaitIdle(queue_);
        }
        if (diag_queue_ != VK_NULL_HANDLE && api_.vkQueueWaitIdle) {
            (void)api_.vkQueueWaitIdle(diag_queue_);
        }
"""

_DESTRUCTOR_FREE_ANCHOR = """        if (fence_) api_.vkDestroyFence(device_, fence_, nullptr);
        if (cmd_pool_) {
"""

_DESTRUCTOR_FREE_REPLACEMENT = """        if (diag_fence_) api_.vkDestroyFence(device_, diag_fence_, nullptr);
        if (diag_fg_pool_) {
            api_.vkDestroyQueryPool(device_, diag_fg_pool_, nullptr);
        }
        if (diag_contention_pool_) {
            api_.vkDestroyQueryPool(device_, diag_contention_pool_, nullptr);
        }
        for (GpuBuffer& b : diag_buffers_) {
            if (b.buffer) api_.vkDestroyBuffer(device_, b.buffer, nullptr);
            if (b.memory) api_.vkFreeMemory(device_, b.memory, nullptr);
        }
        if (fence_) api_.vkDestroyFence(device_, fence_, nullptr);
        if (cmd_pool_) {
"""

_SELECTED_ANCHOR = "    uint32_t selected_family = 0xFFFFFFFFu;\n"

_SELECTED_REPLACEMENT = """    uint32_t selected_family = 0xFFFFFFFFu;
    uint32_t selected_queue_count = 0u;
    uint32_t selected_timestamp_valid_bits = 0u;
"""

_FAMILY_ANCHOR = """        for (uint32_t q = 0; q < qcount; ++q) {
            if (qprops[q].queueCount > 0u &&
                (qprops[q].queueFlags & VK_QUEUE_COMPUTE_BIT) != 0u) {
                family = q;
                break;
            }
        }
"""

_FAMILY_REPLACEMENT = """        for (uint32_t q = 0; q < qcount; ++q) {
            if (qprops[q].queueCount >= 2u &&
                (qprops[q].queueFlags & VK_QUEUE_COMPUTE_BIT) != 0u) {
                family = q;
                selected_queue_count = qprops[q].queueCount;
                selected_timestamp_valid_bits =
                    qprops[q].timestampValidBits;
                break;
            }
        }
"""

_QUEUE_FAMILY_ANCHOR = "    queue_family_ = selected_family;\n"

_QUEUE_FAMILY_REPLACEMENT = """    queue_family_ = selected_family;
    if (selected_queue_count < 2u) {
        throw std::runtime_error(
            "DIR23 diagnostic requires same queue family second queue");
    }
    diag_family_queue_count_ = selected_queue_count;
    diag_timestamp_valid_bits_ = selected_timestamp_valid_bits;
    diag_same_family_two_queues_ = true;
"""

_QUEUE_CREATE_ANCHOR = """    qci.queueFamilyIndex = queue_family_;
    qci.queueCount = 1u;
    qci.pQueuePriorities = &priority;
"""

_QUEUE_CREATE_REPLACEMENT = """    qci.queueFamilyIndex = queue_family_;
    qci.queueCount = 2u;
    float priorities[2] = {priority, priority};
    qci.pQueuePriorities = priorities;
"""

_GET_QUEUE_ANCHOR = """    api_.vkGetDeviceQueue(device_, queue_family_, 0u, &queue_);
    if (queue_ == VK_NULL_HANDLE) {
        throw std::runtime_error("failed to get compute queue");
    }
"""

_GET_QUEUE_REPLACEMENT = """    api_.vkGetDeviceQueue(device_, queue_family_, 0u, &queue_);
    if (queue_ == VK_NULL_HANDLE) {
        throw std::runtime_error("failed to get compute queue");
    }
    api_.vkGetDeviceQueue(device_, queue_family_, 1u, &diag_queue_);
    if (diag_queue_ == VK_NULL_HANDLE) {
        throw std::runtime_error("failed to get same-family second queue");
    }
"""

_COMMAND_RES_ANCHOR = """    cbai.commandBufferCount = 1u;
    check_vk(api_.vkAllocateCommandBuffers(device_, &cbai, &cmd_),
             "vkAllocateCommandBuffers");
    VkFenceCreateInfo fci{};
    fci.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
    fci.flags = 0u;
    check_vk(api_.vkCreateFence(device_, &fci, nullptr, &fence_),
             "vkCreateFence");
"""

_COMMAND_RES_REPLACEMENT = """    cbai.commandBufferCount = 1u;
    check_vk(api_.vkAllocateCommandBuffers(device_, &cbai, &cmd_),
             "vkAllocateCommandBuffers");
    check_vk(api_.vkAllocateCommandBuffers(device_, &cbai, &diag_cmd_),
             "vkAllocateCommandBuffers(diag)");
    VkFenceCreateInfo fci{};
    fci.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
    fci.flags = 0u;
    check_vk(api_.vkCreateFence(device_, &fci, nullptr, &fence_),
             "vkCreateFence");
    check_vk(api_.vkCreateFence(device_, &fci, nullptr, &diag_fence_),
             "vkCreateFence(diag)");
"""

_MAP_ANCHOR = """void Prototype::map_upload_staging(size_t buffer_index, size_t total,
                                   size_t off_coeffs, size_t off_frame,
                                   size_t off_oldacc, const InputData& in) {
"""

_DIAG_METHODS = r"""
size_t Prototype::create_diag_buffer(uint64_t requested_bytes,
                                     VkBufferUsageFlags usage,
                                     VkMemoryPropertyFlags memory_flags,
                                     const std::string& purpose) {
    if (requested_bytes > static_cast<uint64_t>(
            phys_props_.limits.maxStorageBufferRange)) {
        throw std::runtime_error(
            "DIR23 diag buffer exceeds maxStorageBufferRange: " + purpose);
    }
    if (requested_bytes > kDir18AllocationCapBytes) {
        throw std::runtime_error(
            "DIR23 diag buffer exceeds 256 MiB allocation cap: " + purpose);
    }
    const uint64_t base_active = active_bytes_ + diag_allocated_bytes_;
    if (base_active > kDir18AllocationCapBytes ||
        requested_bytes > kDir18AllocationCapBytes - base_active) {
        throw std::runtime_error(
            "DIR23 combined allocations exceed 256 MiB cap: " + purpose);
    }
    VkDeviceSize size = static_cast<VkDeviceSize>(
        std::max<uint64_t>(requested_bytes, 16ULL));
    VkBufferCreateInfo bci{};
    bci.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
    bci.size = size;
    bci.usage = usage;
    bci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
    GpuBuffer gpu;
    gpu.requested = requested_bytes;
    gpu.purpose = purpose;
    check_vk(api_.vkCreateBuffer(device_, &bci, nullptr, &gpu.buffer),
             "vkCreateBuffer(diag)");
    VkMemoryRequirements req{};
    api_.vkGetBufferMemoryRequirements(device_, gpu.buffer, &req);
    const uint64_t req_bytes = static_cast<uint64_t>(req.size);
    if (req_bytes > static_cast<uint64_t>(max_memory_allocation_size_)) {
        api_.vkDestroyBuffer(device_, gpu.buffer, nullptr);
        throw std::runtime_error(
            "DIR23 diag buffer exceeds maxMemoryAllocationSize: " + purpose);
    }
    if (req_bytes > kDir18AllocationCapBytes) {
        api_.vkDestroyBuffer(device_, gpu.buffer, nullptr);
        throw std::runtime_error(
            "DIR23 diag single allocation exceeds 256 MiB cap: " + purpose);
    }
    if (base_active > kDir18AllocationCapBytes ||
        req_bytes > kDir18AllocationCapBytes - base_active) {
        api_.vkDestroyBuffer(device_, gpu.buffer, nullptr);
        throw std::runtime_error(
            "DIR23 combined actual allocations exceed 256 MiB cap: " + purpose);
    }
    uint32_t type_index = find_memory_type(req.memoryTypeBits, memory_flags);
    VkMemoryAllocateInfo mai{};
    mai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    mai.allocationSize = req.size;
    mai.memoryTypeIndex = type_index;
    VkResult alloc_result =
        api_.vkAllocateMemory(device_, &mai, nullptr, &gpu.memory);
    if (alloc_result != VK_SUCCESS) {
        api_.vkDestroyBuffer(device_, gpu.buffer, nullptr);
        check_vk(alloc_result, "vkAllocateMemory(diag)");
    }
    gpu.allocated = req_bytes;
    gpu.memory_type = type_index;
    gpu.heap_index = mem_props_.memoryTypes[type_index].heapIndex;
    gpu.device_local =
        (mem_props_.memoryTypes[type_index].propertyFlags &
         VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) != 0u;
    diag_allocated_bytes_ += gpu.allocated;
    diag_combined_peak_bytes_ = active_bytes_ + diag_allocated_bytes_;
    if (diag_combined_peak_bytes_ > kDir18AllocationCapBytes) {
        api_.vkDestroyBuffer(device_, gpu.buffer, nullptr);
        api_.vkFreeMemory(device_, gpu.memory, nullptr);
        diag_allocated_bytes_ -= gpu.allocated;
        throw std::runtime_error(
            "DIR23 combined peak exceeds 256 MiB cap: " + purpose);
    }
    size_t index = diag_buffers_.size();
    diag_buffers_.push_back(gpu);
    check_vk(api_.vkBindBufferMemory(device_, diag_buffers_.back().buffer,
                                     diag_buffers_.back().memory, 0u),
             "vkBindBufferMemory(diag)");
    return index;
}

void Prototype::create_diag_resources() {
    diag_allocated_bytes_ = 0;
    diag_combined_peak_bytes_ = active_bytes_;
    diag_timestamps_available_ = false;
    diag_timestamp_period_ns_ = 0.0;
    diag_gpu_timestamps_available_ = false;
    diag_gpu_contention_available_ = false;
    diag_overlap_ns_ = 0;
    diag_overlap_source_ = "none";
    diag_overlap_actual_ = false;
    const VkBufferUsageFlags device_usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
    const VkMemoryPropertyFlags device_mem =
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
    create_diag_buffer(kDiag23ContentionBytes, device_usage, device_mem,
                       "diag_contention_fill_1mib");
    diag_combined_peak_bytes_ = active_bytes_ + diag_allocated_bytes_;
    if (diag_combined_peak_bytes_ > kDir18AllocationCapBytes) {
        throw std::runtime_error(
            "DIR23 combined allocations exceed 256 MiB cap");
    }
    if (diag_timestamp_valid_bits_ > 0u &&
        std::isfinite(static_cast<double>(
            phys_props_.limits.timestampPeriod)) &&
        static_cast<double>(phys_props_.limits.timestampPeriod) > 0.0) {
        VkQueryPoolCreateInfo qpci{};
        qpci.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO;
        qpci.queryType = VK_QUERY_TYPE_TIMESTAMP;
        qpci.queryCount = 2u;
        check_vk(api_.vkCreateQueryPool(device_, &qpci, nullptr,
                                        &diag_fg_pool_),
                 "vkCreateQueryPool(fg)");
        if (diag_contention_enabled_) {
            check_vk(api_.vkCreateQueryPool(device_, &qpci, nullptr,
                                            &diag_contention_pool_),
                     "vkCreateQueryPool(contention)");
        }
        diag_timestamps_available_ = true;
        diag_timestamp_period_ns_ =
            static_cast<double>(phys_props_.limits.timestampPeriod);
    }
}

void Prototype::record_diag_overlap() {
    diag_overlap_ns_ = 0u;
    diag_overlap_source_ = "none";
    diag_overlap_actual_ = false;
    if (!diag_contention_enabled_ || !diag_gpu_timestamps_available_ ||
        !diag_gpu_contention_available_) {
        return;
    }
    const double start = std::max(diag_gpu_fg_start_ns_,
                                  diag_gpu_contention_start_ns_);
    const double end = std::min(diag_gpu_fg_end_ns_,
                                diag_gpu_contention_end_ns_);
    if (end > start) {
        diag_overlap_ns_ = static_cast<uint64_t>(end - start);
    }
    diag_overlap_source_ = "gpu";
    diag_overlap_actual_ = diag_overlap_ns_ > kDiag23OverlapErrorNs;
}

void Prototype::release_diag_resources() {
    const auto start = std::chrono::steady_clock::now();
    if (diag_fg_pool_) {
        api_.vkDestroyQueryPool(device_, diag_fg_pool_, nullptr);
        diag_fg_pool_ = VK_NULL_HANDLE;
    }
    if (diag_contention_pool_) {
        api_.vkDestroyQueryPool(device_, diag_contention_pool_, nullptr);
        diag_contention_pool_ = VK_NULL_HANDLE;
    }
    if (diag_fence_) {
        api_.vkDestroyFence(device_, diag_fence_, nullptr);
        diag_fence_ = VK_NULL_HANDLE;
    }
    for (GpuBuffer& b : diag_buffers_) {
        if (b.buffer) {
            api_.vkDestroyBuffer(device_, b.buffer, nullptr);
            b.buffer = VK_NULL_HANDLE;
        }
        if (b.memory) {
            api_.vkFreeMemory(device_, b.memory, nullptr);
            b.memory = VK_NULL_HANDLE;
        }
    }
    diag_buffers_.clear();
    diag_reclaim_ms_ = std::chrono::duration<double, std::milli>(
        std::chrono::steady_clock::now() - start).count();
    diag_contention_reclaimed_ = (
        diag_fg_pool_ == VK_NULL_HANDLE &&
        diag_contention_pool_ == VK_NULL_HANDLE &&
        diag_fence_ == VK_NULL_HANDLE && diag_buffers_.empty());
}

"""

_EXEC_CHECK_ANCHOR = """    reset_x_ = args.reset_x;
    reset_y_ = args.reset_y;
"""

_EXEC_CHECK_REPLACEMENT = """    reset_x_ = args.reset_x;
    reset_y_ = args.reset_y;
    diag_contention_enabled_ = args.diag_contention;
    if (in.width != 512u || in.height != 512u || args.mode != "exact") {
        throw std::runtime_error(
            "DIR23 diagnostic requires fixed 512x512 exact mode");
    }
    diag_host_origin_ns_ = diag23_now_ns();
"""

_CREATE_DIAG_ANCHOR = """    buf_readback_ = create_buffer(rb_total_, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                  staging_mem, "staging_readback");
"""

_CREATE_DIAG_REPLACEMENT = """    buf_readback_ = create_buffer(rb_total_, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                  staging_mem, "staging_readback");
    create_diag_resources();
"""

_BEGIN_CMD_ANCHOR = """    check_vk(api_.vkBeginCommandBuffer(cmd_, &begin_info),
             "vkBeginCommandBuffer");
"""

_BEGIN_CMD_REPLACEMENT = """    check_vk(api_.vkBeginCommandBuffer(cmd_, &begin_info),
             "vkBeginCommandBuffer");
    if (diag_timestamps_available_) {
        api_.vkCmdResetQueryPool(cmd_, diag_fg_pool_, 0u, 2u);
        api_.vkCmdWriteTimestamp(
            cmd_, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, diag_fg_pool_, 0u);
    }
"""

_END_CMD_ANCHOR = """    check_vk(api_.vkEndCommandBuffer(cmd_), "vkEndCommandBuffer");
"""

_END_CMD_REPLACEMENT = """    if (diag_timestamps_available_) {
        api_.vkCmdWriteTimestamp(
            cmd_, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, diag_fg_pool_, 1u);
    }
    check_vk(api_.vkEndCommandBuffer(cmd_), "vkEndCommandBuffer");
    if (diag_contention_enabled_) {
        VkCommandBufferBeginInfo diag_begin{};
        diag_begin.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        diag_begin.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        check_vk(api_.vkBeginCommandBuffer(diag_cmd_, &diag_begin),
                 "vkBeginCommandBuffer(diag)");
        if (diag_timestamps_available_) {
            api_.vkCmdResetQueryPool(
                diag_cmd_, diag_contention_pool_, 0u, 2u);
            api_.vkCmdWriteTimestamp(
                diag_cmd_, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
                diag_contention_pool_, 0u);
        }
        api_.vkCmdFillBuffer(
            diag_cmd_, diag_buffers_[0].buffer, 0u,
            static_cast<VkDeviceSize>(kDiag23ContentionBytes), 0u);
        if (diag_timestamps_available_) {
            api_.vkCmdWriteTimestamp(
                diag_cmd_, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,
                diag_contention_pool_, 1u);
        }
        check_vk(api_.vkEndCommandBuffer(diag_cmd_),
                 "vkEndCommandBuffer(diag)");
    }
"""

_SUBMIT_ANCHOR = """    const auto t0 = std::chrono::steady_clock::now();
    check_vk(api_.vkQueueSubmit(queue_, 1u, &submit, fence_),
             "vkQueueSubmit");
    ++submission_count_;
"""

_SUBMIT_REPLACEMENT = """    VkSubmitInfo diag_submit{};
    diag_submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
    diag_submit.commandBufferCount = 1u;
    diag_submit.pCommandBuffers = &diag_cmd_;
    if (diag_contention_enabled_) {
        diag_contention_submit_start_ns_ =
            diag23_now_ns() - diag_host_origin_ns_;
        check_vk(api_.vkQueueSubmit(diag_queue_, 1u, &diag_submit,
                                    diag_fence_),
                 "vkQueueSubmit(diag)");
        diag_contention_submit_end_ns_ =
            diag23_now_ns() - diag_host_origin_ns_;
        diag_contention_submission_count_ = 1u;
    }
    const auto t0 = std::chrono::steady_clock::now();
    diag_fg_submit_start_ns_ = diag23_now_ns() - diag_host_origin_ns_;
    check_vk(api_.vkQueueSubmit(queue_, 1u, &submit, fence_),
             "vkQueueSubmit");
    ++submission_count_;
    diag_fg_submit_end_ns_ = diag23_now_ns() - diag_host_origin_ns_;
"""

_WAIT_ANCHOR = """    const auto t1 = std::chrono::steady_clock::now();
    elapsed_ms_ =
        std::chrono::duration<double, std::milli>(t1 - t0).count();
    check_vk(api_.vkQueueWaitIdle(queue_), "vkQueueWaitIdle");
"""

_WAIT_REPLACEMENT = """    const auto t1 = std::chrono::steady_clock::now();
    elapsed_ms_ =
        std::chrono::duration<double, std::milli>(t1 - t0).count();
    diag_fg_fence_end_ns_ = diag23_now_ns() - diag_host_origin_ns_;
    elapsed_ms_ = static_cast<double>(
        diag_fg_fence_end_ns_ - diag_fg_submit_start_ns_) / 1e6;
    if (diag_contention_enabled_) {
        const auto diag_wait_start = std::chrono::steady_clock::now();
        VkResult diag_wait_result = api_.vkWaitForFences(
            device_, 1u, &diag_fence_, VK_TRUE, kFenceWaitNs);
        const auto diag_wait_end = std::chrono::steady_clock::now();
        diag_contention_wait_ms_ =
            std::chrono::duration<double, std::milli>(
                diag_wait_end - diag_wait_start).count();
        diag_contention_fence_end_ns_ =
            diag23_now_ns() - diag_host_origin_ns_;
        if (diag_wait_result != VK_SUCCESS) {
            gpu_wait_failed_ = true;
        }
        check_vk(diag_wait_result, "vkWaitForFences(diag)");
    }
    diag_gpu_timestamps_available_ = false;
    diag_gpu_contention_available_ = false;
    if (diag_timestamps_available_) {
        uint64_t fg_ticks[2] = {0u, 0u};
        VkResult fg_res = api_.vkGetQueryPoolResults(
            device_, diag_fg_pool_, 0u, 2u, sizeof(fg_ticks), fg_ticks,
            sizeof(uint64_t),
            VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WAIT_BIT);
        if (fg_res == VK_SUCCESS) {
            const int64_t fg_span_ticks = diag23_rel_ticks(
                fg_ticks[1], fg_ticks[0], diag_timestamp_valid_bits_);
            if (fg_span_ticks >= 0 &&
                diag23_half_range_ok(fg_span_ticks,
                                     diag_timestamp_valid_bits_)) {
                diag_gpu_timestamps_available_ = true;
                const uint64_t fg_span =
                    static_cast<uint64_t>(fg_span_ticks);
                double fg_start_ns = 0.0;
                double fg_end_ns =
                    static_cast<double>(fg_span) *
                    diag_timestamp_period_ns_;
                double c_start_ns = 0.0;
                double c_end_ns = 0.0;
                if (diag_contention_enabled_) {
                    uint64_t c_ticks[2] = {0u, 0u};
                    VkResult c_res = api_.vkGetQueryPoolResults(
                        device_, diag_contention_pool_, 0u, 2u,
                        sizeof(c_ticks), c_ticks, sizeof(uint64_t),
                        VK_QUERY_RESULT_64_BIT |
                            VK_QUERY_RESULT_WAIT_BIT);
                    if (c_res == VK_SUCCESS) {
                        const int64_t c_start_rel = diag23_rel_ticks(
                            c_ticks[0], fg_ticks[0],
                            diag_timestamp_valid_bits_);
                        const int64_t c_end_rel = diag23_rel_ticks(
                            c_ticks[1], fg_ticks[0],
                            diag_timestamp_valid_bits_);
                        if (diag23_half_range_ok(
                                c_start_rel,
                                diag_timestamp_valid_bits_) &&
                            diag23_half_range_ok(
                                c_end_rel,
                                diag_timestamp_valid_bits_) &&
                            diag23_half_range_ok(
                                c_end_rel - c_start_rel,
                                diag_timestamp_valid_bits_)) {
                            diag_gpu_contention_available_ = true;
                            const int64_t min_rel = std::min<int64_t>(
                                0, std::min(c_start_rel, c_end_rel));
                            const uint64_t shift = min_rel < 0
                                ? static_cast<uint64_t>(-min_rel) : 0ULL;
                            fg_start_ns = static_cast<double>(shift) *
                                diag_timestamp_period_ns_;
                            fg_end_ns = static_cast<double>(
                                shift + fg_span) *
                                diag_timestamp_period_ns_;
                            c_start_ns = static_cast<double>(
                                static_cast<uint64_t>(
                                    c_start_rel - min_rel)) *
                                diag_timestamp_period_ns_;
                            c_end_ns = static_cast<double>(
                                static_cast<uint64_t>(
                                    c_end_rel - min_rel)) *
                                diag_timestamp_period_ns_;
                        }
                    }
                }
                diag_gpu_fg_start_ns_ = diag23_floor_ns(fg_start_ns);
                diag_gpu_fg_end_ns_ = diag23_floor_ns(fg_end_ns);
                if (diag_gpu_fg_end_ns_ < diag_gpu_fg_start_ns_) {
                    diag_gpu_fg_end_ns_ = diag_gpu_fg_start_ns_;
                }
                if (diag_gpu_contention_available_) {
                    diag_gpu_contention_start_ns_ =
                        diag23_floor_ns(c_start_ns);
                    diag_gpu_contention_end_ns_ =
                        diag23_floor_ns(c_end_ns);
                    if (diag_gpu_contention_end_ns_ <
                        diag_gpu_contention_start_ns_) {
                        diag_gpu_contention_end_ns_ =
                            diag_gpu_contention_start_ns_;
                    }
                } else {
                    diag_gpu_contention_start_ns_ = 0.0;
                    diag_gpu_contention_end_ns_ = 0.0;
                }
            }
        }
    }
    record_diag_overlap();
    const auto fg_idle_start = std::chrono::steady_clock::now();
    check_vk(api_.vkQueueWaitIdle(queue_), "vkQueueWaitIdle");
    const auto fg_idle_end = std::chrono::steady_clock::now();
    diag_fg_idle_ms_ = std::chrono::duration<double, std::milli>(
        fg_idle_end - fg_idle_start).count();
    if (diag_contention_enabled_) {
        const auto c_idle_start = std::chrono::steady_clock::now();
        check_vk(api_.vkQueueWaitIdle(diag_queue_), "vkQueueWaitIdle(diag)");
        const auto c_idle_end = std::chrono::steady_clock::now();
        diag_contention_idle_ms_ =
            std::chrono::duration<double, std::milli>(
                c_idle_end - c_idle_start).count();
    }
    diag_fences_ok_ = true;
    diag_drain_ok_ = true;
"""

_RELEASE_ANCHOR = """    write_final_output(args.output, in, out);
    collect_heaps();
"""

_RELEASE_REPLACEMENT = """    write_final_output(args.output, in, out);
    release_diag_resources();
    collect_heaps();
"""

_STATS_ANCHOR = """    out << "  }\\n";
    out << "}\\n";
    const std::string text = out.str();
"""

_STATS_REPLACEMENT = r"""    out << "  },\n";
    const double diag_fg_span_ms = elapsed_ms_;
    const double diag_gpu_span_ms = diag_gpu_timestamps_available_
        ? (diag_gpu_fg_end_ns_ - diag_gpu_fg_start_ns_) / 1e6 : 0.0;
    const double diag_work_bytes =
        static_cast<double>(kDiag23FixedOutputBytes);
    const double diag_work_words =
        static_cast<double>(kDiag23FixedOutputWords);
    out << "  \"diag23\": {\n";
    out << "    \"schema\": \"diag23-device-run-v1\",\n";
    out << "    \"fixed_workload\": {\"tier\": {\"width\": 512, "
           "\"height\": 512, \"strip_rows\": 85}, \"mode\": \"exact\", "
           "\"version\": \"18\", \"single_run\": true, \"output_bytes\": "
        << kDiag23FixedOutputBytes << ", \"output_words\": "
        << kDiag23FixedOutputWords << "},\n";
    out << "    \"queue\": {\"same_family\": "
        << (diag_same_family_two_queues_ ? "true" : "false")
        << ", \"family_index\": " << queue_family_
        << ", \"family_queue_count\": " << diag_family_queue_count_
        << ", \"foreground_queue_index\": 0, "
           "\"contention_queue_index\": 1},\n";
    out << "    \"contention\": {\"enabled\": "
        << (diag_contention_enabled_ ? "true" : "false")
        << ", \"kind\": \"single_fill\", \"bytes\": "
        << kDiag23ContentionBytes << ", \"added_work_bytes\": "
        << (diag_contention_enabled_ ? kDiag23ContentionBytes : 0ULL)
        << ", \"fill_value\": 0, \"independent_buffer\": true, "
           "\"single_submission\": true, \"submissions\": "
        << diag_contention_submission_count_ << ", \"commands\": "
        << (diag_contention_enabled_ ? 1u : 0u) << "},\n";
    out << "    \"timestamps\": {\n";
    out << "      \"host_clock\": \"steady_clock_relative_ns\",\n";
    out << "      \"host\": {\"fg_submit_start_ns\": "
        << diag_fg_submit_start_ns_ << ", \"fg_submit_end_ns\": "
        << diag_fg_submit_end_ns_ << ", \"fg_fence_end_ns\": "
        << diag_fg_fence_end_ns_ << ", \"contention_submit_start_ns\": "
        << diag_contention_submit_start_ns_
        << ", \"contention_submit_end_ns\": "
        << diag_contention_submit_end_ns_
        << ", \"contention_fence_end_ns\": "
        << diag_contention_fence_end_ns_ << "},\n";
    out << "      \"gpu_available\": "
        << (diag_gpu_timestamps_available_ ? "true" : "false")
        << ", \"gpu_timestamp_domain\": \"two device timestamp query pools "
           "on the same device; selected queue-family timestampValidBits "
           "wrap handled; relative origin\", "
           "\"gpu_timestamp_period_ns\": ";
    if (diag_timestamps_available_) {
        out << diag_timestamp_period_ns_;
    } else {
        out << "null";
    }
    out << ", \"gpu_timestamp_valid_bits\": ";
    if (diag_timestamps_available_) {
        out << diag_timestamp_valid_bits_;
    } else {
        out << "null";
    }
    out << ",\n      \"gpu\": {";
    if (diag_gpu_timestamps_available_) {
        out << "\"fg_start_ns\": " << diag_gpu_fg_start_ns_
            << ", \"fg_end_ns\": " << diag_gpu_fg_end_ns_;
    } else {
        out << "\"fg_start_ns\": null, \"fg_end_ns\": null";
    }
    if (diag_gpu_contention_available_) {
        out << ", \"contention_start_ns\": "
            << diag_gpu_contention_start_ns_
            << ", \"contention_end_ns\": "
            << diag_gpu_contention_end_ns_;
    } else {
        out << ", \"contention_start_ns\": null, "
               "\"contention_end_ns\": null";
    }
    out << "},\n      \"overlap\": {\"timestamp_source\": \""
        << diag_overlap_source_ << "\", \"command_window_overlap_ns\": ";
    if (diag_gpu_timestamps_available_ && diag_gpu_contention_available_ &&
        diag_contention_enabled_) {
        out << diag_overlap_ns_;
    } else {
        out << "null";
    }
    out << ", \"overlap_error_ns\": " << kDiag23OverlapErrorNs
        << ", \"command_window_overlap_exceeds_error\": "
        << (diag_overlap_actual_ ? "true" : "false")
        << ", \"execution_unit_parallelism\": null"
        << ", \"parallelism_proven\": false"
        << ", \"queued_only\": "
        << ((diag_contention_enabled_ && !diag_overlap_actual_)
                ? "true" : "false")
        << "}\n";
    out << "    },\n";
    out << "    \"metrics\": {\"foreground_work_bytes\": "
        << kDiag23FixedOutputBytes << ", \"foreground_work_words\": "
        << kDiag23FixedOutputWords
        << ", \"foreground_launch_to_complete_ms\": " << diag_fg_span_ms
        << ", \"gpu_time_ms\": ";
    if (diag_gpu_timestamps_available_) {
        out << diag_gpu_span_ms;
    } else {
        out << "null";
    }
    out << ", \"throughput\": {\"basis\": "
           "\"host_foreground_launch_to_complete\", \"bytes_per_ms\": ";
    if (diag_fg_span_ms > 0.0) {
        out << (diag_work_bytes / diag_fg_span_ms);
    } else {
        out << "null";
    }
    out << ", \"words_per_ms\": ";
    if (diag_fg_span_ms > 0.0) {
        out << (diag_work_words / diag_fg_span_ms);
    } else {
        out << "null";
    }
    out << ", \"gpu_bytes_per_ms\": ";
    if (diag_gpu_timestamps_available_ && diag_gpu_span_ms > 0.0) {
        out << (diag_work_bytes / diag_gpu_span_ms);
    } else {
        out << "null";
    }
    out << ", \"gpu_words_per_ms\": ";
    if (diag_gpu_timestamps_available_ && diag_gpu_span_ms > 0.0) {
        out << (diag_work_words / diag_gpu_span_ms);
    } else {
        out << "null";
    }
    out << "}, \"queue_latency_ns\": null, "
           "\"queue_latency_available\": false, "
           "\"queue_latency_note\": \"host and device timestamp domains are "
           "not synchronized\"},\n";
    out << "    \"fences\": {\"fg_wait_ms\": " << dir21_wait_ms_
        << ", \"contention_wait_ms\": " << diag_contention_wait_ms_
        << ", \"timeout_ns\": " << kFenceWaitNs << ", \"both_signaled\": "
        << (diag_fences_ok_ ? "true" : "false") << "},\n";
    out << "    \"drain\": {\"fg_idle_ms\": " << diag_fg_idle_ms_
        << ", \"contention_idle_ms\": " << diag_contention_idle_ms_
        << ", \"both_idle\": " << (diag_drain_ok_ ? "true" : "false")
        << "},\n";
    out << "    \"reclaim\": {\"contention_reclaimed\": "
        << (diag_contention_reclaimed_ ? "true" : "false")
        << ", \"reclaim_ms\": " << diag_reclaim_ms_
        << ", \"foreground_release\": \"existing destructor\"},\n";
    out << "    \"resource_caps\": {\"cap_bytes\": "
        << kDir18AllocationCapBytes << ", \"foreground_peak_bytes\": "
        << peak_bytes_ << ", \"contention_requested_bytes\": "
        << kDiag23ContentionBytes << ", \"contention_allocated_bytes\": "
        << diag_allocated_bytes_ << ", \"combined_peak_bytes\": "
        << diag_combined_peak_bytes_ << ", \"combined_within_cap\": "
        << ((diag_combined_peak_bytes_ <= kDir18AllocationCapBytes)
                ? "true" : "false")
        << ", \"max_memory_allocation_size\": "
        << max_memory_allocation_size_ << ", \"max_storage_buffer_range\": "
        << phys_props_.limits.maxStorageBufferRange << "},\n";
    out << "    \"prerequisite_policy\": {"
           "\"required_consecutive_same_type_points\": 3, "
           "\"same_type_required\": true, \"aligned_required\": true, "
           "\"enforced_by\": \"coordinator_block_runner\", "
           "\"measured_here\": false, \"proves_passed\": false},\n";
    out << "    \"sampling_policy\": {\"design_required\": \"ABBABAAB\", "
           "\"independent_on_off_required\": true, "
           "\"legacy_5ms_required\": true, "
           "\"legacy_25ms_required\": true, "
           "\"legacy_warning_parity_required\": true, "
           "\"pair_open_interval_5pct_required\": true, "
           "\"balanced_required\": true, "
           "\"enforced_by\": \"coordinator_block_runner\", "
           "\"measured_here\": false, \"proves_passed\": false},\n";
    out << "    \"expected_handshake\": [\"DIR10_READY\", \"G\", "
           "\"DIR10_DRAINED\", \"X\"],\n";
    out << "    \"handshake_verification_in_stats\": false,\n";
    out << "    \"output_verification_in_stats\": false,\n";
    out << "    \"verification_owner\": \"coordinator separate in-place "
           "proof\",\n";
    out << "    \"validation_policy\": {"
           "\"fixed_512_exact_required\": true, "
           "\"original_caps_preserved_required\": true, "
           "\"original_stats_fields_preserved_required\": true, "
           "\"iir21_breakdown_preserved_required\": true, "
           "\"enforced_by\": \"existing iir18/iir21 validators\", "
           "\"measured_here\": false, \"proves_passed\": false}\n";
    out << "  }\n";
    out << "}\n";
    const std::string text = out.str();
"""

_TRANSFORMS = (
    ("functions", _FUNCS_ANCHOR, _FUNCS_REPLACEMENT),
    ("constants", _CONSTANTS_ANCHOR, _CONSTANTS_REPLACEMENT),
    ("args", _ARGS_ANCHOR, _ARGS_REPLACEMENT),
    ("parse", _PARSE_ANCHOR, _PARSE_REPLACEMENT),
    ("members", _MEMBERS_ANCHOR, _MEMBERS_REPLACEMENT),
    ("decl", _DECL_ANCHOR, _DECL_REPLACEMENT),
    ("destructor_wait", _DESTRUCTOR_WAIT_ANCHOR,
     _DESTRUCTOR_WAIT_REPLACEMENT),
    ("destructor_free", _DESTRUCTOR_FREE_ANCHOR,
     _DESTRUCTOR_FREE_REPLACEMENT),
    ("selected", _SELECTED_ANCHOR, _SELECTED_REPLACEMENT),
    ("family", _FAMILY_ANCHOR, _FAMILY_REPLACEMENT),
    ("queue_family", _QUEUE_FAMILY_ANCHOR, _QUEUE_FAMILY_REPLACEMENT),
    ("queue_create", _QUEUE_CREATE_ANCHOR, _QUEUE_CREATE_REPLACEMENT),
    ("get_queue", _GET_QUEUE_ANCHOR, _GET_QUEUE_REPLACEMENT),
    ("command_res", _COMMAND_RES_ANCHOR, _COMMAND_RES_REPLACEMENT),
    ("diag_methods", _MAP_ANCHOR, _DIAG_METHODS + _MAP_ANCHOR),
    ("exec_check", _EXEC_CHECK_ANCHOR, _EXEC_CHECK_REPLACEMENT),
    ("create_diag", _CREATE_DIAG_ANCHOR, _CREATE_DIAG_REPLACEMENT),
    ("begin_cmd", _BEGIN_CMD_ANCHOR, _BEGIN_CMD_REPLACEMENT),
    ("end_cmd", _END_CMD_ANCHOR, _END_CMD_REPLACEMENT),
    ("submit", _SUBMIT_ANCHOR, _SUBMIT_REPLACEMENT),
    ("wait", _WAIT_ANCHOR, _WAIT_REPLACEMENT),
    ("release", _RELEASE_ANCHOR, _RELEASE_REPLACEMENT),
    ("stats", _STATS_ANCHOR, _STATS_REPLACEMENT),
)

_REQUIRED_TOKENS = (
    "kDir18AllocationCapBytes",
    "kDir18MaxDim",
    "kDir18MaxPixels",
    "kMaxInputFileBytes",
    "DIR10_READY",
    "DIR10_DRAINED",
    "write_final_output",
    "write_new_binary_file",
    "--stats must not be empty",
    "refusing to overwrite",
    "dir21_breakdown",
    "dir21_wait_ms_",
    "single_submission",
    "vkQueueSubmit",
    "vkWaitForFences",
    "vkQueueWaitIdle",
    "vkCmdFillBuffer",
    "vkCreateQueryPool",
    "vkDestroyQueryPool",
    "vkCmdResetQueryPool",
    "vkCmdWriteTimestamp",
    "vkGetQueryPoolResults",
    "kDiag23ContentionBytes",
    "kDiag23OverlapErrorNs",
    "diag23-device-run-v1",
    "fixed 512x512 exact mode",
    "same queue family second queue",
    "diag_contention_fill_1mib",
    "release_diag_resources",
    "record_diag_overlap",
    "combined allocations exceed 256 MiB cap",
    "expected_handshake",
    "handshake_verification_in_stats",
    "output_verification_in_stats",
    "verification_owner",
    "command_window_overlap_ns",
    "command_window_overlap_exceeds_error",
    "execution_unit_parallelism",
    "parallelism_proven",
    "selected_timestamp_valid_bits",
    "diag_timestamp_valid_bits_",
    "diag23_rel_ticks",
    "diag23_floor_ns",
    "diag23_half_range_ok",
    "diag_gpu_contention_available_",
    "gpu_timestamp_valid_bits",
    "steady_clock_relative_ns",
    "diag_host_origin_ns_",
    "prerequisite_policy",
    "required_consecutive_same_type_points",
    "sampling_policy",
    "ABBABAAB",
    "legacy_5ms_required",
    "legacy_25ms_required",
    "legacy_warning_parity_required",
    "pair_open_interval_5pct_required",
    "validation_policy",
    "proves_passed",
    "measured_here",
    "bool diag_contention = false;",
    "--diag-contention",
    "--diag-no-contention",
)


def generate_iir18_source() -> dict:
    """Return isolated generated source text; never writes or compiles."""
    original = iir21.HOST_PATHS["18"].read_text(encoding="utf-8")
    text = iir21.instrument("18", original)
    for label, anchor, replacement in _TRANSFORMS:
        text = _apply(text, anchor, replacement, label)
    validation = validate_generated_source(text)
    return {
        "schema": SCHEMA,
        "source_name": SOURCE_NAME,
        "base_source": "scripts/inference-study/isnet/vram/iir18/"
                       "iir18_vulkan.cpp",
        "instrumentation": (
            "iir21.instrument('18', source) plus fixed DIR-23 strict-anchor "
            "transforms"),
        "source": text,
        "shaders": [
            "iir18_horizontal_tile.spv",
            "iir18_vertical_tile.spv",
        ],
        "fixed_workload": {
            "tier": {"width": FIXED_WIDTH, "height": FIXED_HEIGHT,
                     "strip_rows": FIXED_STRIP_ROWS},
            "mode": "exact",
            "version": "18",
            "single_run": True,
            "output_bytes": FIXED_OUTPUT_BYTES,
            "output_words": FIXED_OUTPUT_WORDS,
        },
        "contention": {
            "scope": "same_process",
            "queue_family": "same_family_second_queue",
            "queue_index": 1,
            "kind": "single_fill",
            "bytes": CONTENTION_BYTES,
            "fill_value": 0,
            "independent_buffer": True,
            "single_submission": True,
            "default_enabled": False,
            "enable_flag": "--diag-contention",
            "disable_flag": "--diag-no-contention",
        },
        "timestamps": {
            "host_clock": "steady_clock_relative_ns",
            "timestamp_valid_bits_source": (
                "selected VkQueueFamilyProperties.timestampValidBits"),
            "timestamp_wrap_handled": True,
            "half_range_protection": (
                "strict_less_than_half_valid_bit_range; ambiguous "
                "timestamps unavailable, never conclude overlap"),
            "gpu_domain": (
                "two device timestamp query pools on the same device; "
                "relative origin"),
            "gpu_nullable": True,
            "foreground_gpu_readback_all_arms": True,
            "queue_latency_nullable": True,
            "overlap_error_ns": OVERLAP_ERROR_NS,
            "overlap_scope": (
                "command_window_top_bottom_timestamp_intersection"),
            "command_window_overlap_requires_exceeding_error": True,
            "execution_unit_parallelism_proven": False,
        },
        "prerequisite_policy": {
            "required_consecutive_same_type_points": 3,
            "same_type_required": True,
            "aligned_required": True,
            "enforced_by": "coordinator_block_runner",
            "measured_here": False,
            "proves_passed": False,
        },
        "sampling_policy": {
            "design_required": "ABBABAAB",
            "independent_on_off_required": True,
            "legacy_5ms_required": True,
            "legacy_25ms_required": True,
            "legacy_warning_parity_required": True,
            "pair_open_interval_5pct_required": True,
            "balanced_required": True,
            "enforced_by": "coordinator_block_runner",
            "measured_here": False,
            "proves_passed": False,
        },
        "validation_policy": {
            "fixed_512_exact_required": True,
            "original_caps_preserved_required": True,
            "original_stats_fields_preserved_required": True,
            "iir21_breakdown_preserved_required": True,
            "enforced_by": "existing iir18/iir21 validators",
            "measured_here": False,
            "proves_passed": False,
        },
        "stats_verification": {
            "handshake": "coordinator_after_drained_and_x",
            "output": "coordinator_after_exit",
            "claimed_in_stats": False,
        },
        "caps": {
            "allocation_cap_bytes": CAP_BYTES,
            "max_dim": FIXED_WIDTH,
            "max_pixels": FIXED_WIDTH * FIXED_HEIGHT,
            "max_input_bytes": 128 * 1024 * 1024,
            "fence_timeout_ns": FENCE_TIMEOUT_NS,
        },
        "handshake": list(HANDSHAKE),
        "preserved_validation": [
            "iir18.validate_measured_stats",
            "iir21.validate_breakdown('18', stats)",
        ],
        "coordinator_compiles": True,
        "worker_device_authorized": False,
        "static_synthetic_only": True,
        "measured": False,
        "validation": validation,
    }


def _bracket_balance(text):
    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    in_string = None
    escape = False
    line_comment = False
    block_comment = False
    i = 0
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if line_comment:
            if ch == "\n":
                line_comment = False
        elif block_comment:
            if ch == "*" and nxt == "/":
                block_comment = False
                i += 1
        elif in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_string:
                in_string = None
        elif ch == "/" and nxt == "/":
            line_comment = True
            i += 1
        elif ch == "/" and nxt == "*":
            block_comment = True
            i += 1
        elif ch in ('"', "'"):
            in_string = ch
        elif ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            if not stack or stack.pop() != pairs[ch]:
                return False
        i += 1
    return not stack and in_string is None


def validate_generated_source(text) -> dict:
    """Check required protections, diagnostic anchors and bracket balance."""
    if type(text) is not str or not text:
        raise ValueError("generated source must be non-empty text")
    missing = [token for token in _REQUIRED_TOKENS if token not in text]
    if missing:
        raise ValueError(
            "generated source missing tokens: " + ", ".join(missing))
    if not _bracket_balance(text):
        raise ValueError("generated source bracket imbalance")
    checks = {
        "original_caps_tokens": all(token in text for token in (
            "kDir18AllocationCapBytes", "kDir18MaxDim", "kDir18MaxPixels",
            "kMaxInputFileBytes", "refusing to overwrite")),
        "original_handshake_tokens": all(token in text for token in (
            "DIR10_READY", "DIR10_DRAINED")),
        "original_output_tokens": all(token in text for token in (
            "write_final_output", "write_new_binary_file")),
        "iir21_breakdown_tokens": all(token in text for token in (
            "dir21_breakdown", "dir21_wait_ms_")),
        "second_queue_same_family": (
            "qci.queueCount = 2u;" in text
            and "queueCount >= 2u" in text
            and "selected_queue_count < 2u" in text
            and "same queue family second queue" in text),
        "timestamp_valid_bits_from_family": (
            "phys_props_.limits.timestampValidBits" not in text
            and "qprops[q].timestampValidBits" in text
            and "selected_timestamp_valid_bits" in text
            and "diag_timestamp_valid_bits_" in text
            and "diag23_rel_ticks" in text),
        "contention_default_off": (
            "bool diag_contention = false;" in text
            and 'flag == "--diag-contention"' in text
            and 'flag == "--diag-no-contention"' in text),
        "foreground_gpu_all_arms": (
            "uint64_t fg_ticks[2]" in text
            and "diag_gpu_contention_available_" in text
            and "if (diag_timestamps_available_ && diag_contention_enabled_)"
            not in text
            and "fg_res == VK_SUCCESS" in text),
        "relative_host_clock": (
            "steady_clock_relative_ns" in text
            and "diag_host_origin_ns_" in text
            and "diag23_now_ns() - diag_host_origin_ns_" in text
            and "static_cast<double>(\n        diag_fg_fence_end_ns_ - "
                "diag_fg_submit_start_ns_) / 1e6" in text),
        "overlap_single_shift": (
            "shift + static_cast<uint64_t>" not in text
            and "c_start_rel - min_rel" in text
            and "c_end_rel - min_rel" in text
            and "min_rel = std::min<int64_t>" in text),
        "gpu_floor_ns": (
            "diag23_floor_ns(fg_start_ns)" in text
            and "diag23_floor_ns(fg_end_ns)" in text
            and "diag23_floor_ns(c_start_ns)" in text
            and "diag23_floor_ns(c_end_ns)" in text
            and "diag_overlap_ns_ > kDiag23OverlapErrorNs" in text),
        "half_range_protection": (
            "diag23_half_range_ok(fg_span_ticks" in text
            and text.count("diag23_half_range_ok(") >= 4
            and "c_end_rel - c_start_rel" in text),
        "three_point_and_sampling_policy": (
            r'\"prerequisite_policy\"' in text
            and r'\"required_consecutive_same_type_points\": 3' in text
            and r'\"same_type_required\": true' in text
            and r'\"aligned_required\": true' in text
            and r'\"sampling_policy\"' in text
            and r'\"design_required\": \"ABBABAAB\"' in text
            and r'\"independent_on_off_required\": true' in text
            and r'\"legacy_5ms_required\": true' in text
            and r'\"legacy_25ms_required\": true' in text
            and r'\"legacy_warning_parity_required\": true' in text
            and r'\"pair_open_interval_5pct_required\": true' in text
            and r'\"balanced_required\": true' in text
            and r'\"validation_policy\"' in text
            and r'\"proves_passed\": false' in text
            and r'\"measured_here\": false' in text),
        "output_precision": (
            "out.precision(std::numeric_limits<double>::max_digits10);"
            in text),
        "fixed_contention_fill": (
            "kDiag23ContentionBytes = 1024ULL * 1024ULL;" in text
            and "vkCmdFillBuffer(" in text
            and "diag_contention_fill_1mib" in text),
        "same_domain_timestamps": (
            "diag23_now_ns()" in text
            and "VK_QUERY_TYPE_TIMESTAMP" in text
            and "diag_gpu_timestamps_available_" in text),
        "overlap_error": (
            "kDiag23OverlapErrorNs = 100000ULL;" in text
            and "diag_overlap_ns_ > kDiag23OverlapErrorNs" in text),
        "nullable_gpu_and_latency": (
            r'\"gpu_time_ms\": ' in text
            and r'\"queue_latency_ns\": null' in text
            and r'\"execution_unit_parallelism\": null' in text
            and r'\"parallelism_proven\": false' in text),
        "command_window_only": (
            r'\"command_window_overlap_ns\": ' in text
            and r'\"command_window_overlap_exceeds_error\": ' in text
            and r'\"execution_unit_parallelism\": null' in text
            and r'\"parallelism_proven\": false' in text),
        "stats_no_handshake_output_claim": (
            r'\"handshake_verification_in_stats\": false' in text
            and r'\"output_verification_in_stats\": false' in text
            and "original_handshake_preserved" not in text
            and "original_output_preserved" not in text),
        "fences_drain_reclaim_caps": all(token in text for token in (
            "both_signaled", "both_idle", "contention_reclaimed",
            "combined_within_cap", "release_diag_resources")),
        "fixed_512_exact": "fixed 512x512 exact mode" in text,
        "bracket_balance": True,
    }
    if not all(checks.values()):
        failed = [key for key, value in checks.items() if not value]
        raise ValueError(
            "generated source validation failed: " + ", ".join(failed))
    return {
        "schema": "diag23-device-source-validation-v1",
        "ok": True,
        "checks": checks,
        "required_token_count": len(_REQUIRED_TOKENS),
        "static_synthetic_only": True,
        "compiled": False,
        "measured": False,
    }


def device_source_interface() -> dict:
    return {
        "schema": "diag23-device-source-interface-v1",
        "module": "diag23.device_diag",
        "api": [
            "generate_iir18_source()",
            "validate_generated_source(text)",
            "device_source_interface()",
        ],
        "source_name": SOURCE_NAME,
        "base_source": "scripts/inference-study/isnet/vram/iir18/"
                       "iir18_vulkan.cpp",
        "fixed_workload": {
            "tier": {"width": FIXED_WIDTH, "height": FIXED_HEIGHT,
                     "strip_rows": FIXED_STRIP_ROWS},
            "mode": "exact",
            "version": "18",
            "single_run": True,
            "output_bytes": FIXED_OUTPUT_BYTES,
            "output_words": FIXED_OUTPUT_WORDS,
        },
        "contention": {
            "scope": "same_process",
            "queue_family": "same_family_second_queue",
            "queue_index": 1,
            "kind": "single_fill",
            "bytes": CONTENTION_BYTES,
            "fill_value": 0,
            "independent_buffer": True,
            "single_submission": True,
            "default_enabled": False,
            "enable_flag": "--diag-contention",
            "disable_flag": "--diag-no-contention",
        },
        "timestamp_valid_bits_source": (
            "selected VkQueueFamilyProperties.timestampValidBits"),
        "timestamp_wrap_handled": True,
        "half_range_protection": (
            "strict_less_than_half_valid_bit_range; ambiguous timestamps "
            "unavailable, never conclude overlap"),
        "overlap_normalization": "single_shift_from_signed_valid_bit_ticks",
        "host_span_reconciliation": (
            "same integer timestamp pair, strict output-precision check"),
        "foreground_gpu_readback_all_arms": True,
        "prerequisite_policy": {
            "required_consecutive_same_type_points": 3,
            "same_type_required": True,
            "aligned_required": True,
            "enforced_by": "coordinator_block_runner",
            "measured_here": False,
            "proves_passed": False,
        },
        "sampling_policy": {
            "design_required": "ABBABAAB",
            "independent_on_off_required": True,
            "legacy_5ms_required": True,
            "legacy_25ms_required": True,
            "legacy_warning_parity_required": True,
            "pair_open_interval_5pct_required": True,
            "balanced_required": True,
            "enforced_by": "coordinator_block_runner",
            "measured_here": False,
            "proves_passed": False,
        },
        "validation_policy": {
            "fixed_512_exact_required": True,
            "original_caps_preserved_required": True,
            "original_stats_fields_preserved_required": True,
            "iir21_breakdown_preserved_required": True,
            "enforced_by": "existing iir18/iir21 validators",
            "measured_here": False,
            "proves_passed": False,
        },
        "overlap_error_ns": OVERLAP_ERROR_NS,
        "overlap_scope": (
            "command_window_top_bottom_timestamp_intersection"),
        "execution_unit_parallelism_proven": False,
        "nullable_fields": ["gpu_time_ms", "gpu_bytes_per_ms",
                            "gpu_words_per_ms", "queue_latency_ns",
                            "command_window_overlap_ns",
                            "contention_gpu_timestamps"],
        "stats_verification": {
            "handshake": "coordinator_after_drained_and_x",
            "output": "coordinator_after_exit",
            "claimed_in_stats": False,
        },
        "caps": {
            "allocation_cap_bytes": CAP_BYTES,
            "fence_timeout_ns": FENCE_TIMEOUT_NS,
            "max_input_bytes": 128 * 1024 * 1024,
        },
        "handshake": list(HANDSHAKE),
        "preserved_validation": [
            "iir18.validate_measured_stats",
            "iir21.validate_breakdown('18', stats)",
        ],
        "coordinator_compiles": True,
        "worker_device_authorized": False,
        "static_synthetic_only": True,
        "measured": False,
    }


def main():
    import json
    payload = generate_iir18_source()
    payload = {
        key: value for key, value in payload.items() if key != "source"}
    print(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
