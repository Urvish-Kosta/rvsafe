#!/usr/bin/env python3
"""Double-fault campaign: are the "latent" faults really latent?

The single-fault metrics count every undetected fault inside safety-mechanism
hardware as latent (conservative). A fault in the mechanism is only truly
latent if, together with a second fault in the mission logic, it lets that
second fault escape. This campaign tests exactly that:

  A = each stuck-at fault in a mechanism flip-flop that the single-fault
      campaign classified as latent (permanent, present from reset)
  B = K faults drawn from the SEUs in mission logic that the single-fault
      campaign classified as DETECTED (so they are known to be dangerous)

A run injects A and B together. A is confirmed latent if, with A present, at
least one of its partners B becomes residual (corrupts state without alarm).

    fi/latent_campaign.py [--configs dcls,dcls_e2e] [--workload bench_mixed] [-k 8]

Writes results/latent/<config>_<workload>.csv (+ .json). Only K partners are
tried per A, so a fault that would mask some other partner can be missed: the
confirmed fraction is a LOWER bound on the true latent fraction, and the
resulting LFM an UPPER bound. The single-fault LFM is the matching lower bound.
"""
import argparse, csv, json, random, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fi"))
sys.path.insert(0, str(ROOT / "scripts"))
from configs import params              # noqa: E402
from campaign import run_jobs, git_sha  # noqa: E402


def load(cfg, wl, model):
    return list(csv.DictReader(open(ROOT / "results/raw" / cfg / f"{wl}_{model}.csv")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", default="dcls,dcls_e2e")
    ap.add_argument("--workload", default="bench_mixed")
    ap.add_argument("-k", type=int, default=8)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=2)
    a = ap.parse_args()
    hexfile = ROOT / "workloads/build" / f"{a.workload}.hex"
    for cfg in a.configs.split(","):
        d = ROOT / "build" / f"fi_{cfg}"
        region = {int(r["index"]): r["region"] for r in csv.DictReader(open(d / "sites.csv"))}
        undetected = lambda r: int(r["first_div"]) < 0 and int(r["alarm_cyc"]) < 0
        A = [r for r in load(cfg, a.workload, "sa")
             if region[int(r["site"])] == "sm" and undetected(r)]
        B = [r for r in load(cfg, a.workload, "seu")
             if region[int(r["site"])] == "mission"
             and int(r["first_div"]) >= 0 and int(r["alarm_cyc"]) >= 0]
        rng = random.Random(f"{a.seed}/{cfg}/{a.workload}/latent")
        faults = []
        for x in A:
            for y in rng.sample(B, min(a.k, len(B))):
                faults.append(f"{x['kind']} {x['site']} 0 + seu {y['site']} {y['cycle']}")
        ecc = ["--mem-ecc"] if params(cfg)["MEM_ECC"] else []
        tmp = d / "tmp"; tmp.mkdir(exist_ok=True)
        rows = run_jobs(d / "obj" / "harness", hexfile, ecc, faults, a.jobs, tmp)
        # A harness built before double-fault support parses only the first
        # fault of each line and would silently run single faults.
        if not rows[0].endswith(",fault2"):
            sys.exit(f"{cfg}: harness has no double-fault support - rebuild it")
        res = ROOT / "results/latent"; res.mkdir(parents=True, exist_ok=True)
        (res / f"{cfg}_{a.workload}.csv").write_text("\n".join(rows) + "\n")
        (res / f"{cfg}_{a.workload}.json").write_text(json.dumps({
            "config": cfg, "workload": a.workload, "k": a.k, "seed": a.seed,
            "latent_candidates": len(A), "detected_partners_pool": len(B),
            "runs": len(faults), "git": git_sha(),
            "command": f"fi/latent_campaign.py --configs {cfg} --workload {a.workload} "
                       f"-k {a.k} --seed {a.seed}"}, indent=2) + "\n")
        print(f"{cfg}: {len(A)} latent candidates x {a.k} partners = {len(faults)} runs")


if __name__ == "__main__":
    main()
