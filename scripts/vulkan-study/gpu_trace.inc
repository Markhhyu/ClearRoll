// gpu_trace.inc -- research-only GPU timestamp and submit diagnostics.
//
// Included by scripts/vulkan-study/gpu_overlay.py in the
// CLEARROLL_RESEARCH_ARM=C + CLEARROLL_GPU_TRACE=1 overlay of
// engine/src/gpu/vulkan_gpu.cpp.  Nothing in this file runs unless both
// conditions are active; when inactive no query pool is created and no
// timestamp command is recorded.
//
// Everything here is introspection only:
//   * no queue submit, wait, barrier, queue idle, flush or staging change,
//   * no shader, precision, batch or adaptive-budget change,
//   * no file or log output while GPU work is timed; the only writer is
//     emit_snapshot(), called from device_heap_capacity_bytes() when a host
//     memory_report asks for a CRGPU snapshot.
//
// Raw values on the CRGPU wire are integer device timestamp ticks (or integer
// nanoseconds for CPU timings).  gpu_trace.py converts ticks to nanoseconds
// using the reported timestampPeriod and does not mix host and device clocks
// unless calibration succeeded.
#ifndef CLEARROLL_GPU_TRACE_INC
#define CLEARROLL_GPU_TRACE_INC

namespace spk::gpu::research {

using TraceClock = std::chrono::steady_clock;

inline uint64_t trace_elapsed_ns(TraceClock::time_point start, TraceClock::time_point end) {
    if (end <= start) return 0;
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count());
}

inline std::string trace_safe_name(const char* name) {
    std::string out;
    if (!name) return std::string("unknown");
    for (const char* p = name; *p && out.size() < 64; ++p) {
        const unsigned char c = static_cast<unsigned char>(*p);
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
            (c >= '0' && c <= '9') || c == '_')
            out.push_back(char(c));
        else
            out.push_back('_');
    }
    if (out.empty()) out = "unknown";
    return out;
}

inline double trace_finite(double value) {
    return std::isfinite(value) ? value : 0.0;
}

struct XferCounters {
    uint64_t upload_ops = 0, upload_bytes = 0;
    uint64_t readback_ops = 0, readback_bytes = 0;
    uint64_t fill_ops = 0, fill_bytes = 0;
    uint64_t copy_ops = 0, copy_bytes = 0;

    uint64_t total_ops() const {
        return upload_ops + readback_ops + fill_ops + copy_ops;
    }
    uint64_t total_bytes() const {
        return upload_bytes + readback_bytes + fill_bytes + copy_bytes;
    }
    unsigned kinds() const {
        return (upload_ops ? 1u : 0u) + (readback_ops ? 1u : 0u) +
               (fill_ops ? 1u : 0u) + (copy_ops ? 1u : 0u);
    }
    void add(const char* kind, uint64_t bytes) {
        if (!kind) return;
        if (std::strcmp(kind, "upload") == 0) { ++upload_ops; upload_bytes += bytes; }
        else if (std::strcmp(kind, "readback") == 0) { ++readback_ops; readback_bytes += bytes; }
        else if (std::strcmp(kind, "fill") == 0) { ++fill_ops; fill_bytes += bytes; }
        else if (std::strcmp(kind, "copy") == 0) { ++copy_ops; copy_bytes += bytes; }
    }
};

struct PendingKernel {
    std::string name;
    uint64_t threads = 0;
    uint64_t groups = 0;
    bool has_ts = false;
    uint32_t q_start = 0;
    uint32_t q_end = 0;
};

struct KernelRecord {
    uint64_t bid = 0;
    std::string name;
    uint64_t threads = 0;
    uint64_t groups = 0;
    bool has_ts = false;
    uint64_t start_tick = 0;
    uint64_t end_tick = 0;
    uint32_t q_start = 0;
    uint32_t q_end = 0;
};

struct SubmitRecord {
    uint64_t bid = 0;
    std::string kind = "batch";
    std::string queue = "compute";
    uint64_t dispatches = 0;
    uint64_t threads = 0;
    bool mixed = false;
    XferCounters xfer;
    uint64_t submit_ns = 0;
    uint64_t wait_ns = 0;
    uint64_t start_ns = 0;
    uint64_t end_ns = 0;
    bool has_ts = false;
    uint64_t start_tick = 0;
    uint64_t end_tick = 0;
    uint32_t queries = 0;
};

struct TransferPending {
    bool pending = false;
    bool submitted = false;
    bool has_ts = false;
    uint32_t q_start = 0;
    uint32_t q_end = 0;
    std::string kind;
    uint64_t bytes = 0;
    uint64_t bid = 0;
    uint64_t submit_ns = 0;
    uint64_t start_ns = 0;
};

class GpuTrace {
public:
    static constexpr uint32_t kBatchQueryCapacity = 512;
    static constexpr uint32_t kTransferQueryCapacity = 4;  // two transfer slots * 2

    GpuTrace() = default;

    void configure(bool active) {
        active_ = active;
        origin_ = TraceClock::now();
        if (!active_) return;
        cap_status_ = "ok";
        cap_reason_.clear();
        transfer_reason_.clear();
        cal_status_ = "unavailable";
        cal_reason_ = "extension_unavailable";
    }

    bool active() const { return active_; }

    uint64_t now_ns() const { return trace_elapsed_ns(origin_, TraceClock::now()); }

    void initialize(VkInstance instance, VkPhysicalDevice physical, VkDevice device,
                    const VkPhysicalDeviceProperties& properties,
                    uint32_t queue_family, uint32_t transfer_family,
                    uint32_t calibration_api, bool host_query_reset) {
        if (!active_) return;
        device_ = device;
        queue_family_ = queue_family;
        transfer_family_ = transfer_family;
        period_ns_ = double(properties.limits.timestampPeriod);
        calibration_api_ = calibration_api;
        host_query_reset_ = host_query_reset;
        cap_status_ = "ok";
        cap_reason_.clear();
        compute_supported_ = false;
        transfer_supported_ = false;
        transfer_host_reset_ = false;
        transfer_reason_.clear();
        valid_bits_ = 0;
        transfer_valid_bits_ = 0;
        transfer_flags_ = 0;

        uint32_t family_count = 0;
        if (vkGetPhysicalDeviceQueueFamilyProperties == nullptr) {
            cap_status_ = "unsupported";
            cap_reason_ = "queue_family_query_missing";
            transfer_reason_ = "queue_family_query_missing";
        } else {
            vkGetPhysicalDeviceQueueFamilyProperties(physical, &family_count, nullptr);
            std::vector<VkQueueFamilyProperties> families(family_count);
            if (family_count)
                vkGetPhysicalDeviceQueueFamilyProperties(physical, &family_count, families.data());
            if (queue_family >= family_count) {
                cap_status_ = "rejected";
                cap_reason_ = "queue_family_invalid";
                transfer_reason_ = "queue_family_invalid";
            } else {
                valid_bits_ = families[queue_family].timestampValidBits;
                if (transfer_family < family_count) {
                    transfer_valid_bits_ = families[transfer_family].timestampValidBits;
                    transfer_flags_ = families[transfer_family].queueFlags;
                } else {
                    transfer_reason_ = "queue_family_invalid";
                }
            }
        }

        if (cap_status_ == "ok") {
            if (!std::isfinite(period_ns_) || period_ns_ <= 0.0) {
                cap_status_ = "rejected";
                cap_reason_ = "invalid_timestamp_period";
            } else if ((valid_bits_ != 0 && (valid_bits_ < 36 || valid_bits_ > 64)) ||
                       (transfer_valid_bits_ != 0 &&
                        (transfer_valid_bits_ < 36 || transfer_valid_bits_ > 64))) {
                cap_status_ = "rejected";
                cap_reason_ = "invalid_timestamp_bits";
            } else if (valid_bits_ == 0) {
                cap_status_ = "unsupported";
                cap_reason_ = "queue_timestamp_bits_zero";
                transfer_reason_ = "queue_timestamp_bits_zero";
            } else if (vkCmdWriteTimestamp == nullptr || vkCreateQueryPool == nullptr ||
                       vkGetQueryPoolResults == nullptr || vkDestroyQueryPool == nullptr ||
                       vkCmdResetQueryPool == nullptr) {
                cap_status_ = "unsupported";
                cap_reason_ = "timestamp_entry_missing";
                transfer_reason_ = "timestamp_entry_missing";
            } else {
                VkQueryPoolCreateInfo info{};
                info.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO;
                info.queryType = VK_QUERY_TYPE_TIMESTAMP;
                info.queryCount = kBatchQueryCapacity;
                VkResult result = vkCreateQueryPool(device_, &info, nullptr, &batch_pool_);
                if (result != VK_SUCCESS) {
                    batch_pool_ = VK_NULL_HANDLE;
                    cap_status_ = "failed";
                    cap_reason_ = "query_pool_create_failed";
                    transfer_reason_ = "query_pool_create_failed";
                } else {
                    compute_supported_ = true;
                    const bool transfer_compute_family =
                        (transfer_flags_ & (VK_QUEUE_COMPUTE_BIT | VK_QUEUE_GRAPHICS_BIT)) != 0;
                    const bool transfer_reset_ok =
                        transfer_compute_family || (host_query_reset_ && vkResetQueryPool != nullptr);
                    if (transfer_family >= family_count) {
                        transfer_supported_ = false;
                        transfer_reason_ = "queue_family_invalid";
                    } else if (transfer_valid_bits_ == 0) {
                        transfer_supported_ = false;
                        transfer_reason_ = "queue_timestamp_bits_zero";
                    } else if (!transfer_reset_ok) {
                        transfer_supported_ = false;
                        transfer_reason_ = "transfer_queue_command_reset_unsupported";
                    } else {
                        VkQueryPoolCreateInfo tinfo{};
                        tinfo.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO;
                        tinfo.queryType = VK_QUERY_TYPE_TIMESTAMP;
                        tinfo.queryCount = kTransferQueryCapacity;
                        VkResult tresult = vkCreateQueryPool(device_, &tinfo, nullptr, &transfer_pool_);
                        if (tresult != VK_SUCCESS) {
                            transfer_pool_ = VK_NULL_HANDLE;
                            cap_status_ = "failed";
                            cap_reason_ = "query_pool_create_failed";
                            transfer_supported_ = false;
                            transfer_reason_ = "query_pool_create_failed";
                        } else {
                            transfer_supported_ = true;
                            transfer_host_reset_ = !transfer_compute_family;
                            transfer_reason_.clear();
                        }
                    }
                }
            }
        }

        calibrate(instance, physical, device);
    }

    void shutdown(VkDevice device) {
        if (device && vkDestroyQueryPool) {
            if (batch_pool_ != VK_NULL_HANDLE) vkDestroyQueryPool(device, batch_pool_, nullptr);
            if (transfer_pool_ != VK_NULL_HANDLE) vkDestroyQueryPool(device, transfer_pool_, nullptr);
        }
        batch_pool_ = VK_NULL_HANDLE;
        transfer_pool_ = VK_NULL_HANDLE;
    }

    // ---- compute/sync batch recording -------------------------------------

    void batch_begin(VkCommandBuffer command) {
        if (!active_) return;
        batch_open_ = true;
        batch_ts_ = false;
        batch_qnext_ = 2;
        batch_query_count_ = 0;
        batch_kernels_.clear();
        batch_xfer_ = XferCounters{};
        batch_label_ = "batch";
        pending_started_ = false;
        pending_has_ts_ = false;
        pending_q_ = 0;
        if (compute_supported_ && batch_pool_ != VK_NULL_HANDLE) {
            vkCmdResetQueryPool(command, batch_pool_, 0, kBatchQueryCapacity);
            vkCmdWriteTimestamp(command, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, batch_pool_, 0);
            batch_ts_ = true;
            total_queries_.fetch_add(1, std::memory_order_relaxed);
        }
    }

    void dispatch_begin(VkCommandBuffer command) {
        if (!active_ || !batch_open_) return;
        pending_started_ = true;
        pending_has_ts_ = false;
        pending_q_ = 0;
        if (batch_ts_) {
            if (batch_qnext_ + 2 <= kBatchQueryCapacity) {
                vkCmdWriteTimestamp(command, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                                    batch_pool_, batch_qnext_);
                pending_has_ts_ = true;
                pending_q_ = batch_qnext_;
                total_queries_.fetch_add(1, std::memory_order_relaxed);
            } else {
                set_error("query_capacity_exceeded");
            }
        }
    }

    void dispatch_end(VkCommandBuffer command, const char* kernel,
                      uint64_t threads, uint64_t groups) {
        if (!active_ || !batch_open_) return;
        PendingKernel pending;
        pending.name = trace_safe_name(kernel);
        pending.threads = threads;
        pending.groups = groups;
        if (pending_started_ && pending_has_ts_) {
            vkCmdWriteTimestamp(command, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                                batch_pool_, pending_q_ + 1);
            total_queries_.fetch_add(1, std::memory_order_relaxed);
            pending.has_ts = true;
            pending.q_start = pending_q_;
            pending.q_end = pending_q_ + 1;
            batch_qnext_ += 2;
        }
        batch_kernels_.push_back(std::move(pending));
        total_dispatches_.fetch_add(1, std::memory_order_relaxed);
        pending_started_ = false;
        pending_has_ts_ = false;
    }

    void set_batch_label(const char* operation) {
        if (!active_ || !operation) return;
        if (std::strcmp(operation, "Vulkan zero fill") == 0) batch_label_ = "fill";
        else if (std::strcmp(operation, "Vulkan device copy") == 0) batch_label_ = "copy";
        else if (std::strcmp(operation, "Vulkan host readback") == 0) batch_label_ = "readback";
        else if (std::strcmp(operation, "Vulkan upload") == 0) batch_label_ = "upload";
        else if (std::strcmp(operation, "Vulkan LUT upload") == 0) batch_label_ = "upload";
        else batch_label_ = "batch";
    }

    void note_transfer(const char* kind, uint64_t bytes) {
        if (!active_ || !batch_open_) return;
        batch_xfer_.add(kind, bytes);
    }

    void batch_end_command(VkCommandBuffer command) {
        if (!active_ || !batch_open_) return;
        if (batch_ts_ && batch_pool_ != VK_NULL_HANDLE) {
            vkCmdWriteTimestamp(command, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, batch_pool_, 1);
            total_queries_.fetch_add(1, std::memory_order_relaxed);
            batch_query_count_ = batch_qnext_;
        } else {
            batch_query_count_ = 0;
        }
    }

    void batch_abandon() {
        if (!active_) return;
        if (batch_open_ && !batch_kernels_.empty()) set_error("batch_abandoned");
        clear_batch();
    }

    void batch_capture(bool submitted, uint64_t submit_ns, uint64_t wait_ns,
                       uint64_t start_ns, uint64_t end_ns) {
        if (!active_ || !batch_open_) return;
        if (!submitted) {
            set_error("submit_failed");
            clear_batch();
            return;
        }
        deferred_ = true;
        deferred_submit_ns_ = submit_ns;
        deferred_wait_ns_ = wait_ns;
        deferred_start_ns_ = start_ns;
        deferred_end_ns_ = end_ns;
    }

    void batch_publish() {
        if (!active_ || !deferred_) return;
        deferred_ = false;
        if (!batch_open_) return;
        SubmitRecord event;
        event.bid = next_bid_++;
        event.queue = "compute";
        event.dispatches = uint64_t(batch_kernels_.size());
        for (const auto& kernel : batch_kernels_) event.threads += kernel.threads;
        event.xfer = batch_xfer_;
        const bool has_xfer = event.xfer.total_ops() > 0;
        event.mixed = (event.dispatches > 0 && has_xfer) ||
                      (event.xfer.kinds() > 1) ||
                      (event.dispatches > 0 && batch_xfer_.kinds() > 0);
        if (event.dispatches > 0) {
            event.kind = "compute";
        } else if (batch_label_ != "batch" && batch_label_ != "compute") {
            event.kind = batch_label_;
        } else if (event.xfer.upload_ops && event.xfer.kinds() == 1) {
            event.kind = "upload";
        } else if (event.xfer.readback_ops && event.xfer.kinds() == 1) {
            event.kind = "readback";
        } else if (event.xfer.fill_ops && event.xfer.kinds() == 1) {
            event.kind = "fill";
        } else if (event.xfer.copy_ops && event.xfer.kinds() == 1) {
            event.kind = "copy";
        } else {
            event.kind = "batch";
        }
        event.submit_ns = deferred_submit_ns_;
        event.wait_ns = deferred_wait_ns_;
        event.start_ns = deferred_start_ns_;
        event.end_ns = deferred_end_ns_;

        std::vector<KernelRecord> kernels;
        kernels.reserve(batch_kernels_.size());
        bool ts_ok = false;
        std::vector<uint64_t> results;
        if (batch_ts_ && batch_pool_ != VK_NULL_HANDLE && batch_query_count_ >= 2) {
            ts_ok = read_queries(batch_pool_, kBatchQueryCapacity, 0,
                                 batch_query_count_, results);
        }
        const uint64_t mask = timestamp_mask();
        if (ts_ok) {
            event.has_ts = true;
            event.start_tick = results[0] & mask;
            event.end_tick = results[1] & mask;
            event.queries = uint32_t(results.size());
        } else if (batch_ts_) {
            event.queries = 0;
        }
        for (auto& kernel : batch_kernels_) {
            KernelRecord record;
            record.bid = event.bid;
            record.name = std::move(kernel.name);
            record.threads = kernel.threads;
            record.groups = kernel.groups;
            if (kernel.has_ts && ts_ok && kernel.q_end < results.size()) {
                record.has_ts = true;
                record.start_tick = results[kernel.q_start] & mask;
                record.end_tick = results[kernel.q_end] & mask;
                record.q_start = kernel.q_start;
                record.q_end = kernel.q_end;
            } else if (kernel.has_ts && ts_ok) {
                set_error("query_index_invalid");
            }
            kernels.push_back(std::move(record));
        }

        {
            std::lock_guard<std::mutex> lock(pending_mutex_);
            pending_submits_.push_back(std::move(event));
            for (auto& kernel : kernels) pending_kernels_.push_back(std::move(kernel));
            total_submits_.fetch_add(1, std::memory_order_relaxed);
        }
        clear_batch();
    }

    // ---- transfer queue ring slots ----------------------------------------

    void transfer_begin(size_t slot, VkCommandBuffer command, const char* kind, uint64_t bytes) {
        if (!active_) return;
        if (slot >= 2) { set_error("transfer_slot_invalid"); return; }
        TransferPending& pending = transfers_[slot];
        pending = TransferPending{};
        pending.pending = true;
        pending.kind = kind ? kind : "batch";
        pending.bytes = bytes;
        if (transfer_supported_ && transfer_pool_ != VK_NULL_HANDLE) {
            const uint32_t query = uint32_t(slot * 2);
            // A dedicated transfer family cannot record vkCmdResetQueryPool;
            // this path is enabled only after hostQueryReset was verified and
            // enabled at device creation for the active trace.
            if (transfer_host_reset_)
                vkResetQueryPool(device_, transfer_pool_, query, 2);
            else
                vkCmdResetQueryPool(command, transfer_pool_, query, 2);
            vkCmdWriteTimestamp(command, VK_PIPELINE_STAGE_TRANSFER_BIT,
                                transfer_pool_, query);
            pending.has_ts = true;
            pending.q_start = query;
            pending.q_end = query + 1;
            total_queries_.fetch_add(1, std::memory_order_relaxed);
        }
    }

    void transfer_end_command(size_t slot, VkCommandBuffer command) {
        if (!active_ || slot >= 2) return;
        TransferPending& pending = transfers_[slot];
        if (!pending.pending || !pending.has_ts) return;
        vkCmdWriteTimestamp(command, VK_PIPELINE_STAGE_TRANSFER_BIT,
                            transfer_pool_, pending.q_end);
        total_queries_.fetch_add(1, std::memory_order_relaxed);
    }

    void transfer_submitted(size_t slot, uint64_t submit_ns, uint64_t start_ns) {
        if (!active_ || slot >= 2) return;
        TransferPending& pending = transfers_[slot];
        if (!pending.pending) return;
        pending.submitted = true;
        pending.submit_ns = submit_ns;
        pending.start_ns = start_ns;
        pending.bid = next_bid_++;
    }

    void transfer_abort(size_t slot) {
        if (!active_ || slot >= 2) return;
        if (transfers_[slot].pending) set_error("transfer_submit_failed");
        transfers_[slot] = TransferPending{};
    }

    void transfer_failed(size_t slot, const char* token) {
        if (!active_ || slot >= 2) return;
        if (transfers_[slot].pending) set_error(token ? token : "transfer_failed");
        transfers_[slot] = TransferPending{};
    }

    void transfer_retired(size_t slot, uint64_t wait_ns, uint64_t end_ns) {
        if (!active_ || slot >= 2) return;
        TransferPending& pending = transfers_[slot];
        if (!pending.pending) return;
        if (!pending.submitted) {
            pending = TransferPending{};
            return;
        }
        SubmitRecord event;
        event.bid = pending.bid;
        event.queue = "transfer";
        event.kind = pending.kind;
        event.dispatches = 0;
        event.threads = 0;
        event.mixed = false;
        event.xfer.add(pending.kind.c_str(), pending.bytes);
        event.submit_ns = pending.submit_ns;
        event.wait_ns = wait_ns;
        event.start_ns = pending.start_ns;
        event.end_ns = end_ns;
        if (pending.has_ts && transfer_pool_ != VK_NULL_HANDLE) {
            std::vector<uint64_t> values;
            if (read_queries(transfer_pool_, kTransferQueryCapacity, pending.q_start, 2, values)) {
                const uint64_t mask = transfer_timestamp_mask();
                event.has_ts = true;
                event.start_tick = values[0] & mask;
                event.end_tick = values[1] & mask;
                event.queries = 2;
            }
        }
        {
            std::lock_guard<std::mutex> lock(pending_mutex_);
            pending_submits_.push_back(std::move(event));
            total_submits_.fetch_add(1, std::memory_order_relaxed);
        }
        pending = TransferPending{};
    }

    // ---- snapshot emission ------------------------------------------------

    void emit_snapshot() {
        if (!active_) return;
        std::vector<SubmitRecord> submits;
        std::vector<KernelRecord> kernels;
        std::string error;
        uint64_t sequence = 0;
        uint64_t total_dispatches = 0, total_submits = 0, total_queries = 0;
        {
            std::lock_guard<std::mutex> lock(pending_mutex_);
            submits.swap(pending_submits_);
            kernels.swap(pending_kernels_);
            error = error_;
            sequence = snapshot_seq_++;
            total_dispatches = total_dispatches_.load(std::memory_order_relaxed);
            total_submits = total_submits_.load(std::memory_order_relaxed);
            total_queries = total_queries_.load(std::memory_order_relaxed);
        }
        const double period = trace_finite(period_ns_);
        const double cal_freq = trace_finite(cal_host_frequency_hz_);
        const double cal_dev = trace_finite(cal_max_deviation_ns_);
        std::fprintf(stderr,
            "CRGPU {\"t\":\"snap\",\"v\":1,\"seq\":%llu,\"events\":%llu,\"err\":\"%s\","
            "\"totals\":{\"dispatches\":%llu,\"submits\":%llu,\"queries\":%llu},"
            "\"cap\":{\"status\":\"%s\",\"reason\":\"%s\",\"queue_family\":%u,"
            "\"queue_valid_bits\":%u,\"transfer_family\":%u,\"transfer_valid_bits\":%u,"
            "\"period_ns\":%.17g,\"query_capacity\":%u,\"compute_supported\":%s,"
            "\"transfer_supported\":%s,\"transfer_reason\":\"%s\"},"
            "\"cal\":{\"status\":\"%s\",\"reason\":\"%s\",\"host_domain\":\"%s\","
            "\"device_domain\":\"%s\",\"host_frequency_hz\":%.17g,\"samples\":%u,"
            "\"max_deviation_ns\":%.17g,\"device_time\":%llu,\"host_time\":%llu}}\n",
            static_cast<unsigned long long>(sequence),
            static_cast<unsigned long long>(submits.size() + kernels.size()),
            error.c_str(),
            static_cast<unsigned long long>(total_dispatches),
            static_cast<unsigned long long>(total_submits),
            static_cast<unsigned long long>(total_queries),
            cap_status_.c_str(), cap_reason_.c_str(), queue_family_, valid_bits_,
            transfer_family_, transfer_valid_bits_, period, kBatchQueryCapacity,
            compute_supported_ ? "true" : "false",
            transfer_supported_ ? "true" : "false", transfer_reason_.c_str(),
            cal_status_.c_str(), cal_reason_.c_str(), cal_host_domain_.c_str(),
            cal_device_domain_.c_str(), cal_freq, cal_samples_, cal_dev,
            static_cast<unsigned long long>(cal_device_time_),
            static_cast<unsigned long long>(cal_host_time_));
        uint64_t index = 0;
        for (const auto& event : submits) {
            const char* gpu = "null";
            std::string gpu_text;
            if (event.has_ts) {
                char buffer[160];
                std::snprintf(buffer, sizeof(buffer),
                    "{\"start_tick\":%llu,\"end_tick\":%llu,\"queries\":%u}",
                    static_cast<unsigned long long>(event.start_tick),
                    static_cast<unsigned long long>(event.end_tick), event.queries);
                gpu_text = buffer;
                gpu = gpu_text.c_str();
            }
            std::fprintf(stderr,
                "CRGPU {\"t\":\"sub\",\"i\":%llu,\"bid\":%llu,\"kind\":\"%s\",\"queue\":\"%s\","
                "\"dispatches\":%llu,\"threads\":%llu,\"mixed\":%s,"
                "\"xfer\":{\"upload\":{\"ops\":%llu,\"bytes\":%llu},"
                "\"readback\":{\"ops\":%llu,\"bytes\":%llu},"
                "\"fill\":{\"ops\":%llu,\"bytes\":%llu},"
                "\"copy\":{\"ops\":%llu,\"bytes\":%llu}},"
                "\"cpu\":{\"submit_ns\":%llu,\"wait_ns\":%llu,\"start_ns\":%llu,\"end_ns\":%llu},"
                "\"gpu\":%s}\n",
                static_cast<unsigned long long>(index++),
                static_cast<unsigned long long>(event.bid), event.kind.c_str(),
                event.queue.c_str(),
                static_cast<unsigned long long>(event.dispatches),
                static_cast<unsigned long long>(event.threads),
                event.mixed ? "true" : "false",
                static_cast<unsigned long long>(event.xfer.upload_ops),
                static_cast<unsigned long long>(event.xfer.upload_bytes),
                static_cast<unsigned long long>(event.xfer.readback_ops),
                static_cast<unsigned long long>(event.xfer.readback_bytes),
                static_cast<unsigned long long>(event.xfer.fill_ops),
                static_cast<unsigned long long>(event.xfer.fill_bytes),
                static_cast<unsigned long long>(event.xfer.copy_ops),
                static_cast<unsigned long long>(event.xfer.copy_bytes),
                static_cast<unsigned long long>(event.submit_ns),
                static_cast<unsigned long long>(event.wait_ns),
                static_cast<unsigned long long>(event.start_ns),
                static_cast<unsigned long long>(event.end_ns),
                gpu);
        }
        for (const auto& kernel : kernels) {
            const char* gpu = "null";
            std::string gpu_text;
            if (kernel.has_ts) {
                char buffer[160];
                std::snprintf(buffer, sizeof(buffer),
                    "{\"start_tick\":%llu,\"end_tick\":%llu,\"qstart\":%u,\"qend\":%u}",
                    static_cast<unsigned long long>(kernel.start_tick),
                    static_cast<unsigned long long>(kernel.end_tick),
                    kernel.q_start, kernel.q_end);
                gpu_text = buffer;
                gpu = gpu_text.c_str();
            }
            std::fprintf(stderr,
                "CRGPU {\"t\":\"ker\",\"i\":%llu,\"bid\":%llu,\"name\":\"%s\","
                "\"threads\":%llu,\"groups\":%llu,\"gpu\":%s}\n",
                static_cast<unsigned long long>(index++),
                static_cast<unsigned long long>(kernel.bid), kernel.name.c_str(),
                static_cast<unsigned long long>(kernel.threads),
                static_cast<unsigned long long>(kernel.groups), gpu);
        }
        std::fflush(stderr);
    }

private:
    void clear_batch() {
        batch_open_ = false;
        batch_ts_ = false;
        batch_qnext_ = 2;
        batch_query_count_ = 0;
        batch_kernels_.clear();
        batch_xfer_ = XferCounters{};
        batch_label_ = "batch";
        pending_started_ = false;
        pending_has_ts_ = false;
        pending_q_ = 0;
        deferred_ = false;
        deferred_submit_ns_ = 0;
        deferred_wait_ns_ = 0;
        deferred_start_ns_ = 0;
        deferred_end_ns_ = 0;
    }

    void set_error(const char* token) {
        if (!token) return;
        std::lock_guard<std::mutex> lock(pending_mutex_);
        if (error_.empty()) error_ = token;
    }

    bool read_queries(VkQueryPool pool, uint32_t capacity, uint32_t first, uint32_t count,
                      std::vector<uint64_t>& values) {
        if (count == 0 || first > capacity || count > capacity - first) {
            set_error("query_index_invalid");
            return false;
        }
        // VK_QUERY_RESULT_WITH_AVAILABILITY_BIT with VK_QUERY_RESULT_64_BIT
        // writes a pair of 64-bit words per query: value then availability.
        // Never ask the driver to wait for results here.
        std::vector<uint64_t> packed(size_t(count) * 2, 0ULL);
        const VkResult result = vkGetQueryPoolResults(
            device_, pool, first, count,
            VkDeviceSize(packed.size() * sizeof(uint64_t)), packed.data(),
            VkDeviceSize(2) * sizeof(uint64_t),
            VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WITH_AVAILABILITY_BIT);
        if (result != VK_SUCCESS) {
            set_error("query_results_failed");
            return false;
        }
        values.resize(count);
        for (uint32_t i = 0; i < count; ++i) {
            const uint64_t availability = packed[size_t(i) * 2 + 1];
            if (availability == 0) {
                set_error("query_unavailable");
                return false;
            }
            if (availability != 1) {
                set_error("query_availability_invalid");
                return false;
            }
            values[i] = packed[size_t(i) * 2];
        }
        return true;
    }

    uint64_t timestamp_mask() const {
        if (valid_bits_ >= 64) return ~uint64_t(0);
        if (valid_bits_ == 0) return 0;
        return (uint64_t(1) << valid_bits_) - 1;
    }

    uint64_t transfer_timestamp_mask() const {
        if (transfer_valid_bits_ >= 64) return ~uint64_t(0);
        if (transfer_valid_bits_ == 0) return 0;
        return (uint64_t(1) << transfer_valid_bits_) - 1;
    }

    void calibrate(VkInstance instance, VkPhysicalDevice physical, VkDevice device) {
        cal_status_ = "unavailable";
        cal_reason_ = calibration_api_ ? "entry_point_missing" : "extension_unavailable";
        cal_host_domain_.clear();
        cal_device_domain_.clear();
        cal_host_frequency_hz_ = 0.0;
        cal_samples_ = 0;
        cal_max_deviation_ns_ = 0.0;
        cal_device_time_ = 0;
        cal_host_time_ = 0;
        if (!calibration_api_) return;
        if (vkGetInstanceProcAddr == nullptr || vkGetDeviceProcAddr == nullptr) {
            cal_reason_ = "entry_point_missing";
            return;
        }
#if defined(VK_KHR_calibrated_timestamps)
        if (calibration_api_ == 1) {
            auto get_domains = reinterpret_cast<PFN_vkGetPhysicalDeviceCalibrateableTimeDomainsKHR>(
                vkGetInstanceProcAddr(instance, "vkGetPhysicalDeviceCalibrateableTimeDomainsKHR"));
            auto get_stamps = reinterpret_cast<PFN_vkGetCalibratedTimestampsKHR>(
                vkGetDeviceProcAddr(device, "vkGetCalibratedTimestampsKHR"));
            if (!get_domains || !get_stamps) {
                cal_reason_ = "entry_point_missing";
                return;
            }
            uint32_t domain_count = 0;
            if (get_domains(physical, &domain_count, nullptr) != VK_SUCCESS ||
                domain_count == 0 || domain_count > 32) {
                cal_reason_ = "domains_query_failed";
                return;
            }
            std::vector<VkTimeDomainKHR> domains(domain_count);
            if (get_domains(physical, &domain_count, domains.data()) != VK_SUCCESS) {
                cal_reason_ = "domains_query_failed";
                return;
            }
            bool has_device = false, has_host = false;
#ifdef _WIN32
            const VkTimeDomainKHR host_domain = VK_TIME_DOMAIN_QUERY_PERFORMANCE_COUNTER_KHR;
#else
            const VkTimeDomainKHR host_domain = VK_TIME_DOMAIN_CLOCK_MONOTONIC_KHR;
#endif
            for (const auto domain : domains) {
                if (domain == VK_TIME_DOMAIN_DEVICE_KHR) has_device = true;
                if (domain == host_domain) has_host = true;
            }
            if (!has_device) { cal_reason_ = "device_domain_missing"; return; }
            if (!has_host) { cal_reason_ = "host_domain_missing"; return; }
            double host_frequency = 0.0;
#ifdef _WIN32
            LARGE_INTEGER frequency{};
            if (!QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0) {
                cal_reason_ = "host_frequency_failed";
                return;
            }
            host_frequency = double(frequency.QuadPart);
#else
            host_frequency = 1000000000.0;
#endif
            VkCalibratedTimestampInfoKHR infos[2]{};
            infos[0].sType = VK_STRUCTURE_TYPE_CALIBRATED_TIMESTAMP_INFO_KHR;
            infos[0].timeDomain = host_domain;
            infos[1].sType = VK_STRUCTURE_TYPE_CALIBRATED_TIMESTAMP_INFO_KHR;
            infos[1].timeDomain = VK_TIME_DOMAIN_DEVICE_KHR;
            constexpr uint32_t kSamples = 4;
            uint64_t max_deviation = 0;
            uint64_t host0 = 0, device0 = 0;
            for (uint32_t i = 0; i < kSamples; ++i) {
                uint64_t stamps[2] = {0ULL, 0ULL};
                uint64_t deviation = 0;
                if (get_stamps(device, 2, infos, stamps, &deviation) != VK_SUCCESS) {
                    cal_reason_ = "call_failed";
                    return;
                }
                if (i == 0) {
                    host0 = stamps[0];
                    device0 = stamps[1];
                }
                if (deviation > max_deviation) max_deviation = deviation;
            }
            if (!std::isfinite(host_frequency) || host_frequency <= 0.0) {
                cal_reason_ = "host_frequency_failed";
                return;
            }
            if (max_deviation == 0) {
                cal_reason_ = "zero_deviation";
                return;
            }
            cal_status_ = "ok";
            cal_reason_.clear();
#ifdef _WIN32
            cal_host_domain_ = "qpc";
#else
            cal_host_domain_ = "clock_monotonic";
#endif
            cal_device_domain_ = "device_timestamp";
            cal_host_frequency_hz_ = host_frequency;
            cal_samples_ = kSamples;
            cal_max_deviation_ns_ = double(max_deviation);
            cal_device_time_ = device0;
            cal_host_time_ = host0;
            return;
        }
#endif
#if defined(VK_EXT_calibrated_timestamps)
        if (calibration_api_ == 2) {
            auto get_domains = reinterpret_cast<PFN_vkGetPhysicalDeviceCalibrateableTimeDomainsEXT>(
                vkGetInstanceProcAddr(instance, "vkGetPhysicalDeviceCalibrateableTimeDomainsEXT"));
            auto get_stamps = reinterpret_cast<PFN_vkGetCalibratedTimestampsEXT>(
                vkGetDeviceProcAddr(device, "vkGetCalibratedTimestampsEXT"));
            if (!get_domains || !get_stamps) {
                cal_reason_ = "entry_point_missing";
                return;
            }
            uint32_t domain_count = 0;
            if (get_domains(physical, &domain_count, nullptr) != VK_SUCCESS ||
                domain_count == 0 || domain_count > 32) {
                cal_reason_ = "domains_query_failed";
                return;
            }
            std::vector<VkTimeDomainEXT> domains(domain_count);
            if (get_domains(physical, &domain_count, domains.data()) != VK_SUCCESS) {
                cal_reason_ = "domains_query_failed";
                return;
            }
            bool has_device = false, has_host = false;
#ifdef _WIN32
            const VkTimeDomainEXT host_domain = VK_TIME_DOMAIN_QUERY_PERFORMANCE_COUNTER_EXT;
#else
            const VkTimeDomainEXT host_domain = VK_TIME_DOMAIN_CLOCK_MONOTONIC_EXT;
#endif
            for (const auto domain : domains) {
                if (domain == VK_TIME_DOMAIN_DEVICE_EXT) has_device = true;
                if (domain == host_domain) has_host = true;
            }
            if (!has_device) { cal_reason_ = "device_domain_missing"; return; }
            if (!has_host) { cal_reason_ = "host_domain_missing"; return; }
            double host_frequency = 0.0;
#ifdef _WIN32
            LARGE_INTEGER frequency{};
            if (!QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0) {
                cal_reason_ = "host_frequency_failed";
                return;
            }
            host_frequency = double(frequency.QuadPart);
#else
            host_frequency = 1000000000.0;
#endif
            VkCalibratedTimestampInfoEXT infos[2]{};
            infos[0].sType = VK_STRUCTURE_TYPE_CALIBRATED_TIMESTAMP_INFO_EXT;
            infos[0].timeDomain = host_domain;
            infos[1].sType = VK_STRUCTURE_TYPE_CALIBRATED_TIMESTAMP_INFO_EXT;
            infos[1].timeDomain = VK_TIME_DOMAIN_DEVICE_EXT;
            constexpr uint32_t kSamples = 4;
            uint64_t max_deviation = 0;
            uint64_t host0 = 0, device0 = 0;
            for (uint32_t i = 0; i < kSamples; ++i) {
                uint64_t stamps[2] = {0ULL, 0ULL};
                uint64_t deviation = 0;
                if (get_stamps(device, 2, infos, stamps, &deviation) != VK_SUCCESS) {
                    cal_reason_ = "call_failed";
                    return;
                }
                if (i == 0) {
                    host0 = stamps[0];
                    device0 = stamps[1];
                }
                if (deviation > max_deviation) max_deviation = deviation;
            }
            if (!std::isfinite(host_frequency) || host_frequency <= 0.0) {
                cal_reason_ = "host_frequency_failed";
                return;
            }
            if (max_deviation == 0) {
                cal_reason_ = "zero_deviation";
                return;
            }
            cal_status_ = "ok";
            cal_reason_.clear();
#ifdef _WIN32
            cal_host_domain_ = "qpc";
#else
            cal_host_domain_ = "clock_monotonic";
#endif
            cal_device_domain_ = "device_timestamp";
            cal_host_frequency_hz_ = host_frequency;
            cal_samples_ = kSamples;
            cal_max_deviation_ns_ = double(max_deviation);
            cal_device_time_ = device0;
            cal_host_time_ = host0;
            return;
        }
#endif
        cal_reason_ = "headers_missing";
    }

    bool active_ = false;
    TraceClock::time_point origin_{};
    VkDevice device_ = VK_NULL_HANDLE;
    VkQueryPool batch_pool_ = VK_NULL_HANDLE;
    VkQueryPool transfer_pool_ = VK_NULL_HANDLE;
    uint32_t queue_family_ = 0;
    uint32_t transfer_family_ = 0;
    uint32_t valid_bits_ = 0;
    uint32_t transfer_valid_bits_ = 0;
    VkQueueFlags transfer_flags_ = 0;
    double period_ns_ = 0.0;
    bool compute_supported_ = false;
    bool transfer_supported_ = false;
    bool transfer_host_reset_ = false;
    uint32_t calibration_api_ = 0;
    bool host_query_reset_ = false;
    std::string cap_status_ = "ok";
    std::string cap_reason_;
    std::string transfer_reason_;
    std::string cal_status_ = "unavailable";
    std::string cal_reason_ = "extension_unavailable";
    std::string cal_host_domain_;
    std::string cal_device_domain_;
    double cal_host_frequency_hz_ = 0.0;
    uint32_t cal_samples_ = 0;
    double cal_max_deviation_ns_ = 0.0;
    uint64_t cal_device_time_ = 0;
    uint64_t cal_host_time_ = 0;

    bool batch_open_ = false;
    bool batch_ts_ = false;
    uint32_t batch_qnext_ = 2;
    uint32_t batch_query_count_ = 0;
    std::vector<PendingKernel> batch_kernels_;
    XferCounters batch_xfer_;
    std::string batch_label_ = "batch";
    bool pending_started_ = false;
    bool pending_has_ts_ = false;
    uint32_t pending_q_ = 0;
    bool deferred_ = false;
    uint64_t deferred_submit_ns_ = 0;
    uint64_t deferred_wait_ns_ = 0;
    uint64_t deferred_start_ns_ = 0;
    uint64_t deferred_end_ns_ = 0;
    std::array<TransferPending, 2> transfers_{};
    uint64_t next_bid_ = 0;
    uint64_t snapshot_seq_ = 0;
    mutable std::mutex pending_mutex_;
    std::vector<SubmitRecord> pending_submits_;
    std::vector<KernelRecord> pending_kernels_;
    std::string error_;
    std::atomic<uint64_t> total_dispatches_{0};
    std::atomic<uint64_t> total_submits_{0};
    std::atomic<uint64_t> total_queries_{0};
};

}  // namespace spk::gpu::research

#endif  // CLEARROLL_GPU_TRACE_INC
