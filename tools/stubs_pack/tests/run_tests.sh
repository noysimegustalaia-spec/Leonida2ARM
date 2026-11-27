#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Phase 0 contributors
set -e
D=$(cd "$(dirname "$0")/.." && pwd); W=$(mktemp -d)
python3 -I "$D/tests/test_gen.py"
python3 -I "$D/gen_stubs.py" --imports "$D/data/imports_sample.json" --rules "$D/data/stubs.rules" --skip-rvas "$D/data/skip.txt" --header mock_runtime.h --out "$W/stubs_gen"
python3 -I "$D/gen_stubs.py" --imports "$D/data/imports_sample.json" --rules "$D/data/stubs.rules" --skip-rvas "$D/data/skip.txt" --header mock_runtime.h --out "$W/stubs_gen2"
sed "s/stubs_gen2.h/stubs_gen.h/" "$W/stubs_gen2.c" | cmp - "$W/stubs_gen.c"
gcc -std=c99 -O2 -Wall -Wextra -Werror -I"$D/tests" -I"$W" -c "$W/stubs_gen.c" -o "$W/s.o"
gcc -std=c99 -O2 -Wall -Wextra -Werror -I"$D/tests" -I"$W" "$D/tests/test_stubs.c" "$W/stubs_gen.c" -o "$W/t"
"$W/t" "$D/tests/vectors.txt"
command -v clang >/dev/null && clang -std=c99 -Wall -Wextra -Werror -fsyntax-only -I"$D/tests" "$W/stubs_gen.c"
echo OK
