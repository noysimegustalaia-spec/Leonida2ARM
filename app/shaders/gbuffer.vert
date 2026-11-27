#version 450
// gbuffer.vert - Phase 0 geometry pass
// Push constant: 64B model + 8B matIdx/flags = 72B (Adreno guarantees 128B)

layout(location = 0) in vec3 inPos;
layout(location = 1) in vec3 inNormal;
layout(location = 2) in vec4 inTangent;
layout(location = 3) in vec2 inUV;

layout(push_constant) uniform Push {
    mat4 model;
    uint matIdx;
    uint flags;
} pc;

layout(set = 0, binding = 0) uniform FrameUBO {
    mat4 viewProj;      // current frame, NOT jittered
    mat4 prevViewProj;  // previous frame, NOT jittered
    vec4 camPos;
    vec2 jitterNDC;     // (2*h-1)/renderRes
    vec2 prevJitter;    // previous frame, same units (TAA history correction)
} ubo;

layout(location = 0) out vec3 vWorldPos;
layout(location = 1) out vec3 vNormal;
layout(location = 2) out vec2 vUV;
layout(location = 3) out vec2 vVelocity;
layout(location = 4) out vec4 vTangent;

void main() {
    vec4 world = pc.model * vec4(inPos, 1.0);

    vWorldPos = world.xyz;
    mat3 nrm    = mat3(pc.model);
    vNormal     = normalize(nrm * inNormal);
    vTangent    = vec4(normalize(nrm * inTangent.xyz), inTangent.w);
    vUV         = inUV;

    vec4 clipCur  = ubo.viewProj * world;
    vec4 clipPrev = ubo.prevViewProj * world;

    // Velocity must be measured from the UNJITTERED positions. If the jitter
    // leaks in here it becomes a constant +/-0.5 texel reprojection error and
    // TAA resamples a slightly wrong neighbour every frame, which shows up as
    // permanent softness on a static camera.
    vVelocity = (clipCur.xy / clipCur.w) - (clipPrev.xy / clipPrev.w);

    // Jitter in clip space: equivalent to offsetting NDC by jitterNDC.
    vec4 clipJit = clipCur;
    clipJit.xy += ubo.jitterNDC * clipJit.w;
    gl_Position = clipJit;
}
