// DIR-14 isolated Vulkan capability probe for the 37x341 IIR GPU tool.
// Dynamic loader only; no Vulkan import library is linked.  Mirrors the
// reused iir12_vulkan.cpp adapter selection (unique NVIDIA Vulkan 1.1 compute
// adapter) and reports the device limit needed to gate shared-array arms.
#if defined(_WIN32)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#endif

#include <vulkan/vulkan.h>

#if defined(_WIN32)
#include <windows.h>
#else
#include <dlfcn.h>
#endif

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

#if defined(_WIN32)
using LibHandle = HMODULE;
LibHandle load_vulkan() { return LoadLibraryA("vulkan-1.dll"); }
void unload_vulkan(LibHandle lib) { if (lib) FreeLibrary(lib); }
#else
using LibHandle = void*;
LibHandle load_vulkan() {
    void* lib = dlopen("libvulkan.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!lib) lib = dlopen("libvulkan.so", RTLD_NOW | RTLD_LOCAL);
    return lib;
}
void unload_vulkan(LibHandle lib) { if (lib) dlclose(lib); }
#endif

template <typename T>
T load_symbol(LibHandle lib, const char* name) {
#if defined(_WIN32)
    FARPROC proc = GetProcAddress(lib, name);
#else
    void* proc = dlsym(lib, name);
#endif
    T out = nullptr;
    static_assert(sizeof(out) == sizeof(proc), "pointer size");
    std::memcpy(&out, &proc, sizeof(out));
    return out;
}

#define IIR14_VK_FUNCS(X) \
    X(vkCreateInstance) \
    X(vkDestroyInstance) \
    X(vkEnumeratePhysicalDevices) \
    X(vkGetPhysicalDeviceProperties) \
    X(vkGetPhysicalDeviceQueueFamilyProperties)

struct Api {
#define IIR14_DECL(name) PFN_##name name = nullptr;
    IIR14_VK_FUNCS(IIR14_DECL)
#undef IIR14_DECL
    void load(LibHandle lib) {
#define IIR14_LOAD(name) \
        name = load_symbol<PFN_##name>(lib, #name); \
        if (!name) throw std::runtime_error("missing Vulkan symbol: " #name);
        IIR14_VK_FUNCS(IIR14_LOAD)
#undef IIR14_LOAD
    }
};

void check_vk(VkResult result, const char* what) {
    if (result != VK_SUCCESS) {
        throw std::runtime_error(std::string(what) + " failed: "
                                 + std::to_string(static_cast<int>(result)));
    }
}

std::string json_escape(const char* text) {
    std::string out;
    for (const unsigned char* p = reinterpret_cast<const unsigned char*>(text);
         p && *p; ++p) {
        if (*p == '"' || *p == '\\') {
            out.push_back('\\');
            out.push_back(static_cast<char>(*p));
        } else if (*p >= 0x20 && *p < 0x7f) {
            out.push_back(static_cast<char>(*p));
        } else {
            out.push_back('?');
        }
    }
    return out;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && (std::strcmp(argv[1], "-h") == 0 ||
                      std::strcmp(argv[1], "--help") == 0)) {
        std::fprintf(stderr, "usage: iir14_caps\n");
        return 0;
    }
    LibHandle lib = nullptr;
    VkInstance instance = VK_NULL_HANDLE;
    try {
        lib = load_vulkan();
        if (!lib) throw std::runtime_error("failed to load Vulkan loader");
        Api api;
        api.load(lib);
        VkApplicationInfo app{};
        app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
        app.pApplicationName = "iir14_caps";
        app.applicationVersion = 1u;
        app.pEngineName = "iir14_caps";
        app.engineVersion = 1u;
        app.apiVersion = VK_API_VERSION_1_1;
        VkInstanceCreateInfo ici{};
        ici.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
        ici.pApplicationInfo = &app;
        check_vk(api.vkCreateInstance(&ici, nullptr, &instance),
                 "vkCreateInstance");
        uint32_t count = 0u;
        VkResult er = api.vkEnumeratePhysicalDevices(instance, &count, nullptr);
        if (er != VK_SUCCESS && er != VK_INCOMPLETE) {
            check_vk(er, "vkEnumeratePhysicalDevices");
        }
        if (count == 0u) throw std::runtime_error("no Vulkan physical device");
        std::vector<VkPhysicalDevice> devices(count);
        er = api.vkEnumeratePhysicalDevices(instance, &count, devices.data());
        if (er != VK_SUCCESS) check_vk(er, "vkEnumeratePhysicalDevices");
        devices.resize(count);
        struct Candidate {
            VkPhysicalDeviceProperties props;
            uint32_t queue_family;
        };
        std::vector<Candidate> candidates;
        for (VkPhysicalDevice device : devices) {
            VkPhysicalDeviceProperties props{};
            api.vkGetPhysicalDeviceProperties(device, &props);
            if (props.vendorID != 0x10DEu) continue;
            if (props.apiVersion < VK_API_VERSION_1_1) continue;
            uint32_t qcount = 0u;
            api.vkGetPhysicalDeviceQueueFamilyProperties(device, &qcount,
                                                         nullptr);
            if (qcount == 0u) continue;
            std::vector<VkQueueFamilyProperties> families(qcount);
            api.vkGetPhysicalDeviceQueueFamilyProperties(device, &qcount,
                                                         families.data());
            bool found = false;
            uint32_t family = 0u;
            for (uint32_t i = 0u; i < qcount; ++i) {
                if (families[i].queueCount > 0u &&
                    (families[i].queueFlags & VK_QUEUE_COMPUTE_BIT) != 0u) {
                    found = true;
                    family = i;
                    break;
                }
            }
            if (found) candidates.push_back(Candidate{props, family});
        }
        if (candidates.size() != 1u) {
            throw std::runtime_error(
                "expected exactly one NVIDIA Vulkan 1.1 compute adapter, got "
                + std::to_string(candidates.size()));
        }
        const Candidate& c = candidates[0];
        const VkPhysicalDeviceLimits& lim = c.props.limits;
        std::printf(
            "{\n"
            "  \"result\": \"ok\",\n"
            "  \"device_name\": \"%s\",\n"
            "  \"vendor_id\": %u,\n"
            "  \"device_id\": %u,\n"
            "  \"api_version\": %u,\n"
            "  \"queue_family_index\": %u,\n"
            "  \"max_compute_shared_memory_size\": %u,\n"
            "  \"max_workgroup_size_x\": %u,\n"
            "  \"max_workgroup_size_y\": %u,\n"
            "  \"max_workgroup_size_z\": %u,\n"
            "  \"max_workgroup_count_x\": %u,\n"
            "  \"max_compute_work_group_invocations\": %u,\n"
            "  \"max_storage_buffer_range\": %u\n"
            "}\n",
            json_escape(c.props.deviceName).c_str(),
            static_cast<unsigned>(c.props.vendorID),
            static_cast<unsigned>(c.props.deviceID),
            static_cast<unsigned>(c.props.apiVersion),
            static_cast<unsigned>(c.queue_family),
            static_cast<unsigned>(lim.maxComputeSharedMemorySize),
            static_cast<unsigned>(lim.maxComputeWorkGroupSize[0]),
            static_cast<unsigned>(lim.maxComputeWorkGroupSize[1]),
            static_cast<unsigned>(lim.maxComputeWorkGroupSize[2]),
            static_cast<unsigned>(lim.maxComputeWorkGroupCount[0]),
            static_cast<unsigned>(lim.maxComputeWorkGroupInvocations),
            static_cast<unsigned>(lim.maxStorageBufferRange));
        api.vkDestroyInstance(instance, nullptr);
        instance = VK_NULL_HANDLE;
        unload_vulkan(lib);
        return 0;
    } catch (const std::exception& e) {
        if (instance != VK_NULL_HANDLE && lib) {
            Api api;
            try {
                api.load(lib);
                api.vkDestroyInstance(instance, nullptr);
            } catch (...) {
            }
        }
        unload_vulkan(lib);
        std::fprintf(stderr, "iir14_caps: error: %s\n", e.what());
        return 1;
    }
}
