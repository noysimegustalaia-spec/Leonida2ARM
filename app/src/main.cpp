// Phase 0 Day 1-2: Android + Vulkan swapchain + 1 frame in flight + 30 fps pacing
// Build: NativeActivity (no Gradle needed). GameActivity is the production path.
#include <android/api-level.h>
#include <android/choreographer.h>
#include <android/log.h>
#include <android/native_window.h>
#include <android_native_app_glue.h>
#include <dlfcn.h>
#include <sys/system_properties.h>
#include <vulkan/vulkan.h>
#include <vulkan/vulkan_android.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <thread>
#include <vector>

#include "frame.h"
#include "renderpass.h"
#include "renderer.h"

#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, "phase0", __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, "phase0", __VA_ARGS__)

// ---- vsync reference for the pacer ---------------------------------------
// The callback runs on this thread's looper, so the atomic is only a safety
// net; frameTimeNanos is the panel's CLOCK_MONOTONIC instant either way.
static std::atomic<int64_t> g_vsyncNs{0};

static void vsyncTick(int64_t frameTimeNanos, void* data) {
    g_vsyncNs.store(frameTimeNanos, std::memory_order_relaxed);
    AChoreographer_postFrameCallback64((AChoreographer*)data, vsyncTick, data);
}

// ---- validation layer plumbing -------------------------------------------
static VkDebugReportCallbackEXT g_dbgReport = VK_NULL_HANDLE;

static VKAPI_ATTR VkBool32 VKAPI_CALL debugReportCb(
    VkDebugReportFlagsEXT flags, VkDebugReportObjectTypeEXT /*objType*/,
    uint64_t /*obj*/, size_t /*location*/, int32_t code,
    const char* layerPrefix, const char* msg, void* /*userData*/) {
    int prio = (flags & VK_DEBUG_REPORT_ERROR_BIT_EXT)   ? ANDROID_LOG_ERROR
             : (flags & VK_DEBUG_REPORT_WARNING_BIT_EXT) ? ANDROID_LOG_WARN
                                                         : ANDROID_LOG_INFO;
    __android_log_print(prio, "vkval", "[%s] code=%d %s",
                        layerPrefix ? layerPrefix : "?", (int)code, msg);
    return VK_FALSE;
}

static constexpr uint32_t kRenderW = 1067;
static constexpr uint32_t kRenderH = 480;
static constexpr double   kTargetMs = 1000.0 / 30.0;
// How long before the target vsync the GPU work must be finished. Covers the
// pacer's own wake-up jitter, the fence wait and the CPU command recording
// that happens between the wake and the submit. Finishing earlier costs no
// latency: the image waits for the same vsync either way.
// The panel is 90 Hz and the frame is aimed at every 3rd vsync (33.27 ms).
// The GPU has to be done early enough that the compositor can still latch the
// buffer for that vsync; 2.5 ms was too tight (14% of frames slipped to a 4th
// refresh) and the slip cost more than the extra headroom does.
static constexpr double   kPacerMarginMs = 9.0;

struct App {
    android_app* app = nullptr;

    VkInstance       inst = VK_NULL_HANDLE;
    VkSurfaceKHR     surface = VK_NULL_HANDLE;
    VkPhysicalDevice pd = VK_NULL_HANDLE;
    VkDevice         dev = VK_NULL_HANDLE;
    VkQueue          queue = VK_NULL_HANDLE;
    uint32_t         qfam = 0;
    VkSwapchainKHR   swapchain = VK_NULL_HANDLE;
    VkFormat         format = VK_FORMAT_B8G8R8A8_UNORM;
    VkExtent2D       extent{};
    std::vector<VkImage> images;
    std::vector<VkImageView> views;
    std::vector<VkFramebuffer> fbs;
    VkRenderPass     rp = VK_NULL_HANDLE;
    FrameLoop        loop;
    Renderer         renderer;
    bool             rendererReady = false;
    double           startMs = 0.0;
    float            tsPeriod = 1.0f;

    std::vector<double> samples;
    std::vector<double> frameMs;   // raw per-frame wall deltas, rolling window
    double prevWall = 0.0;
    double acc = 0.0;
    int    accN = 0;
    double t0 = 0.0;
    uint64_t frameCount = 0;
    double   lastWall = 0.0;

    bool ready = false;
};

static double nowMs() {
    using namespace std::chrono;
    return duration<double, std::milli>(steady_clock::now().time_since_epoch()).count();
}

// Sleep most of the way, then spin the last 100 us so the wake-up is not at
// the mercy of the scheduler's timer slack.
static void sleepUntilMs(double t) {
    double now = nowMs();
    if (t <= now) return;
    double sleepMs = t - now;
    if (sleepMs > 0.2) {
        std::this_thread::sleep_for(std::chrono::duration<double, std::milli>(sleepMs - 0.1));
    }
    while (nowMs() < t) { /* spin */ }
}

static void destroySwapchain(App& a) {
    if (a.dev == VK_NULL_HANDLE) return;
    a.renderer.destroyPresentPipeline();
    for (auto fb : a.fbs) vkDestroyFramebuffer(a.dev, fb, nullptr);
    for (auto v : a.views) vkDestroyImageView(a.dev, v, nullptr);
    a.fbs.clear();
    a.views.clear();
    a.images.clear();
    if (a.rp) vkDestroyRenderPass(a.dev, a.rp, nullptr);
    a.rp = VK_NULL_HANDLE;
    if (a.swapchain) vkDestroySwapchainKHR(a.dev, a.swapchain, nullptr);
    a.swapchain = VK_NULL_HANDLE;
}

static bool createSwapchain(App& a) {
    VkSurfaceCapabilitiesKHR caps{};
    vkGetPhysicalDeviceSurfaceCapabilitiesKHR(a.pd, a.surface, &caps);

    uint32_t fmtCount = 0;
    vkGetPhysicalDeviceSurfaceFormatsKHR(a.pd, a.surface, &fmtCount, nullptr);
    std::vector<VkSurfaceFormatKHR> fmts(fmtCount);
    vkGetPhysicalDeviceSurfaceFormatsKHR(a.pd, a.surface, &fmtCount, fmts.data());

    VkSurfaceFormatKHR chosen = fmts[0];
    for (auto& f : fmts) {
        if ((f.format == VK_FORMAT_B8G8R8A8_UNORM || f.format == VK_FORMAT_R8G8B8A8_UNORM) &&
            f.colorSpace == VK_COLOR_SPACE_SRGB_NONLINEAR_KHR) {
            chosen = f;
            break;
        }
    }
    a.format = chosen.format;

    a.extent = caps.currentExtent;
    if (a.extent.width == UINT32_MAX) {
        a.extent.width  = std::clamp(a.extent.width,  caps.minImageExtent.width,  caps.maxImageExtent.width);
        a.extent.height = std::clamp(a.extent.height, caps.minImageExtent.height, caps.maxImageExtent.height);
    }

    // 2 images. If the driver refuses, fall back to its minimum (usually 3).
    uint32_t want = 2;
    if (want < caps.minImageCount) want = caps.minImageCount;
    if (caps.maxImageCount && want > caps.maxImageCount) want = caps.maxImageCount;

    VkSwapchainCreateInfoKHR sci{VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR};
    sci.surface = a.surface;
    sci.minImageCount = want;
    sci.imageFormat = chosen.format;
    sci.imageColorSpace = chosen.colorSpace;
    sci.imageExtent = a.extent;
    sci.imageArrayLayers = 1;
    sci.imageUsage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT;
    sci.imageSharingMode = VK_SHARING_MODE_EXCLUSIVE;
    // Android reports currentTransform = ROTATE_90 because the panel is natively
    // portrait while we render landscape. preTransform tells the presentation
    // engine which rotation we have ALREADY baked into the image. We render an
    // unrotated landscape image, so we must declare IDENTITY and let the
    // compositor apply the 90 degree rotation. Declaring currentTransform here
    // (the previous behaviour) promised a pre-rotated image we never produced,
    // which is exactly why the scene appeared rotated 90 degrees on screen.
    sci.preTransform = VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
    if (!(caps.supportedTransforms & VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR)) {
        LOGE("IDENTITY transform unsupported, falling back to currentTransform");
        // The app already renders in the surface's landscape orientation, so ask the
    // presentation engine for no extra rotation. Setting this to currentTransform
    // (ROTATE_90 on this panel) makes the compositor rotate the image 90 degrees,
    // which is what produced the transposed terrain.
    sci.preTransform = VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
    }
    // Adreno 642L only advertises INHERIT; honour whatever the surface allows.
    if (caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR)
        sci.compositeAlpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
    else if (caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_INHERIT_BIT_KHR)
        sci.compositeAlpha = VK_COMPOSITE_ALPHA_INHERIT_BIT_KHR;
    else if (caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_PRE_MULTIPLIED_BIT_KHR)
        sci.compositeAlpha = VK_COMPOSITE_ALPHA_PRE_MULTIPLIED_BIT_KHR;
    else
        sci.compositeAlpha = VK_COMPOSITE_ALPHA_POST_MULTIPLIED_BIT_KHR;
    sci.presentMode = VK_PRESENT_MODE_FIFO_KHR;
    sci.clipped = VK_TRUE;
    sci.oldSwapchain = VK_NULL_HANDLE;

    if (vkCreateSwapchainKHR(a.dev, &sci, nullptr, &a.swapchain) != VK_SUCCESS) {
        LOGE("vkCreateSwapchainKHR failed");
        return false;
    }

    uint32_t n = 0;
    vkGetSwapchainImagesKHR(a.dev, a.swapchain, &n, nullptr);
    a.images.resize(n);
    vkGetSwapchainImagesKHR(a.dev, a.swapchain, &n, a.images.data());

    a.views.resize(n);
    for (uint32_t i = 0; i < n; ++i) {
        VkImageViewCreateInfo vci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        vci.image = a.images[i];
        vci.viewType = VK_IMAGE_VIEW_TYPE_2D;
        vci.format = a.format;
        vci.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        vci.subresourceRange.levelCount = 1;
        vci.subresourceRange.layerCount = 1;
        vkCreateImageView(a.dev, &vci, nullptr, &a.views[i]);
    }

    VkAttachmentDescription att{};
    att.format = a.format;
    att.samples = VK_SAMPLE_COUNT_1_BIT;
    att.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
    att.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    att.stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    att.stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    att.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    att.finalLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;

    VkAttachmentReference ref{0, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkSubpassDescription sub{};
    sub.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
    sub.colorAttachmentCount = 1;
    sub.pColorAttachments = &ref;

    VkSubpassDependency dep{};
    dep.srcSubpass = VK_SUBPASS_EXTERNAL;
    dep.dstSubpass = 0;
    dep.srcStageMask = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
    dep.dstStageMask = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
    dep.dstAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT;

    VkRenderPassCreateInfo rpci{VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO};
    rpci.attachmentCount = 1;
    rpci.pAttachments = &att;
    rpci.subpassCount = 1;
    rpci.pSubpasses = &sub;
    rpci.dependencyCount = 1;
    rpci.pDependencies = &dep;
    if (vkCreateRenderPass(a.dev, &rpci, nullptr, &a.rp) != VK_SUCCESS) return false;

    a.fbs.resize(n);
    for (uint32_t i = 0; i < n; ++i) {
        VkFramebufferCreateInfo fci{VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO};
        fci.renderPass = a.rp;
        fci.attachmentCount = 1;
        fci.pAttachments = &a.views[i];
        fci.width = a.extent.width;
        fci.height = a.extent.height;
        fci.layers = 1;
        vkCreateFramebuffer(a.dev, &fci, nullptr, &a.fbs[i]);
    }

    LOGI("swapchain: %ux%u fmt=%d images=%u (caps min=%u max=%u)",
         a.extent.width, a.extent.height, (int)a.format, n,
         caps.minImageCount, caps.maxImageCount);
    LOGI("surface: currentTransform=0x%x supportedTransforms=0x%x compositeAlpha=0x%x",
         (unsigned)caps.currentTransform, (unsigned)caps.supportedTransforms,
         (unsigned)caps.supportedCompositeAlpha);
    return true;
}

static bool initVulkan(App& a) {
    VkApplicationInfo ai{VK_STRUCTURE_TYPE_APPLICATION_INFO};
    ai.pApplicationName = "gta6-phase0";
    ai.apiVersion = VK_API_VERSION_1_1;

    // instance extensions: surface + android surface (+ debug report if present)
    uint32_t iec = 0;
    vkEnumerateInstanceExtensionProperties(nullptr, &iec, nullptr);
    std::vector<VkExtensionProperties> iexts(iec);
    vkEnumerateInstanceExtensionProperties(nullptr, &iec, iexts.data());
    bool hasDebugReport = false;
    for (auto& e : iexts)
        if (strcmp(e.extensionName, VK_EXT_DEBUG_REPORT_EXTENSION_NAME) == 0) hasDebugReport = true;

    std::vector<const char*> instExt = {
        VK_KHR_SURFACE_EXTENSION_NAME, VK_KHR_ANDROID_SURFACE_EXTENSION_NAME};
    if (hasDebugReport) instExt.push_back(VK_EXT_DEBUG_REPORT_EXTENSION_NAME);

    // validation layer: enable when the .so is bundled and visible to the loader
    uint32_t lc = 0;
    vkEnumerateInstanceLayerProperties(&lc, nullptr);
    std::vector<VkLayerProperties> lav(lc);
    vkEnumerateInstanceLayerProperties(&lc, lav.data());
    const char* kValidation = "VK_LAYER_KHRONOS_validation";
    bool haveValidation = false;
    for (auto& l : lav) {
        LOGI("instance layer: %s", l.layerName);
        if (strcmp(l.layerName, kValidation) == 0) haveValidation = true;
    }

    // Validation is opt-in: debug.phase0.validation=1 enables it. The layer
    // costs several ms per frame, so the demo build runs without it.
    char vprop[PROP_VALUE_MAX] = {0};
    __system_property_get("debug.phase0.validation", vprop);
    const bool wantValidation = (vprop[0] == '1' && vprop[1] == '\0');

    std::vector<const char*> layers;
    if (haveValidation && wantValidation) layers.push_back(kValidation);
    LOGI("validation layer: %s",
         !haveValidation ? "not found"
                         : (wantValidation ? "ENABLED" : "off (opt-in)"));

    VkInstanceCreateInfo ici{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
    ici.pApplicationInfo = &ai;
    ici.enabledExtensionCount = (uint32_t)instExt.size();
    ici.ppEnabledExtensionNames = instExt.data();
    ici.enabledLayerCount = (uint32_t)layers.size();
    ici.ppEnabledLayerNames = layers.empty() ? nullptr : layers.data();

    if (vkCreateInstance(&ici, nullptr, &a.inst) != VK_SUCCESS) return false;

    if (haveValidation && hasDebugReport) {
        auto createDbg = (PFN_vkCreateDebugReportCallbackEXT)
            vkGetInstanceProcAddr(a.inst, "vkCreateDebugReportCallbackEXT");
        if (createDbg) {
            VkDebugReportCallbackCreateInfoEXT dci{
                VK_STRUCTURE_TYPE_DEBUG_REPORT_CALLBACK_CREATE_INFO_EXT};
            dci.flags = VK_DEBUG_REPORT_ERROR_BIT_EXT | VK_DEBUG_REPORT_WARNING_BIT_EXT |
                        VK_DEBUG_REPORT_PERFORMANCE_WARNING_BIT_EXT;
            dci.pfnCallback = debugReportCb;
            if (createDbg(a.inst, &dci, nullptr, &g_dbgReport) == VK_SUCCESS)
                LOGI("debug report callback installed");
        }
    }

    VkAndroidSurfaceCreateInfoKHR asci{VK_STRUCTURE_TYPE_ANDROID_SURFACE_CREATE_INFO_KHR};
    asci.window = a.app->window;
    if (vkCreateAndroidSurfaceKHR(a.inst, &asci, nullptr, &a.surface) != VK_SUCCESS) return false;

    uint32_t n = 0;
    vkEnumeratePhysicalDevices(a.inst, &n, nullptr);
    if (n == 0) return false;
    std::vector<VkPhysicalDevice> pds(n);
    vkEnumeratePhysicalDevices(a.inst, &n, pds.data());
    a.pd = pds[0];

    VkPhysicalDeviceProperties props{};
    vkGetPhysicalDeviceProperties(a.pd, &props);
    a.tsPeriod = props.limits.timestampPeriod;

    uint32_t qn = 0;
    vkGetPhysicalDeviceQueueFamilyProperties(a.pd, &qn, nullptr);
    std::vector<VkQueueFamilyProperties> qfs(qn);
    vkGetPhysicalDeviceQueueFamilyProperties(a.pd, &qn, qfs.data());

    bool found = false;
    for (uint32_t i = 0; i < qn; ++i) {
        VkBool32 present = VK_FALSE;
        vkGetPhysicalDeviceSurfaceSupportKHR(a.pd, i, a.surface, &present);
        if ((qfs[i].queueFlags & VK_QUEUE_GRAPHICS_BIT) && present) {
            a.qfam = i;
            found = true;
            break;
        }
    }
    if (!found) return false;

    float prio = 1.0f;
    VkDeviceQueueCreateInfo qci{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
    qci.queueFamilyIndex = a.qfam;
    qci.queueCount = 1;
    qci.pQueuePriorities = &prio;

    // VK_GOOGLE_display_timing lets the pacer lock to the real vsync grid.
    // Without it the 33.33 ms clock has an arbitrary phase against the panel
    // and ~40% of frames land one refresh late.
    bool haveDisplayTiming = false;
    {
        uint32_t en = 0;
        if (vkEnumerateDeviceExtensionProperties(a.pd, nullptr, &en, nullptr) == VK_SUCCESS && en) {
            std::vector<VkExtensionProperties> avail(en);
            if (vkEnumerateDeviceExtensionProperties(a.pd, nullptr, &en, avail.data()) == VK_SUCCESS) {
                for (const auto& e : avail) {
                    if (!strcmp(e.extensionName, VK_GOOGLE_DISPLAY_TIMING_EXTENSION_NAME))
                        haveDisplayTiming = true;
                }
            }
        }
    }

    const char* devExt[2] = {VK_KHR_SWAPCHAIN_EXTENSION_NAME,
                             VK_GOOGLE_DISPLAY_TIMING_EXTENSION_NAME};
    VkDeviceCreateInfo dci{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
    dci.queueCreateInfoCount = 1;
    dci.pQueueCreateInfos = &qci;
    dci.enabledExtensionCount = haveDisplayTiming ? 2u : 1u;
    dci.ppEnabledExtensionNames = devExt;

    if (vkCreateDevice(a.pd, &dci, nullptr, &a.dev) != VK_SUCCESS) return false;
    vkGetDeviceQueue(a.dev, a.qfam, 0, &a.queue);

    LOGI("device: %s api=%u.%u.%u tsPeriod=%.3f",
         props.deviceName,
         VK_VERSION_MAJOR(props.apiVersion),
         VK_VERSION_MINOR(props.apiVersion),
         VK_VERSION_PATCH(props.apiVersion),
         props.limits.timestampPeriod);

    if (!createSwapchain(a)) return false;
    if (!a.loop.init(a.dev, a.swapchain, a.queue, a.qfam, a.tsPeriod,
                     (uint32_t)a.images.size())) return false;
    {
        char pv[PROP_VALUE_MAX] = {0};
        __system_property_get("debug.phase0.pacer", pv);
        if (pv[0] == '0') a.loop.lockEnabled = false;
    }
    LOGI("pacer: %s refresh=%.3f ms",
         (a.loop.vsyncLocked() && a.loop.lockEnabled) ? "vsync-locked" : "free-running",
         a.loop.refreshIntervalMs());

    if (!a.rendererReady) {
        if (!a.renderer.create(a.dev, a.pd, a.queue, a.qfam, kRenderW, kRenderH)) {
            LOGE("renderer.create failed");
            return false;
        }
        a.rendererReady = true;
    }
    if (!a.renderer.createPresentPipeline(a.rp, a.extent)) {
        LOGE("present pipeline failed");
        return false;
    }

    a.startMs = nowMs();
    a.ready = true;
    return true;
}

static void renderFrame(App& a) {
    if (!a.ready) return;

    if (!a.loop.begin()) {
        LOGE("loop.begin() failed - recreating swapchain");
        vkDeviceWaitIdle(a.dev);
        a.loop.shutdown();
        destroySwapchain(a);
        if (!createSwapchain(a)) return;
        if (!a.loop.init(a.dev, a.swapchain, a.queue, a.qfam, a.tsPeriod,
                         (uint32_t)a.images.size())) return;
        if (!a.renderer.createPresentPipeline(a.rp, a.extent)) return;
        return;
    }

    float t = (float)((nowMs() - a.startMs) * 0.001);
    float aspect = (float)a.extent.width / (float)a.extent.height;
    a.renderer.updateFrame(t, aspect);
    a.renderer.recordShadow(a.loop.cmd);
    a.renderer.recordGBuffer(a.loop.cmd);
    a.renderer.recordPost(a.loop.cmd);
    a.renderer.recordPresent(a.loop.cmd, a.fbs[a.loop.imageIndex], a.rp, a.extent);

    a.loop.end();

    a.frameCount++;
    double wall = nowMs();
    if (a.lastWall == 0.0) a.lastWall = wall;

    // Raw per-frame deltas over a rolling 150-frame window (5 s at 30 fps).
    // The 1 Hz line below reports a 30-frame mean, which averages away exactly
    // the hitches the acceptance gate is looking for; this is the honest tail.
    if (a.prevWall > 0.0) {
        double dt = wall - a.prevWall;
        if (dt > 0.0 && dt < 1000.0) a.frameMs.push_back(dt);
    }
    a.prevWall = wall;

    if (a.frameMs.size() >= 150) {
        std::vector<double> s = a.frameMs;
        std::sort(s.begin(), s.end());
        size_t n = s.size();
        double sum = 0.0;
        for (double v : s) sum += v;
        LOGI("window %zu frames: avg %.2f ms  p50 %.2f  p90 %.2f  p99 %.2f  max %.2f  pacer=%s",
             n, sum / n, s[n / 2], s[(size_t)(n * 0.90)],
             s[(size_t)(n * 0.99)], s[n - 1],
             a.loop.pacerActive() ? "vsync" : "free");
        a.frameMs.clear();
    }

    if (a.frameCount % 30 == 0) {
        double dt = wall - a.lastWall;
        a.lastWall = wall;
        LOGI("frame %llu img=%u gpu=%.2f ms  wall=%.2f ms (%.1f fps)",
             (unsigned long long)a.frameCount, a.loop.imageIndex,
             a.loop.lastFrameMs(), dt / 30.0, 30000.0 / dt);
    }

    if (a.loop.lastFrameMs() > 0.0) {
        double ms = a.loop.lastFrameMs();
        a.samples.push_back(ms);
    }
}

static void printStats(App& a) {
    if (a.samples.empty()) return;
    std::sort(a.samples.begin(), a.samples.end());
    size_t n = a.samples.size();
    double sum = 0.0;
    for (double v : a.samples) sum += v;
    LOGI("=== %zu frames: avg %.2f ms  p50 %.2f  p99 %.2f  max %.2f",
         n, sum / n, a.samples[n / 2], a.samples[(size_t)(n * 0.99)], a.samples[n - 1]);
    a.samples.clear();
}

static void handleCmd(android_app* app, int32_t cmd) {
    App* a = (App*)app->userData;
    switch (cmd) {
        case APP_CMD_INIT_WINDOW:
            if (app->window) {
                if (!a->ready) {
                    // The panel is 90 Hz and the content is a fixed 30 Hz
                    // source. Declaring that lets SurfaceFlinger choose a
                    // 30 Hz mode instead of holding a second frame, which is
                    // both power and latency. The symbol is API 30+, and this
                    // build targets API 29, so it has to be resolved at run
                    // time rather than linked: referencing it directly makes
                    // the NDK mark the call unavailable at compile time.
                    using SetFrameRateFn = int32_t (*)(ANativeWindow*, float, int8_t);
                    // RTLD_DEFAULT only searches libraries already loaded into
                    // the process; the app never links libandroid.so, so the
                    // symbol resolves to null. dlopen it explicitly.
                    static void* sLibAndroid =
                        dlopen("libandroid.so", RTLD_NOW | RTLD_LOCAL);
                    auto setFrameRate = sLibAndroid
                        ? (SetFrameRateFn)dlsym(sLibAndroid, "ANativeWindow_setFrameRate")
                        : nullptr;
                    if (setFrameRate && android_get_device_api_level() >= 30) {
                        int32_t rc = setFrameRate(
                            app->window, 30.0f,
                            ANATIVEWINDOW_FRAME_RATE_COMPATIBILITY_FIXED_SOURCE);
                        LOGI("frame-rate hint: 30 Hz FIXED_SOURCE rc=%d", (int)rc);
                    } else {
                        LOGI("frame-rate hint: unavailable (API %d, sym %p)",
                             android_get_device_api_level(), (void*)setFrameRate);
                    }
                    initVulkan(*a);
                }
            }
            break;
        case APP_CMD_TERM_WINDOW:
            printStats(*a);
            if (a->ready) {
                vkDeviceWaitIdle(a->dev);
                a->loop.shutdown();
                destroySwapchain(*a);
                if (a->rendererReady) {
                    a->renderer.destroy();
                    a->rendererReady = false;
                }
                vkDestroyDevice(a->dev, nullptr);
                if (g_dbgReport != VK_NULL_HANDLE && a->inst != VK_NULL_HANDLE) {
                    auto destroyDbg = (PFN_vkDestroyDebugReportCallbackEXT)
                        vkGetInstanceProcAddr(a->inst, "vkDestroyDebugReportCallbackEXT");
                    if (destroyDbg) destroyDbg(a->inst, g_dbgReport, nullptr);
                    g_dbgReport = VK_NULL_HANDLE;
                }
                vkDestroySurfaceKHR(a->inst, a->surface, nullptr);
                vkDestroyInstance(a->inst, nullptr);
                a->dev = VK_NULL_HANDLE;
                a->inst = VK_NULL_HANDLE;
                a->ready = false;
            }
            break;
        default:
            break;
    }
}

void android_main(struct android_app* app) {
    App a;
    a.app = app;
    app->userData = &a;
    app->onAppCmd = handleCmd;

    double next = nowMs();

    AChoreographer* choreo = AChoreographer_getInstance();
    if (choreo) AChoreographer_postFrameCallback64(choreo, vsyncTick, choreo);
    else LOGI("choreographer: unavailable, pacer will free-run");

    for (;;) {
        int events = 0;
        android_poll_source* source = nullptr;
        int timeout = a.ready ? 0 : -1;
        while (ALooper_pollOnce(timeout, nullptr, &events, (void**)&source) >= 0) {
            if (source) source->process(app, source);
            if (app->destroyRequested) {
                printStats(a);
                return;
            }
            timeout = 0;
        }

        if (a.ready) {
            int64_t vn = g_vsyncNs.exchange(0, std::memory_order_relaxed);
            if (vn > 0) a.loop.setVsyncPhase(vn);

            renderFrame(a);

            // Pacer. With display timing the deadline is the real vsync grid:
            // submit early enough that the GPU work ends kPacerMarginMs before
            // the slot this frame is meant to land on. Without it, fall back
            // to the free-running 33.33 ms clock.
            double wake = a.loop.pacerWakeMs(kTargetMs, kPacerMarginMs);
            if (wake > 0.0) {
                sleepUntilMs(wake);
                next = wake + kTargetMs;
            } else {
                next += kTargetMs;
                double now = nowMs();
                if (next > now) {
                    sleepUntilMs(next);
                } else if (now - next > 3.0 * kTargetMs) {
                    next = now;   // we fell far behind, resync instead of bursting
                }
            }
        }
    }
}
