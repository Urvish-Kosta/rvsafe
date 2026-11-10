#!/usr/bin/env python3
"""Known-answer self-checks of the fault-injection harness (Stage 2 gate).

A fault-injection campaign is only as good as its classifier: a harness that
silently mislabels faults produces precise-looking but meaningless metrics.
Each check below has an answer known in advance from the design, so a failure
means the harness (or the design) is wrong, not that the metric moved.

  K1 netlist == RTL      the gate-level netlist reproduces the RTL golden
                         event stream on every workload (per config)
  K2 BPU is timing-only  no SEU in the branch predictor can corrupt
                         architectural state (it only changes predictions)
  K3 PC stuck-at         pc_if[2] stuck at 0 or 1 must corrupt execution,
                         and the unhardened core must not raise any alarm
  K4 regfile ECC         with RF_ECC, no single upset in the register-file
                         storage can be residual
  K5 memory ECC          with MEM_ECC, no single memory upset can be residual
  K6 lockstep            with DCLS, no SEU in the main core can be residual
  K7 checkpoint sound    early "re-converged" classification gives exactly
                         the same verdicts as simulating every run to the end
  K8 double-fault path   a fault paired with a partner that can never fire
                         (an SEU scheduled after the program ends) gets exactly
                         its single-fault verdict, and pairs are really parsed

    tests/fi_selfcheck.py [-n 300]      (skips checks whose config is not built)
"""
import argparse, csv, random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fi"))
from configs import CONFIGS, params   # noqa: E402

WL = "bench_mixed"
HEX = ROOT / "workloads/build" / f"{WL}.hex"
results = []


def harness(cfg):
    h = ROOT / "build" / f"fi_{cfg}" / "obj" / "harness"
    return h if h.exists() else None


def ecc_flag(cfg):
    return ["--mem-ecc"] if params(cfg)["MEM_ECC"] else []


def sites(cfg):
    return list(csv.DictReader(open(ROOT / "build" / f"fi_{cfg}" / "sites.csv")))


def golden_cycles(cfg):
    with tempfile.NamedTemporaryFile(suffix=".txt") as t:
        subprocess.run([str(harness(cfg)), str(HEX), "--golden-info", t.name, *ecc_flag(cfg)],
                       check=True, capture_output=True)
        lines = dict(l.split(" ", 1) for l in Path(t.name).read_text().splitlines())
    return int(lines["cycles"]) - 17, [int(x) for x in lines["imem"].split()], \
        [int(x) for x in lines["dmem"].split()]


def run(cfg, faults, extra=()):
    with tempfile.TemporaryDirectory() as d:
        fi, fo = Path(d) / "f.txt", Path(d) / "r.csv"
        fi.write_text("\n".join(faults) + "\n")
        subprocess.run([str(harness(cfg)), str(HEX), "--faults", str(fi), "--out", str(fo),
                        *ecc_flag(cfg), *extra], check=True, capture_output=True)
        return list(csv.DictReader(open(fo)))


def report(name, ok, detail):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name:22s} {detail}")


def div(r):
    return int(r["first_div"]) >= 0


def alarm(r):
    return int(r["alarm_cyc"]) >= 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=300)
    n = ap.parse_args().n
    rng = random.Random(2026)
    built = [c for c in CONFIGS if harness(c)]
    print(f"configs built: {', '.join(built)}   workload: {WL}   n={n}\n")

    # K1 ---------------------------------------------------------------
    sys.path.insert(0, str(ROOT / "scripts"))
    from build_rtl import build as build_rtl
    hexes = sorted((ROOT / "workloads/build").glob("*.hex"))
    for cfg in built:
        rtl = build_rtl(cfg)
        same = 0
        for h in hexes:
            with tempfile.NamedTemporaryFile() as a, tempfile.NamedTemporaryFile() as b:
                subprocess.run([str(rtl), str(h), "--events", a.name, *ecc_flag(cfg)],
                               capture_output=True)
                subprocess.run([str(harness(cfg)), str(h), "--events", b.name, *ecc_flag(cfg)],
                               capture_output=True)
                same += Path(a.name).read_bytes() == Path(b.name).read_bytes() != b""
        report(f"K1 netlist==RTL {cfg}", same == len(hexes), f"{same}/{len(hexes)} workloads")

    cyc, ifoot, dfoot = golden_cycles(built[0])

    # K2 ---------------------------------------------------------------
    if "base" in built:
        bpu = [int(s["index"]) for s in sites("base") if s["unit"] == "main.bpu"]
        r = run("base", [f"seu {rng.choice(bpu)} {rng.randrange(cyc)}" for _ in range(n)])
        bad = sum(div(x) for x in r)
        report("K2 BPU timing-only", bad == 0, f"{bad}/{n} BPU upsets corrupted state")

    # K3 ---------------------------------------------------------------
        pc2 = [int(s["index"]) for s in sites("base") if s["name"] == "u_main.pc_if[2]"]
        r = run("base", [f"sa0 {pc2[0]} 0", f"sa1 {pc2[0]} 0"])
        ok = len(pc2) == 1 and all(div(x) and not alarm(x) for x in r)
        report("K3 PC stuck-at", ok, "both polarities corrupt, no alarm" if ok else str(r))

    # K4 ---------------------------------------------------------------
    for cfg in [c for c in built if params(c)["RF_ECC"]]:
        rf = [int(s["index"]) for s in sites(cfg) if s["name"].startswith("u_main.u_rf.regs")]
        r = run(cfg, [f"seu {rng.choice(rf)} {rng.randrange(cyc)}" for _ in range(n)])
        res = sum(div(x) and not alarm(x) for x in r)
        corrupted = sum(div(x) for x in r)
        report(f"K4 regfile ECC {cfg}", res == 0 and corrupted == 0,
               f"residual={res} corrupted={corrupted} detected_safe="
               f"{sum(alarm(x) and not div(x) for x in r)}/{n}")

    # K5 ---------------------------------------------------------------
    for cfg in [c for c in built if params(c)["MEM_ECC"]]:
        pool = [("imem", w) for w in ifoot] + [("dmem", w) for w in dfoot]
        fl = []
        for _ in range(n):
            k, w = rng.choice(pool)
            fl.append(f"{k} {w} {rng.randrange(cyc)} {rng.randrange(39)}")
        r = run(cfg, fl)
        res = sum(div(x) and not alarm(x) for x in r)
        report(f"K5 memory ECC {cfg}", res == 0 and sum(div(x) for x in r) == 0,
               f"residual={res} corrupted={sum(div(x) for x in r)}/{n}")

    # K6 ---------------------------------------------------------------
    for cfg in [c for c in built if params(c)["DCLS"]]:
        main_core = [int(s["index"]) for s in sites(cfg) if s["unit"].startswith("main.")]
        r = run(cfg, [f"seu {rng.choice(main_core)} {rng.randrange(cyc)}" for _ in range(n)])
        res = sum(div(x) and not alarm(x) for x in r)
        report(f"K6 lockstep {cfg}", res == 0,
               f"residual={res}  detected={sum(div(x) and alarm(x) for x in r)}/{n}")

    # K7 ---------------------------------------------------------------
    cfg = built[0]
    nfl = len(sites(cfg))
    fl = [f"seu {rng.randrange(nfl)} {rng.randrange(cyc)}" for _ in range(n)]
    fast, slow = run(cfg, fl), run(cfg, fl, ["--no-ckpt"])
    key = lambda x: (div(x), alarm(x))
    same = sum(key(a) == key(b) for a, b in zip(fast, slow))
    early = sum(a["end"] == "3" for a in fast)
    # early > 0 guards against the check passing vacuously (it once did: a
    # condition typo disabled early stopping for SEUs altogether)
    report("K7 checkpoint sound", same == n and early > 0, f"{same}/{n} identical verdicts, "
           f"{early} stopped early")

    # K8 ---------------------------------------------------------------
    cfg = "dcls" if "dcls" in built else built[0]
    nfl = len(sites(cfg))
    cyc8, _, _ = golden_cycles(cfg)
    single = [f"seu {rng.randrange(nfl)} {rng.randrange(cyc8)}" for _ in range(n // 3)]
    paired = [f"{f} + seu {rng.randrange(nfl)} {10 * cyc8}" for f in single]
    a, b = run(cfg, single), run(cfg, paired)
    same = sum(key(x) == key(y) for x, y in zip(a, b))
    parsed = all(r.get("fault2", "-") != "-" for r in b)
    report("K8 double-fault path", same == len(single) and parsed,
           f"{same}/{len(single)} identical verdicts, partner column present: {parsed}")

    print(f"\n{sum(results)}/{len(results)} checks passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
