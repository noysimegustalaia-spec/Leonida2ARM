CONTEXT
Static recompilation of an x86-64 Windows binary I own, into portable C99 for
ARM64. It is never executed and no game data ships. This is a clean-room
implementation of public ISA semantics, not a copy of anyone's code.

RULES
- Output only the code blocks and the short table asked for. No prose.
- C99. No libc beyond <stdint.h> and <stddef.h>.
- Mark anything you are not certain of with UNVERIFIED.
- Your output is compiled and diffed against real hardware; a wrong answer is
  discarded without discussion, so a guess costs the whole packet.

TASK A
Implement these as `static inline`, over
`typedef struct { uint8_t b[32]; } vec256;`
with `get32/get64/put32/put64` little-endian accessors assumed to exist.
Sources and destination may alias. Semantics = Intel SDM, AVX2 forms.

  vpsubusw  (d,a,b,words=16)  unsigned saturating subtract, 16-bit
  vpunpcklbw(d,a,b,bytes=32)  interleave low bytes, per 128-bit lane
  vpunpckhbw(d,a,b,bytes=32)  interleave high bytes, per 128-bit lane
  vpmuldq   (d,a,b,q=4)       signed(even dwords) -> 4 signed qwords
  vpabsd    (d,a,lanes=8)     two's-complement abs, 32-bit
  vpabsw    (d,a,lanes=16)    two's-complement abs, 16-bit
  vpcmpgtb  (d,a,b,bytes=32)  signed compare, 0xff/0x00 per byte
  vpcmpgtw  (d,a,b,words=16)  signed compare, 0xffff/0x0000 per word
  vphsubd   (d,a,b,lanes=8)   horizontal subtract, per 128-bit lane, dwords
  vpmovzxbq (d,a)             low 4 bytes -> 4 qwords, zero extended
  vsqrtps   (d,a,lanes=8)     correctly rounded sqrtf

State in the table which operand you treat as the destination for
`vpunpck*` (VEX form has three distinct operands: dst, src1, src2).

TASK B
Write one file `int_simd.c` that compiles with `gcc -O2 -std=c99 -mavx2` and:

1. includes <immintrin.h>, <stdio.h>, <string.h>, <stdint.h>
2. has `static int fails;`
3. NaN-aware compare for the float case: qNaN vs qNaN is equal (payload and
   sign are not architectural); NaN vs number is a failure
4. runs 2000 iterations per helper: 1500 from a deterministic xorshift64,
   the rest from boundary values (0, 1, 0x7fffffff, 0x80000000, 0xffffffff,
   0x8000, 0xffff, all-ones; and for the float case +0.0f, -0.0f, +inf,
   -inf, a qNaN, a denormal)
5. calls each helper with (a,b) and with (b,a) so a swapped-operand bug
   cannot hide
6. makes d==a and d==b in at least a quarter of the cases, comparing
   against a temporary for the intrinsic path
7. on mismatch prints one line
   `NAME case=<n> a=<32 hex> b=<32 hex> got=<32 hex> want=<32 hex>`
   and increments fails
8. ends with `printf("fails=%d\n", fails); return fails != 0;`
9. if an instruction has no gcc intrinsic, emit it with AT&T inline asm

OUTPUT
(1) helpers, (2) harness, (3) table: helper | semantics assumed | the input
most likely to break a naive implementation.
