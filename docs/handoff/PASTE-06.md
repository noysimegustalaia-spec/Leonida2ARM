CONTEXT
Static recompilation of an x86-64 Windows binary I own, into portable C99 for
ARM64. It is never executed and no game data ships. This is a clean-room
implementation of public API semantics, not a copy of anyone's code.

RULES
- Output only the code and the notes asked for.
- GLSL 4.50 (Vulkan) and C99. No Vulkan headers.
- Mark anything you are not certain of with UNVERIFIED.
- I measure the result on a real Adreno 642L, so state your assumptions about
  workgroup size, register pressure and bandwidth instead of hiding them.

SITUATION
9282 of the shipped shaders use the mesh pipeline. The target GPU reports
Vulkan 1.1 and does **not** support VK_EXT_mesh_shader. Task and mesh stages
must therefore be lowered to something 1.1 can run.

TASK 1 — decide
Compare these and pick one, with the numbers you are reasoning from:
  (a) compute shader writes a vertex buffer and an index buffer, then a normal
      indexed draw
  (b) vertex shader that computes its own vertex by indexing a per-draw table
  (c) geometry shader amplification from a dummy point/triangle list
  (d) any better option
Consider: number of draws per frame, whether vertex data is reused across
primitives, extra bandwidth, and whether a device-local scratch buffer plus a
pipeline barrier is cheaper than amplification. Say what each option costs in
bytes per vertex and per triangle.

TASK 2 — code
Produce, for option (a) as the default:
  - the GLSL compute shader skeleton that reads the mesh shader's inputs and
    writes `vec4 out_pos[]`, the remaining out attributes, and `uint out_idx[]`
    using the same emission order the mesh stage would produce
  - the host-side C sequence: scratch buffer sizes, `VkBufferUsageFlags`,
    the exact memory barrier between dispatch and draw, and the draw call
  - how to handle a workgroup that writes zero primitives (must still leave the
    draw valid)

TASK 3 — limits
List what is lost against real mesh shading (per-primitive culling, meshlet
reuse, early depth/stencil) and, for each, say whether it changes the image or
only the cost.

TASK 4 — probe
List the device features and limits to query at startup to pick between the
options at runtime, and the threshold values that should flip the choice.

OUTPUT
(1) the decision with its reasoning, (2) the compute shader, (3) the host
sequence, (4) the loss list, (5) the probe list.
