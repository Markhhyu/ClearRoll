// One device, one compute queue, no swapchain or changes to the product backend.
#include "volk.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using U = uint32_t;
constexpr uint64_t timeout = 10'000'000'000;
constexpr U rounds = 10;
constexpr U bindingCount = 2;

void require(bool condition, const char* what) {
    if (!condition) throw std::runtime_error(what);
}

void checked(VkResult result, const char* operation) {
    if (result != VK_SUCCESS)
        throw std::runtime_error(std::string(operation) + " VkResult=" + std::to_string(result));
}

#define VK(call) checked((call), #call)

uint64_t ticks(uint64_t a, uint64_t b, U bits) {
    require(bits && bits <= 64, "invalid timestamp width");
    return (b - a) & (~uint64_t(0) >> (64 - bits));
}

bool fits(uint64_t budget, uint64_t used, uint64_t bytes) { return used < budget && bytes <= budget - used; }

bool pushVariant(U version, U precision) { return version == 4 && precision == 0; }

// Resolve the only two capability skips that belong to the core push path.
const char* pushReason(bool feature, U maxDescriptors) {
    if (!feature) return "push_feature";
    if (maxDescriptors < bindingCount) return "push_limit";
    return nullptr;
}

std::string uuidText(const uint8_t* id) {
    static constexpr char digits[] = "0123456789abcdef";
    std::string out;
    out.reserve(2 * VK_UUID_SIZE);
    for (U i = 0; i < VK_UUID_SIZE; ++i) {
        out += digits[id[i] >> 4];
        out += digits[id[i] & 0x0f];
    }
    return out;
}

std::vector<U> words(const std::string& name, size_t limit) {
    std::ifstream f(name, std::ios::binary | std::ios::ate);
    auto n = f.tellg();
    require(n > 0 && size_t(n) <= limit && n % 4 == 0, "invalid input size");
    std::vector<U> out(size_t(n) / 4);
    f.seekg(0);
    require(bool(f.read(reinterpret_cast<char*>(out.data()), n)), "short read");
    return out;
}

struct Slot {
    VkCommandBuffer cmd{};
    VkDescriptorSet set{};
    VkDescriptorBufferInfo info[bindingCount]{};
    float* mapped{};
    uint64_t signal{};
    U frame{};
};

struct Study {
    U api, mode, depth;
    bool modern, map2, preferCached, push, requirePush;
    bool pushFeature{};
    U maxPushDescriptors{}, descriptorPools{}, descriptorSets{}, pushCalls{}, bindCalls{};
    U hostType{};
    VkInstance instance{};
    VkPhysicalDevice gpu{};
    VkPhysicalDeviceProperties props{};
    VkDevice device{};
    VkQueue queue{};
    U family{}, validBits{};
    VkPhysicalDeviceMemoryProperties memory{};
    VkPhysicalDeviceMemoryBudgetPropertiesEXT budget{
        VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_BUDGET_PROPERTIES_EXT};
    bool hasBudget{};
    std::array<uint64_t, VK_MAX_MEMORY_HEAPS> reserved{};
    U scratchHeap{};
    uint64_t allocated{};
    VkPipelineLayout layout{};
    VkPipeline pipeline{};
    VkSemaphore timeline{};
    VkQueryPool queries{};
    // Destruction actions own Vulkan handles and capture this instance.
    std::vector<std::move_only_function<void()>> cleanup;
    Study(const Study&) = delete;
    Study& operator=(const Study&) = delete;

    Study(U version, U precision, U slots, bool cached, bool pushPath, bool requirePushPath)
        : api(version), mode(precision), depth(slots), modern(api >= 3), map2(api >= 4),
          preferCached(cached), push(pushPath), requirePush(requirePushPath) {}

    ~Study() {
        if (device) {
            vkDeviceWaitIdle(device);
            for (auto i = cleanup.rbegin(); i != cleanup.rend(); ++i)
                (*i)();
            vkDestroyDevice(device, nullptr);
        }
        if (instance) vkDestroyInstance(instance, nullptr);
    }

    // Forced runs must never turn an unavailable path into a successful skip.
    const char* unavailable(const char* reason) const {
        if (requirePush) throw std::runtime_error(std::string("required push path unavailable: ") + reason);
        return reason;
    }

    // Only unsupported capabilities may be skipped. Never recast a runtime error as a fallback.
    const char* open(U index) {
        VK(volkInitialize());
        const U version = VK_MAKE_API_VERSION(0, 1, api, 0);
        U loader = volkGetInstanceVersion();
        std::cout << "{\"header_version\":" << VK_HEADER_VERSION << ",\"loader\":" << loader
                  << ",\"api\":" << api << ",\"mode\":" << mode << ",\"depth\":" << depth
                  << ",\"prefer_cached\":" << preferCached << ",\"map2\":" << map2;
        if (loader < version) return unavailable("loader");
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.apiVersion = version;
        VkInstanceCreateInfo ci{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        ci.pApplicationInfo = &app;
        VK(vkCreateInstance(&ci, nullptr, &instance));
        volkLoadInstance(instance);
        U n = 0;
        VK(vkEnumeratePhysicalDevices(instance, &n, nullptr));
        require(index < n, "invalid physical device index");
        std::vector<VkPhysicalDevice> devices(n);
        VK(vkEnumeratePhysicalDevices(instance, &n, devices.data()));
        gpu = devices.at(index);
        vkGetPhysicalDeviceProperties(gpu, &props);
        std::cout << ",\"device\":" << std::quoted(props.deviceName) << ",\"type\":" << props.deviceType
                  << ",\"driver\":" << props.driverVersion << ",\"supported\":" << props.apiVersion;
        if (props.apiVersion < version) return unavailable("device_api");

        VkPhysicalDeviceIDProperties ids{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ID_PROPERTIES};
        VkPhysicalDeviceProperties2 identified{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2};
        identified.pNext = &ids;
        vkGetPhysicalDeviceProperties2(gpu, &identified);
        std::cout << ",\"vendor\":" << props.vendorID << ",\"device_id\":" << props.deviceID
                  << ",\"device_uuid\":" << std::quoted(uuidText(ids.deviceUUID))
                  << ",\"driver_uuid\":" << std::quoted(uuidText(ids.driverUUID));

        VkPhysicalDeviceVulkan14Features f14{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_4_FEATURES};
        VkPhysicalDeviceVulkan14Properties p14{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_4_PROPERTIES};
        VkPhysicalDeviceVulkan13Features f13{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_3_FEATURES};
        VkPhysicalDeviceVulkan12Features f12{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES};
        VkPhysicalDeviceVulkan11Features f11{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_1_FEATURES};
        VkPhysicalDeviceFeatures2 features{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2};
        features.pNext = &f11;
        f11.pNext = &f12;
        if (modern) f12.pNext = &f13;
        if (push) f13.pNext = &f14;
        vkGetPhysicalDeviceFeatures2(gpu, &features);
        if (push) {
            VkPhysicalDeviceProperties2 detailed{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2};
            detailed.pNext = &p14;
            vkGetPhysicalDeviceProperties2(gpu, &detailed);
            pushFeature = f14.pushDescriptor != VK_FALSE;
            maxPushDescriptors = p14.maxPushDescriptors;
        }
        std::cout << ",\"timeline\":" << f12.timelineSemaphore << ",\"sync2\":" << f13.synchronization2
                  << ",\"storage16\":" << f11.storageBuffer16BitAccess
                  << ",\"arithmetic16\":" << f12.shaderFloat16;
        if (push)
            std::cout << ",\"push_feature\":" << (pushFeature ? 1 : 0)
                      << ",\"max_push_descriptors\":" << maxPushDescriptors;
        if (!f12.timelineSemaphore) return unavailable("timeline");
        if (modern && !f13.synchronization2) return unavailable("sync2");
        if (mode && !f11.storageBuffer16BitAccess) return unavailable("storage16");
        if (mode == 2 && !f12.shaderFloat16) return unavailable("arithmetic16");
        if (push) {
            if (auto reason = pushReason(pushFeature, maxPushDescriptors)) return unavailable(reason);
        }

        vkGetPhysicalDeviceQueueFamilyProperties(gpu, &n, nullptr);
        std::vector<VkQueueFamilyProperties> families(n);
        vkGetPhysicalDeviceQueueFamilyProperties(gpu, &n, families.data());
        while (family < n && !(families[family].queueFlags & VK_QUEUE_COMPUTE_BIT))
            ++family;
        if (family == n) return unavailable("compute");
        validBits = families[family].timestampValidBits;

        VK(vkEnumerateDeviceExtensionProperties(gpu, nullptr, &n, nullptr));
        std::vector<VkExtensionProperties> extensions(n);
        VK(vkEnumerateDeviceExtensionProperties(gpu, nullptr, &n, extensions.data()));
        const char* ext = VK_EXT_MEMORY_BUDGET_EXTENSION_NAME;
        for (auto& e : extensions)
            hasBudget |= !std::strcmp(e.extensionName, ext);
        VkPhysicalDeviceMemoryProperties2 mem{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_PROPERTIES_2};
        if (hasBudget) mem.pNext = &budget;
        vkGetPhysicalDeviceMemoryProperties2(gpu, &mem);
        memory = mem.memoryProperties;

        f11 = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_1_FEATURES};
        f12 = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES};
        f13 = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_3_FEATURES};
        f11.storageBuffer16BitAccess = mode != 0;
        f11.pNext = &f12;
        f12.timelineSemaphore = VK_TRUE;
        f12.shaderFloat16 = mode == 2;
        if (modern) {
            f12.pNext = &f13;
            f13.synchronization2 = VK_TRUE;
        }
        if (push) {
            // Selectively enable only the 1.4 feature that this experiment needs.
            f14 = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_4_FEATURES};
            f14.pushDescriptor = VK_TRUE;
            f13.pNext = &f14;
        }
        float priority = 1;
        VkDeviceQueueCreateInfo q{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        q.queueFamilyIndex = family;
        q.queueCount = 1;
        q.pQueuePriorities = &priority;
        VkDeviceCreateInfo dc{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        dc.pNext = &f11;
        dc.pQueueCreateInfos = &q;
        dc.queueCreateInfoCount = 1;
        if (hasBudget) {
            dc.enabledExtensionCount = 1;
            dc.ppEnabledExtensionNames = &ext;
        }
        VK(vkCreateDevice(gpu, &dc, nullptr, &device));
        volkLoadDevice(device);
        vkGetDeviceQueue(device, family, 0, &queue);
        require(!modern || (vkQueueSubmit2 && vkCmdPipelineBarrier2 && vkCmdWriteTimestamp2),
                "missing sync2");
        require(!map2 || (vkMapMemory2 && vkUnmapMemory2), "missing core map2");
        if (push) {
            require(vkCmdPushDescriptorSet && vkGetDeviceProcAddr(device, "vkCmdPushDescriptorSet"),
                    "missing core vkCmdPushDescriptorSet");
            std::cout << ",\"push_entry\":1";
        }
        return nullptr;
    }

    VkBuffer buffer(VkDeviceSize bytes, float** mapped) {
        VkBufferCreateInfo ci{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        ci.size = bytes;
        ci.usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT;
        VkBuffer b{};
        VK(vkCreateBuffer(device, &ci, nullptr, &b));
        VkDeviceMemory mem{};
        cleanup.emplace_back([this, b] { vkDestroyBuffer(device, b, nullptr); });
        VkMemoryRequirements req{};
        vkGetBufferMemoryRequirements(device, b, &req);
        U flags = mapped ? VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
                         : VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
        U type = 0;
        while (type < memory.memoryTypeCount && (!(req.memoryTypeBits & (1u << type)) ||
                                                 (memory.memoryTypes[type].propertyFlags & flags) != flags))
            ++type;
        require(type < memory.memoryTypeCount, "required memory type unavailable");
        if (mapped && preferCached) {
            U cached = flags | VK_MEMORY_PROPERTY_HOST_CACHED_BIT;
            for (U i = type; i < memory.memoryTypeCount; ++i) {
                if ((req.memoryTypeBits & (1u << i)) &&
                    (memory.memoryTypes[i].propertyFlags & cached) == cached) {
                    type = i;
                    break;
                }
            }
        }
        if (mapped) hostType = type;
        U heap = memory.memoryTypes[type].heapIndex;
        if (!mapped) scratchHeap = heap;
        require(fits(32u << 20, allocated, req.size), "study allocation cap");
        if (hasBudget)
            require(fits(budget.heapBudget[heap], budget.heapUsage[heap], reserved[heap] + req.size),
                    "insufficient reported heap budget");
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        ai.allocationSize = req.size;
        ai.memoryTypeIndex = type;
        VK(vkAllocateMemory(device, &ai, nullptr, &mem));
        cleanup.back() = [this, b, mem] {
            vkDestroyBuffer(device, b, nullptr);
            vkFreeMemory(device, mem, nullptr);
        };
        allocated += req.size;
        reserved[heap] += req.size;
        VK(vkBindBufferMemory(device, b, mem, 0));
        if (mapped) {
            void* ptr{};
            if (map2) {
                VkMemoryMapInfo info{VK_STRUCTURE_TYPE_MEMORY_MAP_INFO};
                info.memory = mem;
                info.size = VK_WHOLE_SIZE;
                VK(vkMapMemory2(device, &info, &ptr));
            } else {
                VK(vkMapMemory(device, mem, 0, VK_WHOLE_SIZE, 0, &ptr));
            }
            *mapped = static_cast<float*>(ptr);
            cleanup.emplace_back([this, mem] {
                if (map2) {
                    VkMemoryUnmapInfo info{VK_STRUCTURE_TYPE_MEMORY_UNMAP_INFO};
                    info.memory = mem;
                    vkUnmapMemory2(device, &info);
                } else
                    vkUnmapMemory(device, mem);
            });
        }
        return b;
    }

    void setup(std::vector<Slot>& slots, U count, const std::string& shader) {
        VkDescriptorSetLayoutBinding bindings[bindingCount]{};
        for (U i = 0; i < bindingCount; ++i)
            bindings[i] = {i, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, VK_SHADER_STAGE_COMPUTE_BIT, nullptr};
        VkDescriptorSetLayoutCreateInfo si{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        if (push) si.flags = VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT;
        si.bindingCount = bindingCount;
        si.pBindings = bindings;
        VkDescriptorSetLayout sets{};
        VK(vkCreateDescriptorSetLayout(device, &si, nullptr, &sets));
        cleanup.emplace_back([this, sets] { vkDestroyDescriptorSetLayout(device, sets, nullptr); });
        VkPushConstantRange pc{VK_SHADER_STAGE_COMPUTE_BIT, 0, 8};
        VkPipelineLayoutCreateInfo li{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        li.setLayoutCount = li.pushConstantRangeCount = 1;
        li.pSetLayouts = &sets;
        li.pPushConstantRanges = &pc;
        VK(vkCreatePipelineLayout(device, &li, nullptr, &layout));
        cleanup.emplace_back([this] { vkDestroyPipelineLayout(device, layout, nullptr); });

        auto code = words(shader, 1 << 20);
        VkShaderModuleCreateInfo sm{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        sm.codeSize = code.size() * 4;
        sm.pCode = code.data();
        VkShaderModule module{};
        VK(vkCreateShaderModule(device, &sm, nullptr, &module));
        cleanup.emplace_back([this, module] { vkDestroyShaderModule(device, module, nullptr); });
        VkComputePipelineCreateInfo pi{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        pi.layout = layout;
        pi.stage = {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO};
        pi.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
        pi.stage.module = module;
        pi.stage.pName = "main";
        VK(vkCreateComputePipelines(device, VK_NULL_HANDLE, 1, &pi, nullptr, &pipeline));
        cleanup.emplace_back([this] { vkDestroyPipeline(device, pipeline, nullptr); });

        VkSemaphoreTypeCreateInfo type{VK_STRUCTURE_TYPE_SEMAPHORE_TYPE_CREATE_INFO};
        type.semaphoreType = VK_SEMAPHORE_TYPE_TIMELINE;
        VkSemaphoreCreateInfo sem{VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
        sem.pNext = &type;
        VK(vkCreateSemaphore(device, &sem, nullptr, &timeline));
        cleanup.emplace_back([this] { vkDestroySemaphore(device, timeline, nullptr); });
        if (validBits) {
            VkQueryPoolCreateInfo qi{VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO};
            qi.queryType = VK_QUERY_TYPE_TIMESTAMP;
            qi.queryCount = 2 * rounds;
            VK(vkCreateQueryPool(device, &qi, nullptr, &queries));
            cleanup.emplace_back([this] { vkDestroyQueryPool(device, queries, nullptr); });
        }

        VkDescriptorPool pool{};
        if (!push) {
            VkDescriptorPoolSize size{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, depth * bindingCount};
            VkDescriptorPoolCreateInfo dp{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
            dp.maxSets = depth;
            dp.poolSizeCount = 1;
            dp.pPoolSizes = &size;
            VK(vkCreateDescriptorPool(device, &dp, nullptr, &pool));
            ++descriptorPools;
            cleanup.emplace_back([this, pool] { vkDestroyDescriptorPool(device, pool, nullptr); });
        }
        VkCommandPoolCreateInfo cp{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        cp.queueFamilyIndex = family;
        cp.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        VkCommandPool commands{};
        VK(vkCreateCommandPool(device, &cp, nullptr, &commands));
        cleanup.emplace_back([this, commands] { vkDestroyCommandPool(device, commands, nullptr); });
        for (auto& s : slots) {
            VkCommandBufferAllocateInfo ca{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
            ca.commandPool = commands;
            ca.commandBufferCount = 1;
            VK(vkAllocateCommandBuffers(device, &ca, &s.cmd));
            if (!push) {
                VkDescriptorSetAllocateInfo da{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
                da.descriptorPool = pool;
                da.descriptorSetCount = 1;
                da.pSetLayouts = &sets;
                VK(vkAllocateDescriptorSets(device, &da, &s.set));
                ++descriptorSets;
            }
            s.info[0] = {buffer(count * 12, &s.mapped), 0, VK_WHOLE_SIZE};
            s.info[1] = {buffer(count * (mode ? 2 : 4), nullptr), 0, VK_WHOLE_SIZE};
            if (!push) {
                for (U i = 0; i < bindingCount; ++i) {
                    VkWriteDescriptorSet write{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
                    write.dstSet = s.set;
                    write.dstBinding = i;
                    write.descriptorCount = 1;
                    write.descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
                    write.pBufferInfo = &s.info[i];
                    vkUpdateDescriptorSets(device, 1, &write, 0, nullptr);
                }
            }
        }
    }

    void barrier(VkCommandBuffer cmd, bool host) {
        const auto src = VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT;
        const auto dst = host ? VK_PIPELINE_STAGE_HOST_BIT : VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT;
        // Both passes bind both SSBOs. Cover storage writes as well as the scratch read.
        const VkAccessFlags next =
            host ? VK_ACCESS_HOST_READ_BIT : (VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_SHADER_WRITE_BIT);
        if (modern) {
            VkMemoryBarrier2 b{VK_STRUCTURE_TYPE_MEMORY_BARRIER_2};
            b.srcStageMask = src;
            b.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
            b.dstStageMask = dst;
            b.dstAccessMask = next;
            VkDependencyInfo info{VK_STRUCTURE_TYPE_DEPENDENCY_INFO};
            info.memoryBarrierCount = 1;
            info.pMemoryBarriers = &b;
            vkCmdPipelineBarrier2(cmd, &info);
        } else {
            VkMemoryBarrier b{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
            b.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
            b.dstAccessMask = next;
            vkCmdPipelineBarrier(cmd, src, dst, 0, 1, &b, 0, nullptr, 0, nullptr);
        }
    }

    void stamp(const Slot& s, U end) {
        if (!queries) return;
        U index = s.frame * 2 + end;
        auto stage = end ? VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT : VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT;
        if (modern)
            vkCmdWriteTimestamp2(s.cmd, stage, queries, index);
        else
            vkCmdWriteTimestamp(s.cmd, stage, queries, index);
    }

    void submit(Slot& s, U n) {
        VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        VK(vkBeginCommandBuffer(s.cmd, &bi));
        if (queries) vkCmdResetQueryPool(s.cmd, queries, s.frame * 2, 2);
        stamp(s, 0);
        vkCmdBindPipeline(s.cmd, VK_PIPELINE_BIND_POINT_COMPUTE, pipeline);
        if (push) {
            VkWriteDescriptorSet writes[bindingCount]{};
            for (U i = 0; i < bindingCount; ++i) {
                writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
                writes[i].dstBinding = i;
                writes[i].descriptorCount = 1;
                writes[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
                writes[i].pBufferInfo = &s.info[i];
            }
            vkCmdPushDescriptorSet(s.cmd, VK_PIPELINE_BIND_POINT_COMPUTE, layout, 0, bindingCount,
                                   writes);
            ++pushCalls;
        } else {
            vkCmdBindDescriptorSets(s.cmd, VK_PIPELINE_BIND_POINT_COMPUTE, layout, 0, 1, &s.set, 0,
                                    nullptr);
            ++bindCalls;
        }
        for (U pass = 0; pass < 2; ++pass) {
            U pc[] = {n, pass};
            vkCmdPushConstants(s.cmd, layout, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(pc), pc);
            vkCmdDispatch(s.cmd, (n + 63) / 64, 1, 1);
            barrier(s.cmd, pass == 1);
        }
        stamp(s, 1);
        VK(vkEndCommandBuffer(s.cmd));
        s.signal = s.frame + 1;
        if (modern) {
            VkCommandBufferSubmitInfo command{VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO};
            command.commandBuffer = s.cmd;
            VkSemaphoreSubmitInfo signal{VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO};
            signal.semaphore = timeline;
            signal.value = s.signal;
            signal.stageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT;
            VkSubmitInfo2 info{VK_STRUCTURE_TYPE_SUBMIT_INFO_2};
            info.commandBufferInfoCount = info.signalSemaphoreInfoCount = 1;
            info.pCommandBufferInfos = &command;
            info.pSignalSemaphoreInfos = &signal;
            VK(vkQueueSubmit2(queue, 1, &info, VK_NULL_HANDLE));
        } else {
            VkTimelineSemaphoreSubmitInfo values{VK_STRUCTURE_TYPE_TIMELINE_SEMAPHORE_SUBMIT_INFO};
            values.signalSemaphoreValueCount = 1;
            values.pSignalSemaphoreValues = &s.signal;
            VkSubmitInfo info{VK_STRUCTURE_TYPE_SUBMIT_INFO};
            info.pNext = &values;
            info.commandBufferCount = info.signalSemaphoreCount = 1;
            info.pCommandBuffers = &s.cmd;
            info.pSignalSemaphores = &timeline;
            VK(vkQueueSubmit(queue, 1, &info, VK_NULL_HANDLE));
        }
    }

    void execute(const std::vector<U>& data, const std::string& shader, const std::string& output) {
        const U n = U(data.size()) + 1;
        std::vector<Slot> slots(depth);
        setup(slots, n, shader);
        std::vector<U> sample;
        auto finish = [&](Slot& s) {
            if (!s.signal) return;
            VkSemaphoreWaitInfo wait{VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO};
            wait.semaphoreCount = 1;
            wait.pSemaphores = &timeline;
            wait.pValues = &s.signal;
            VK(vkWaitSemaphores(device, &wait, timeout));
            // Unique per dispatch, even after many reuses of the same physical slot.
            require(s.mapped[n] == float(s.signal), "stale slot tag");
            auto* first = s.mapped + n + 1;
            // Skip both tags. Save the fetched values followed by the log arguments.
            if (sample.empty()) {
                sample.resize(2 * data.size());
                std::memcpy(sample.data(), first, data.size() * 4);
                std::memcpy(sample.data() + data.size(), first + n, data.size() * 4);
            } else {
                require(!std::memcmp(sample.data(), first, data.size() * 4) &&
                            !std::memcmp(sample.data() + data.size(), first + n, data.size() * 4),
                        "unstable roundtrip");
            }
            s.signal = 0;
        };
        using Clock = std::chrono::steady_clock;
        Clock::time_point start;
        for (U frame = 0; frame < rounds; ++frame) {
            if (frame == 2) {
                for (auto& slot : slots)
                    finish(slot);
                start = Clock::now();
            }
            auto& slot = slots[frame % depth];
            finish(slot);
            slot.frame = frame;
            slot.mapped[0] = float(frame + 1);
            std::memcpy(slot.mapped + 1, data.data(), data.size() * 4);
            std::memset(slot.mapped + n, 0xff, 2 * n * 4);
            submit(slot, n);
        }
        for (auto& slot : slots)
            finish(slot);
        const auto elapsed = std::chrono::duration<double, std::micro>(Clock::now() - start);
        std::cout << ",\"batch_us_per_frame\":" << elapsed.count() / (rounds - 2);
        VK(vkDeviceWaitIdle(device));
        std::cout << ",\"host_type\":" << hostType
                  << ",\"host_flags\":" << memory.memoryTypes[hostType].propertyFlags
                  << ",\"frames\":" << rounds
                  << ",\"allocated\":" << allocated << ",\"scratch_bytes\":" << depth * n * (mode ? 2 : 4)
                  << ",\"heap\":" << scratchHeap << ",\"heap_size\":" << memory.memoryHeaps[scratchHeap].size
                  << ",\"binding\":" << (push ? "\"push\"" : "\"descriptor_set\"")
                  << ",\"descriptor_pools\":" << descriptorPools
                  << ",\"descriptor_sets\":" << descriptorSets
                  << ",\"push_calls\":" << pushCalls << ",\"bind_calls\":" << bindCalls;
        if (hasBudget)
            std::cout << ",\"budget\":" << budget.heapBudget[scratchHeap]
                      << ",\"usage\":" << budget.heapUsage[scratchHeap];
        std::cout << ",\"timestamp_bits\":" << validBits << ",\"period_ns\":" << props.limits.timestampPeriod
                  << ",\"gpu_us\":[";
        if (queries) {
            std::array<uint64_t, 2 * rounds> values{};
            VK(vkGetQueryPoolResults(device, queries, 0, 2 * rounds, sizeof(values), values.data(),
                                     sizeof(uint64_t), VK_QUERY_RESULT_64_BIT));
            for (U i = 0; i < rounds; ++i) {
                auto t = ticks(values[2 * i], values[2 * i + 1], validBits);
                if (i) std::cout << ',';
                std::cout << double(t) * props.limits.timestampPeriod / 1000.;
            }
        }
        std::cout << "]";
        std::ofstream file(output, std::ios::binary);
        file.write(reinterpret_cast<const char*>(sample.data()), sample.size() * 4);
        file.close();
        require(bool(file), "result write failed");
    }
};

U number(const char* arg) {
    size_t used = 0;
    auto value = std::stoul(arg, &used);
    require(used == std::strlen(arg) && value < 1024, "invalid argument");
    return U(value);
}
} // namespace

int main(int argc, char** argv) try {
    if (argc == 2 && !std::strcmp(argv[1], "--controls")) {
        require(ticks(0xfffffffe, 3, 32) == 5 && ticks(UINT64_MAX, 1, 64) == 2, "timestamp wrap");
        require(fits(20, 15, 5) && !fits(20, 15, 6) && !fits(20, 21, 1), "budget guard");
        require(pushVariant(4, 0) && !pushVariant(3, 0) && !pushVariant(4, 1), "push variant guard");
        require(!pushReason(true, bindingCount) &&
                    !std::strcmp(pushReason(true, 1), "push_limit") &&
                    !std::strcmp(pushReason(false, 8), "push_feature"),
                "push capability guard");
        return 0;
    }
    require(argc >= 9,
            "usage: vk_study MINOR MODE SLOTS DEVICE INPUT SHADER OUTPUT PREFER_CACHED "
            "[--push | --require-push]");
    U api = number(argv[1]), mode = number(argv[2]), depth = number(argv[3]);
    require(api >= 2 && api <= 4 && mode <= 2 && (depth == 1 || depth == 2), "invalid experiment");
    require(number(argv[8]) <= 1, "invalid cache preference");
    bool push = false, requirePush = false;
    for (int i = 9; i < argc; ++i) {
        if (!std::strcmp(argv[i], "--push"))
            push = true;
        else if (!std::strcmp(argv[i], "--require-push"))
            push = requirePush = true;
        else
            require(false, "invalid option");
    }
    require(!push || pushVariant(api, mode), "push descriptor requires Vulkan 1.4 FP32");
    Study test(api, mode, depth, number(argv[8]) != 0, push, requirePush);
    if (auto reason = test.open(number(argv[4]))) {
        std::cout << ",\"skip\":\"" << reason << "\"}\n";
        return 0;
    }
    test.execute(words(argv[5], 1 << 20), argv[6], argv[7]);
    std::cout << "}\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
