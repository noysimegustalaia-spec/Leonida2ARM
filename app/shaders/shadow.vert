#version 450
// shadow.vert - depth-only, 2 cascades packed in a 2048x1024 atlas
layout(location = 0) in vec3 inPos;
layout(location = 1) in vec2 inUV;

layout(push_constant) uniform Push {
    mat4 model;      // 64 B
    uint cascade;    // 4 B  -> 68 B total, safe on Adreno (128 B guarantee)
} pc;

layout(set = 0, binding = 0) uniform ShadowUBO {
    mat4 lightVP[2];
} u;

layout(location = 0) out vec2 vUV;

void main() {
    vUV = inUV;
    gl_Position = u.lightVP[pc.cascade] * pc.model * vec4(inPos, 1.0);
}
