CONTEXT
Static recompilation of an x86-64 Windows binary I own, into portable C99 for
ARM64. It is never executed and no game data ships. This is a clean-room
implementation of public API semantics, not a copy of anyone's code.

RULES
- Output only the code asked for. No prose outside the notes requested.
- C99. No D3D12 or Vulkan headers: define every type and enum yourself.
- Mark anything you are not certain of with UNVERIFIED.
- I parse real blobs captured from the running application, so a guessed field
  offset will be caught immediately.

BELIEVED LAYOUT (correct me where wrong, then implement)
A serialized root signature is a versioned byte container. Root parameters are
a counted table; each entry carries a parameter type (0 = descriptor table,
1 = 32-bit constants, 2 = constant buffer view, 3 = shader resource view,
4 = unordered access view), a shader visibility, a slot, and type-specific
data. A descriptor range carries a range type (0 = CBV, 1 = SRV, 2 = UAV,
3 = sampler), a descriptor count (0xffffffff meaning unbounded), a base shader
register, a register space, and an offset in DWORDs. Root constants carry a
shader register, register space and a 32-bit count. Static samplers carry
filter, address modes, comparison, border colour, LOD range, anisotropy and
max-anisotropy, plus register/space.

TASK
Write `rootsig.c`:

1. `int rs_parse(const uint8_t *blob, size_t n, struct rs *out);`
   Returns 0 on success, negative on malformed input. Populates:
     - flags (allow input assembler, deny VS/HS/DS/GS/PS/CS access, deny
       shader access if the flag exists)
     - the parameter array with a resolved kind per parameter
     - for tables: the range array
     - for root constants: register, space, dword count
     - static samplers
   Validate every count and offset against `n`; reject on overflow. No
   allocation: fill caller-provided fixed arrays (declare the caps).

2. `int rs_to_vk(const struct rs *rs, struct vk_layout *out);` producing
   descriptor set layouts, push constant ranges and immutable samplers.
   State your mapping policy explicitly, and say what you do for:
     - unbounded ranges
     - a register space greater than 0
     - root descriptors (inline CBV/SRV/UAV) since Vulkan has no direct
       equivalent outside push descriptors
     - two tables in the same space with overlapping bindings

OUTPUT
(1) rootsig.c, (2) notes: which believed fields were wrong, and the four
mapping decisions above.
