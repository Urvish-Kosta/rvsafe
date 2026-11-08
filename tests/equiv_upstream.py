#!/usr/bin/env python3
"""Equivalence check: rvsafe_core (every config) vs the unmodified upstream core.

For each workload, the upstream pipeline (core/sim/verilator, built from the
vendored sources without any change) produces its retire trace. That trace is
converted into the same architectural event stream the rvsafe harness records:
register-file writes (rd, data) and data-memory word writes (word index,
merged 32-bit word), in program order, followed by the exit value.

Every safety configuration must reproduce the upstream stream exactly: the
mechanisms may only add alarms, never change behaviour in a fault-free run.

    tests/equiv_upstream.py [config ...]     (default: all configs)
"""
import subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fi"))
sys.path.insert(0, str(ROOT / "scripts"))
from configs import CONFIGS, params          # noqa: E402
from build_rtl import build                  # noqa: E402

RESET, WORDS = 0x80000000, 16384
F3 = lambda instr: (instr >> 12) & 7


def upstream_sim():
    d = ROOT / "core/sim/verilator"
    subprocess.run(["make", "-C", str(d), "pipe"], check=True, stdout=subprocess.DEVNULL)
    return d / "obj_dir_pipe/Vcore_pipe"


def upstream_events(sim, hexfile):
    mem = [0] * WORDS
    for i, line in enumerate(Path(hexfile).read_text().split()):
        mem[i] = int(line, 16)
    with tempfile.NamedTemporaryFile(suffix=".trace") as tf:
        out = subprocess.run([str(sim), f"+hex={hexfile}", "+max_cycles=20000000",
                              f"+trace_file={tf.name}"], capture_output=True, text=True)
        tohost = int(out.stdout.split("tohost=0x")[1][:8], 16)
        lines = Path(tf.name).read_text().splitlines()[1:]
    ev = []
    for ln in lines:
        cyc, pc, instr, rd, wdata, maddr, mdata = ln.split()
        instr = int(instr, 16)
        if rd != "-" and rd != "x0":
            ev.append(f"rf {int(rd[1:])} {wdata}")
        if maddr != "-":
            a, v = int(maddr, 16), int(mdata, 16)
            w = ((a - RESET) >> 2) & (WORDS - 1)
            old, f3 = mem[w], F3(instr) & 3
            if f3 == 0:
                sh = (a & 3) * 8
                new = (old & ~(0xFF << sh)) | ((v & 0xFF) << sh)
            elif f3 == 1:
                sh = (a & 2) * 8
                new = (old & ~(0xFFFF << sh)) | ((v & 0xFFFF) << sh)
            else:
                new = v
            mem[w] = new & 0xFFFFFFFF
            ev.append(f"mem {w} {mem[w]:08x}")
    ev.append(f"exit {tohost:08x}")
    return ev


def main():
    cfgs = sys.argv[1:] or list(CONFIGS)
    usim = upstream_sim()
    hexes = sorted((ROOT / "workloads/build").glob("*.hex"))
    ref = {h.stem: upstream_events(usim, h) for h in hexes}
    fails = 0
    for cfg in cfgs:
        h_bin = build(cfg)
        ecc = ["--mem-ecc"] if params(cfg)["MEM_ECC"] else []
        ok = 0
        for h in hexes:
            with tempfile.NamedTemporaryFile(suffix=".ev") as ef:
                r = subprocess.run([str(h_bin), str(h), "--events", ef.name, *ecc],
                                   capture_output=True, text=True)
                got = Path(ef.name).read_text().splitlines()
            if r.returncode == 0 and got == ref[h.stem]:
                ok += 1
            else:
                fails += 1
                n = next((i for i, (a, b) in enumerate(zip(got, ref[h.stem])) if a != b),
                         min(len(got), len(ref[h.stem])))
                print(f"  MISMATCH {cfg}/{h.stem} rc={r.returncode} at event {n}: "
                      f"got {got[n:n+1]} want {ref[h.stem][n:n+1]}")
        total = sum(len(v) for v in ref.values())
        print(f"{cfg:8s}: {ok}/{len(hexes)} workloads identical to upstream "
              f"({total} events compared)")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
