CONTEXT
Static recompilation of an x86-64 Windows binary I own, into portable C99 for
ARM64. It is never executed and no game data ships. This is a clean-room
implementation of public API semantics, not a copy of anyone's code.

RULES
- Output only the code asked for, plus the notes requested.
- C99. No Vulkan headers: define the enums yourself as `uint32_t` constants.
- Mark anything you are not certain of with UNVERIFIED.
- I diff your tables against the reference implementation I already have.

TASK
Write `barriers.c`: the resource-state translation.

  struct px_barrier {
      uint32_t src_stage, dst_stage;   /* VkPipelineStageFlags2 bits   */
      uint32_t src_access, dst_access; /* VkAccessFlags2 bits          */
      uint32_t layout;                 /* VkImageLayout                */
      int      discard;                /* 1 when contents may be dropped */
  };
  int d3d12_state_to_vk(uint32_t state, int is_depth_or_stencil,
                        int is_buffer, struct px_barrier *out);

`state` is a bitmask of the D3D12_RESOURCE_STATES flags. Required behaviour:

1. Handle the single-flag cases: VERTEX_AND_CONSTANT_BUFFER (~0x1),
   INDEX_BUFFER (~0x2), RENDER_TARGET (~0x4), UNORDERED_ACCESS (~0x8),
   DEPTH_WRITE (~0x10), DEPTH_READ (~0x20), NON_PIXEL_SHADER_RESOURCE (~0x40),
   PIXEL_SHADER_RESOURCE (~0x80), STREAM_OUT (~0x100), INDIRECT_ARGUMENT
   (~0x200), COPY_DEST (~0x400), COPY_SOURCE (~0x800), RESOLVE_DEST (~0x1000),
   RESOLVE_SOURCE (~0x2000), PREDICATION (~0x400) if it exists, and 0 = COMMON.
2. Handle PROMOTED and DECAYED combinations: return the union of the per-flag
   results, and say which bit you OR in for each promotion.
3. Buffers: `layout` must come out as either GENERAL or UNDEFINED depending on
   the state; never an image-only layout. Depth target with DEPTH_READ only
   must be DEPTH_STENCIL_READ_ONLY_OPTIMAL; with DEPTH_WRITE anything,
   DEPTH_ATTACHMENT_OPTIMAL. RENDER_TARGET must be COLOR_ATTACHMENT_OPTIMAL.
4. PRESENT (~0) on a swapchain image must be PRESENT_SRC_KHR with the same
   state value as COMMON but different layout; explain how the caller tells
   them apart and what you require from it.
5. Set `discard = 1` only when transitioning out of a state whose contents are
   not preserved (UNDEFINED / PRESENT on a non-swapchain image).
6. `src_stage`/`src_access` must be consistent with the *previous* state, so
   also provide:
     void d3d12_state_src(uint32_t state, int depth, int is_buffer,
                          uint32_t *stage, uint32_t *access);
   and make the two functions agree for every single flag.

OUTPUT
(1) barriers.c, (2) a table: D3D12 state | layout | src stage+access |
dst stage+access, for every single flag and for the PROMOTED/DECAYED forms.
