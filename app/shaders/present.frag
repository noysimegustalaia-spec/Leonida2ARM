#version 450
// present.frag - FSR 1 RCAS, writes the swapchain.
//
// The upscale pass now emits display-referred values (ACES + sRGB), which is
// where AMD's FSR1 contract puts RCAS: sharpening in perceptual space, after
// tonemapping. When the post chain is bypassed (debug.phase0.post=0) this pass
// receives linear HDR instead and tonemaps each tap itself.
layout(location = 0) in vec2 vUV;
layout(location = 0) out vec4 oColor;

layout(set = 0, binding = 0) uniform sampler2D uHDR;

layout(push_constant) uniform Push {
    vec2 texel;      // 1/outputRes
    float sharpness; // RCAS stops, 0.2
    float exposure;  // >0 = source is linear HDR; 0 = already display-referred
} pc;

vec3 aces(vec3 x) {
    return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14),
                 0.0, 1.0);
}

vec3 toSRGB(vec3 c) {
    return mix(c * 12.92,
               1.055 * pow(max(c, vec3(0.0)), vec3(1.0 / 2.4)) - 0.055,
               step(vec3(0.0031308), c));
}

vec3 loadTap(vec2 uv) {
    vec3 c = texture(uHDR, uv).rgb;
    if (pc.exposure > 0.0) c = toSRGB(aces(c * pc.exposure));
    return c;
}

// Port of FsrRcasF from AMD FidelityFX FSR1 (ffx_fsr1.h, MIT).
// Copyright (c) 2022 Advanced Micro Devices, Inc. MIT license; see NOTICE.
// Minimal 3x3 neighbourhood: b / d e f / h. The negative lobe is limited by
// the local min/max ring, which is what keeps it from ringing on edges.
vec3 rcas(vec2 uv) {
    vec3 b = loadTap(uv + vec2(0.0, -pc.texel.y));
    vec3 d = loadTap(uv + vec2(-pc.texel.x, 0.0));
    vec3 e = loadTap(uv);
    vec3 f = loadTap(uv + vec2(pc.texel.x, 0.0));
    vec3 h = loadTap(uv + vec2(0.0, pc.texel.y));

    // Luma times 2.
    float bL = b.b * 0.5 + (b.r * 0.5 + b.g);
    float dL = d.b * 0.5 + (d.r * 0.5 + d.g);
    float eL = e.b * 0.5 + (e.r * 0.5 + e.g);
    float fL = f.b * 0.5 + (f.r * 0.5 + f.g);
    float hL = h.b * 0.5 + (h.r * 0.5 + h.g);

    // Noise detection: how much of the local contrast is not a real edge.
    float nz = 0.25 * bL + 0.25 * dL + 0.25 * fL + 0.25 * hL - eL;
    float range = max(max(max(bL, dL), max(eL, fL)), hL) -
                  min(min(min(bL, dL), min(eL, fL)), hL);
    nz = clamp(abs(nz) / max(range, 1e-6), 0.0, 1.0);
    nz = -0.5 * nz + 1.0;

    // Min and max of the ring.
    vec3 mn4 = min(min(min(b, d), f), h);
    vec3 mx4 = max(max(max(b, d), f), h);

    // Limiters. The guards keep black/white from producing 0/0; a constant
    // neighbourhood gives lobe = 0 either way, so the result is unchanged.
    vec3 hitMin = min(mn4, e) / max(4.0 * mx4, vec3(1e-6));
    vec3 hitMax = (1.0 - max(mx4, e)) / min(4.0 * mn4 - 4.0, vec3(-1e-6));

    vec3 lobe3 = max(-hitMin, hitMax);
    float lobe = max(-0.1875, min(max(max(lobe3.r, lobe3.g), lobe3.b), 0.0));
    lobe *= exp2(-pc.sharpness);   // FsrRcasCon: sharpness in stops
    lobe *= nz;                    // FSR_RCAS_DENOISE

    // Medium-precision reciprocal in the reference; exact here.
    float rcpL = 1.0 / (4.0 * lobe + 1.0);
    return (lobe * (b + d + f + h) + e) * rcpL;
}

void main() {
    oColor = vec4(rcas(vUV), 1.0);
}
