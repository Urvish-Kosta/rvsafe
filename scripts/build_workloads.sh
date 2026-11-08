#!/usr/bin/env bash
# Build the campaign workloads from the vendored upstream sources (unchanged)
# into workloads/build/<name>.hex. Same compiler flags as upstream.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
P=""
for p in riscv32-unknown-elf- riscv64-unknown-elf- riscv-none-elf-; do
  command -v "${p}gcc" >/dev/null 2>&1 && { P="$p"; break; }
done
[[ -n "$P" ]] || { echo "need a riscv*-elf gcc"; exit 2; }
CC="${P}gcc"; OBJCOPY="${P}objcopy"
CFLAGS="-march=rv32im_zicsr -mabi=ilp32 -mno-relax -nostdlib -nostartfiles -ffreestanding -Wl,--no-warn-rwx-segments"
B=workloads/build; mkdir -p "$B"
build() {  # name, sources...
  local n=$1; shift
  $CC $CFLAGS -Icore/sw/common -Icore/sw/bench -Wl,-T,core/sw/common/link.ld "$@" -o "$B/$n.elf"
  $OBJCOPY -O binary "$B/$n.elf" "$B/$n.bin"
  python3 core/tools/bin2hex.py "$B/$n.bin" "$B/$n.hex"
}
for t in core/sw/tests/isa/*.S; do
  n=$(basename "$t" .S); build "$n" core/sw/common/crt.S "$t"
done
for s in core/sw/bench/*.S; do n=$(basename "$s" .S); build "$n" "$s"; done
for s in core/sw/bench/*.c; do n=$(basename "$s" .c); build "$n" -O2 core/sw/common/crt0.S "$s"; done
ls "$B"/*.hex | wc -l | xargs echo "built hex images:"
