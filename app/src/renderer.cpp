#include "renderer.h"
#include "renderpass.h"
#include "spirv_shaders.h"
#include "neon_math.h"

#include <android/log.h>
#include <sys/system_properties.h>
#include <cmath>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <vector>

#define RLOGI(...) __android_log_print(ANDROID_LOG_INFO, "phase0", __VA_ARGS__)
#define RLOGE(...) __android_log_print(ANDROID_LOG_ERROR, "phase0", __VA_ARGS__)

// ============================================================ small math ==
static const float PI_F = 3.14159265358979f;

// Material UBO capacity. The real map uses tens of materials; the terrain
// fallback uses the first ten. 256 * 64 B = 16 KB, pinned once.
static const uint32_t kMaxMaterials = 256;

// Halton(2,3), 16 samples. Index 0 is the centre so a paused camera still
// resolves; the rest walk the pixel in a low-discrepancy order.
static const float kHalton2[16] = {
    0.5f,     0.25f,    0.75f,    0.125f,   0.625f,   0.375f,   0.875f,   0.0625f,
    0.5625f,  0.3125f,  0.8125f,  0.1875f,  0.6875f,  0.4375f,  0.9375f,  0.03125f
};
static const float kHalton3[16] = {
    1.0f/3.0f,   2.0f/3.0f,   1.0f/9.0f,   4.0f/9.0f,   7.0f/9.0f,   2.0f/9.0f,
    5.0f/9.0f,   8.0f/9.0f,   1.0f/27.0f, 10.0f/27.0f, 19.0f/27.0f,  4.0f/27.0f,
   13.0f/27.0f, 22.0f/27.0f,  7.0f/27.0f, 16.0f/27.0f
};


static void mat4Identity(float* m) {
    memset(m, 0, 64);
    m[0] = m[5] = m[10] = m[15] = 1.0f;
}

static void mat4Mul(float* out, const float* a, const float* b) {
    p0::mat4Mul(out, a, b);
}

static void mat4Perspective(float* m, float fovy, float aspect, float zn, float zf) {
    memset(m, 0, 64);
    float f = 1.0f / tanf(fovy * 0.5f);
    m[0]  = f / aspect;
    m[5]  = -f;                       // Vulkan: Y points down in NDC
    m[10] = zf / (zn - zf);
    m[11] = -1.0f;
    m[14] = (zf * zn) / (zn - zf);
}

// Right-handed orthographic with Vulkan's [0,1] depth range (RH_ZO).
static void mat4Ortho(float* m, float l, float r, float b, float t, float n, float f) {
    memset(m, 0, 64);
    m[0]  = 2.0f / (r - l);
    m[5]  = 2.0f / (t - b);
    m[10] = -1.0f / (f - n);
    m[12] = -(r + l) / (r - l);
    m[13] = -(t + b) / (t - b);
    m[14] = -n / (f - n);
    m[15] = 1.0f;
}

static void mat4LookAt(float* m, const float* eye, const float* center, const float* up) {
    float f[3] = {center[0] - eye[0], center[1] - eye[1], center[2] - eye[2]};
    float fl = sqrtf(f[0] * f[0] + f[1] * f[1] + f[2] * f[2]);
    f[0] /= fl; f[1] /= fl; f[2] /= fl;

    float s[3] = {f[1] * up[2] - f[2] * up[1],
                  f[2] * up[0] - f[0] * up[2],
                  f[0] * up[1] - f[1] * up[0]};
    float sl = sqrtf(s[0] * s[0] + s[1] * s[1] + s[2] * s[2]);
    s[0] /= sl; s[1] /= sl; s[2] /= sl;

    float u[3] = {s[1] * f[2] - s[2] * f[1],
                  s[2] * f[0] - s[0] * f[2],
                  s[0] * f[1] - s[1] * f[0]};

    // Column-major storage: m[col * 4 + row].
    //   row0 =  s, row1 =  u, row2 = -f, row3 = 0
    m[0] = s[0];  m[4] = s[1];  m[8]  = s[2];   m[12] = -(s[0] * eye[0] + s[1] * eye[1] + s[2] * eye[2]);
    m[1] = u[0];  m[5] = u[1];  m[9]  = u[2];   m[13] = -(u[0] * eye[0] + u[1] * eye[1] + u[2] * eye[2]);
    m[2] = -f[0]; m[6] = -f[1]; m[10] = -f[2];  m[14] =  (f[0] * eye[0] + f[1] * eye[1] + f[2] * eye[2]);
    m[3] = 0;     m[7] = 0;     m[11] = 0;      m[15] = 1;
}

static bool mat4Inverse(float* out, const float* m) {
    float inv[16];
    inv[0]  =  m[5]*m[10]*m[15] - m[5]*m[11]*m[14] - m[9]*m[6]*m[15] + m[9]*m[7]*m[14] + m[13]*m[6]*m[11] - m[13]*m[7]*m[10];
    inv[4]  = -m[4]*m[10]*m[15] + m[4]*m[11]*m[14] + m[8]*m[6]*m[15] - m[8]*m[7]*m[14] - m[12]*m[6]*m[11] + m[12]*m[7]*m[10];
    inv[8]  =  m[4]*m[9]*m[15] - m[4]*m[11]*m[13] - m[8]*m[5]*m[15] + m[8]*m[7]*m[13] + m[12]*m[5]*m[11] - m[12]*m[7]*m[9];
    inv[12] = -m[4]*m[9]*m[14] + m[4]*m[10]*m[13] + m[8]*m[5]*m[14] - m[8]*m[6]*m[13] - m[12]*m[5]*m[10] + m[12]*m[6]*m[9];
    inv[1]  = -m[1]*m[10]*m[15] + m[1]*m[11]*m[14] + m[9]*m[2]*m[15] - m[9]*m[3]*m[14] - m[13]*m[2]*m[11] + m[13]*m[3]*m[10];
    inv[5]  =  m[0]*m[10]*m[15] - m[0]*m[11]*m[14] - m[8]*m[2]*m[15] + m[8]*m[3]*m[14] + m[12]*m[2]*m[11] - m[12]*m[3]*m[10];
    inv[9]  = -m[0]*m[9]*m[15] + m[0]*m[11]*m[13] + m[8]*m[1]*m[15] - m[8]*m[3]*m[13] - m[12]*m[1]*m[11] + m[12]*m[3]*m[9];
    inv[13] =  m[0]*m[9]*m[14] - m[0]*m[10]*m[13] - m[8]*m[1]*m[14] + m[8]*m[2]*m[13] + m[12]*m[1]*m[10] - m[12]*m[2]*m[9];
    inv[2]  =  m[1]*m[6]*m[15] - m[1]*m[7]*m[14] - m[5]*m[2]*m[15] + m[5]*m[3]*m[14] + m[13]*m[2]*m[7] - m[13]*m[3]*m[6];
    inv[6]  = -m[0]*m[6]*m[15] + m[0]*m[7]*m[14] + m[4]*m[2]*m[15] - m[4]*m[3]*m[14] - m[12]*m[2]*m[7] + m[12]*m[3]*m[6];
    inv[10] =  m[0]*m[5]*m[15] - m[0]*m[7]*m[13] - m[4]*m[1]*m[15] + m[4]*m[3]*m[13] + m[12]*m[1]*m[7] - m[12]*m[3]*m[5];
    inv[14] = -m[0]*m[5]*m[14] + m[0]*m[6]*m[13] + m[4]*m[1]*m[14] - m[4]*m[2]*m[13] - m[12]*m[1]*m[6] + m[12]*m[2]*m[5];
    inv[3]  = -m[1]*m[6]*m[11] + m[1]*m[7]*m[10] + m[5]*m[2]*m[11] - m[5]*m[3]*m[10] - m[9]*m[2]*m[7] + m[9]*m[3]*m[6];
    inv[7]  =  m[0]*m[6]*m[11] - m[0]*m[7]*m[10] - m[4]*m[2]*m[11] + m[4]*m[3]*m[10] + m[8]*m[2]*m[7] - m[8]*m[3]*m[6];
    inv[11] = -m[0]*m[5]*m[11] + m[0]*m[7]*m[9] + m[4]*m[1]*m[11] - m[4]*m[3]*m[9] - m[8]*m[1]*m[7] + m[8]*m[3]*m[5];
    inv[15] =  m[0]*m[5]*m[10] - m[0]*m[6]*m[9] - m[4]*m[1]*m[10] + m[4]*m[2]*m[9] + m[8]*m[1]*m[6] - m[8]*m[2]*m[5];

    float det = m[0]*inv[0] + m[1]*inv[4] + m[2]*inv[8] + m[3]*inv[12];
    if (fabsf(det) < 1e-20f) return false;
    det = 1.0f / det;
    for (int i = 0; i < 16; ++i) out[i] = inv[i] * det;
    return true;
}

// ---- shadow cascade fitting ------------------------------------------------
// Fit a tight orthographic light frustum around one slice of the view frustum.
//
// Two details make the difference between a stable shadow map and one that
// crawls: (1) the box is squared in light space so the square tile is not
// wasted on one axis, and (2) its centre is snapped to whole shadow texels, so
// sub-texel camera motion does not shift the depth compare by a fraction of a
// texel every frame.
static void fitCascade(float* outVP, const float* view, float fovy, float aspect,
                       float z0, float z1, const float* lightDir, uint32_t tile) {
    float sub[16], vps[16], inv[16];
    mat4Perspective(sub, fovy, aspect, z0, z1);
    mat4Mul(vps, sub, view);
    if (!mat4Inverse(inv, vps)) { mat4Identity(outVP); return; }

    // Unproject the 8 corners of the slice's NDC cube back to world space.
    float c[8][3];
    int n = 0;
    for (int zi = 0; zi < 2; ++zi) {
        for (int yi = 0; yi < 2; ++yi) {
            for (int xi = 0; xi < 2; ++xi) {
                float p[4] = {xi ? 1.0f : -1.0f, yi ? 1.0f : -1.0f,
                              zi ? 1.0f : 0.0f, 1.0f};
                float q[4];
                p0::transformVec4(inv, p, q);
                float w = q[3];
                if (fabsf(w) < 1e-9f) w = 1e-9f;
                c[n][0] = q[0] / w;
                c[n][1] = q[1] / w;
                c[n][2] = q[2] / w;
                ++n;
            }
        }
    }

    float cen[3] = {0.0f, 0.0f, 0.0f};
    for (int i = 0; i < 8; ++i) {
        cen[0] += c[i][0]; cen[1] += c[i][1]; cen[2] += c[i][2];
    }
    cen[0] *= 0.125f; cen[1] *= 0.125f; cen[2] *= 0.125f;

    float rad = 0.0f;
    for (int i = 0; i < 8; ++i) {
        float d[3] = {c[i][0] - cen[0], c[i][1] - cen[1], c[i][2] - cen[2]};
        rad = fmaxf(rad, sqrtf(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]));
    }

    // lightDir is the direction light travels, so the light sits on the
    // opposite side of the slice centre.
    float up[3] = {0.0f, 1.0f, 0.0f};
    if (fabsf(lightDir[1]) > 0.98f) { up[0] = 0.0f; up[1] = 0.0f; up[2] = 1.0f; }

    float eye[3] = {cen[0] - lightDir[0] * (rad + 2.0f),
                    cen[1] - lightDir[1] * (rad + 2.0f),
                    cen[2] - lightDir[2] * (rad + 2.0f)};
    float lv[16];
    mat4LookAt(lv, eye, cen, up);

    float mn[3] = {1e30f, 1e30f, 1e30f};
    float mx[3] = {-1e30f, -1e30f, -1e30f};
    for (int i = 0; i < 8; ++i) {
        float ls[3];
        p0::transformPoint3(lv, c[i], ls);
        mn[0] = fminf(mn[0], ls[0]); mx[0] = fmaxf(mx[0], ls[0]);
        mn[1] = fminf(mn[1], ls[1]); mx[1] = fmaxf(mx[1], ls[1]);
        mn[2] = fminf(mn[2], ls[2]); mx[2] = fmaxf(mx[2], ls[2]);
    }

    float cx = (mn[0] + mx[0]) * 0.5f;
    float cy = (mn[1] + mx[1]) * 0.5f;
    float half = 0.5f * fmaxf(mx[0] - mn[0], mx[1] - mn[1]) * 1.05f;
    half = fmaxf(half, 0.5f);

    float texel = (2.0f * half) / (float)tile;
    cx = floorf(cx / texel + 0.5f) * texel;
    cy = floorf(cy / texel + 0.5f) * texel;

    // View space looks down -Z, so the nearest corner has the largest z.
    float zn = -mx[2] - 1.0f;
    float zf = -mn[2] + 1.0f;
    if (zn < 0.05f) zn = 0.05f;
    if (zf <= zn) zf = zn + 1.0f;

    float proj[16];
    mat4Ortho(proj, cx - half, cx + half, cy - half, cy + half, zn, zf);
    mat4Mul(outVP, proj, lv);
}

// ============================================================ GPU helpers ==
static uint32_t findMemType(VkPhysicalDevice pd, uint32_t bits, VkMemoryPropertyFlags want) {
    VkPhysicalDeviceMemoryProperties mp{};
    vkGetPhysicalDeviceMemoryProperties(pd, &mp);
    for (uint32_t i = 0; i < mp.memoryTypeCount; ++i)
        if ((bits & (1u << i)) && (mp.memoryTypes[i].propertyFlags & want) == want) return i;
    for (uint32_t i = 0; i < mp.memoryTypeCount; ++i)
        if (bits & (1u << i)) return i;
    return 0;
}

static bool createBuffer(VkDevice dev, VkPhysicalDevice pd, VkDeviceSize size,
                         VkBufferUsageFlags usage, VkMemoryPropertyFlags props,
                         VkBuffer* buf, VkDeviceMemory* mem) {
    VkBufferCreateInfo bci{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
    bci.size = size;
    bci.usage = usage;
    bci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
    if (vkCreateBuffer(dev, &bci, nullptr, buf) != VK_SUCCESS) return false;

    VkMemoryRequirements mr{};
    vkGetBufferMemoryRequirements(dev, *buf, &mr);

    VkMemoryAllocateInfo mai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
    mai.allocationSize = mr.size;
    mai.memoryTypeIndex = findMemType(pd, mr.memoryTypeBits, props);
    if (vkAllocateMemory(dev, &mai, nullptr, mem) != VK_SUCCESS) return false;
    return vkBindBufferMemory(dev, *buf, *mem, 0) == VK_SUCCESS;
}

static bool createImage2D(VkDevice dev, VkPhysicalDevice pd, uint32_t w, uint32_t h,
                          VkFormat fmt, VkImageUsageFlags usage,
                          VkImage* img, VkDeviceMemory* mem) {
    VkImageCreateInfo ici{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
    ici.imageType = VK_IMAGE_TYPE_2D;
    ici.format = fmt;
    ici.extent = {w, h, 1};
    ici.mipLevels = 1;
    ici.arrayLayers = 1;
    ici.samples = VK_SAMPLE_COUNT_1_BIT;
    ici.tiling = VK_IMAGE_TILING_OPTIMAL;
    ici.usage = usage;
    ici.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
    ici.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    if (vkCreateImage(dev, &ici, nullptr, img) != VK_SUCCESS) return false;

    VkMemoryRequirements mr{};
    vkGetImageMemoryRequirements(dev, *img, &mr);

    VkMemoryAllocateInfo mai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
    mai.allocationSize = mr.size;
    mai.memoryTypeIndex = findMemType(pd, mr.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    if (vkAllocateMemory(dev, &mai, nullptr, mem) != VK_SUCCESS) return false;
    return vkBindImageMemory(dev, *img, *mem, 0) == VK_SUCCESS;
}

static VkImageView createView2D(VkDevice dev, VkImage img, VkFormat fmt, VkImageAspectFlags aspect) {
    VkImageViewCreateInfo vci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
    vci.image = img;
    vci.viewType = VK_IMAGE_VIEW_TYPE_2D;
    vci.format = fmt;
    vci.subresourceRange.aspectMask = aspect;
    vci.subresourceRange.levelCount = 1;
    vci.subresourceRange.layerCount = 1;
    VkImageView v = VK_NULL_HANDLE;
    vkCreateImageView(dev, &vci, nullptr, &v);
    return v;
}

static VkShaderModule makeModule(VkDevice dev, const uint32_t* code, size_t bytes) {
    VkShaderModuleCreateInfo ci{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
    ci.codeSize = bytes;
    ci.pCode = code;
    VkShaderModule m = VK_NULL_HANDLE;
    vkCreateShaderModule(dev, &ci, nullptr, &m);
    return m;
}

static void imageBarrier(VkCommandBuffer cmd, VkImage img,
                         VkImageLayout oldL, VkImageLayout newL,
                         VkAccessFlags srcA, VkAccessFlags dstA,
                         VkPipelineStageFlags srcS, VkPipelineStageFlags dstS) {
    VkImageMemoryBarrier b{};
    b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    b.oldLayout = oldL;
    b.newLayout = newL;
    b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = img;
    b.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    b.subresourceRange.levelCount = 1;
    b.subresourceRange.layerCount = 1;
    b.srcAccessMask = srcA;
    b.dstAccessMask = dstA;
    vkCmdPipelineBarrier(cmd, srcS, dstS, 0, 0, nullptr, 0, nullptr, 1, &b);
}

// Same as imageBarrier but for depth images, where the aspect must be DEPTH.
static void imageBarrierAspect(VkCommandBuffer cmd, VkImage img, VkImageAspectFlags aspect,
                               VkImageLayout oldL, VkImageLayout newL,
                               VkAccessFlags srcA, VkAccessFlags dstA,
                               VkPipelineStageFlags srcS, VkPipelineStageFlags dstS) {
    VkImageMemoryBarrier b{};
    b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    b.oldLayout = oldL;
    b.newLayout = newL;
    b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = img;
    b.subresourceRange.aspectMask = aspect;
    b.subresourceRange.levelCount = 1;
    b.subresourceRange.layerCount = 1;
    b.srcAccessMask = srcA;
    b.dstAccessMask = dstA;
    vkCmdPipelineBarrier(cmd, srcS, dstS, 0, 0, nullptr, 0, nullptr, 1, &b);
}

// ============================================================ UBO structs ==
struct FrameUbo {
    float viewProj[16];
    float prevViewProj[16];
    float camPos[4];
    float jitter[2];      // current frame, NDC units
    float prevJitter[2];  // previous frame, NDC units (was _pad)
};

struct MaterialGpu {
    float albedoAO[4];
    float params[4];
    float uvScaleOffset[4];
    uint32_t albedoLayer, normalLayer, flags, p0;
};

struct LightUbo {
    float invViewProj[16];
    float shadowVP[32];
    float camPos[4];
    float cascadeSplit[4];
    float dirDir[4];
    float dirColor[4];
    float pointPos[32];
    float pointColor[32];
    uint32_t counts[4];
    float params[4];
};

struct PushModel {
    float model[16];
    uint32_t matIdx;
    uint32_t flags;
};

// Depth-only pass for the shadow atlas. There is no colour attachment, so the
// subpass has a depth reference only; that is legal in Vulkan and is what makes
// a two-cascade atlas cheap.
static VkRenderPass createShadowRenderPass(VkDevice dev, VkFormat fmt) {
    VkAttachmentDescription att{};
    att.format         = fmt;
    att.samples        = VK_SAMPLE_COUNT_1_BIT;
    att.loadOp         = VK_ATTACHMENT_LOAD_OP_CLEAR;
    att.storeOp        = VK_ATTACHMENT_STORE_OP_STORE;
    att.stencilLoadOp  = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    att.stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    att.initialLayout  = VK_IMAGE_LAYOUT_UNDEFINED;
    att.finalLayout    = VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL;

    VkAttachmentReference depthRef{};
    depthRef.attachment = 0;
    depthRef.layout     = VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL;

    VkSubpassDescription sp{};
    sp.pipelineBindPoint       = VK_PIPELINE_BIND_POINT_GRAPHICS;
    sp.colorAttachmentCount    = 0;
    sp.pDepthStencilAttachment = &depthRef;

    VkSubpassDependency dep{};
    dep.srcSubpass    = VK_SUBPASS_EXTERNAL;
    dep.dstSubpass    = 0;
    dep.srcStageMask  = VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT;
    dep.dstStageMask  = VK_PIPELINE_STAGE_EARLY_FRAGMENT_TESTS_BIT |
                        VK_PIPELINE_STAGE_LATE_FRAGMENT_TESTS_BIT;
    dep.srcAccessMask = 0;
    dep.dstAccessMask = VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT;

    VkRenderPassCreateInfo rpci{VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO};
    rpci.attachmentCount = 1;
    rpci.pAttachments    = &att;
    rpci.subpassCount    = 1;
    rpci.pSubpasses      = &sp;
    rpci.dependencyCount = 1;
    rpci.pDependencies   = &dep;

    VkRenderPass rp = VK_NULL_HANDLE;
    if (vkCreateRenderPass(dev, &rpci, nullptr, &rp) != VK_SUCCESS) return VK_NULL_HANDLE;
    return rp;
}

// ============================================================ terrain =====
static float terrainHeight(float x, float z) {
    return 6.0f * sinf(x * 0.011f) * cosf(z * 0.013f)
         + 3.0f * sinf(x * 0.031f + 1.7f) * sinf(z * 0.023f)
         + 1.5f * sinf(x * 0.071f + 0.4f) * cosf(z * 0.061f + 2.1f);
}

static void terrainNormal(float x, float z, float* n) {
    float e = 0.5f;
    float hL = terrainHeight(x - e, z);
    float hR = terrainHeight(x + e, z);
    float hD = terrainHeight(x, z - e);
    float hU = terrainHeight(x, z + e);
    float dx = (hR - hL) / (2.0f * e);
    float dz = (hU - hD) / (2.0f * e);
    float nx = -dx, ny = 1.0f, nz = -dz;
    float l = sqrtf(nx * nx + ny * ny + nz * nz);
    n[0] = nx / l; n[1] = ny / l; n[2] = nz / l;
}

// ============================================================== assets ====
static bool readAsset(AAssetManager* am, const char* name, std::vector<uint8_t>& out) {
    AAsset* a = AAssetManager_open(am, name, AASSET_MODE_STAGING);
    if (!a) return false;
    const off64_t len = AAsset_getLength64(a);
    out.resize((size_t)len);
    const int r = AAsset_read(a, out.data(), (size_t)len);
    AAsset_close(a);
    return r == (int)len;
}

template <typename T>
static T rdLE(const uint8_t* p) {
    T v;
    memcpy(&v, p, sizeof(T));
    return v;
}

static uint32_t astcBytes(uint32_t w, uint32_t h, uint32_t bw, uint32_t bh) {
    return ((w + bw - 1u) / bw) * ((h + bh - 1u) / bh) * 16u;
}

static VkFormat astcFormat(uint32_t bw, uint32_t bh) {
    if (bw == 4 && bh == 4) return VK_FORMAT_ASTC_4x4_UNORM_BLOCK;
    if (bw == 5 && bh == 5) return VK_FORMAT_ASTC_5x5_UNORM_BLOCK;
    if (bw == 6 && bh == 6) return VK_FORMAT_ASTC_6x6_UNORM_BLOCK;
    if (bw == 8 && bh == 8) return VK_FORMAT_ASTC_8x8_UNORM_BLOCK;
    if (bw == 10 && bh == 10) return VK_FORMAT_ASTC_10x10_UNORM_BLOCK;
    if (bw == 12 && bh == 12) return VK_FORMAT_ASTC_12x12_UNORM_BLOCK;
    return VK_FORMAT_UNDEFINED;
}

bool Renderer::loadMap(AAssetManager* am, std::vector<Vertex>& verts,
                       std::vector<uint32_t>& idx) {
    std::vector<uint8_t> mb, ab;
    if (!readAsset(am, "map/cell.p0m", mb)) return false;
    if (!readAsset(am, "map/cell.p0a", ab)) return false;
    if (mb.size() < P0M_HEADER_BYTES || memcmp(mb.data(), "P0M2", 4) != 0) return false;
    if (ab.size() < 32 || memcmp(ab.data(), "P0A2", 4) != 0) return false;

    const uint8_t* mh = mb.data();
    const uint32_t nv = rdLE<uint32_t>(mh + 8);
    const uint32_t ni = rdLE<uint32_t>(mh + 12);
    const uint32_t nm = rdLE<uint32_t>(mh + 16);
    const uint32_t nd = rdLE<uint32_t>(mh + 20);
    if (nm == 0 || nm > kMaxMaterials) return false;
    const size_t want = 64 + (size_t)nm * 64 + (size_t)nd * 16 +
                        (size_t)nv * 32 + (size_t)ni * 4;
    if (mb.size() != want) {
        RLOGE("map : P0M size mismatch (%zu != %zu)", mb.size(), want);
        return false;
    }

    MaterialGpu* dst = (MaterialGpu*)matUBOMap;
    const uint8_t* mp = mh + 64;
    for (uint32_t i = 0; i < nm; ++i) {
        const uint8_t* s = mp + (size_t)i * 64;
        MaterialGpu g{};
        memcpy(g.albedoAO, s, 16);
        memcpy(g.params, s + 16, 16);
        memcpy(g.uvScaleOffset, s + 32, 16);
        const uint32_t al = rdLE<uint32_t>(s + 48);
        const uint32_t nl = rdLE<uint32_t>(s + 52);
        const uint32_t fl = rdLE<uint32_t>(s + 56);
        g.albedoLayer = (al == 0xFFFFFFFFu) ? 0u : al;
        g.normalLayer = nl;
        // bit0: normal map present, bit1: albedo was authored in sRGB
        g.flags = (nl != 0xFFFFFFFFu) ? (fl | 3u) : (fl | 2u);
        dst[i] = g;
    }
    mapMaterials = nm;

    const uint8_t* dp = mp + (size_t)nm * 64;
    mapDraws.clear();
    mapDraws.reserve(nd);
    for (uint32_t i = 0; i < nd; ++i) {
        const uint8_t* s = dp + (size_t)i * 16;
        MapDraw d;
        d.firstIndex = rdLE<uint32_t>(s);
        d.indexCount = rdLE<uint32_t>(s + 4);
        d.materialIndex = rdLE<uint32_t>(s + 8);
        if (d.firstIndex + d.indexCount > ni || d.materialIndex >= nm) return false;
        mapDraws.push_back(d);
    }
    mapIndices = ni;

    const uint8_t* vp = dp + (size_t)nd * 16;
    verts.resize(nv);
    for (uint32_t i = 0; i < nv; ++i) {
        const uint8_t* s = vp + (size_t)i * 32;
        Vertex& v = verts[i];
        v.px = rdLE<float>(s + 0);  v.py = rdLE<float>(s + 4);  v.pz = rdLE<float>(s + 8);
        v.nx = rdLE<float>(s + 12); v.ny = rdLE<float>(s + 16); v.nz = rdLE<float>(s + 20);
        v.u  = rdLE<float>(s + 24); v.v  = rdLE<float>(s + 28);
        v.tx = 0.0f; v.ty = 0.0f; v.tz = 0.0f; v.tw = 1.0f;   // sentinel
    }
    const uint8_t* ip = vp + (size_t)nv * 32;
    idx.resize(ni);
    memcpy(idx.data(), ip, (size_t)ni * 4);

    const float mnx = rdLE<float>(mh + 36), mny = rdLE<float>(mh + 40), mnz = rdLE<float>(mh + 44);
    const float mxx = rdLE<float>(mh + 48), mxy = rdLE<float>(mh + 52), mxz = rdLE<float>(mh + 56);
    mapCenter[0] = 0.5f * (mnx + mxx);
    mapCenter[1] = 0.5f * (mny + mxy);
    mapCenter[2] = 0.5f * (mnz + mxz);
    const float ex = mxx - mnx, ez = mxz - mnz, ey = mxy - mny;
    mapRadius = 0.5f * sqrtf(ex * ex + ey * ey + ez * ez);
    if (mapRadius < 8.0f) mapRadius = 8.0f;

    // ---- P0A2 -> 2D array of ASTC ----------------------------------------
    const uint8_t* ah = ab.data();
    const uint32_t capw = rdLE<uint16_t>(ah + 8);
    const uint32_t caph = rdLE<uint16_t>(ah + 10);
    const uint32_t bw = ah[12], bh = ah[13];
    const uint32_t layers = rdLE<uint16_t>(ah + 14);
    const uint32_t mips = rdLE<uint32_t>(ah + 16);
    const uint32_t layerBytes = rdLE<uint32_t>(ah + 20);
    if (layers == 0 || mips == 0) return false;
    const uint32_t whiteMip0 = astcBytes(capw, caph, bw, bh);
    if (ab.size() != 32 + (size_t)whiteMip0 + (size_t)(layers - 1) * layerBytes) {
        RLOGE("map : P0A size mismatch");
        return false;
    }
    const VkFormat fmt = astcFormat(bw, bh);
    if (fmt == VK_FORMAT_UNDEFINED) return false;

    uint32_t whiteChain = 0;
    for (uint32_t k = 0; k < mips; ++k)
        whiteChain += astcBytes(capw >> k, caph >> k, bw, bh);
    const size_t stageSize = whiteChain + (size_t)(layers - 1) * layerBytes;

    VkBuffer stage = VK_NULL_HANDLE;
    VkDeviceMemory stageMem = VK_NULL_HANDLE;
    if (!createBuffer(dev, pd, stageSize, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                      VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                      &stage, &stageMem)) return false;
    uint8_t* sp = nullptr;
    vkMapMemory(dev, stageMem, 0, stageSize, 0, (void**)&sp);

    // Layer 0 is solid white. The container only stores its mip 0, so tile the
    // first 16 B block across every mip: a constant-colour ASTC block repeats.
    {
        const uint8_t* white = ah + 32;
        size_t off = 0;
        for (uint32_t k = 0; k < mips; ++k) {
            const uint32_t n = astcBytes(capw >> k, caph >> k, bw, bh);
            for (uint32_t b = 0; b < n; b += 16) memcpy(sp + off + b, white, 16);
            off += n;
        }
    }
    memcpy(sp + whiteChain, ah + 32 + whiteMip0, (size_t)(layers - 1) * layerBytes);
    vkUnmapMemory(dev, stageMem);

    VkImageCreateInfo ici{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
    ici.imageType = VK_IMAGE_TYPE_2D;
    ici.format = fmt;
    ici.extent = {capw, caph, 1};
    ici.mipLevels = mips;
    ici.arrayLayers = layers;
    ici.samples = VK_SAMPLE_COUNT_1_BIT;
    ici.tiling = VK_IMAGE_TILING_OPTIMAL;
    ici.usage = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT;
    ici.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
    ici.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    if (vkCreateImage(dev, &ici, nullptr, &texArrayImg) != VK_SUCCESS) return false;

    VkMemoryRequirements mr{};
    vkGetImageMemoryRequirements(dev, texArrayImg, &mr);
    VkMemoryAllocateInfo mai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
    mai.allocationSize = mr.size;
    mai.memoryTypeIndex = findMemType(pd, mr.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    if (vkAllocateMemory(dev, &mai, nullptr, &texArrayMem) != VK_SUCCESS) return false;
    if (vkBindImageMemory(dev, texArrayImg, texArrayMem, 0) != VK_SUCCESS) return false;

    VkCommandPoolCreateInfo pci{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
    pci.queueFamilyIndex = qfam;
    pci.flags = VK_COMMAND_POOL_CREATE_TRANSIENT_BIT;
    VkCommandPool pool = VK_NULL_HANDLE;
    vkCreateCommandPool(dev, &pci, nullptr, &pool);
    VkCommandBufferAllocateInfo cbi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
    cbi.commandPool = pool;
    cbi.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    cbi.commandBufferCount = 1;
    VkCommandBuffer cb = VK_NULL_HANDLE;
    vkAllocateCommandBuffers(dev, &cbi, &cb);
    VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
    vkBeginCommandBuffer(cb, &bi);

    {
        VkImageMemoryBarrier b{};
        b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
        b.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED;
        b.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
        b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        b.image = texArrayImg;
        b.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, mips, 0, layers};
        b.srcAccessMask = 0;
        b.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
                             VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, nullptr, 0, nullptr, 1, &b);
    }

    {
        size_t off = 0;
        for (uint32_t l = 0; l < layers; ++l) {
            for (uint32_t k = 0; k < mips; ++k) {
                const uint32_t w = std::max(1u, capw >> k);
                const uint32_t h = std::max(1u, caph >> k);
                VkBufferImageCopy c{};
                c.bufferOffset = off;
                c.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, k, l, 1};
                c.imageExtent = {w, h, 1};
                vkCmdCopyBufferToImage(cb, stage, texArrayImg,
                                       VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &c);
                off += astcBytes(w, h, bw, bh);
            }
        }
    }

    imageBarrier(cb, texArrayImg, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                 VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, VK_ACCESS_TRANSFER_WRITE_BIT,
                 VK_ACCESS_SHADER_READ_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                 VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT);
    vkEndCommandBuffer(cb);
    VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
    si.commandBufferCount = 1;
    si.pCommandBuffers = &cb;
    vkQueueSubmit(queue, 1, &si, VK_NULL_HANDLE);
    vkQueueWaitIdle(queue);
    vkDestroyCommandPool(dev, pool, nullptr);
    vkDestroyBuffer(dev, stage, nullptr);
    vkFreeMemory(dev, stageMem, nullptr);

    VkImageViewCreateInfo vci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
    vci.image = texArrayImg;
    vci.viewType = VK_IMAGE_VIEW_TYPE_2D_ARRAY;
    vci.format = fmt;
    vci.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, mips, 0, layers};
    if (vkCreateImageView(dev, &vci, nullptr, &texArrayView) != VK_SUCCESS) return false;

    texLayers = layers;
    texMips = mips;
    mapLoaded = true;
    RLOGI("map : %u verts, %u tris, %u mats, %u draws, %u layers, %u mips (%dx%d)",
          nv, ni / 3, nm, nd, layers, mips, capw, caph);
    return true;
}

// ============================================================ create ======
bool Renderer::create(VkDevice d, VkPhysicalDevice p, VkQueue q, uint32_t qf,
                      uint32_t renderW, uint32_t renderH, AAssetManager* am) {
    dev = d; pd = p; queue = q; qfam = qf;
    rw = renderW; rh = renderH;

    // Prove the NEON path against the scalar one before anything uses it, and
    // put the number in logcat. On a non-NEON build this logs the fallback.
    {
        p0::NeonSelfTest nt = p0::runNeonSelfTest();
        if (nt.haveNeon) {
            RLOGI("neon: selftest %s maxErr=%.2e  mat4x4 x%d: scalar %.3f ms, neon %.3f ms (%.2fx)",
                  nt.pass ? "PASS" : "FAIL", (double)nt.maxErr, nt.iterations,
                  nt.refMs, nt.neonMs,
                  nt.neonMs > 0.0 ? nt.refMs / nt.neonMs : 0.0);
            RLOGI("asm : selftest %s maxErr=%.2e paletteErr=%.2e  mat4x4 x%d: asm %.3f ms (%.2fx vs scalar)",
                  nt.asmPass ? "PASS" : "FAIL", (double)nt.asmErr,
                  (double)nt.paletteErr, nt.iterations, nt.asmMs,
                  nt.asmMs > 0.0 ? nt.refMs / nt.asmMs : 0.0);
            RLOGI("asm : palette x8 x%d: scalar %.3f ms, asm %.3f ms (%.2fx)  dispatch=%s",
                  nt.iterations, nt.paletteRefMs, nt.paletteAsmMs,
                  nt.paletteAsmMs > 0.0 ? nt.paletteRefMs / nt.paletteAsmMs : 0.0,
                  nt.asmUsed ? "asm" : "intrinsics");
        } else {
            RLOGI("neon: scalar fallback build (no NEON path)");
        }
    }

    // Bisect switches. Read once: they select which stages exist, and changing
    // them mid-frame would leave half the chain in the other mode.
    {
        char v[PROP_VALUE_MAX] = {0};
        __system_property_get("debug.phase0.post", v);
        postEnabled = !(v[0] && atoi(v) == 0);

        char s[PROP_VALUE_MAX] = {0};
        __system_property_get("debug.phase0.shadow", s);
        if (s[0]) {
            int m = atoi(s);
            if (m >= 0 && m <= 2) shadowMode = m;
        }

        // Motion-blur shutter, in units of full-frame displacement per side.
        // 0 = off, 0.25 = 180 degree shutter (film standard), 0.5 = 360.
        // The shader taps symmetrically, so the total trail is 2*scale frames.
        char b[PROP_VALUE_MAX] = {0};
        __system_property_get("debug.phase0.blur", b);
        if (b[0]) {
            float bs = (float)atof(b);
            if (bs >= 0.0f && bs <= 1.0f) blurScale = bs;
        }

        // A/B for the TAA history-lookup correction. 0 reproduces the old
        // behaviour (no jitter-delta term) so the difference can be measured
        // with two screenshots instead of argued about.
        char t[PROP_VALUE_MAX] = {0};
        __system_property_get("debug.phase0.taa", t);
        if (t[0]) taaJitterFix = (atoi(t) != 0);

        // Park the camera so an A/B of the TAA lookup compares the same
        // pixels instead of two different frames of the orbit.
        char fz[PROP_VALUE_MAX] = {0};
        __system_property_get("debug.phase0.freeze", fz);
        if (fz[0]) freezeTime = (atoi(fz) != 0);

        // Upscaler A/B. 1 = FSR 1 EASU (default), 0 = Catmull-Rom.
        char fs[PROP_VALUE_MAX] = {0};
        __system_property_get("debug.phase0.fsr", fs);
        if (fs[0]) fsrEnabled = (atoi(fs) != 0);

        RLOGI("toggles: post=%d shadow=%d blur=%.3f taaFix=%d freeze=%d fsr=%d",
              postEnabled ? 1 : 0, shadowMode, (double)blurScale,
              taaJitterFix ? 1 : 0, freezeTime ? 1 : 0, fsrEnabled ? 1 : 0);
    }

    GBufferFormats fmt = phase0Formats();
    gbufRP = createGBufferRenderPass(dev, fmt);
    if (gbufRP == VK_NULL_HANDLE) { RLOGE("gbuffer render pass failed"); return false; }

    for (int i = 0; i < 5; ++i) {
        if (!createImage2D(dev, pd, rw, rh, fmt.color[i],
                           VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_SAMPLED_BIT,
                           &gimg[i], &gmem[i])) {
            RLOGE("gbuffer image %d failed", i);
            return false;
        }
        gview[i] = createView2D(dev, gimg[i], fmt.color[i], VK_IMAGE_ASPECT_COLOR_BIT);
    }

    if (!createImage2D(dev, pd, rw, rh, fmt.depth,
                       VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT | VK_IMAGE_USAGE_SAMPLED_BIT,
                       &dimg, &dmem)) {
        RLOGE("depth image failed");
        return false;
    }
    dview = createView2D(dev, dimg, fmt.depth, VK_IMAGE_ASPECT_DEPTH_BIT);

    VkImageView fbAtt[6] = {gview[0], gview[1], gview[2], gview[3], gview[4], dview};
    VkFramebufferCreateInfo fci{VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO};
    fci.renderPass = gbufRP;
    fci.attachmentCount = 6;
    fci.pAttachments = fbAtt;
    fci.width = rw;
    fci.height = rh;
    fci.layers = 1;
    if (vkCreateFramebuffer(dev, &fci, nullptr, &gbufFB) != VK_SUCCESS) {
        RLOGE("gbuffer framebuffer failed");
        return false;
    }

    if (!createImage2D(dev, pd, rw, rh, VK_FORMAT_R16G16B16A16_SFLOAT,
                       VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_SAMPLED_BIT,
                       &hdr, &hdrMem)) {
        RLOGE("hdr image failed");
        return false;
    }
    hdrView = createView2D(dev, hdr, VK_FORMAT_R16G16B16A16_SFLOAT, VK_IMAGE_ASPECT_COLOR_BIT);

    // ---- post chain images (RGBA16F) --------------------------------------
    // resolved / blur / history are render-res; upImg is created with the
    // swapchain in createPresentPipeline().
    {
        VkImage*      imgs[5] = {&hist[0], &hist[1], &resolved, &blurImg, nullptr};
        VkImageView*  views[5] = {&histView[0], &histView[1], &resolvedView, &blurView, nullptr};
        VkDeviceMemory* mems[5] = {&histMem[0], &histMem[1], &resolvedMem, &blurMem, nullptr};
        for (int i = 0; i < 4; ++i) {
            if (!createImage2D(dev, pd, rw, rh, VK_FORMAT_R16G16B16A16_SFLOAT,
                               VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_SAMPLED_BIT |
                               VK_IMAGE_USAGE_TRANSFER_DST_BIT,
                               imgs[i], mems[i])) {
                RLOGE("post image %d failed", i);
                return false;
            }
            *views[i] = createView2D(dev, *imgs[i], VK_FORMAT_R16G16B16A16_SFLOAT,
                                     VK_IMAGE_ASPECT_COLOR_BIT);
        }
    }

    // ---- shadow atlas: 2048x1024, cascade 0 in the left tile ---------------
    if (!createImage2D(dev, pd, kShadowTile * 2, kShadowTile, VK_FORMAT_D32_SFLOAT,
                       VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT |
                       VK_IMAGE_USAGE_SAMPLED_BIT,
                       &shadowImg, &shadowMem)) {
        RLOGE("shadow atlas failed");
        return false;
    }
    shadowView = createView2D(dev, shadowImg, VK_FORMAT_D32_SFLOAT,
                              VK_IMAGE_ASPECT_DEPTH_BIT);
    if (!shadowView) { RLOGE("shadow view failed"); return false; }

    shadowRP = createShadowRenderPass(dev, VK_FORMAT_D32_SFLOAT);
    if (!shadowRP) { RLOGE("shadow render pass failed"); return false; }

    {
        VkImageView att = shadowView;
        VkFramebufferCreateInfo fci{VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO};
        fci.renderPass      = shadowRP;
        fci.attachmentCount = 1;
        fci.pAttachments    = &att;
        fci.width           = kShadowTile * 2;
        fci.height          = kShadowTile;
        fci.layers          = 1;
        if (vkCreateFramebuffer(dev, &fci, nullptr, &shadowFB) != VK_SUCCESS) {
            RLOGE("shadow framebuffer failed");
            return false;
        }
    }

    // 2 x mat4 lightVP
    if (!createBuffer(dev, pd, 128, VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT,
                      VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                      &shadowUBO, &shadowUBOMem)) {
        RLOGE("shadow UBO failed");
        return false;
    }
    vkMapMemory(dev, shadowUBOMem, 0, 128, 0, &shadowUBOMap);


    // samplers
    VkSamplerCreateInfo sci{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
    sci.magFilter = VK_FILTER_LINEAR;
    sci.minFilter = VK_FILTER_LINEAR;
    sci.mipmapMode = VK_SAMPLER_MIPMAP_MODE_LINEAR;
    sci.addressModeU = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    sci.addressModeV = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    sci.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    sci.maxLod = 16.0f;
    if (vkCreateSampler(dev, &sci, nullptr, &sampLinear) != VK_SUCCESS) return false;
    sci.magFilter = VK_FILTER_NEAREST;
    sci.minFilter = VK_FILTER_NEAREST;
    if (vkCreateSampler(dev, &sci, nullptr, &sampNearest) != VK_SUCCESS) return false;

    // uniform buffers
    if (!createBuffer(dev, pd, sizeof(FrameUbo), VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT,
                      VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                      &frameUBO, &frameUBOMem)) return false;
    vkMapMemory(dev, frameUBOMem, 0, sizeof(FrameUbo), 0, &frameUBOMap);

    if (!createBuffer(dev, pd, sizeof(MaterialGpu) * kMaxMaterials, VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT,
                      VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                      &matUBO, &matUBOMem)) return false;
    vkMapMemory(dev, matUBOMem, 0, sizeof(MaterialGpu) * kMaxMaterials, 0, &matUBOMap);

    MaterialGpu mats[kMaxMaterials]{};
    for (uint32_t i = 0; i < kMaxMaterials; ++i) {
        mats[i].albedoAO[0] = 0.55f; mats[i].albedoAO[1] = 0.50f;
        mats[i].albedoAO[2] = 0.44f; mats[i].albedoAO[3] = 1.0f;
        mats[i].params[0] = 0.0f;    // metallic
        mats[i].params[1] = 0.62f;   // roughness
        mats[i].params[2] = 0.0f;    // emissive
        mats[i].params[3] = 1.0f;    // specular
        mats[i].uvScaleOffset[0] = 16.0f;
        mats[i].uvScaleOffset[1] = 16.0f;
        mats[i].uvScaleOffset[2] = 0.0f;
        mats[i].uvScaleOffset[3] = 0.0f;
    }
    auto setMat = [&](int i, float r, float g, float b, float metal, float rough) {
        mats[i].albedoAO[0] = r; mats[i].albedoAO[1] = g;
        mats[i].albedoAO[2] = b; mats[i].albedoAO[3] = 1.0f;
        mats[i].params[0] = metal;
        mats[i].params[1] = rough;
    };
    setMat(0, 0.20f, 0.25f, 0.13f, 0.0f, 0.95f);   // terrain: dry grass
    setMat(1, 0.07f, 0.07f, 0.08f, 0.0f, 0.72f);   // asphalt
    setMat(2, 0.62f, 0.60f, 0.55f, 0.0f, 0.85f);   // warm white
    setMat(3, 0.55f, 0.47f, 0.36f, 0.0f, 0.90f);   // sand
    setMat(4, 0.20f, 0.28f, 0.34f, 0.4f, 0.25f);   // blue glass
    setMat(5, 0.42f, 0.42f, 0.42f, 0.0f, 0.92f);   // concrete
    setMat(6, 0.48f, 0.26f, 0.18f, 0.0f, 0.88f);   // terracotta
    setMat(7, 0.16f, 0.30f, 0.30f, 0.5f, 0.22f);   // teal glass
    setMat(8, 0.10f, 0.12f, 0.16f, 0.6f, 0.18f);   // dark glass
    setMat(9, 0.72f, 0.72f, 0.70f, 0.0f, 0.80f);   // white stucco
    memcpy(matUBOMap, mats, sizeof(mats));

    if (!createBuffer(dev, pd, sizeof(LightUbo), VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT,
                      VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                      &lightUBO, &lightUBOMem)) return false;
    vkMapMemory(dev, lightUBOMem, 0, sizeof(LightUbo), 0, &lightUBOMap);

    // ---- white 1x1 texture ------------------------------------------------
    if (!createImage2D(dev, pd, 1, 1, VK_FORMAT_R8G8B8A8_UNORM,
                       VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT,
                       &whiteImg, &whiteMem)) return false;
    whiteView = createView2D(dev, whiteImg, VK_FORMAT_R8G8B8A8_UNORM, VK_IMAGE_ASPECT_COLOR_BIT);

    // ---- terrain ----------------------------------------------------------
    // Grid resolution is overridable so the geometry-cost slope can be measured
    // without a rebuild:
    //   adb shell setprop debug.phase0.grid 707   -> ~3.0 M triangles
    //   adb shell setprop debug.phase0.grid 0     -> back to the 384 default
    int N = 384;
    {
        char gp[PROP_VALUE_MAX] = {0};
        __system_property_get("debug.phase0.grid", gp);
        if (gp[0]) {
            int v = atoi(gp);
            if (v >= 16 && v <= 1024) N = v;
        }
    }
    const float SIZE = 1000.0f;
    const float step = SIZE / (float)N;
    const float origin = -SIZE * 0.5f;

    vertexCount = (uint32_t)((N + 1) * (N + 1));
    indexCount = (uint32_t)(N * N * 6);

    std::vector<Vertex> verts;
    verts.resize(vertexCount);
    for (int z = 0; z <= N; ++z) {
        for (int x = 0; x <= N; ++x) {
            float wx = origin + x * step;
            float wz = origin + z * step;
            float wy = terrainHeight(wx, wz);
            float n[3];
            terrainNormal(wx, wz, n);
            Vertex& vv = verts[z * (N + 1) + x];
            vv.px = wx; vv.py = wy; vv.pz = wz;
            vv.nx = n[0]; vv.ny = n[1]; vv.nz = n[2];
            vv.tx = 1.0f; vv.ty = 0.0f; vv.tz = 0.0f; vv.tw = 1.0f;
            vv.u = (float)x / (float)N;
            vv.v = (float)z / (float)N;
        }
    }

    std::vector<uint32_t> idx;
    idx.resize(indexCount);
    uint32_t k = 0;
    for (int z = 0; z < N; ++z) {
        for (int x = 0; x < N; ++x) {
            uint32_t i0 = (uint32_t)(z * (N + 1) + x);
            uint32_t i1 = i0 + 1;
            uint32_t i2 = i0 + (uint32_t)(N + 1);
            uint32_t i3 = i2 + 1;
            idx[k++] = i0; idx[k++] = i2; idx[k++] = i1;
            idx[k++] = i1; idx[k++] = i2; idx[k++] = i3;
        }
    }

    // The terrain counts were set before the city appended geometry; the draw
    // calls use these members, so refresh them from the real vector sizes.
    if (am) {
        if (!loadMap(am, verts, idx)) {
            RLOGI("map : no packed map in assets, keeping the generated terrain");
        }
    }
    vertexCount = (uint32_t)verts.size();
    indexCount  = (uint32_t)idx.size();

    VkDeviceSize vsize = (VkDeviceSize)verts.size() * sizeof(Vertex);
    VkDeviceSize isize = (VkDeviceSize)idx.size() * sizeof(uint32_t);

    VkBuffer vstage = VK_NULL_HANDLE, istage = VK_NULL_HANDLE;
    VkDeviceMemory vstageMem = VK_NULL_HANDLE, istageMem = VK_NULL_HANDLE;

    if (!createBuffer(dev, pd, vsize, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                      VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                      &vstage, &vstageMem)) return false;
    if (!createBuffer(dev, pd, isize, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                      VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                      &istage, &istageMem)) return false;

    void* ptr = nullptr;
    vkMapMemory(dev, vstageMem, 0, vsize, 0, &ptr); memcpy(ptr, verts.data(), (size_t)vsize); vkUnmapMemory(dev, vstageMem);
    vkMapMemory(dev, istageMem, 0, isize, 0, &ptr); memcpy(ptr, idx.data(), (size_t)isize); vkUnmapMemory(dev, istageMem);

    if (!createBuffer(dev, pd, vsize,
                      VK_BUFFER_USAGE_VERTEX_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT |
                      VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                      VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, &vbuf, &vbufMem)) return false;
    if (!createBuffer(dev, pd, isize,
                      VK_BUFFER_USAGE_INDEX_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT |
                      VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                      VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, &ibuf, &ibufMem)) return false;

    // one-time upload command buffer
    {
        VkCommandPoolCreateInfo pci{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pci.queueFamilyIndex = qfam;
        pci.flags = VK_COMMAND_POOL_CREATE_TRANSIENT_BIT;
        VkCommandPool pool = VK_NULL_HANDLE;
        vkCreateCommandPool(dev, &pci, nullptr, &pool);

        VkCommandBufferAllocateInfo cbi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        cbi.commandPool = pool;
        cbi.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        cbi.commandBufferCount = 1;
        VkCommandBuffer cb = VK_NULL_HANDLE;
        vkAllocateCommandBuffers(dev, &cbi, &cb);

        VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        vkBeginCommandBuffer(cb, &bi);

        VkBufferCopy bc{};
        bc.size = vsize;
        vkCmdCopyBuffer(cb, vstage, vbuf, 1, &bc);
        bc.size = isize;
        vkCmdCopyBuffer(cb, istage, ibuf, 1, &bc);

        // white 1x1 pixel must come from its own staging buffer, not the vertex data
        VkBuffer wstage = VK_NULL_HANDLE;
        VkDeviceMemory wstageMem = VK_NULL_HANDLE;
        if (!createBuffer(dev, pd, 4, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                          VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                          &wstage, &wstageMem)) return false;
        void* wp = nullptr;
        vkMapMemory(dev, wstageMem, 0, 4, 0, &wp);
        ((uint32_t*)wp)[0] = 0xFFFFFFFFu;
        vkUnmapMemory(dev, wstageMem);

        // white texture upload + layout
        VkImageMemoryBarrier ib{};
        ib.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
        ib.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED;
        ib.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
        ib.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        ib.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        ib.image = whiteImg;
        ib.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        ib.subresourceRange.levelCount = 1;
        ib.subresourceRange.layerCount = 1;
        ib.srcAccessMask = 0;
        ib.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
                             VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, nullptr, 0, nullptr,
                             1, &ib);

        VkBufferImageCopy bic{};
        bic.imageSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        bic.imageSubresource.layerCount = 1;
        bic.imageExtent = {1, 1, 1};
        vkCmdCopyBufferToImage(cb, wstage, whiteImg, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &bic);

        ib.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
        ib.newLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        ib.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        ib.dstAccessMask = VK_ACCESS_SHADER_READ_BIT;
        vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TRANSFER_BIT,
                             VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, 0, 0, nullptr, 0,
                             nullptr, 1, &ib);

        // make the buffer copies visible to vertex/index fetch
        VkBufferMemoryBarrier bb[2]{};
        for (int i = 0; i < 2; ++i) {
            bb[i].sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER;
            bb[i].srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
            bb[i].dstAccessMask = VK_ACCESS_VERTEX_ATTRIBUTE_READ_BIT | VK_ACCESS_INDEX_READ_BIT;
            bb[i].srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
            bb[i].dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
            bb[i].size = VK_WHOLE_SIZE;
        }
        bb[0].buffer = vbuf;
        bb[1].buffer = ibuf;
        vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TRANSFER_BIT,
                             VK_PIPELINE_STAGE_VERTEX_INPUT_BIT, 0, 0, nullptr, 2, bb,
                             0, nullptr);

        // ---- zero the TAA history so frame 1 never reads uninitialised
        // memory. A NaN in the history would survive mix(h, cur, 1.0) because
        // NaN * 0.0 is still NaN.
        for (int i = 0; i < 2; ++i) {
            imageBarrier(cb, hist[i],
                         VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                         0, VK_ACCESS_TRANSFER_WRITE_BIT,
                         VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT);
            VkClearColorValue cv{};
            cv.float32[0] = 0.0f; cv.float32[1] = 0.0f;
            cv.float32[2] = 0.0f; cv.float32[3] = 1.0f;
            VkImageSubresourceRange r{};
            r.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
            r.levelCount = 1;
            r.layerCount = 1;
            vkCmdClearColorImage(cb, hist[i], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, &cv, 1, &r);
            imageBarrier(cb, hist[i],
                         VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                         VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                         VK_ACCESS_TRANSFER_WRITE_BIT, VK_ACCESS_SHADER_READ_BIT,
                         VK_PIPELINE_STAGE_TRANSFER_BIT,
                         VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);
        }

        // ---- debug readback of the uploaded buffers ----------------------
        vkEndCommandBuffer(cb);
        VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        si.commandBufferCount = 1;
        si.pCommandBuffers = &cb;
        vkQueueSubmit(queue, 1, &si, VK_NULL_HANDLE);
        vkQueueWaitIdle(queue);

        vkDestroyBuffer(dev, wstage, nullptr);
        vkFreeMemory(dev, wstageMem, nullptr);

        vkDestroyCommandPool(dev, pool, nullptr);
    }

    vkDestroyBuffer(dev, vstage, nullptr);
    vkFreeMemory(dev, vstageMem, nullptr);
    vkDestroyBuffer(dev, istage, nullptr);
    vkFreeMemory(dev, istageMem, nullptr);

    // ---- descriptor layouts ----------------------------------------------
    VkDescriptorSetLayoutBinding gb[3]{};
    gb[0].binding = 0; gb[0].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
    gb[0].descriptorCount = 1; gb[0].stageFlags = VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT;
    gb[1].binding = 1; gb[1].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
    gb[1].descriptorCount = 1; gb[1].stageFlags = VK_SHADER_STAGE_FRAGMENT_BIT;
    gb[2].binding = 2; gb[2].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
    gb[2].descriptorCount = 1; gb[2].stageFlags = VK_SHADER_STAGE_FRAGMENT_BIT;

    VkDescriptorSetLayoutCreateInfo lci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
    lci.bindingCount = 3; lci.pBindings = gb;
    if (vkCreateDescriptorSetLayout(dev, &lci, nullptr, &gbufLayout) != VK_SUCCESS) return false;

    VkDescriptorSetLayoutBinding lb[8]{};
    for (int i = 0; i < 6; ++i) {
        lb[i].binding = (uint32_t)i;
        lb[i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        lb[i].descriptorCount = 1;
        lb[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
    }
    lb[6].binding = 6; lb[6].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
    lb[6].descriptorCount = 1; lb[6].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
    lb[7].binding = 7; lb[7].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
    lb[7].descriptorCount = 1; lb[7].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;

    lci.bindingCount = 8; lci.pBindings = lb;
    if (vkCreateDescriptorSetLayout(dev, &lci, nullptr, &lightLayout) != VK_SUCCESS) return false;

    VkDescriptorSetLayoutBinding pb{};
    pb.binding = 0; pb.descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
    pb.descriptorCount = 1; pb.stageFlags = VK_SHADER_STAGE_FRAGMENT_BIT;
    lci.bindingCount = 1; lci.pBindings = &pb;
    if (vkCreateDescriptorSetLayout(dev, &lci, nullptr, &presentLayout) != VK_SUCCESS) return false;

    // ---- post-chain layouts ----------------------------------------------
    // taa: current, history, velocity, depth + resolved/history storage
    {
        VkDescriptorSetLayoutBinding t[6]{};
        for (int i = 0; i < 4; ++i) {
            t[i].binding = (uint32_t)i;
            t[i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
            t[i].descriptorCount = 1;
            t[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        }
        for (int i = 4; i < 6; ++i) {
            t[i].binding = (uint32_t)i;
            t[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
            t[i].descriptorCount = 1;
            t[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        }
        lci.bindingCount = 6; lci.pBindings = t;
        if (vkCreateDescriptorSetLayout(dev, &lci, nullptr, &taaLayout) != VK_SUCCESS) return false;
    }

    // blur: colour, velocity + blurred storage
    {
        VkDescriptorSetLayoutBinding t[3]{};
        t[0].binding = 0; t[0].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        t[0].descriptorCount = 1; t[0].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        t[1].binding = 1; t[1].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        t[1].descriptorCount = 1; t[1].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        t[2].binding = 2; t[2].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
        t[2].descriptorCount = 1; t[2].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        lci.bindingCount = 3; lci.pBindings = t;
        if (vkCreateDescriptorSetLayout(dev, &lci, nullptr, &blurLayout) != VK_SUCCESS) return false;
    }

    // upscale: source + destination storage
    {
        VkDescriptorSetLayoutBinding t[2]{};
        t[0].binding = 0; t[0].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        t[0].descriptorCount = 1; t[0].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        t[1].binding = 1; t[1].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
        t[1].descriptorCount = 1; t[1].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        lci.bindingCount = 2; lci.pBindings = t;
        if (vkCreateDescriptorSetLayout(dev, &lci, nullptr, &upscaleLayout) != VK_SUCCESS) return false;
    }

    // shadow: lightVP UBO (vertex) + alpha test texture (fragment)
    {
        VkDescriptorSetLayoutBinding t[2]{};
        t[0].binding = 0; t[0].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
        t[0].descriptorCount = 1; t[0].stageFlags = VK_SHADER_STAGE_VERTEX_BIT;
        t[1].binding = 1; t[1].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        t[1].descriptorCount = 1; t[1].stageFlags = VK_SHADER_STAGE_FRAGMENT_BIT;
        lci.bindingCount = 2; lci.pBindings = t;
        if (vkCreateDescriptorSetLayout(dev, &lci, nullptr, &shadowLayout) != VK_SUCCESS) return false;
    }

    VkDescriptorPoolSize ps[3]{};
    ps[0].type = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER; ps[0].descriptorCount = 27;
    ps[1].type = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;         ps[1].descriptorCount = 6;
    ps[2].type = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;          ps[2].descriptorCount = 10;

    VkDescriptorPoolCreateInfo dpci{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
    dpci.maxSets = 9;
    dpci.poolSizeCount = 3;
    dpci.pPoolSizes = ps;
    if (vkCreateDescriptorPool(dev, &dpci, nullptr, &descPool) != VK_SUCCESS) return false;

    // Nine sets: gbuffer, lighting, present, taa x2, blur, upscale, shadow,
    // and the raw-present bypass set. (There used to be a tenth, an unused
    // second shadowLayout, which just wasted a UBO and a sampler in the pool.)
    VkDescriptorSetLayout layouts[9] = {gbufLayout, lightLayout, presentLayout,
                                        taaLayout, taaLayout,
                                        blurLayout, upscaleLayout,
                                        shadowLayout,
                                        presentLayout};
    VkDescriptorSet sets[9]{};
    VkDescriptorSetAllocateInfo dsa{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
    dsa.descriptorPool = descPool;
    dsa.descriptorSetCount = 9;
    dsa.pSetLayouts = layouts;
    if (vkAllocateDescriptorSets(dev, &dsa, sets) != VK_SUCCESS) return false;
    gbufSet = sets[0]; lightSet = sets[1]; presentSet = sets[2];
    taaSet[0] = sets[3]; taaSet[1] = sets[4];
    blurSet = sets[5]; upscaleSet = sets[6];
    shadowSet = sets[7];
    presentSetRaw = sets[8];

    // ---- write descriptors ------------------------------------------------
    VkDescriptorBufferInfo dbiFrame{frameUBO, 0, sizeof(FrameUbo)};
    VkDescriptorBufferInfo dbiMat{matUBO, 0, sizeof(MaterialGpu) * kMaxMaterials};
    VkDescriptorImageInfo diiWhite{sampLinear,
                                   mapLoaded ? texArrayView : whiteView,
                                   VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};

    VkWriteDescriptorSet w[3]{};
    w[0].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET; w[0].dstSet = gbufSet;
    w[0].dstBinding = 0; w[0].descriptorCount = 1;
    w[0].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER; w[0].pBufferInfo = &dbiFrame;
    w[1].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET; w[1].dstSet = gbufSet;
    w[1].dstBinding = 1; w[1].descriptorCount = 1;
    w[1].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER; w[1].pBufferInfo = &dbiMat;
    w[2].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET; w[2].dstSet = gbufSet;
    w[2].dstBinding = 2; w[2].descriptorCount = 1;
    w[2].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER; w[2].pImageInfo = &diiWhite;
    vkUpdateDescriptorSets(dev, 3, w, 0, nullptr);

    VkDescriptorImageInfo diiG[6]{};
    // The G-buffer attachment order is albedo, normal, metal, velocity,
    // emissive (gbuffer.frag locations 0..4). The lighting pass used to bind
    // gview[3] as emissive and gview[4] as depth, i.e. velocity as emissive
    // and emissive as depth: the sky never took the background branch because
    // depth read 0, and world position was reconstructed from a bogus z.
    const int kLightView[5] = {0, 1, 2, 4, -1};   // -1 = the depth attachment
    for (int i = 0; i < 5; ++i) {
        diiG[i].sampler = sampNearest;
        if (kLightView[i] >= 0) {
            diiG[i].imageView = gview[kLightView[i]];
            diiG[i].imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        } else {
            diiG[i].imageView = dview;
            diiG[i].imageLayout = VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL;
        }
    }
    // binding 5 is the shadow atlas, not the white fallback. Nearest sampling
    // because lighting.comp does its own 4-tap PCF; linear filtering a depth
    // format is also not guaranteed on this GPU.
    diiG[5].sampler = sampNearest;
    diiG[5].imageView = shadowView;
    diiG[5].imageLayout = VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL;

    VkDescriptorImageInfo diiHdr{sampLinear, hdrView, VK_IMAGE_LAYOUT_GENERAL};
    VkDescriptorBufferInfo dbiLight{lightUBO, 0, sizeof(LightUbo)};

    VkWriteDescriptorSet lw[8]{};
    for (int i = 0; i < 6; ++i) {
        lw[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        lw[i].dstSet = lightSet;
        lw[i].dstBinding = (uint32_t)i;
        lw[i].descriptorCount = 1;
        lw[i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        lw[i].pImageInfo = &diiG[i];
    }
    lw[6].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
    lw[6].dstSet = lightSet; lw[6].dstBinding = 6; lw[6].descriptorCount = 1;
    lw[6].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER; lw[6].pBufferInfo = &dbiLight;
    lw[7].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
    lw[7].dstSet = lightSet; lw[7].dstBinding = 7; lw[7].descriptorCount = 1;
    lw[7].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE; lw[7].pImageInfo = &diiHdr;
    vkUpdateDescriptorSets(dev, 8, lw, 0, nullptr);

    // ---- shadow descriptors ----------------------------------------------
    {
        VkDescriptorBufferInfo dbiShadow{shadowUBO, 0, 128};
        VkDescriptorImageInfo  diiAlpha{sampNearest, whiteView,
                                       VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};

        VkWriteDescriptorSet sw[2]{};
        sw[0].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        sw[0].dstSet = shadowSet; sw[0].dstBinding = 0; sw[0].descriptorCount = 1;
        sw[0].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
        sw[0].pBufferInfo = &dbiShadow;
        sw[1].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        sw[1].dstSet = shadowSet; sw[1].dstBinding = 1; sw[1].descriptorCount = 1;
        sw[1].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        sw[1].pImageInfo = &diiAlpha;
        vkUpdateDescriptorSets(dev, 2, sw, 0, nullptr);
    }

    // ---- TAA + blur descriptors ------------------------------------------
    // presentSet and upscaleSet are written in createPresentPipeline(), once
    // the swapchain-sized target exists.
    for (int s = 0; s < 2; ++s) {
        VkDescriptorImageInfo in[4];
        in[0].sampler = sampLinear;  in[0].imageView = hdrView;
        in[0].imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        in[1].sampler = sampLinear;  in[1].imageView = histView[1 - s];
        in[1].imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        in[2].sampler = sampNearest; in[2].imageView = gview[3];
        in[2].imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        in[3].sampler = sampNearest; in[3].imageView = dview;
        in[3].imageLayout = VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL;

        VkDescriptorImageInfo out[2];
        out[0].sampler = VK_NULL_HANDLE; out[0].imageView = resolvedView;
        out[0].imageLayout = VK_IMAGE_LAYOUT_GENERAL;
        out[1].sampler = VK_NULL_HANDLE; out[1].imageView = histView[s];
        out[1].imageLayout = VK_IMAGE_LAYOUT_GENERAL;

        VkWriteDescriptorSet w[6]{};
        for (int i = 0; i < 4; ++i) {
            w[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            w[i].dstSet = taaSet[s]; w[i].dstBinding = (uint32_t)i;
            w[i].descriptorCount = 1;
            w[i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
            w[i].pImageInfo = &in[i];
        }
        for (int i = 0; i < 2; ++i) {
            w[4 + i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            w[4 + i].dstSet = taaSet[s]; w[4 + i].dstBinding = (uint32_t)(4 + i);
            w[4 + i].descriptorCount = 1;
            w[4 + i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
            w[4 + i].pImageInfo = &out[i];
        }
        vkUpdateDescriptorSets(dev, 6, w, 0, nullptr);
    }

    {
        VkDescriptorImageInfo bi[2];
        bi[0].sampler = sampLinear;  bi[0].imageView = resolvedView;
        bi[0].imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        bi[1].sampler = sampNearest; bi[1].imageView = gview[3];
        bi[1].imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;

        VkDescriptorImageInfo bo;
        bo.sampler = VK_NULL_HANDLE; bo.imageView = blurView;
        bo.imageLayout = VK_IMAGE_LAYOUT_GENERAL;

        VkWriteDescriptorSet w[3]{};
        for (int i = 0; i < 2; ++i) {
            w[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            w[i].dstSet = blurSet; w[i].dstBinding = (uint32_t)i;
            w[i].descriptorCount = 1;
            w[i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
            w[i].pImageInfo = &bi[i];
        }
        w[2].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        w[2].dstSet = blurSet; w[2].dstBinding = 2;
        w[2].descriptorCount = 1;
        w[2].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
        w[2].pImageInfo = &bo;
        vkUpdateDescriptorSets(dev, 3, w, 0, nullptr);
    }

    // ---- pipeline layouts -------------------------------------------------
    VkPushConstantRange pcr{};
    pcr.stageFlags = VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT;
    pcr.offset = 0;
    pcr.size = sizeof(PushModel);

    VkPipelineLayoutCreateInfo plci{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
    plci.setLayoutCount = 1; plci.pSetLayouts = &gbufLayout;
    plci.pushConstantRangeCount = 1; plci.pPushConstantRanges = &pcr;
    if (vkCreatePipelineLayout(dev, &plci, nullptr, &gbufPipeLayout) != VK_SUCCESS) return false;

    VkPushConstantRange pcrPresent{};
    pcrPresent.stageFlags = VK_SHADER_STAGE_FRAGMENT_BIT;
    pcrPresent.offset = 0;
    pcrPresent.size = 16;
    plci.setLayoutCount = 1; plci.pSetLayouts = &presentLayout;
    plci.pushConstantRangeCount = 1; plci.pPushConstantRanges = &pcrPresent;
    if (vkCreatePipelineLayout(dev, &plci, nullptr, &presentPipeLayout) != VK_SUCCESS) return false;

    plci.setLayoutCount = 1; plci.pSetLayouts = &lightLayout;
    plci.pushConstantRangeCount = 0; plci.pPushConstantRanges = nullptr;
    if (vkCreatePipelineLayout(dev, &plci, nullptr, &lightPipeLayout) != VK_SUCCESS) return false;

    // ---- G-buffer pipeline ------------------------------------------------
    VkShaderModule vs = makeModule(dev, kGbufferVertSpv, kGbufferVertSpvSize);
    VkShaderModule fs = makeModule(dev, kGbufferFragSpv, kGbufferFragSpvSize);
    if (!vs || !fs) { RLOGE("gbuffer shader module failed"); return false; }

    VkPipelineShaderStageCreateInfo st[2]{};
    st[0].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    st[0].stage = VK_SHADER_STAGE_VERTEX_BIT; st[0].module = vs; st[0].pName = "main";
    st[1].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    st[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT; st[1].module = fs; st[1].pName = "main";

    VkVertexInputBindingDescription vib{};
    vib.binding = 0; vib.stride = sizeof(Vertex); vib.inputRate = VK_VERTEX_INPUT_RATE_VERTEX;

    VkVertexInputAttributeDescription via[4]{};
    via[0] = {0, 0, VK_FORMAT_R32G32B32_SFLOAT, offsetof(Vertex, px)};
    via[1] = {1, 0, VK_FORMAT_R32G32B32_SFLOAT, offsetof(Vertex, nx)};
    via[2] = {2, 0, VK_FORMAT_R32G32B32A32_SFLOAT, offsetof(Vertex, tx)};
    via[3] = {3, 0, VK_FORMAT_R32G32_SFLOAT, offsetof(Vertex, u)};

    VkPipelineVertexInputStateCreateInfo vis{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
    vis.vertexBindingDescriptionCount = 1; vis.pVertexBindingDescriptions = &vib;
    vis.vertexAttributeDescriptionCount = 4; vis.pVertexAttributeDescriptions = via;

    VkPipelineInputAssemblyStateCreateInfo ias{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
    ias.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;

    VkViewport vp{0, 0, (float)rw, (float)rh, 0.0f, 1.0f};
    VkRect2D sc{{0, 0}, {rw, rh}};
    VkPipelineViewportStateCreateInfo vps{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
    vps.viewportCount = 1; vps.pViewports = &vp;
    vps.scissorCount = 1; vps.pScissors = &sc;

    VkPipelineRasterizationStateCreateInfo rs{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
    rs.polygonMode = VK_POLYGON_MODE_FILL;
    rs.cullMode = VK_CULL_MODE_NONE;
    rs.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
    rs.lineWidth = 1.0f;

    VkPipelineMultisampleStateCreateInfo ms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
    ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;

    VkPipelineDepthStencilStateCreateInfo ds{VK_STRUCTURE_TYPE_PIPELINE_DEPTH_STENCIL_STATE_CREATE_INFO};
    ds.depthTestEnable = VK_TRUE;
    ds.depthWriteEnable = VK_TRUE;
    ds.depthCompareOp = VK_COMPARE_OP_LESS_OR_EQUAL;

    VkPipelineColorBlendAttachmentState cba[5]{};
    for (int i = 0; i < 5; ++i) {
        cba[i].blendEnable = VK_FALSE;
        cba[i].colorWriteMask = VK_COLOR_COMPONENT_R_BIT | VK_COLOR_COMPONENT_G_BIT |
                                VK_COLOR_COMPONENT_B_BIT | VK_COLOR_COMPONENT_A_BIT;
    }
    VkPipelineColorBlendStateCreateInfo cbs{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
    cbs.attachmentCount = 5; cbs.pAttachments = cba;

    VkGraphicsPipelineCreateInfo gpci{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
    gpci.stageCount = 2; gpci.pStages = st;
    gpci.pVertexInputState = &vis;
    gpci.pInputAssemblyState = &ias;
    gpci.pViewportState = &vps;
    gpci.pRasterizationState = &rs;
    gpci.pMultisampleState = &ms;
    gpci.pDepthStencilState = &ds;
    gpci.pColorBlendState = &cbs;
    gpci.layout = gbufPipeLayout;
    gpci.renderPass = gbufRP;
    gpci.subpass = 0;

    VkResult pr = vkCreateGraphicsPipelines(dev, VK_NULL_HANDLE, 1, &gpci, nullptr, &gbufPipe);
    vkDestroyShaderModule(dev, vs, nullptr);
    vkDestroyShaderModule(dev, fs, nullptr);
    if (pr != VK_SUCCESS) { RLOGE("gbuffer pipeline failed %d", (int)pr); return false; }

    // ---- lighting pipeline ------------------------------------------------
    VkShaderModule cs = makeModule(dev, kLightingCompSpv, kLightingCompSpvSize);
    if (!cs) { RLOGE("lighting shader module failed"); return false; }

    VkComputePipelineCreateInfo cpci{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
    cpci.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    cpci.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
    cpci.stage.module = cs;
    cpci.stage.pName = "main";
    cpci.layout = lightPipeLayout;

    pr = vkCreateComputePipelines(dev, VK_NULL_HANDLE, 1, &cpci, nullptr, &lightPipe);
    vkDestroyShaderModule(dev, cs, nullptr);
    if (pr != VK_SUCCESS) { RLOGE("lighting pipeline failed %d", (int)pr); return false; }

    // ---- post-chain compute pipelines ------------------------------------
    auto makeCompute = [&](const uint32_t* spv, size_t bytes, VkDescriptorSetLayout set,
                           uint32_t pushBytes, VkPipelineLayout* outLayout,
                           VkPipeline* outPipe) -> bool {
        VkPushConstantRange r{};
        r.stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        r.offset = 0;
        r.size = pushBytes;

        VkPipelineLayoutCreateInfo pl{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        pl.setLayoutCount = 1;
        pl.pSetLayouts = &set;
        pl.pushConstantRangeCount = pushBytes ? 1u : 0u;
        pl.pPushConstantRanges = pushBytes ? &r : nullptr;
        if (vkCreatePipelineLayout(dev, &pl, nullptr, outLayout) != VK_SUCCESS) return false;

        VkShaderModule m = makeModule(dev, spv, bytes);
        if (!m) return false;

        VkComputePipelineCreateInfo ci{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        ci.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
        ci.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
        ci.stage.module = m;
        ci.stage.pName = "main";
        ci.layout = *outLayout;

        VkResult res = vkCreateComputePipelines(dev, VK_NULL_HANDLE, 1, &ci, nullptr, outPipe);
        vkDestroyShaderModule(dev, m, nullptr);
        return res == VK_SUCCESS;
    };

    if (!makeCompute(kTaaCompSpv, kTaaCompSpvSize, taaLayout, 32,
                     &taaPipeLayout, &taaPipe)) {
        RLOGE("taa pipeline failed");
        return false;
    }
    if (!makeCompute(kBlurCompSpv, kBlurCompSpvSize, blurLayout, 16,
                     &blurPipeLayout, &blurPipe)) {
        RLOGE("blur pipeline failed");
        return false;
    }
    if (!makeCompute(kUpscaleCompSpv, kUpscaleCompSpvSize, upscaleLayout, 32,
                     &upscalePipeLayout, &upscalePipe)) {
        RLOGE("upscale pipeline failed");
        return false;
    }

    // ---- shadow pipeline (depth only, dynamic viewport per cascade) --------
    {
        VkPushConstantRange spr{};
        spr.stageFlags = VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT;
        spr.offset = 0;
        spr.size = 68;   // mat4 model + uint cascade

        VkPipelineLayoutCreateInfo spl{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        spl.setLayoutCount = 1;
        spl.pSetLayouts = &shadowLayout;
        spl.pushConstantRangeCount = 1;
        spl.pPushConstantRanges = &spr;
        if (vkCreatePipelineLayout(dev, &spl, nullptr, &shadowPipeLayout) != VK_SUCCESS) {
            RLOGE("shadow pipeline layout failed");
            return false;
        }

        VkShaderModule svs = makeModule(dev, kShadowVertSpv, kShadowVertSpvSize);
        VkShaderModule sfs = makeModule(dev, kShadowFragSpv, kShadowFragSpvSize);
        if (!svs || !sfs) { RLOGE("shadow shader module failed"); return false; }

        VkPipelineShaderStageCreateInfo sst[2]{};
        sst[0].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
        sst[0].stage = VK_SHADER_STAGE_VERTEX_BIT; sst[0].module = svs; sst[0].pName = "main";
        sst[1].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
        sst[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT; sst[1].module = sfs; sst[1].pName = "main";

        VkVertexInputBindingDescription svib{};
        svib.binding = 0; svib.stride = sizeof(Vertex);
        svib.inputRate = VK_VERTEX_INPUT_RATE_VERTEX;

        VkVertexInputAttributeDescription svia[2]{};
        svia[0] = {0, 0, VK_FORMAT_R32G32B32_SFLOAT, offsetof(Vertex, px)};
        svia[1] = {1, 0, VK_FORMAT_R32G32_SFLOAT,    offsetof(Vertex, u)};

        VkPipelineVertexInputStateCreateInfo svis{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        svis.vertexBindingDescriptionCount = 1;
        svis.pVertexBindingDescriptions = &svib;
        svis.vertexAttributeDescriptionCount = 2;
        svis.pVertexAttributeDescriptions = svia;

        VkPipelineInputAssemblyStateCreateInfo sias{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
        sias.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;

        VkPipelineViewportStateCreateInfo svps{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
        svps.viewportCount = 1;
        svps.scissorCount = 1;

        VkDynamicState dyn[2] = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
        VkPipelineDynamicStateCreateInfo spds{VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO};
        spds.dynamicStateCount = 2;
        spds.pDynamicStates = dyn;

        VkPipelineRasterizationStateCreateInfo srs{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
        srs.polygonMode = VK_POLYGON_MODE_FILL;
        srs.cullMode = VK_CULL_MODE_NONE;
        srs.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
        srs.lineWidth = 1.0f;
        // Slope-scaled bias on top of the shader's own bias: terrain at grazing
        // light angles acnes badly without it.
        srs.depthBiasEnable = VK_TRUE;
        srs.depthBiasConstantFactor = 1.25f;
        srs.depthBiasSlopeFactor = 1.75f;

        VkPipelineMultisampleStateCreateInfo sms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
        sms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;

        VkPipelineDepthStencilStateCreateInfo sds{VK_STRUCTURE_TYPE_PIPELINE_DEPTH_STENCIL_STATE_CREATE_INFO};
        sds.depthTestEnable = VK_TRUE;
        sds.depthWriteEnable = VK_TRUE;
        sds.depthCompareOp = VK_COMPARE_OP_LESS_OR_EQUAL;

        VkGraphicsPipelineCreateInfo sgp{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
        sgp.stageCount = 2; sgp.pStages = sst;
        sgp.pVertexInputState = &svis;
        sgp.pInputAssemblyState = &sias;
        sgp.pViewportState = &svps;
        sgp.pRasterizationState = &srs;
        sgp.pMultisampleState = &sms;
        sgp.pDepthStencilState = &sds;
        sgp.pDynamicState = &spds;
        sgp.layout = shadowPipeLayout;
        sgp.renderPass = shadowRP;
        sgp.subpass = 0;

        VkResult sr = vkCreateGraphicsPipelines(dev, VK_NULL_HANDLE, 1, &sgp, nullptr,
                                                &shadowPipe);
        vkDestroyShaderModule(dev, svs, nullptr);
        vkDestroyShaderModule(dev, sfs, nullptr);
        if (sr != VK_SUCCESS) { RLOGE("shadow pipeline failed %d", (int)sr); return false; }
    }

    RLOGI("renderer ready: %ux%u, %u tris", rw, rh, indexCount / 3);
    return true;
}

void Renderer::destroyPresentPipeline() {
    if (presentPipe) vkDestroyPipeline(dev, presentPipe, nullptr);
    presentPipe = VK_NULL_HANDLE;

    if (upView) vkDestroyImageView(dev, upView, nullptr);
    if (upImg) vkDestroyImage(dev, upImg, nullptr);
    if (upMem) vkFreeMemory(dev, upMem, nullptr);
    upView = VK_NULL_HANDLE;
    upImg  = VK_NULL_HANDLE;
    upMem  = VK_NULL_HANDLE;
    upInit = false;
}

void Renderer::destroy() {
    destroyPresentPipeline();
    if (gbufPipe) vkDestroyPipeline(dev, gbufPipe, nullptr);
    if (lightPipe) vkDestroyPipeline(dev, lightPipe, nullptr);
    if (taaPipe) vkDestroyPipeline(dev, taaPipe, nullptr);
    if (blurPipe) vkDestroyPipeline(dev, blurPipe, nullptr);
    if (upscalePipe) vkDestroyPipeline(dev, upscalePipe, nullptr);
    if (shadowPipe) vkDestroyPipeline(dev, shadowPipe, nullptr);
    if (gbufPipeLayout) vkDestroyPipelineLayout(dev, gbufPipeLayout, nullptr);
    if (lightPipeLayout) vkDestroyPipelineLayout(dev, lightPipeLayout, nullptr);
    if (presentPipeLayout) vkDestroyPipelineLayout(dev, presentPipeLayout, nullptr);
    if (taaPipeLayout) vkDestroyPipelineLayout(dev, taaPipeLayout, nullptr);
    if (blurPipeLayout) vkDestroyPipelineLayout(dev, blurPipeLayout, nullptr);
    if (upscalePipeLayout) vkDestroyPipelineLayout(dev, upscalePipeLayout, nullptr);
    if (shadowPipeLayout) vkDestroyPipelineLayout(dev, shadowPipeLayout, nullptr);
    if (descPool) vkDestroyDescriptorPool(dev, descPool, nullptr);
    if (gbufLayout) vkDestroyDescriptorSetLayout(dev, gbufLayout, nullptr);
    if (lightLayout) vkDestroyDescriptorSetLayout(dev, lightLayout, nullptr);
    if (presentLayout) vkDestroyDescriptorSetLayout(dev, presentLayout, nullptr);
    if (taaLayout) vkDestroyDescriptorSetLayout(dev, taaLayout, nullptr);
    if (blurLayout) vkDestroyDescriptorSetLayout(dev, blurLayout, nullptr);
    if (upscaleLayout) vkDestroyDescriptorSetLayout(dev, upscaleLayout, nullptr);
    if (shadowLayout) vkDestroyDescriptorSetLayout(dev, shadowLayout, nullptr);

    for (int i = 0; i < 5; ++i) {
        if (gview[i]) vkDestroyImageView(dev, gview[i], nullptr);
        if (gimg[i]) vkDestroyImage(dev, gimg[i], nullptr);
        if (gmem[i]) vkFreeMemory(dev, gmem[i], nullptr);
        gview[i] = VK_NULL_HANDLE; gimg[i] = VK_NULL_HANDLE; gmem[i] = VK_NULL_HANDLE;
    }
    if (dview) vkDestroyImageView(dev, dview, nullptr);
    if (dimg) vkDestroyImage(dev, dimg, nullptr);
    if (dmem) vkFreeMemory(dev, dmem, nullptr);
    if (hdrView) vkDestroyImageView(dev, hdrView, nullptr);
    if (hdr) vkDestroyImage(dev, hdr, nullptr);
    if (hdrMem) vkFreeMemory(dev, hdrMem, nullptr);

    for (int i = 0; i < 2; ++i) {
        if (histView[i]) vkDestroyImageView(dev, histView[i], nullptr);
        if (hist[i]) vkDestroyImage(dev, hist[i], nullptr);
        if (histMem[i]) vkFreeMemory(dev, histMem[i], nullptr);
        histView[i] = VK_NULL_HANDLE; hist[i] = VK_NULL_HANDLE; histMem[i] = VK_NULL_HANDLE;
    }
    if (resolvedView) vkDestroyImageView(dev, resolvedView, nullptr);
    if (resolved) vkDestroyImage(dev, resolved, nullptr);
    if (resolvedMem) vkFreeMemory(dev, resolvedMem, nullptr);
    if (blurView) vkDestroyImageView(dev, blurView, nullptr);
    if (blurImg) vkDestroyImage(dev, blurImg, nullptr);
    if (blurMem) vkFreeMemory(dev, blurMem, nullptr);

    if (shadowFB) vkDestroyFramebuffer(dev, shadowFB, nullptr);
    if (shadowRP) vkDestroyRenderPass(dev, shadowRP, nullptr);
    if (shadowView) vkDestroyImageView(dev, shadowView, nullptr);
    if (shadowImg) vkDestroyImage(dev, shadowImg, nullptr);
    if (shadowMem) vkFreeMemory(dev, shadowMem, nullptr);
    if (shadowUBO) vkDestroyBuffer(dev, shadowUBO, nullptr);
    if (shadowUBOMem) vkFreeMemory(dev, shadowUBOMem, nullptr);
    if (whiteView) vkDestroyImageView(dev, whiteView, nullptr);
    if (whiteImg) vkDestroyImage(dev, whiteImg, nullptr);
    if (whiteMem) vkFreeMemory(dev, whiteMem, nullptr);
    if (gbufFB) vkDestroyFramebuffer(dev, gbufFB, nullptr);
    if (gbufRP) vkDestroyRenderPass(dev, gbufRP, nullptr);

    if (frameUBO) vkDestroyBuffer(dev, frameUBO, nullptr);
    if (frameUBOMem) vkFreeMemory(dev, frameUBOMem, nullptr);
    if (matUBO) vkDestroyBuffer(dev, matUBO, nullptr);
    if (matUBOMem) vkFreeMemory(dev, matUBOMem, nullptr);
    if (lightUBO) vkDestroyBuffer(dev, lightUBO, nullptr);
    if (lightUBOMem) vkFreeMemory(dev, lightUBOMem, nullptr);
    if (vbuf) vkDestroyBuffer(dev, vbuf, nullptr);
    if (vbufMem) vkFreeMemory(dev, vbufMem, nullptr);
    if (ibuf) vkDestroyBuffer(dev, ibuf, nullptr);
    if (ibufMem) vkFreeMemory(dev, ibufMem, nullptr);
    if (sampLinear) vkDestroySampler(dev, sampLinear, nullptr);
    if (sampNearest) vkDestroySampler(dev, sampNearest, nullptr);
}

bool Renderer::createPresentPipeline(VkRenderPass swapRP, VkExtent2D extent) {
    destroyPresentPipeline();

    outW = extent.width;
    outH = extent.height;

    if (!createImage2D(dev, pd, outW, outH, VK_FORMAT_R16G16B16A16_SFLOAT,
                       VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_SAMPLED_BIT,
                       &upImg, &upMem)) {
        RLOGE("upscale target failed");
        return false;
    }
    upView = createView2D(dev, upImg, VK_FORMAT_R16G16B16A16_SFLOAT, VK_IMAGE_ASPECT_COLOR_BIT);
    if (!upView) { RLOGE("upscale view failed"); return false; }

    VkShaderModule vs = makeModule(dev, kPresentVertSpv, kPresentVertSpvSize);
    VkShaderModule fs = makeModule(dev, kPresentFragSpv, kPresentFragSpvSize);
    if (!vs || !fs) return false;

    VkPipelineShaderStageCreateInfo st[2]{};
    st[0].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    st[0].stage = VK_SHADER_STAGE_VERTEX_BIT; st[0].module = vs; st[0].pName = "main";
    st[1].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    st[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT; st[1].module = fs; st[1].pName = "main";

    VkPipelineVertexInputStateCreateInfo vis{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
    VkPipelineInputAssemblyStateCreateInfo ias{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
    ias.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;

    VkViewport vp{0, 0, (float)extent.width, (float)extent.height, 0.0f, 1.0f};
    VkRect2D sc{{0, 0}, extent};
    VkPipelineViewportStateCreateInfo vps{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
    vps.viewportCount = 1; vps.pViewports = &vp;
    vps.scissorCount = 1; vps.pScissors = &sc;

    VkPipelineRasterizationStateCreateInfo rs{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
    rs.polygonMode = VK_POLYGON_MODE_FILL;
    rs.cullMode = VK_CULL_MODE_NONE;
    rs.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
    rs.lineWidth = 1.0f;

    VkPipelineMultisampleStateCreateInfo ms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
    ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;

    VkPipelineColorBlendAttachmentState cba{};
    cba.blendEnable = VK_FALSE;
    cba.colorWriteMask = 0xF;
    VkPipelineColorBlendStateCreateInfo cbs{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
    cbs.attachmentCount = 1; cbs.pAttachments = &cba;

    VkGraphicsPipelineCreateInfo gpci{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
    gpci.stageCount = 2; gpci.pStages = st;
    gpci.pVertexInputState = &vis;
    gpci.pInputAssemblyState = &ias;
    gpci.pViewportState = &vps;
    gpci.pRasterizationState = &rs;
    gpci.pMultisampleState = &ms;
    gpci.pColorBlendState = &cbs;
    gpci.layout = presentPipeLayout;
    gpci.renderPass = swapRP;

    VkResult r = vkCreateGraphicsPipelines(dev, VK_NULL_HANDLE, 1, &gpci, nullptr, &presentPipe);
    vkDestroyShaderModule(dev, vs, nullptr);
    vkDestroyShaderModule(dev, fs, nullptr);
    if (r != VK_SUCCESS) { RLOGE("present pipeline failed %d", (int)r); return false; }

    // ---- present now samples the upscaled target -------------------------
    {
        VkDescriptorImageInfo di{};
        di.sampler = sampLinear;
        di.imageView = upView;
        di.imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;

        VkWriteDescriptorSet pw{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        pw.dstSet = presentSet;
        pw.dstBinding = 0;
        pw.descriptorCount = 1;
        pw.descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        pw.pImageInfo = &di;
        vkUpdateDescriptorSets(dev, 1, &pw, 0, nullptr);
    }

    // ---- bypass path: present reads the HDR target directly ---------------
    {
        VkDescriptorImageInfo di{};
        di.sampler = sampLinear;
        di.imageView = hdrView;
        di.imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;

        VkWriteDescriptorSet pw{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        pw.dstSet = presentSetRaw;
        pw.dstBinding = 0;
        pw.descriptorCount = 1;
        pw.descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        pw.pImageInfo = &di;
        vkUpdateDescriptorSets(dev, 1, &pw, 0, nullptr);
    }

    // ---- upscale: blur -> upImg ------------------------------------------
    {
        VkDescriptorImageInfo src{}, dst{};
        src.sampler = sampLinear;
        src.imageView = blurView;
        src.imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        dst.sampler = VK_NULL_HANDLE;
        dst.imageView = upView;
        dst.imageLayout = VK_IMAGE_LAYOUT_GENERAL;

        VkWriteDescriptorSet uw[2]{};
        uw[0].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        uw[0].dstSet = upscaleSet; uw[0].dstBinding = 0; uw[0].descriptorCount = 1;
        uw[0].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        uw[0].pImageInfo = &src;
        uw[1].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        uw[1].dstSet = upscaleSet; uw[1].dstBinding = 1; uw[1].descriptorCount = 1;
        uw[1].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
        uw[1].pImageInfo = &dst;
        vkUpdateDescriptorSets(dev, 2, uw, 0, nullptr);
    }

    return true;
}

// ============================================================ per frame ===
void Renderer::updateFrame(float t, float aspect) {
    // debug.phase0.freeze parks the orbit so an A/B screenshot compares the
    // same pixels. With a static camera velocity is exactly zero, which is
    // also the case where the old TAA lookup was worst.
    const float tt = freezeTime ? 0.0f : t;
    float eye[3];
    float center[3];
    if (mapLoaded) {
        // Orbit the baked cell. Radius comes from the P0M bbox, so a bigger
        // cell automatically pulls the camera back.
        const float r = mapRadius * 1.35f + 10.0f;
        eye[0] = mapCenter[0] + r * sinf(tt * 0.18f);
        eye[1] = mapCenter[1] + mapRadius * 0.30f + 6.0f * sinf(tt * 0.31f);
        eye[2] = mapCenter[2] + r * cosf(tt * 0.18f);
        center[0] = mapCenter[0];
        center[1] = mapCenter[1];
        center[2] = mapCenter[2];
    } else {
        eye[0] = 320.0f * sinf(tt * 0.18f);
        eye[1] = 135.0f + 12.0f * sinf(tt * 0.31f);
        eye[2] = 320.0f * cosf(tt * 0.18f);
        center[0] = 0.0f;
        center[1] = 10.0f;
        center[2] = 0.0f;
    }
    float up[3] = {0.0f, 1.0f, 0.0f};

    float view[16], proj[16], vp[16];
    mat4LookAt(view, eye, center, up);
    mat4Perspective(proj, 60.0f * PI_F / 180.0f, aspect, 0.5f, 2500.0f);
    mat4Mul(vp, proj, view);

    FrameUbo f{};
    memcpy(f.viewProj, vp, 64);
    memcpy(f.prevViewProj, havePrev ? prevViewProj : vp, 64);
    f.camPos[0] = eye[0]; f.camPos[1] = eye[1]; f.camPos[2] = eye[2]; f.camPos[3] = 1.0f;

    // Halton(2,3) sub-pixel jitter, +/-0.5 px. gbuffer.vert applies it to
    // gl_Position only; velocity stays unjittered so reprojection is exact.
    // prevJitter is carried so taa.comp can correct the history lookup by
    // (J_prev - J_cur): without it the history is read at the unjittered
    // position while the sample actually sits at the jittered one. Measured in
    // tools/test_taa.py: 0.488 px RMS, up to 1.894 px, and a step edge that
    // widens from 0.80 to 1.59 px on a still camera.
    {
        uint32_t hi = haltonIndex++ & 15u;
        f.jitter[0] = (2.0f * kHalton2[hi] - 1.0f) / (float)rw;
        f.jitter[1] = (2.0f * kHalton3[hi] - 1.0f) / (float)rh;
        f.prevJitter[0] = havePrev ? prevJitter[0] : f.jitter[0];
        f.prevJitter[1] = havePrev ? prevJitter[1] : f.jitter[1];

        // (J_prev - J_cur) in pixels. NDC spans 2 units across rw pixels, so
        // pixels = ndc * rw * 0.5. taa.comp adds this to the history lookup.
        // Use f.prevJitter, not the member: that is the value the shader
        // actually received, and it is what the test pins.
        if (havePrev) {
            jitDelta[0] = 0.5f * (f.prevJitter[0] - f.jitter[0]) * (float)rw;
            jitDelta[1] = 0.5f * (f.prevJitter[1] - f.jitter[1]) * (float)rh;
        } else {
            jitDelta[0] = jitDelta[1] = 0.0f;
        }
    }
    memcpy(frameUBOMap, &f, sizeof(f));

    memcpy(prevViewProj, vp, 64);
    prevJitter[0] = f.jitter[0];
    prevJitter[1] = f.jitter[1];
    havePrev = true;
    camPos[0] = eye[0]; camPos[1] = eye[1]; camPos[2] = eye[2];

    LightUbo lu{};
    mat4Inverse(lu.invViewProj, vp);

    // ---- shadow cascades --------------------------------------------------
    {
        const float fovy = 60.0f * PI_F / 180.0f;

        // lighting.comp picks a cascade by euclidean distance from the eye, but
        // fitCascade slices by view depth. At a frustum corner the two differ by
        // 1/cos(theta) - 0.579 here - so a point at exactly the split distance
        // has a view depth of only 261 m and lands outside cascade 1's box.
        // Its ndc.z then goes negative, the depth compare fails, and the corner
        // is painted lit: an unshadowed wedge along the frustum edges. Pulling
        // the far cascade's near plane in by cos(theta) closes it. Cascade 0
        // needs no pad, because cos <= 1 means everything it selects is already
        // inside its slice.
        const float tv = tanf(fovy * 0.5f);
        const float th = tv * aspect;
        const float cosMin = 1.0f / sqrtf(1.0f + tv * tv + th * th);

        for (int c = 0; c < 2; ++c) {
            const float z0 = (c == 0) ? cascadeNear[c] : cascadeNear[c] * cosMin;
            fitCascade(&lu.shadowVP[c * 16], view, fovy, aspect,
                       z0, cascadeFar[c], lightDir, kShadowTile);
        }
        memcpy(shadowUBOMap, lu.shadowVP, 128);
    }

    lu.camPos[0] = eye[0]; lu.camPos[1] = eye[1]; lu.camPos[2] = eye[2]; lu.camPos[3] = 1.0f;
    lu.cascadeSplit[0] = cascadeFar[0];
    lu.cascadeSplit[1] = cascadeFar[1];
    lu.dirDir[0] = lightDir[0]; lu.dirDir[1] = lightDir[1];
    lu.dirDir[2] = lightDir[2]; lu.dirDir[3] = 3.2f;
    lu.dirColor[0] = 1.00f; lu.dirColor[1] = 0.95f; lu.dirColor[2] = 0.86f; lu.dirColor[3] = 1.0f;
    lu.counts[0] = 0;
    lu.counts[1] = 0;
    lu.params[0] = 1.0f / (float)kShadowTile;
    lu.params[1] = (shadowMode == 1) ? 1.0f : 0.0f;   // shadow strength

    char dbg[PROP_VALUE_MAX] = {0};
    __system_property_get("debug.phase0.mode", dbg);
    lu.params[2] = dbg[0] ? (float)atoi(dbg) : 0.0f;

    memcpy(lightUBOMap, &lu, sizeof(lu));
}

void Renderer::recordShadow(VkCommandBuffer cmd) {
    VkClearValue cv{};
    cv.depthStencil = {1.0f, 0};

    VkRenderPassBeginInfo rbi{VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO};
    rbi.renderPass  = shadowRP;
    rbi.framebuffer = shadowFB;
    rbi.renderArea.offset = {0, 0};
    rbi.renderArea.extent = {kShadowTile * 2, kShadowTile};
    rbi.clearValueCount = 1;
    rbi.pClearValues = &cv;

    vkCmdBeginRenderPass(cmd, &rbi, VK_SUBPASS_CONTENTS_INLINE);
    vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, shadowPipe);
    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, shadowPipeLayout, 0, 1,
                            &shadowSet, 0, nullptr);

    VkDeviceSize off = 0;
    vkCmdBindVertexBuffers(cmd, 0, 1, &vbuf, &off);
    vkCmdBindIndexBuffer(cmd, ibuf, 0, VK_INDEX_TYPE_UINT32);

    struct { float model[16]; uint32_t cascade; } spc;
    mat4Identity(spc.model);

    // shadowMode 0 skips the geometry but still clears and transitions the
    // atlas, so the descriptor stays valid and the A/B delta is honest.
    for (uint32_t c = 0; shadowMode != 0 && c < 2; ++c) {
        VkViewport vp{(float)(c * kShadowTile), 0.0f,
                      (float)kShadowTile, (float)kShadowTile, 0.0f, 1.0f};
        VkRect2D sc{{(int32_t)(c * kShadowTile), 0}, {kShadowTile, kShadowTile}};
        vkCmdSetViewport(cmd, 0, 1, &vp);
        vkCmdSetScissor(cmd, 0, 1, &sc);

        spc.cascade = c;
        vkCmdPushConstants(cmd, shadowPipeLayout,
                           VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT,
                           0, sizeof(spc), &spc);
        if (mapDraws.empty()) {
            vkCmdDrawIndexed(cmd, indexCount, 1, 0, 0, 0);
        } else {
            for (const MapDraw& d : mapDraws)
                vkCmdDrawIndexed(cmd, d.indexCount, 1, d.firstIndex, 0, 0);
        }
    }
    vkCmdEndRenderPass(cmd);

    // The render pass left the atlas in DEPTH_STENCIL_READ_ONLY; publish the
    // writes to the lighting compute pass.
    imageBarrierAspect(cmd, shadowImg, VK_IMAGE_ASPECT_DEPTH_BIT,
                       VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL,
                       VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL,
                       VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT,
                       VK_ACCESS_SHADER_READ_BIT,
                       VK_PIPELINE_STAGE_LATE_FRAGMENT_TESTS_BIT,
                       VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);
    shadowInit = true;
}

void Renderer::recordGBuffer(VkCommandBuffer cmd) {
    VkClearValue clears[6]{};
    for (int i = 0; i < 5; ++i) { clears[i].color = {{0, 0, 0, 0}}; }
    clears[5].depthStencil = {1.0f, 0};

    VkRenderPassBeginInfo rbi{VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO};
    rbi.renderPass = gbufRP;
    rbi.framebuffer = gbufFB;
    rbi.renderArea.extent = {rw, rh};
    rbi.clearValueCount = 6;
    rbi.pClearValues = clears;

    vkCmdBeginRenderPass(cmd, &rbi, VK_SUBPASS_CONTENTS_INLINE);
    vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, gbufPipe);
    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, gbufPipeLayout, 0, 1,
                            &gbufSet, 0, nullptr);

    VkDeviceSize off = 0;
    vkCmdBindVertexBuffers(cmd, 0, 1, &vbuf, &off);
    vkCmdBindIndexBuffer(cmd, ibuf, 0, VK_INDEX_TYPE_UINT32);

    PushModel pc{};
    mat4Identity(pc.model);
    pc.matIdx = 0;
    pc.flags = 1;

    if (mapDraws.empty()) {
        vkCmdPushConstants(cmd, gbufPipeLayout,
                           VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT,
                           0, sizeof(PushModel), &pc);
        vkCmdDrawIndexed(cmd, indexCount, 1, 0, 0, 0);
    } else {
        for (const MapDraw& d : mapDraws) {
            pc.matIdx = d.materialIndex;
            vkCmdPushConstants(cmd, gbufPipeLayout,
                               VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT,
                               0, sizeof(PushModel), &pc);
            vkCmdDrawIndexed(cmd, d.indexCount, 1, d.firstIndex, 0, 0);
        }
    }
    vkCmdEndRenderPass(cmd);

    // HDR: SHADER_READ_ONLY (prev frame) -> GENERAL (storage write)
    VkImageMemoryBarrier b{};
    b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    b.oldLayout = hdrInit ? VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL
                          : VK_IMAGE_LAYOUT_UNDEFINED;
    b.newLayout = VK_IMAGE_LAYOUT_GENERAL;
    b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = hdr;
    b.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    b.subresourceRange.levelCount = 1;
    b.subresourceRange.layerCount = 1;
    b.srcAccessMask = VK_ACCESS_SHADER_READ_BIT;
    b.dstAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
    vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                         VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, 0, 0, nullptr, 0, nullptr,
                         1, &b);

    vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, lightPipe);
    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, lightPipeLayout, 0, 1,
                            &lightSet, 0, nullptr);
    vkCmdDispatch(cmd, (rw + 7) / 8, (rh + 7) / 8, 1);

    // HDR: GENERAL -> SHADER_READ_ONLY for taa.comp (compute -> compute)
    b.oldLayout = VK_IMAGE_LAYOUT_GENERAL;
    b.newLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    b.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
    b.dstAccessMask = VK_ACCESS_SHADER_READ_BIT;
    vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                         VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, 0, 0, nullptr, 0, nullptr,
                         1, &b);
    hdrInit = true;
}

// ============================================================ post chain ==
void Renderer::recordPost(VkCommandBuffer cmd) {
    if (!postEnabled) return;   // present reads the HDR target directly

    const uint32_t p = frameParity & 1u;

    // resolved / blurImg come back from the previous frame in SHADER_READ_ONLY
    // and are about to be written again by a storage image store. On the very
    // first frame they are still UNDEFINED, so the old layout has to match.
    imageBarrier(cmd, resolved,
                 postPrimed ? VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL
                            : VK_IMAGE_LAYOUT_UNDEFINED,
                 VK_IMAGE_LAYOUT_GENERAL,
                 VK_ACCESS_SHADER_READ_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                 VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);

    imageBarrier(cmd, blurImg,
                 postPrimed ? VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL
                            : VK_IMAGE_LAYOUT_UNDEFINED,
                 VK_IMAGE_LAYOUT_GENERAL,
                 VK_ACCESS_SHADER_READ_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                 VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);

    // The history slot we are about to overwrite was read two frames ago.
    imageBarrier(cmd, hist[p], VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                 VK_IMAGE_LAYOUT_GENERAL,
                 VK_ACCESS_SHADER_READ_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                 VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);

    // ---- TAA --------------------------------------------------------------
    struct { float texel[2]; float blend; float depthRel; float znear; float zfar; float jitterDeltaPx[2]; } tp;
    tp.texel[0] = 1.0f / (float)rw;
    tp.texel[1] = 1.0f / (float)rh;
    // Frame 0 has no valid history: take the current frame whole.
    tp.blend = postPrimed ? 0.1f : 1.0f;
    tp.depthRel = 0.05f;
    tp.znear = 0.5f;
    tp.zfar = 2500.0f;
    tp.jitterDeltaPx[0] = taaJitterFix ? jitDelta[0] : 0.0f;
    tp.jitterDeltaPx[1] = taaJitterFix ? jitDelta[1] : 0.0f;

    vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, taaPipe);
    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, taaPipeLayout, 0, 1,
                            &taaSet[p], 0, nullptr);
    vkCmdPushConstants(cmd, taaPipeLayout, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(tp), &tp);
    vkCmdDispatch(cmd, (rw + 7) / 8, (rh + 7) / 8, 1);

    imageBarrier(cmd, resolved, VK_IMAGE_LAYOUT_GENERAL,
                 VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                 VK_ACCESS_SHADER_WRITE_BIT, VK_ACCESS_SHADER_READ_BIT,
                 VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);

    imageBarrier(cmd, hist[p], VK_IMAGE_LAYOUT_GENERAL,
                 VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                 VK_ACCESS_SHADER_WRITE_BIT, VK_ACCESS_SHADER_READ_BIT,
                 VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);

    // ---- camera motion blur ----------------------------------------------
    struct { float texel[2]; float maxPx; float scale; } bp;
    bp.texel[0] = 1.0f / (float)rw;
    bp.texel[1] = 1.0f / (float)rh;
    bp.maxPx = 24.0f;
    bp.scale = blurScale;

    vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, blurPipe);
    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, blurPipeLayout, 0, 1,
                            &blurSet, 0, nullptr);
    vkCmdPushConstants(cmd, blurPipeLayout, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(bp), &bp);
    vkCmdDispatch(cmd, (rw + 7) / 8, (rh + 7) / 8, 1);

    imageBarrier(cmd, blurImg, VK_IMAGE_LAYOUT_GENERAL,
                 VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                 VK_ACCESS_SHADER_WRITE_BIT, VK_ACCESS_SHADER_READ_BIT,
                 VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);

    // ---- FSR 1 EASU / Catmull-Rom upscale --------------------------------
    imageBarrier(cmd, upImg,
                 upInit ? VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL
                        : VK_IMAGE_LAYOUT_UNDEFINED,
                 VK_IMAGE_LAYOUT_GENERAL,
                 VK_ACCESS_SHADER_READ_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                 VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT);

    struct { float srcSize[2]; float dstSize[2]; float mode[4]; } up;
    up.srcSize[0] = (float)rw;   up.srcSize[1] = (float)rh;
    up.dstSize[0] = (float)outW; up.dstSize[1] = (float)outH;
    up.mode[0] = fsrEnabled ? 1.0f : 0.0f;
    up.mode[1] = up.mode[2] = up.mode[3] = 0.0f;

    vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, upscalePipe);
    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, upscalePipeLayout, 0, 1,
                            &upscaleSet, 0, nullptr);
    vkCmdPushConstants(cmd, upscalePipeLayout, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(up), &up);
    vkCmdDispatch(cmd, (outW + 7) / 8, (outH + 7) / 8, 1);

    imageBarrier(cmd, upImg, VK_IMAGE_LAYOUT_GENERAL,
                 VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                 VK_ACCESS_SHADER_WRITE_BIT, VK_ACCESS_SHADER_READ_BIT,
                 VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT);

    upInit = true;
    postPrimed = true;
    frameParity ^= 1u;
}

void Renderer::recordPresent(VkCommandBuffer cmd, VkFramebuffer fb, VkRenderPass rp,
                             VkExtent2D extent) {
    VkClearValue clear{};
    clear.color = {{0, 0, 0, 1}};

    VkRenderPassBeginInfo rbi{VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO};
    rbi.renderPass = rp;
    rbi.framebuffer = fb;
    rbi.renderArea.extent = extent;
    rbi.clearValueCount = 1;
    rbi.pClearValues = &clear;

    vkCmdBeginRenderPass(cmd, &rbi, VK_SUBPASS_CONTENTS_INLINE);
    vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, presentPipe);
    VkDescriptorSet ps = postEnabled ? presentSet : presentSetRaw;
    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, presentPipeLayout, 0, 1,
                            &ps, 0, nullptr);

    struct { float texel[2]; float sharpness; float exposure; } pc;
    // RCAS samples neighbours in the source image, so the texel size must match
    // whichever target present is actually reading.
    if (postEnabled) {
        pc.texel[0] = 1.0f / (float)extent.width;
        pc.texel[1] = 1.0f / (float)extent.height;
    } else {
        pc.texel[0] = 1.0f / (float)rw;
        pc.texel[1] = 1.0f / (float)rh;
    }
    pc.sharpness = 0.2f;
    // The post chain writes display-referred pixels (ACES + sRGB inside
    // upscale.comp), so present must not tonemap them again. The raw bypass
    // path still receives linear HDR and does need it.
    pc.exposure = postEnabled ? 0.0f : 1.0f;
    vkCmdPushConstants(cmd, presentPipeLayout, VK_SHADER_STAGE_FRAGMENT_BIT, 0, 16, &pc);

    vkCmdDraw(cmd, 3, 1, 0, 0);
    vkCmdEndRenderPass(cmd);
}
