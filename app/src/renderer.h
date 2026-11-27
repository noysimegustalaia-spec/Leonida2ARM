#pragma once
#include <vulkan/vulkan.h>
#include <android/asset_manager.h>
#include <cstdint>
#include <vector>

// One vertex of the P0M2 geometry after the loader expands it to the pipeline
// layout. P0M2 stores 32 B (pos, normal, uv); the tangent is a sentinel that
// gbuffer.vert replaces with an orthonormal basis built from the normal.
struct Vertex {
    float px, py, pz;
    float nx, ny, nz;
    float tx, ty, tz, tw;
    float u, v;
};

// Phase 0 renderer:
//   G-buffer (5 RT + depth)
//     -> lighting.comp            (deferred, compute)
//     -> taa.comp                 (YCoCg clamp + velocity reprojection)
//     -> blur.comp                (camera motion blur, render res)
//     -> upscale.comp             (Catmull-Rom 1067x480 -> swapchain)
//     -> present.frag             (RCAS + ACES + sRGB)
//
// Sizes are locked: 1067x480 internal, swapchain output (2400x1080).
struct Renderer {
    VkDevice       dev = VK_NULL_HANDLE;
    VkPhysicalDevice pd = VK_NULL_HANDLE;
    VkQueue        queue = VK_NULL_HANDLE;
    uint32_t       qfam = 0;

    uint32_t rw = 1067, rh = 480;

    // ---- G-buffer ---------------------------------------------------------
    VkRenderPass   gbufRP = VK_NULL_HANDLE;
    VkFramebuffer  gbufFB = VK_NULL_HANDLE;
    VkImage        gimg[5] = {};
    VkImageView    gview[5] = {};
    VkDeviceMemory gmem[5] = {};
    VkImage        dimg = VK_NULL_HANDLE;
    VkImageView    dview = VK_NULL_HANDLE;
    VkDeviceMemory dmem = VK_NULL_HANDLE;

    // ---- HDR lighting target ---------------------------------------------
    VkImage        hdr = VK_NULL_HANDLE;
    VkImageView    hdrView = VK_NULL_HANDLE;
    VkDeviceMemory hdrMem = VK_NULL_HANDLE;

    // ---- shadow atlas (2 x 1024^2 side by side) ---------------------------
    VkImage        shadowImg = VK_NULL_HANDLE;
    VkImageView    shadowView = VK_NULL_HANDLE;
    VkDeviceMemory shadowMem = VK_NULL_HANDLE;
    VkRenderPass   shadowRP = VK_NULL_HANDLE;
    VkFramebuffer  shadowFB = VK_NULL_HANDLE;
    VkBuffer       shadowUBO = VK_NULL_HANDLE;
    VkDeviceMemory shadowUBOMem = VK_NULL_HANDLE;
    void*          shadowUBOMap = nullptr;

    // ---- post chain (all RGBA16F, render res unless noted) ----------------
    VkImage        hist[2] = {};        // TAA history ping-pong
    VkImageView    histView[2] = {};
    VkDeviceMemory histMem[2] = {};
    VkImage        resolved = VK_NULL_HANDLE;
    VkImageView    resolvedView = VK_NULL_HANDLE;
    VkDeviceMemory resolvedMem = VK_NULL_HANDLE;
    VkImage        blurImg = VK_NULL_HANDLE;
    VkImageView    blurView = VK_NULL_HANDLE;
    VkDeviceMemory blurMem = VK_NULL_HANDLE;
    VkImage        upImg = VK_NULL_HANDLE;   // swapchain res
    VkImageView    upView = VK_NULL_HANDLE;
    VkDeviceMemory upMem = VK_NULL_HANDLE;
    uint32_t       outW = 2400, outH = 1080;

    // ---- samplers ---------------------------------------------------------
    VkSampler sampLinear = VK_NULL_HANDLE;
    VkSampler sampNearest = VK_NULL_HANDLE;

    // ---- uniform buffers --------------------------------------------------
    VkBuffer       frameUBO = VK_NULL_HANDLE;
    VkDeviceMemory frameUBOMem = VK_NULL_HANDLE;
    void*          frameUBOMap = nullptr;

    VkBuffer       matUBO = VK_NULL_HANDLE;
    VkDeviceMemory matUBOMem = VK_NULL_HANDLE;
    void*          matUBOMap = nullptr;

    VkBuffer       lightUBO = VK_NULL_HANDLE;
    VkDeviceMemory lightUBOMem = VK_NULL_HANDLE;
    void*          lightUBOMap = nullptr;

    // ---- geometry ---------------------------------------------------------
    VkBuffer       vbuf = VK_NULL_HANDLE;
    VkDeviceMemory vbufMem = VK_NULL_HANDLE;
    VkBuffer       ibuf = VK_NULL_HANDLE;
    VkDeviceMemory ibufMem = VK_NULL_HANDLE;
    uint32_t       indexCount = 0;
    uint32_t       vertexCount = 0;

    // ---- real map (P0M2 / P0A2) -------------------------------------------
    struct MapDraw { uint32_t firstIndex, indexCount, materialIndex; };
    std::vector<MapDraw> mapDraws;
    uint32_t       mapMaterials = 0;
    uint32_t       mapIndices = 0;
    float          mapCenter[3] = {0.0f, 0.0f, 0.0f};
    float          mapRadius = 320.0f;
    VkImage        texArrayImg = VK_NULL_HANDLE;
    VkImageView    texArrayView = VK_NULL_HANDLE;
    VkDeviceMemory texArrayMem = VK_NULL_HANDLE;
    uint32_t       texLayers = 1;
    uint32_t       texMips = 1;
    bool           mapLoaded = false;

    // ---- white 1x1 fallback texture --------------------------------------
    VkImage        whiteImg = VK_NULL_HANDLE;
    VkImageView    whiteView = VK_NULL_HANDLE;
    VkDeviceMemory whiteMem = VK_NULL_HANDLE;

    // ---- descriptors ------------------------------------------------------
    VkDescriptorSetLayout gbufLayout = VK_NULL_HANDLE;
    VkDescriptorSetLayout lightLayout = VK_NULL_HANDLE;
    VkDescriptorSetLayout presentLayout = VK_NULL_HANDLE;
    VkDescriptorSetLayout taaLayout = VK_NULL_HANDLE;
    VkDescriptorSetLayout blurLayout = VK_NULL_HANDLE;
    VkDescriptorSetLayout upscaleLayout = VK_NULL_HANDLE;
    VkDescriptorSetLayout shadowLayout = VK_NULL_HANDLE;
    VkDescriptorPool      descPool = VK_NULL_HANDLE;
    VkDescriptorSet       gbufSet = VK_NULL_HANDLE;
    VkDescriptorSet       lightSet = VK_NULL_HANDLE;
    VkDescriptorSet       presentSet = VK_NULL_HANDLE;
    VkDescriptorSet       taaSet[2] = {};
    VkDescriptorSet       blurSet = VK_NULL_HANDLE;
    VkDescriptorSet       upscaleSet = VK_NULL_HANDLE;
    VkDescriptorSet       shadowSet = VK_NULL_HANDLE;
    VkDescriptorSet       presentRawSet = VK_NULL_HANDLE;  // hdrView, post chain bypassed
    VkDescriptorSet       presentSetRaw = VK_NULL_HANDLE;  // samples hdr directly

    // ---- pipelines --------------------------------------------------------
    VkPipelineLayout gbufPipeLayout = VK_NULL_HANDLE;
    VkPipelineLayout lightPipeLayout = VK_NULL_HANDLE;
    VkPipelineLayout presentPipeLayout = VK_NULL_HANDLE;
    VkPipelineLayout taaPipeLayout = VK_NULL_HANDLE;
    VkPipelineLayout blurPipeLayout = VK_NULL_HANDLE;
    VkPipelineLayout upscalePipeLayout = VK_NULL_HANDLE;
    VkPipelineLayout shadowPipeLayout = VK_NULL_HANDLE;
    VkPipeline       gbufPipe = VK_NULL_HANDLE;
    VkPipeline       lightPipe = VK_NULL_HANDLE;
    VkPipeline       presentPipe = VK_NULL_HANDLE;
    VkPipeline       taaPipe = VK_NULL_HANDLE;
    VkPipeline       blurPipe = VK_NULL_HANDLE;
    VkPipeline       upscalePipe = VK_NULL_HANDLE;
    VkPipeline       shadowPipe = VK_NULL_HANDLE;

    // ---- state ------------------------------------------------------------
    float camPos[3] = {500.0f, 55.0f, 500.0f};
    float prevViewProj[16] = {};
    float prevJitter[2] = {0.0f, 0.0f};   // NDC units, mirrors FrameUbo
    float jitDelta[2] = {0.0f, 0.0f};     // (J_prev - J_cur) in PIXELS, for TAA
    bool  havePrev = false;
    bool  hdrInit = false;
    uint32_t haltonIndex = 0;

    // post-chain state
    uint32_t frameParity = 0;
    bool  postPrimed = false;      // history cleared and valid
    bool  upInit = false;          // upImg has been written at least once
    float blurScale = 0.25f;       // 180 deg shutter; debug.phase0.blur
    bool  taaJitterFix = true;     // debug.phase0.taa 0 = old, blurrier lookup
    bool  freezeTime = false;      // debug.phase0.freeze 1 = camera parked
    bool  fsrEnabled = true;       // debug.phase0.fsr 0 = Catmull-Rom fallback

    // shadow state
    // The split is chosen from tools/test_cascade.py, not guessed. The camera
    // orbits at radius 320 and the terrain starts 177 m away, so a 150 m first
    // cascade fits nothing but air; 450 m puts the nearest quarter of the
    // visible ground at 1.08 m/texel, which is about one shadow texel per
    // screen pixel at 480p. 1050 m just covers the far terrain corner (971 m).
    static const uint32_t kShadowTile = 1024;
    float lightDir[3] = {-0.40f, -0.82f, -0.41f};
    float cascadeNear[2] = {0.5f, 450.0f};
    float cascadeFar[2]  = {450.0f, 1050.0f};
    bool  shadowInit = false;
    float shadowVP[32] = {};

    // Runtime bisect switches, read once from system properties:
    //   debug.phase0.post   0 = bypass TAA/blur/upscale, present the HDR target
    //   debug.phase0.shadow 0 = no shadow draws and no PCF
    //                       1 = full (default)
    //                       2 = shadow pass runs, PCF disabled (isolates the cost)
    bool postEnabled = true;
    int  shadowMode  = 1;

    bool create(VkDevice d, VkPhysicalDevice p, VkQueue q, uint32_t qf,
                uint32_t renderW, uint32_t renderH, AAssetManager* am);
    void destroy();

    // Parse the P0M2/P0A2 pair packed in the APK assets and take over the
    // geometry, materials and texture array. When it returns false, create()
    // keeps the generated terrain so the demo still shows something.
    bool loadMap(AAssetManager* am, std::vector<Vertex>& verts,
                 std::vector<uint32_t>& idx);

    // rebuild the swapchain-dependent present + upscale targets
    bool createPresentPipeline(VkRenderPass swapRP, VkExtent2D extent);
    void destroyPresentPipeline();

    void updateFrame(float timeSec, float aspect);
    void recordShadow(VkCommandBuffer cmd);    // 2 cascades -> depth atlas
    void recordGBuffer(VkCommandBuffer cmd);   // G-buffer + deferred lighting
    void recordPost(VkCommandBuffer cmd);      // TAA -> blur -> upscale
    void recordPresent(VkCommandBuffer cmd, VkFramebuffer fb, VkRenderPass rp,
                       VkExtent2D extent);
};
