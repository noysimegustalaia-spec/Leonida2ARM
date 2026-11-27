#version 450
// shadow.frag - alpha-tested depth pass (foliage, fences)
layout(location = 0) in vec2 vUV;

layout(set = 0, binding = 1) uniform sampler2D uAlpha;

void main() {
    if (texture(uAlpha, vUV).a < 0.5) discard;
}
