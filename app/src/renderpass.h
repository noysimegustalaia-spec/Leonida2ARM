#pragma once
#include <vulkan/vulkan.h>

// Phase 0 G-buffer, confirmed against vkcap on Adreno 642L:
//   maxColorAttachments = 8  -> 5 colour + depth is safe
//   A2B10G10R10 / B10G11R11 / R16G16F all support COLOR_ATTACHMENT + BLEND
//   D32_SFLOAT supports DEPTH_STENCIL_ATTACHMENT + SAMPLED
//
// NOTE: lighting is a compute pass (lighting.comp), not subpass 1.
// Compute cannot read input attachments, so every G-buffer attachment is
// STORE_OP_STORE and is sampled with texelFetch afterwards.
struct GBufferFormats {
    VkFormat color[5];
    VkFormat depth;
};

inline GBufferFormats phase0Formats() {
    GBufferFormats f{};
    f.color[0] = VK_FORMAT_R8G8B8A8_UNORM;            // albedo + AO
    f.color[1] = VK_FORMAT_A2B10G10R10_UNORM_PACK32;  // oct normal + rough + matId
    f.color[2] = VK_FORMAT_R8G8B8A8_UNORM;            // metal + emissiveScale + spec
    f.color[3] = VK_FORMAT_R16G16_SFLOAT;             // velocity
    f.color[4] = VK_FORMAT_B10G11R11_UFLOAT_PACK32;   // emissive HDR
    f.depth    = VK_FORMAT_D32_SFLOAT;
    return f;
}

VkRenderPass createGBufferRenderPass(VkDevice dev, const GBufferFormats& f);
