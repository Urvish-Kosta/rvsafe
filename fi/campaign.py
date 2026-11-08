#!/usr/bin/env python3
"""Run a fault-injection campaign and store the raw per-fault results.

    fi/campaign.py --configs base,ecc --workloads bench_mixed,bench_sieve \\
                   --models seu,sa,mem -n 1000 --seed 1

For every (config, workload, model):
  1. golden run on the instrumented netlist (cycle count, memory footprint)
  2. sample n faults with a seeded RNG (see sample_faults)
  3. run them in parallel, one harness process per job
  4. write results/raw/<config>/<workload>_<model>.csv  (one row per fault)
     and a .json next to it with everything needed to reproduce the run.

Sampling (statistical fault injection, Leveugle et al., DATE 2009):
  seu : flip-flop uniform over all flops, cycle uniform over the golden run
  sa  : flip-flop uniform, polarity 0/1 uniform; present from reset
  nsa : n distinct gate outputs sampled uniformly (without replacement),
        polarity uniform, present from reset. Only the sampled nets are
        instrumented (build_netlist.build_nets), which keeps simulation fast.
  mem : word uniform over the words the golden run actually fetched or
        accessed (instruction and data memory pooled), bit uniform over the
        stored word width (39 with memory ECC, else 32), cycle uniform.
        Words the program never touches would trivially mask every upset and
        inflate the metrics, so they are excluded on purpose.
"""
import argparse, json, os, random, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fi"))
sys.path.insert(0, str(ROOT / "scripts"))
from configs import params            # noqa: E402
from build_netlist import build, build_nets   # noqa: E402

DRAIN = 16   # must match harness.cpp


def git_sha():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True).stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def golden_info(harness, hexfile, ecc, out):
    subprocess.run([str(harness), str(hexfile), "--golden-info", str(out), *ecc],
                   check=True, capture_output=True)
    info = {}
    for line in Path(out).read_text().splitlines():
        k, *v = line.split()
        info[k] = [int(x) for x in v]
    return info["cycles"][0] - DRAIN - 1, info["imem"], info["dmem"]


def sample_faults(model, n, rng, nflops, cycles, ifoot, dfoot, mem_ecc):
    width = 39 if mem_ecc else 32
    pool = [("imem", w) for w in ifoot] + [("dmem", w) for w in dfoot]
    faults = []
    for _ in range(n):
        if model == "seu":
            faults.append(f"seu {rng.randrange(nflops)} {rng.randrange(cycles)}")
        elif model == "sa":
            faults.append(f"sa{rng.randrange(2)} {rng.randrange(nflops)} 0")
        elif model == "mem":
            kind, w = rng.choice(pool)
            faults.append(f"{kind} {w} {rng.randrange(cycles)} {rng.randrange(width)}")
    return faults


def run_jobs(harness, hexfile, ecc, faults, jobs, tmp):
    chunks = [faults[i::jobs] for i in range(jobs)]
    def one(i):
        fin, fout = tmp / f"f{i}.txt", tmp / f"r{i}.csv"
        fin.write_text("\n".join(chunks[i]) + "\n")
        subprocess.run([str(harness), str(hexfile), "--faults", str(fin), "--out", str(fout),
                        *ecc], check=True, capture_output=True)
        return fout.read_text().splitlines()
    with ThreadPoolExecutor(jobs) as ex:
        parts = list(ex.map(one, range(jobs)))
    header = parts[0][0]
    return [header] + [l for p in parts for l in p[1:]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", required=True)
    ap.add_argument("--workloads", required=True)
    ap.add_argument("--models", default="seu,sa,mem")
    ap.add_argument("-n", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--no-synth", action="store_true", help="reuse an existing netlist")
    a = ap.parse_args()

    for cfg in a.configs.split(","):
        out_dir = ROOT / "build" / f"fi_{cfg}"
        harness = out_dir / "obj" / "harness"
        if not harness.exists() or not a.no_synth:
            if a.no_synth:
                sys.argv.append("--no-synth")
            build(cfg)
        nflops = sum(1 for _ in open(out_dir / "sites.csv")) - 1
        mem_ecc = bool(params(cfg)["MEM_ECC"])
        ecc = ["--mem-ecc"] if mem_ecc else []
        for wl in a.workloads.split(","):
            hexfile = ROOT / "workloads/build" / f"{wl}.hex"
            cycles, ifoot, dfoot = golden_info(harness, hexfile, ecc, out_dir / f"golden_{wl}.txt")
            for model in a.models.split(","):
                # One RNG stream per (seed, config, workload, model): reruns of a
                # subset reproduce exactly the same faults.
                rng = random.Random(f"{a.seed}/{cfg}/{wl}/{model}")
                h, nsites, slot_to_gate = harness, nflops, None
                if model == "nsa":
                    # sample the nets, then build a model instrumenting only them
                    ngates = sum(1 for _ in open(out_dir / "sites_net.csv")) - 1
                    nets = sorted(rng.sample(range(ngates), a.n))
                    h = build_nets(cfg, nets, f"s{a.seed}_{wl}_n{a.n}")
                    slot_to_gate = nets
                    nsites = ngates
                    faults = [f"nsa{rng.randrange(2)} {i} 0" for i in range(a.n)]
                else:
                    faults = sample_faults(model, a.n, rng, nsites, cycles, ifoot, dfoot, mem_ecc)
                t0 = time.time()
                tmp = out_dir / "tmp"; tmp.mkdir(exist_ok=True)
                rows = run_jobs(h, hexfile, ecc, faults, a.jobs, tmp)
                if slot_to_gate:   # report the global gate index, not the slot
                    fixed = [rows[0]]
                    for r in rows[1:]:
                        f = r.split(",")
                        f[1] = str(slot_to_gate[int(f[1])])
                        fixed.append(",".join(f))
                    rows = fixed
                dt = time.time() - t0
                res = ROOT / "results/raw" / cfg
                res.mkdir(parents=True, exist_ok=True)
                (res / f"{wl}_{model}.csv").write_text("\n".join(rows) + "\n")
                meta = {"config": cfg, "params": params(cfg), "workload": wl, "model": model,
                        "n": a.n, "seed": a.seed, "git": git_sha(), "sites": nsites,
                        "golden_cycles": cycles, "imem_footprint_words": len(ifoot),
                        "dmem_footprint_words": len(dfoot), "wall_seconds": round(dt, 1),
                        "command": " ".join(["fi/campaign.py", f"--configs {cfg}",
                                             f"--workloads {wl}", f"--models {model}",
                                             f"-n {a.n}", f"--seed {a.seed}"])}
                (res / f"{wl}_{model}.json").write_text(json.dumps(meta, indent=2) + "\n")
                print(f"{cfg:8s} {wl:12s} {model:4s} n={a.n} {dt:7.1f}s", flush=True)


if __name__ == "__main__":
    main()
