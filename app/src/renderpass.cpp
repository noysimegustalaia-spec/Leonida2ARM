#include "renderpass.h"

VkRenderPass createGBufferRenderPass(VkDevice dev, const GBufferFormats& f) {
    VkAttachmentDescription att[6]{};

    for (int i = 0; i < 5; ++i) {
        att[i].format         = f.color[i];
        att[i].samples        = VK_SAMPLE_COUNT_1_BIT;
        att[i].loadOp         = VK_ATTACHMENT_LOAD_OP_CLEAR;
        att[i].storeOp        = VK_ATTACHMENT_STORE_OP_STORE; // compute samples it
        att[i].stencilLoadOp  = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
        att[i].stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
        att[i].initialLayout  = VK_IMAGE_LAYOUT_UNDEFINED;
        att[i].finalLayout    = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    }

    att[5].format         = f.depth;
    att[5].samples        = VK_SAMPLE_COUNT_1_BIT;
    att[5].loadOp         = VK_ATTACHMENT_LOAD_OP_CLEAR;
    att[5].storeOp        = VK_ATTACHMENT_STORE_OP_STORE;     // TAA samples depth
    att[5].stencilLoadOp  = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    att[5].stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    att[5].initialLayout  = VK_IMAGE_LAYOUT_UNDEFINED;
    att[5].finalLayout    = VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL;

    VkAttachmentReference colorRef[5]{};
    for (int i = 0; i < 5; ++i) {
        colorRef[i].attachment = static_cast<uint32_t>(i);
        colorRef[i].layout     = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
    }

    VkAttachmentReference depthRef{};
    depthRef.attachment = 5;
    depthRef.layout     = VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL;

    VkSubpassDescription sub{};
    sub.pipelineBindPoint       = VK_PIPELINE_BIND_POINT_GRAPHICS;
    sub.colorAttachmentCount    = 5;
    sub.pColorAttachments       = colorRef;
    sub.pDepthStencilAttachment = &depthRef;

    VkSubpassDependency deps[2]{};

    // external -> subpass 0: colour/depth writes
    deps[0].srcSubpass    = VK_SUBPASS_EXTERNAL;
    deps[0].dstSubpass    = 0;
    deps[0].srcStageMask  = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT |
                            VK_PIPELINE_STAGE_EARLY_FRAGMENT_TESTS_BIT;
    deps[0].dstStageMask  = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT |
                            VK_PIPELINE_STAGE_EARLY_FRAGMENT_TESTS_BIT;
    deps[0].srcAccessMask = 0;
    deps[0].dstAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT |
                            VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT;

    // subpass 0 -> external: make attachments visible to the lighting/TAA compute
    deps[1].srcSubpass    = 0;
    deps[1].dstSubpass    = VK_SUBPASS_EXTERNAL;
    deps[1].srcStageMask  = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT |
                            VK_PIPELINE_STAGE_LATE_FRAGMENT_TESTS_BIT;
    deps[1].dstStageMask  = VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT;
    deps[1].srcAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT |
                            VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT;
    deps[1].dstAccessMask = VK_ACCESS_SHADER_READ_BIT;

    VkRenderPassCreateInfo rpci{VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO};
    rpci.attachmentCount = 6;
    rpci.pAttachments    = att;
    rpci.subpassCount    = 1;
    rpci.pSubpasses      = &sub;
    rpci.dependencyCount = 2;
    rpci.pDependencies   = deps;

    VkRenderPass rp = VK_NULL_HANDLE;
    if (vkCreateRenderPass(dev, &rpci, nullptr, &rp) != VK_SUCCESS) return VK_NULL_HANDLE;
    return rp;
}
