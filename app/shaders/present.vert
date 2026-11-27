#version 450
// present.vert - fullscreen triangle, no vertex buffer
// Vertices: (-1,-1) (3,-1) (-1,3) -> covers NDC [-1,1]^2 exactly.
// vUV = p * 0.5 + 0.5 is then the screen uv (0,0 top-left .. 1,1 bottom-right).
layout(location = 0) out vec2 vUV;

void main() {
    vec2 p = vec2((gl_VertexIndex == 1) ? 3.0 : -1.0,
                  (gl_VertexIndex == 2) ? 3.0 : -1.0);
    vUV = p * 0.5 + 0.5;
    gl_Position = vec4(p, 0.0, 1.0);
}
