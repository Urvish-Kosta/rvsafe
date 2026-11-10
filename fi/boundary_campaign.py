#!/usr/bin/env python3
"""Exhaustive stuck-at campaign on the logic OUTSIDE the lockstep sphere.

Lockstep replicates the core, but the logic between the cores and the memories
(ECC decoders and encoder, store-merge multiplexers, alarm OR) exists once.
In the uniform campaign these gates are under 2 % of all gate outputs, so a
few hundred random samples barely touch them. This campaign therefore injects
stuck-at-0 and stuck-at-1 on EVERY such gate output, for one workload, to
measure the gap exactly instead of estimating it.

    fi/boundary_campaign.py [--configs dcls,full] [--workload bench_mixed]

Writes results/boundary/<config>_<workload>.csv (+ .json). These faults are a
targeted population, not a uniform sample: they are reported separately and
never pooled into the SPFM of docs/results.md.
"""
import argparse, csv, json, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fi"))
sys.path.insert(0, str(ROOT / "scripts"))
from configs import params                      # noqa: E402
from build_netlist import build_nets            # noqa: E402
from campaign import run_jobs, git_sha          # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", default="dcls,full,dcls_e2e")
    ap.add_argument("--workload", default="bench_mixed")
    ap.add_argument("--jobs", type=int, default=2)
    a = ap.parse_args()
    hexfile = ROOT / "workloads/build" / f"{a.workload}.hex"
    for cfg in a.configs.split(","):
        d = ROOT / "build" / f"fi_{cfg}"
        sites = list(csv.DictReader(open(d / "sites_net.csv")))
        gates = [int(s["index"]) for s in sites if s["unit"] == "top"]
        h = build_nets(cfg, gates, f"boundary_{len(gates)}")
        faults = [f"nsa{v} {slot} 0" for slot in range(len(gates)) for v in (0, 1)]
        ecc = ["--mem-ecc"] if params(cfg)["MEM_ECC"] else []
        tmp = d / "tmp"; tmp.mkdir(exist_ok=True)
        rows = run_jobs(h, hexfile, ecc, faults, a.jobs, tmp)
        out = [rows[0] + ",region,name"]
        for r in rows[1:]:
            f = r.split(",")
            g = gates[int(f[1])]
            f[1] = str(g)
            out.append(",".join(f) + f",{sites[g]['region']},\"{sites[g]['name']}\"")
        res = ROOT / "results/boundary"; res.mkdir(parents=True, exist_ok=True)
        (res / f"{cfg}_{a.workload}.csv").write_text("\n".join(out) + "\n")
        (res / f"{cfg}_{a.workload}.json").write_text(json.dumps({
            "config": cfg, "workload": a.workload, "gates": len(gates), "faults": len(faults),
            "git": git_sha(),
            "command": f"fi/boundary_campaign.py --configs {cfg} --workload {a.workload}"},
            indent=2) + "\n")
        print(f"{cfg}: {len(gates)} boundary gates, {len(faults)} faults")


if __name__ == "__main__":
    main()
