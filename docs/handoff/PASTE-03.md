CONTEXT
Static recompilation of an x86-64 Windows binary I own, into portable C99 for
ARM64. It is never executed and no game data ships. This is a clean-room
implementation of public API semantics, not a copy of anyone's code.

RULES
- Output only the code blocks asked for. No prose.
- C99. No D3D12 or Vulkan headers: define every enum yourself as `uint32_t`
  constants and map by explicit `switch`. Do not rely on arithmetic between the
  two APIs; their enum values are unrelated.
- Mark anything you are not certain of with UNVERIFIED.
- Your output is compiled and diffed against the reference implementation I
  already have; a wrong answer is discarded silently.

TASK
Write `state_tables.c`: one `switch` per function, exhaustive, with
`default: return 0xffffffffu;` as an error sentinel and no fallthrough.

  uint32_t vk_blend_factor(uint32_t d3d12_blend)
  uint32_t vk_blend_op(uint32_t d3d12_op)
  uint32_t vk_logic_op(uint32_t d3d12_op)
  uint32_t vk_cmp_op(uint32_t d3d12_func)
  uint32_t vk_stencil_op(uint32_t d3d12_op)
  uint32_t vk_fill_mode(uint32_t d3d12_mode)
  uint32_t vk_cull_mode(uint32_t d3d12_mode)          /* CULL_NONE has no
                                                         single Vulkan flag:
                                                         document what you return */
  uint32_t vk_front_face(uint32_t d3d12_winding)
  uint32_t vk_topology(uint32_t d3d12_primitive_topology, int *is_patch_list)
  uint32_t vk_index_type(uint32_t d3d12_format)        /* R16_UINT / R32_UINT */
  uint32_t vk_format(uint32_t dxgi_format, int srgb)   /* see below */
  uint32_t vk_sample_count(uint32_t d3d12_count)

Input enum values are the documented D3D12/DXGI numeric values; write them as
named constants at the top of the file so I can audit them.

For `vk_format`, cover at minimum: R32G32B32A32_*, R16G16B16A16_*, R32G32B32_*,
R32G32_*, R10G10B10A2_UNORM, R11G11B10_FLOAT, R8G8B8A8_* (UNORM, UNORM_SRGB,
UINT, SINT), B8G8R8A8_*, R16G16_*, R16_*, R8_*, BC1..BC7 (UNORM and SRGB),
D16_UNORM, D24_UNORM_S8_UINT, D32_FLOAT, D32_FLOAT_S8X24_UINT, and the TYPELESS
forms. Say explicitly which D3D12 formats have **no** exact Vulkan equivalent
and what you return for them.

OUTPUT
(1) state_tables.c, (2) a list of the mappings you are least sure about.
