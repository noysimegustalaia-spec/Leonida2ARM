#version 450
// gbuffer.frag - Phase 0 G-buffer fill
// RT0 R8G8B8A8_UNORM        albedo.rgb + AO
// RT1 A2B10G10R10_UNORM     octNormal.xy(10+10) + roughness(10) + matId(2)
// RT2 R8G8B8A8_UNORM        metallic, emissiveScale, specular, flags
// RT3 R16G16_SFLOAT         velocity
// RT4 B10G11R11_UFLOAT      emissive HDR

layout(location = 0) in vec3 vWorldPos;
layout(location = 1) in vec3 vNormal;
layout(location = 2) in vec2 vUV;
layout(location = 3) in vec2 vVelocity;
layout(location = 4) in vec4 vTangent;

layout(location = 0) out vec4 oAlbedoAO;
layout(location = 1) out vec4 oNormalRoughMat;
layout(location = 2) out vec4 oMetalEmissive;
layout(location = 3) out vec2 oVelocity;
layout(location = 4) out vec3 oEmissive;

struct Material {
    vec4 albedoAO;        // rgb albedo, a = AO
    vec4 params;          // metallic, roughness, emissiveScale, specular
    vec4 uvScaleOffset;   // xy scale, zw offset
    uint texIndex;
    uint flags;
    uint _p0;
    uint _p1;
};

layout(set = 0, binding = 1) uniform MaterialBlock {
    Material mats[64];
} mb;

layout(set = 0, binding = 2) uniform sampler2D uTex;

layout(push_constant) uniform Push {
    mat4 model;
    uint matIdx;
    uint flags;
} pc;

// ---- Octahedral normal encoding (10 bits per axis is plenty at 480p) ----
vec2 octEncode(vec3 n) {
    n /= (abs(n.x) + abs(n.y) + abs(n.z));
    vec2 o = n.xy;
    if (n.z < 0.0) {
        o = (1.0 - abs(n.yx)) * vec2(n.x >= 0.0 ? 1.0 : -1.0,
                                      n.y >= 0.0 ? 1.0 : -1.0);
    }
    return o; // [-1,1]
}

void main() {
    Material m = mb.mats[pc.matIdx];

    vec2 uv = vUV * m.uvScaleOffset.xy + m.uvScaleOffset.zw;
    vec4 tex = texture(uTex, uv);

    vec3 albedo = m.albedoAO.rgb * tex.rgb;
    float ao    = m.albedoAO.a * tex.a;

    vec3 N = normalize(vNormal);
    if ((m.flags & 1u) != 0u && (pc.flags & 1u) != 0u) {
        // normal map (tangent space)
        vec3 T = normalize(vTangent.xyz);
        vec3 B = cross(N, T) * vTangent.w;
        vec3 nt = tex.rgb * 2.0 - 1.0;
        N = normalize(mat3(T, B, N) * nt);
    }

    vec2 oct = octEncode(N) * 0.5 + 0.5;

    oAlbedoAO        = vec4(albedo, ao);
    oNormalRoughMat  = vec4(oct, m.params.y, float(pc.matIdx & 3u) / 3.0);
    oMetalEmissive   = vec4(m.params.x, m.params.z, m.params.w, 0.0);
    oVelocity        = vVelocity;
    oEmissive        = albedo * m.params.z;
}
