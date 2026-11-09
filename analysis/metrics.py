#!/usr/bin/env python3
"""Classify every injected fault and compute ISO 26262-5 style hardware metrics.

Reads  results/raw/<config>/<workload>_<model>.csv  (+ build/fi_<cfg>/sites*.csv)
Writes results/summary.csv     one row per (config, model, workload|ALL)
       results/units.csv       residual faults per functional unit
       results/latency.csv     detection latency of detected faults

Classification of one fault (div = some architectural write or the exit
differed from the golden run, or the run hung; alarm = any safety-mechanism
alarm fired at any point of the run):

    class            div   alarm   notes
    safe             no    no      masked
    detected_safe    no    yes     masked, but the mechanism still reported it
    detected         yes   yes     corruption, reported
    residual         yes   no      corruption, NOT reported (single-point/residual)
    latent           no    no      subset of safe: site is inside a safety
                                   mechanism. Conservative: every undetected
                                   fault in mechanism hardware is counted as
                                   latent (no double-fault analysis).

Metrics, with uniform weighting of sites (no FIT rates, see docs):
    SPFM = 1 - residual / N
    LFM  = 1 - latent / (N - residual)
    DC   = (detected + detected_safe) / (detected + detected_safe + residual)
           "alarm coverage": of all faults that were either reported or
           corrupted state, the fraction that was reported. A correcting
           mechanism (ECC) stops corruption before it is visible, so its
           catches show up as detected_safe; counting only "detected" would
           score ECC at 0 %. detected_safe also contains some faults that
           would have been masked anyway, so this is an upper estimate; SPFM
           is the primary, unbiased metric.
Each proportion carries a 95 % Wilson score interval.
"""
import csv, json, math, sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
Z = 1.959964   # 95 %
CLASSES = ["safe", "detected_safe", "detected", "residual", "latent"]


def wilson(k, n):
    if n == 0:
        return (float("nan"),) * 3
    p = k / n
    d = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / d
    h = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / d
    return p, max(0.0, c - h), min(1.0, c + h)


def classify(row, region):
    div = int(row["first_div"]) >= 0
    alarm = int(row["alarm_cyc"]) >= 0
    if div:
        return "detected" if alarm else "residual"
    if alarm:
        return "detected_safe"
    return "latent" if region == "sm" else "safe"


def load_sites(cfg):
    d = ROOT / "build" / f"fi_{cfg}"
    def rd(p):
        return {int(r["index"]): (r["region"], r["unit"]) for r in csv.DictReader(open(p))}
    return rd(d / "sites.csv"), rd(d / "sites_net.csv")


def site_info(row, flops, nets):
    k = row["kind"]
    if k in ("seu", "sa0", "sa1"):
        return flops[int(row["site"])]
    if k in ("nsa0", "nsa1"):
        return nets[int(row["site"])]
    return ("mission", f"memory.{k}")   # memory words: data storage


def metrics(counts, has_sm=True):
    n = sum(counts.values())
    res, lat = counts["residual"], counts["latent"]
    det = counts["detected"] + counts["detected_safe"]
    spfm = wilson(n - res, n)
    # LFM is undefined for a design without safety mechanisms
    lfm = wilson((n - res) - lat, n - res) if (n - res and has_sm) else (float("nan"),) * 3
    dc = wilson(det, det + res) if det + res else (float("nan"),) * 3
    return n, spfm, lfm, dc


def main():
    raw = ROOT / "results" / "raw"
    summary, units, lat_rows = [], [], []
    for cfg_dir in sorted(p for p in raw.iterdir() if p.is_dir()):
        cfg = cfg_dir.name
        flops, nets = load_sites(cfg)
        has_sm = any(r == "sm" for r, _ in list(flops.values()) + list(nets.values()))
        per_model = defaultdict(Counter)
        unit_cnt = defaultdict(Counter)
        for f in sorted(cfg_dir.glob("*.csv")):
            meta = json.loads(f.with_suffix(".json").read_text())
            wl, model = meta["workload"], meta["model"]
            c = Counter()
            for row in csv.DictReader(open(f)):
                region, unit = site_info(row, flops, nets)
                cl = classify(row, region)
                c[cl] += 1
                unit_cnt[(model, unit)][cl] += 1
                if cl == "detected":
                    lat_rows.append([cfg, wl, model,
                                     int(row["alarm_cyc"]) - int(row["first_div"])])
            per_model[model] += c
            summary.append(row_for(cfg, model, wl, c, has_sm))
        for model, c in per_model.items():
            summary.append(row_for(cfg, model, "ALL", c, has_sm))
        for (model, unit), c in sorted(unit_cnt.items()):
            units.append([cfg, model, unit, sum(c.values())] + [c[k] for k in CLASSES])

    out = ROOT / "results"
    hdr = ["config", "model", "workload", "n"] + CLASSES + \
          ["spfm", "spfm_lo", "spfm_hi", "lfm", "lfm_lo", "lfm_hi", "dc", "dc_lo", "dc_hi"]
    with open(out / "summary.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(hdr); w.writerows(summary)
    with open(out / "units.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["config", "model", "unit", "n"] + CLASSES); w.writerows(units)
    with open(out / "latency.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["config", "workload", "model", "latency_cycles"])
        w.writerows(lat_rows)
    for r in summary:
        if r[2] == "ALL":
            print(f"{r[0]:8s} {r[1]:4s} n={r[3]:5d} residual={r[4+3]:4d} "
                  f"SPFM={fmt(r[9])} [{fmt(r[10])},{fmt(r[11])}]  "
                  f"LFM={fmt(r[12])}  DC={fmt(r[15])}")


def fmt(x):
    return "  n/a " if x != x else f"{100*x:6.2f}%"


def row_for(cfg, model, wl, c, has_sm):
    n, spfm, lfm, dc = metrics(c, has_sm)
    return [cfg, model, wl, n] + [c[k] for k in CLASSES] + \
           [round(v, 6) for v in (*spfm, *lfm, *dc)]


if __name__ == "__main__":
    main()
