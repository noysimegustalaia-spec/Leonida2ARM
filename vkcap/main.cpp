// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Phase 0 contributors
//
// vkcap - Vulkan capability + bandwidth probe
// Target: Adreno 642L / Vulkan 1.1.0 / Android
// Build: see CMakeLists.txt. Run: adb shell /data/local/tmp/vkcap [--bw]
#include <vulkan/vulkan.h>
#include <android/log.h>

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#define TAG "vkcap"
#define P(...)                          \
    do {                                \
        printf(__VA_ARGS__);            \
        printf("\n");                   \
        fflush(stdout);                 \
        __android_log_print(ANDROID_LOG_INFO, TAG, __VA_ARGS__); \
    } while (0)

static bool g_fail = false;

#define VK_CHECK(x)                                                        \
    do {                                                                   \
        VkResult _r = (x);                                                 \
        if (_r != VK_SUCCESS) {                                            \
            P("  !! %s -> VkResult %d", #x, (int)_r);                      \
            g_fail = true;                                                 \
            return;                                                        \
        }                                                                  \
    } while (0)

// ---------------------------------------------------------------- helpers

static const char* vkResultName(VkResult r) {
    switch (r) {
        case VK_SUCCESS: return "SUCCESS";
        case VK_NOT_READY: return "NOT_READY";
        case VK_TIMEOUT: return "TIMEOUT";
        case VK_EVENT_SET: return "EVENT_SET";
        case VK_EVENT_RESET: return "EVENT_RESET";
        case VK_INCOMPLETE: return "INCOMPLETE";
        case VK_ERROR_OUT_OF_HOST_MEMORY: return "OUT_OF_HOST_MEMORY";
        case VK_ERROR_OUT_OF_DEVICE_MEMORY: return "OUT_OF_DEVICE_MEMORY";
        case VK_ERROR_INITIALIZATION_FAILED: return "INITIALIZATION_FAILED";
        case VK_ERROR_DEVICE_LOST: return "DEVICE_LOST";
        case VK_ERROR_MEMORY_MAP_FAILED: return "MEMORY_MAP_FAILED";
        case VK_ERROR_LAYER_NOT_PRESENT: return "LAYER_NOT_PRESENT";
        case VK_ERROR_EXTENSION_NOT_PRESENT: return "EXTENSION_NOT_PRESENT";
        case VK_ERROR_FEATURE_NOT_PRESENT: return "FEATURE_NOT_PRESENT";
        case VK_ERROR_INCOMPATIBLE_DRIVER: return "INCOMPATIBLE_DRIVER";
        case VK_ERROR_TOO_MANY_OBJECTS: return "TOO_MANY_OBJECTS";
        case VK_ERROR_FORMAT_NOT_SUPPORTED: return "FORMAT_NOT_SUPPORTED";
        case VK_ERROR_SURFACE_LOST_KHR: return "SURFACE_LOST_KHR";
        default: return "OTHER";
    }
}

static std::string versionStr(uint32_t v) {
    char b[64];
    snprintf(b, sizeof(b), "%u.%u.%u", VK_VERSION_MAJOR(v), VK_VERSION_MINOR(v), VK_VERSION_PATCH(v));
    return b;
}

static bool hasExt(const std::vector<VkExtensionProperties>& v, const char* name) {
    for (auto& e : v)
        if (strcmp(e.extensionName, name) == 0) return true;
    return false;
}

struct FmtProbe {
    VkFormat fmt;
    const char* name;
};

static void printFormat(VkPhysicalDevice pd, VkFormat fmt, const char* name) {
    VkFormatProperties fp{};
    vkGetPhysicalDeviceFormatProperties(pd, fmt, &fp);
    const VkFormatFeatureFlags f = fp.optimalTilingFeatures;

    bool sampled = (f & VK_FORMAT_FEATURE_SAMPLED_IMAGE_BIT) != 0;
    bool linear = (f & VK_FORMAT_FEATURE_SAMPLED_IMAGE_FILTER_LINEAR_BIT) != 0;
    bool color = (f & VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BIT) != 0;
    bool blend = (f & VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BLEND_BIT) != 0;
    bool depth = (f & VK_FORMAT_FEATURE_DEPTH_STENCIL_ATTACHMENT_BIT) != 0;
    bool storage = (f & VK_FORMAT_FEATURE_STORAGE_IMAGE_BIT) != 0;
    bool linearFilter = (f & VK_FORMAT_FEATURE_SAMPLED_IMAGE_FILTER_MINMAX_BIT) != 0;

    P("  %-38s sampled=%d linear=%d color=%d blend=%d depth=%d storage=%d minmax=%d",
      name, sampled, linear, color, blend, depth, storage, linearFilter);
}

static uint32_t findMemoryType(VkPhysicalDevice pd, uint32_t typeBits, VkMemoryPropertyFlags want) {
    VkPhysicalDeviceMemoryProperties mp{};
    vkGetPhysicalDeviceMemoryProperties(pd, &mp);
    for (uint32_t i = 0; i < mp.memoryTypeCount; ++i) {
        if ((typeBits & (1u << i)) && (mp.memoryTypes[i].propertyFlags & want) == want) return i;
    }
    for (uint32_t i = 0; i < mp.memoryTypeCount; ++i)
        if (typeBits & (1u << i)) return i;
    return 0;
}

// ---------------------------------------------------------------- bandwidth

static void runBandwidth(VkPhysicalDevice pd, uint32_t qfam, const VkPhysicalDeviceProperties& props) {
    P("");
    P("================ BANDWIDTH TEST ================");

    float prio = 1.0f;
    VkDeviceQueueCreateInfo qci{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
    qci.queueFamilyIndex = qfam;
    qci.queueCount = 1;
    qci.pQueuePriorities = &prio;

    VkDeviceCreateInfo dci{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
    dci.queueCreateInfoCount = 1;
    dci.pQueueCreateInfos = &qci;

    VkDevice dev = VK_NULL_HANDLE;
    VkResult r = vkCreateDevice(pd, &dci, nullptr, &dev);
    if (r != VK_SUCCESS) {
        P("  device create failed: %s", vkResultName(r));
        return;
    }
    VkQueue q = VK_NULL_HANDLE;
    vkGetDeviceQueue(dev, qfam, 0, &q);

    const VkDeviceSize SZ = 128ull << 20;  // 128 MiB per buffer
    const int COPIES = 48;                 // 12 GiB of traffic

    VkBuffer bufs[2]{};
    VkDeviceMemory mems[2]{};

    for (int i = 0; i < 2; ++i) {
        VkBufferCreateInfo bci{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bci.size = SZ;
        bci.usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        bci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
        if (vkCreateBuffer(dev, &bci, nullptr, &bufs[i]) != VK_SUCCESS) {
            P("  buffer create failed");
            vkDestroyDevice(dev, nullptr);
            return;
        }
        VkMemoryRequirements mr{};
        vkGetBufferMemoryRequirements(dev, bufs[i], &mr);
        uint32_t mt = findMemoryType(pd, mr.memoryTypeBits,
                                     VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
        VkMemoryAllocateInfo mai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        mai.allocationSize = mr.size;
        mai.memoryTypeIndex = mt;
        if (vkAllocateMemory(dev, &mai, nullptr, &mems[i]) != VK_SUCCESS) {
            P("  alloc failed (%llu bytes)", (unsigned long long)mr.size);
            vkDestroyDevice(dev, nullptr);
            return;
        }
        vkBindBufferMemory(dev, bufs[i], mems[i], 0);
    }

    VkCommandPoolCreateInfo pci{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
    pci.queueFamilyIndex = qfam;
    pci.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
    VkCommandPool pool = VK_NULL_HANDLE;
    vkCreateCommandPool(dev, &pci, nullptr, &pool);

    VkCommandBufferAllocateInfo cbi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
    cbi.commandPool = pool;
    cbi.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    cbi.commandBufferCount = 1;
    VkCommandBuffer cb = VK_NULL_HANDLE;
    vkAllocateCommandBuffers(dev, &cbi, &cb);

    VkFenceCreateInfo fci{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    VkFence fence = VK_NULL_HANDLE;
    vkCreateFence(dev, &fci, nullptr, &fence);

    const bool canTs = props.limits.timestampPeriod > 0.0f;
    VkQueryPool qp = VK_NULL_HANDLE;
    if (canTs) {
        VkQueryPoolCreateInfo qpci{VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO};
        qpci.queryType = VK_QUERY_TYPE_TIMESTAMP;
        qpci.queryCount = 2;
        vkCreateQueryPool(dev, &qpci, nullptr, &qp);
    }

    auto run = [&](const char* label, bool fill) {
        // warmup
        for (int w = 0; w < 2; ++w) {
            vkResetCommandBuffer(cb, 0);
            VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
            bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
            vkBeginCommandBuffer(cb, &bi);
            if (fill) {
                vkCmdFillBuffer(cb, bufs[0], 0, SZ, 0xA5A5A5A5u);
            } else {
                VkBufferCopy bc{};
                bc.size = SZ;
                for (int i = 0; i < COPIES; ++i) vkCmdCopyBuffer(cb, bufs[0], bufs[1], 1, &bc);
            }
            vkEndCommandBuffer(cb);
            VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
            si.commandBufferCount = 1;
            si.pCommandBuffers = &cb;
            vkQueueSubmit(q, 1, &si, fence);
            vkWaitForFences(dev, 1, &fence, VK_TRUE, UINT64_MAX);
            vkResetFences(dev, 1, &fence);
        }

        double ms = 0.0;
        if (canTs) {
            vkResetCommandBuffer(cb, 0);
            VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
            bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
            vkBeginCommandBuffer(cb, &bi);
            vkCmdResetQueryPool(cb, qp, 0, 2);
            vkCmdWriteTimestamp(cb, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, qp, 0);
            if (fill) {
                vkCmdFillBuffer(cb, bufs[0], 0, SZ, 0x5A5A5A5Au);
            } else {
                VkBufferCopy bc{};
                bc.size = SZ;
                for (int i = 0; i < COPIES; ++i) vkCmdCopyBuffer(cb, bufs[0], bufs[1], 1, &bc);
            }
            vkCmdWriteTimestamp(cb, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, qp, 1);
            vkEndCommandBuffer(cb);
            VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
            si.commandBufferCount = 1;
            si.pCommandBuffers = &cb;
            vkQueueSubmit(q, 1, &si, fence);
            vkWaitForFences(dev, 1, &fence, VK_TRUE, UINT64_MAX);
            vkResetFences(dev, 1, &fence);

            uint64_t ts[2]{};
            vkGetQueryPoolResults(dev, qp, 0, 2, sizeof(ts), ts, sizeof(uint64_t),
                                  VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WAIT_BIT);
            double ns = double(ts[1] - ts[0]) * double(props.limits.timestampPeriod);
            ms = ns / 1e6;
        } else {
            auto t0 = std::chrono::high_resolution_clock::now();
            vkResetCommandBuffer(cb, 0);
            VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
            bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
            vkBeginCommandBuffer(cb, &bi);
            if (fill) {
                vkCmdFillBuffer(cb, bufs[0], 0, SZ, 0x5A5A5A5Au);
            } else {
                VkBufferCopy bc{};
                bc.size = SZ;
                for (int i = 0; i < COPIES; ++i) vkCmdCopyBuffer(cb, bufs[0], bufs[1], 1, &bc);
            }
            vkEndCommandBuffer(cb);
            VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
            si.commandBufferCount = 1;
            si.pCommandBuffers = &cb;
            vkQueueSubmit(q, 1, &si, fence);
            vkWaitForFences(dev, 1, &fence, VK_TRUE, UINT64_MAX);
            vkResetFences(dev, 1, &fence);
            auto t1 = std::chrono::high_resolution_clock::now();
            ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        }

        const double bytes = fill ? double(SZ) : double(SZ) * COPIES * 2.0;
        const double gbs = (bytes / 1e9) / (ms / 1000.0);
        P("  %-18s %8.1f ms   %8.2f GB/s   (%s)", label, ms, gbs,
          canTs ? "GPU timestamp" : "wall clock");
    };

    run("copy 128MiB x48", false);
    run("fill 128MiB", true);

    if (qp) vkDestroyQueryPool(dev, qp, nullptr);
    vkDestroyFence(dev, fence, nullptr);
    vkDestroyCommandPool(dev, pool, nullptr);
    vkFreeMemory(dev, mems[0], nullptr);
    vkFreeMemory(dev, mems[1], nullptr);
    vkDestroyBuffer(dev, bufs[0], nullptr);
    vkDestroyBuffer(dev, bufs[1], nullptr);
    vkDestroyDevice(dev, nullptr);
    P("================================================");
}

// ---------------------------------------------------------------- main

int main(int argc, char** argv) {
    bool wantBw = false;
    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--bw") == 0) wantBw = true;
    }

    P("================================================");
    P(" vkcap - Adreno capability probe");
    P("================================================");

    // instance
    uint32_t instExtCount = 0;
    vkEnumerateInstanceExtensionProperties(nullptr, &instExtCount, nullptr);
    std::vector<VkExtensionProperties> instExts(instExtCount);
    vkEnumerateInstanceExtensionProperties(nullptr, &instExtCount, instExts.data());

    uint32_t layerCount = 0;
    vkEnumerateInstanceLayerProperties(&layerCount, nullptr);
    std::vector<VkLayerProperties> layers(layerCount);
    vkEnumerateInstanceLayerProperties(&layerCount, layers.data());

    P("instance extensions: %u", instExtCount);
    for (auto& e : instExts) P("  inst-ext %s (rev %u)", e.extensionName, e.specVersion);
    P("instance layers: %u", layerCount);
    for (auto& l : layers) P("  layer %s", l.layerName);

    VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
    app.pApplicationName = "vkcap";
    app.applicationVersion = 1;
    app.pEngineName = "none";
    app.engineVersion = 1;
    app.apiVersion = VK_API_VERSION_1_1;

    VkInstanceCreateInfo ici{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
    ici.pApplicationInfo = &app;

    VkInstance inst = VK_NULL_HANDLE;
    VkResult r = vkCreateInstance(&ici, nullptr, &inst);
    if (r != VK_SUCCESS) {
        P("vkCreateInstance failed: %s", vkResultName(r));
        return 1;
    }

    uint32_t pdCount = 0;
    vkEnumeratePhysicalDevices(inst, &pdCount, nullptr);
    if (pdCount == 0) {
        P("no Vulkan physical devices");
        vkDestroyInstance(inst, nullptr);
        return 1;
    }
    std::vector<VkPhysicalDevice> pds(pdCount);
    vkEnumeratePhysicalDevices(inst, &pdCount, pds.data());
    P("physical devices: %u", pdCount);

    for (uint32_t di = 0; di < pdCount; ++di) {
        VkPhysicalDevice pd = pds[di];
        VkPhysicalDeviceProperties props{};
        vkGetPhysicalDeviceProperties(pd, &props);

        P("");
        P("============ DEVICE %u ============", di);
        P("name           : %s", props.deviceName);
        P("apiVersion     : %s", versionStr(props.apiVersion).c_str());
        P("driverVersion  : 0x%08x", props.driverVersion);
        P("vendorID       : 0x%04x", props.vendorID);
        P("deviceID       : 0x%04x", props.deviceID);
        P("deviceType     : %d", (int)props.deviceType);
        P("maxColorAttachments   : %u", props.limits.maxColorAttachments);
        P("maxComputeWorkGroup   : %u x %u x %u",
          props.limits.maxComputeWorkGroupCount[0],
          props.limits.maxComputeWorkGroupCount[1],
          props.limits.maxComputeWorkGroupCount[2]);
        P("maxComputeInvocations : %u", props.limits.maxComputeWorkGroupInvocations);
        P("maxComputeShared      : %u", props.limits.maxComputeSharedMemorySize);
        P("maxImageDimension2D   : %u", props.limits.maxImageDimension2D);
        P("maxSamplerAnisotropy  : %.2f", props.limits.maxSamplerAnisotropy);
        P("timestampPeriod       : %.3f ns", props.limits.timestampPeriod);
        P("timestampValidBits    : %u", props.limits.timestampComputeAndGraphics);
        P("bufferImageGranularity: %llu", (unsigned long long)props.limits.bufferImageGranularity);
        P("nonCoherentAtomSize   : %llu", (unsigned long long)props.limits.nonCoherentAtomSize);

        // subgroup (Vulkan 1.1 core)
        VkPhysicalDeviceSubgroupProperties sg{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_PROPERTIES};
        VkPhysicalDeviceProperties2 p2{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2};
        p2.pNext = &sg;
        vkGetPhysicalDeviceProperties2(pd, &p2);
        P("subgroupSize          : %u", sg.subgroupSize);
        P("subgroupStages        : 0x%08x", sg.supportedStages);
        P("subgroupOps           : 0x%08x", sg.supportedOperations);
        P("subgroupQuadOps       : %u", sg.quadOperationsInAllStages);

        // extensions
        uint32_t ec = 0;
        vkEnumerateDeviceExtensionProperties(pd, nullptr, &ec, nullptr);
        std::vector<VkExtensionProperties> exts(ec);
        vkEnumerateDeviceExtensionProperties(pd, nullptr, &ec, exts.data());
        P("device extensions     : %u", ec);

        const char* interesting[] = {
            "VK_EXT_mesh_shader",
            "VK_KHR_buffer_device_address",
            "VK_EXT_descriptor_indexing",
            "VK_KHR_dynamic_rendering",
            "VK_GOOGLE_display_timing",
            "VK_EXT_subgroup_size_control",
            "VK_EXT_texture_compression_astc_hdr",
            "VK_KHR_shader_float16_int8",
            "VK_KHR_16bit_storage",
            "VK_KHR_8bit_storage",
            "VK_KHR_imageless_framebuffer",
            "VK_EXT_host_query_reset",
            "VK_KHR_sampler_ycbcr_conversion",
            "VK_KHR_maintenance1",
            "VK_KHR_maintenance2",
            "VK_KHR_maintenance3",
            "VK_KHR_create_renderpass2",
            "VK_KHR_depth_stencil_resolve",
            "VK_EXT_scalar_block_layout",
            "VK_KHR_vulkan_memory_model",
            "VK_EXT_memory_budget",
            "VK_EXT_memory_priority",
            "VK_KHR_performance_query",
            "VK_ANDROID_external_memory_android_hardware_buffer",
        };
        for (auto n : interesting)
            P("  %-52s %s", n, hasExt(exts, n) ? "YES" : "no");

        // queue families
        uint32_t qc = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(pd, &qc, nullptr);
        std::vector<VkQueueFamilyProperties> qfs(qc);
        vkGetPhysicalDeviceQueueFamilyProperties(pd, &qc, qfs.data());
        P("queue families: %u", qc);
        for (uint32_t i = 0; i < qc; ++i) {
            P("  qf%u flags=0x%02x count=%u tsBits=%u",
              i, qfs[i].queueFlags, qfs[i].queueCount, qfs[i].timestampValidBits);
        }

        // memory
        VkPhysicalDeviceMemoryProperties mp{};
        vkGetPhysicalDeviceMemoryProperties(pd, &mp);
        P("memory heaps: %u  types: %u", mp.memoryHeapCount, mp.memoryTypeCount);
        for (uint32_t i = 0; i < mp.memoryHeapCount; ++i) {
            P("  heap%u size=%.1f MiB flags=0x%02x", i,
              mp.memoryHeaps[i].size / (1024.0 * 1024.0), mp.memoryHeaps[i].flags);
        }
        for (uint32_t i = 0; i < mp.memoryTypeCount; ++i) {
            P("  type%u heap=%u flags=0x%02x", i, mp.memoryTypes[i].heapIndex,
              mp.memoryTypes[i].propertyFlags);
        }

        // formats
        P("");
        P("---- formats (optimal tiling) ----");
        struct FP { VkFormat f; const char* n; } fmts[] = {
            {VK_FORMAT_BC1_RGBA_UNORM_BLOCK, "BC1_RGBA_UNORM"},
            {VK_FORMAT_BC1_RGBA_SRGB_BLOCK, "BC1_RGBA_SRGB"},
            {VK_FORMAT_BC3_UNORM_BLOCK, "BC3_UNORM"},
            {VK_FORMAT_BC4_UNORM_BLOCK, "BC4_UNORM"},
            {VK_FORMAT_BC5_UNORM_BLOCK, "BC5_UNORM"},
            {VK_FORMAT_BC6H_UFLOAT_BLOCK, "BC6H_UFLOAT"},
            {VK_FORMAT_BC7_UNORM_BLOCK, "BC7_UNORM"},
            {VK_FORMAT_BC7_SRGB_BLOCK, "BC7_SRGB"},
            {VK_FORMAT_ASTC_4x4_UNORM_BLOCK, "ASTC_4x4_UNORM"},
            {VK_FORMAT_ASTC_6x6_UNORM_BLOCK, "ASTC_6x6_UNORM"},
            {VK_FORMAT_ASTC_6x6_SRGB_BLOCK, "ASTC_6x6_SRGB"},
            {VK_FORMAT_ASTC_8x8_UNORM_BLOCK, "ASTC_8x8_UNORM"},
            {VK_FORMAT_A2B10G10R10_UNORM_PACK32, "A2B10G10R10_UNORM"},
            {VK_FORMAT_B10G11R11_UFLOAT_PACK32, "B10G11R11_UFLOAT"},
            {VK_FORMAT_R16G16_SFLOAT, "R16G16_SFLOAT"},
            {VK_FORMAT_R16G16B16A16_SFLOAT, "R16G16B16A16_SFLOAT"},
            {VK_FORMAT_R8G8B8A8_UNORM, "R8G8B8A8_UNORM"},
            {VK_FORMAT_D32_SFLOAT, "D32_SFLOAT"},
            {VK_FORMAT_D24_UNORM_S8_UINT, "D24_UNORM_S8_UINT"},
        };
        for (auto& f : fmts) printFormat(pd, f.f, f.n);

        // pick a queue family for bw
        uint32_t bwQ = UINT32_MAX;
        for (uint32_t i = 0; i < qc; ++i) {
            if (qfs[i].queueFlags & VK_QUEUE_TRANSFER_BIT) { bwQ = i; break; }
        }
        if (bwQ == UINT32_MAX)
            for (uint32_t i = 0; i < qc; ++i)
                if (qfs[i].queueFlags & VK_QUEUE_GRAPHICS_BIT) { bwQ = i; break; }

        if (wantBw && bwQ != UINT32_MAX) runBandwidth(pd, bwQ, props);
    }

    vkDestroyInstance(inst, nullptr);
    P("");
    P("done (fail=%d)", g_fail ? 1 : 0);
    return 0;
}
