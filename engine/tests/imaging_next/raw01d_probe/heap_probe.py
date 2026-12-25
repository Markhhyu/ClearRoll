"""Dedicated Windows diagnostic build only. Cap VMA heaps, never alter shaders."""

LIMITS = r"""
        std::array<VkDeviceSize, VK_MAX_MEMORY_HEAPS> limits{};
        unsigned local_count=0, other_count=0;
        for (uint32_t i=0; i<memory_properties_.memoryHeapCount; ++i) {
            const auto& heap=memory_properties_.memoryHeaps[i];
            const bool local=(heap.flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT)!=0;
            if (local) ++local_count; else ++other_count;
            limits[i]=std::min<VkDeviceSize>(heap.size,(local?1536ull:7168ull)<<20);
        }
        if (local_count!=1 || other_count!=1) {
            error="research heap topology"; return false;
        }
        vma_create.pHeapSizeLimit=limits.data();
"""

PLACEMENT = r"""
            if (b.bytes >= (64ull<<20) &&
                (b.persistent || device_heap_bytes_.load(std::memory_order_relaxed) + b.bytes > (768ull<<20))) {
                uint32_t mask = 0;
                for (uint32_t i=0; i<memory_properties_.memoryTypeCount; ++i)
                    if (!is_device_heap(i) && !(memory_properties_.memoryTypes[i].propertyFlags &
                        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) mask |= uint32_t(1)<<i;
                if (!mask) { error="no separate system heap"; return false; }
                vma_alloc.memoryTypeBits = mask;
                vma_alloc.usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST;
                vma_alloc.requiredFlags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
            }
"""

# Emit the actual allocator high water, including suballocation block slack.
TRACE = r"""
        if (auto path=std::getenv("RAW01D_HEAPS")) {
            auto log=std::fopen(path,"a");
            if(!log) std::abort();
            if(std::fprintf(log,"nonlocal %llu %llu\n",
                static_cast<unsigned long long>(system_peak_.load()),
                static_cast<unsigned long long>(system_compute_.load()))<=0) std::abort();
            std::array<VmaBudget,VK_MAX_MEMORY_HEAPS> budgets{};
            vmaGetHeapBudgets(allocator_,budgets.data());
            for (uint32_t i=0; i<memory_properties_.memoryHeapCount; ++i) {
                const bool local=(memory_properties_.memoryHeaps[i].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT)!=0;
                if(std::fprintf(log,"heap_d %d %llu %llu %llu\n",int(local),
                    static_cast<unsigned long long>(budgets[i].statistics.blockBytes),
                    static_cast<unsigned long long>(budgets[i].statistics.allocationBytes),
                    static_cast<unsigned long long>(device_heap_peak_.load(std::memory_order_relaxed)))<=0)
                    std::abort();
            }
            if(std::fclose(log)) std::abort();
        }
"""

AUDIT = r"""
        j.set("audit_faults", Json(double(now.audit.pending_held + now.audit.over_releases +
            now.audit.reclaim_while_encoding + now.audit.live_underflows)));
        j.set("pending_bytes", Json(double(now.pending_bytes)));
"""


def _before(text, marker, addition):
    if text.count(marker) != 1:
        raise ValueError("research allocation anchor")
    return text.replace(marker, addition + marker)


def bounded(gpu):
    gpu = _before(gpu, "        result = vmaCreateAllocator(&vma_create, &allocator_);", LIMITS)
    marker = "            vma_alloc.requiredFlags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;"
    if gpu.count(marker) != 1:
        raise ValueError("research storage anchor")
    return gpu.replace(marker, marker + PLACEMENT)


def ledger(gpu, engine):
    gpu = _before(gpu, "    std::atomic<uint64_t> device_heap_bytes_{0};", """
    std::atomic<uint64_t> system_bytes_{0}, system_peak_{0}, system_compute_{0};
""")
    gpu = _before(gpu, "        if (!gpu.is_device_heap(type)) return;", """
        if (!gpu.is_device_heap(type)) {
            const uint64_t used=gpu.system_bytes_.fetch_add(bytes)+bytes;
            auto peak=gpu.system_peak_.load();
            while(used>peak && !gpu.system_peak_.compare_exchange_weak(peak,used)) {}
        }
""")
    gpu = _before(gpu, "        if (gpu.is_device_heap(type)) gpu.device_heap_bytes_.fetch_sub", """
        if (!gpu.is_device_heap(type)) gpu.system_bytes_.fetch_sub(bytes);
""")
    gpu = _before(gpu, "        b.memory_type = alloc_info.memoryType;", """
        if(!staging && !is_device_heap(alloc_info.memoryType)) ++system_compute_;
""")
    gpu = _before(gpu, "        out.audit = audit_;", TRACE)
    engine = _before(engine, '        j.set("pool_live_bytes", Json(double(now.live_bytes)));', AUDIT)
    engine = _before(engine, '        std::fprintf(stderr, "memory_estimate ', r"""
        if(auto path=std::getenv("RAW01D_STAGES")) {
            auto log=std::fopen(path,"a");
            if(!log || std::fprintf(log,"%s\n",j.dump().c_str())<=0 || std::fclose(log)) std::abort();
        }
""")
    return gpu, engine
