#!/usr/bin/env python3
"""Build every published number, table and figure from committed result files.

Inputs : results/summary.csv, results/units.csv, results/latency.csv
         (from analysis/metrics.py) and build/fi_<cfg>/area.json
Outputs: results/area.csv
         results/fig_spfm.png        SPFM per configuration, per fault model
         results/fig_tradeoff.png    area overhead vs SEU SPFM
         docs/results.md             all tables (never edit by hand)

No number in the README or docs is typed by hand: they are all produced here.
"""
import csv, json, sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fi"))
from configs import CONFIGS   # noqa: E402

RES, DOCS = ROOT / "results", ROOT / "docs"
MODELS = [("seu", "Transient bit flip (SEU) in flip-flops"),
          ("sa", "Permanent stuck-at in flip-flops"),
          ("nsa", "Permanent stuck-at on gate outputs"),
          ("mem", "Bit flip in memory words")]
ASIL = [("B", 0.90), ("C", 0.97), ("D", 0.99)]
INK, MUTED, GRID, BLUE, SURF = "#0b0b0b", "#6b6b68", "#e4e3df", "#2a78d6", "#fcfcfb"


def read(p):
    return list(csv.DictReader(open(p)))


def pct(x, d=2):
    x = float(x)
    return "n/a" if x != x else f"{100 * x:.{d}f} %"


def area_table():
    rows, base = [], None
    for cfg in CONFIGS:
        p = ROOT / "build" / f"fi_{cfg}" / "area.json"
        if not p.exists():
            continue
        a = json.loads(p.read_text())
        if cfg == "base":
            base = a
        rows.append({"config": cfg, "cells": a["cells"], "flops": a["flops"],
                     "gates": a["gates"], "sm_flops": a["sm_flops"]})
    for r in rows:
        r["cell_overhead"] = round(r["cells"] / base["cells"] - 1, 4) if base else ""
        r["flop_overhead"] = round(r["flops"] / base["flops"] - 1, 4) if base else ""
    with open(RES / "area.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    return {r["config"]: r for r in rows}


def style(ax):
    ax.set_facecolor(SURF)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def fig_spfm(summ):
    allrows = {(r["config"], r["model"]): r for r in summ if r["workload"] == "ALL"}
    cfgs = [c for c in CONFIGS if any((c, m) in allrows for m, _ in MODELS)]
    models = [(m, t) for m, t in MODELS if any((c, m) in allrows for c in cfgs)]
    fig, axes = plt.subplots(1, len(models), figsize=(3.2 * len(models), 3.6), sharey=True,
                             facecolor=SURF)
    if len(models) == 1:
        axes = [axes]
    for ax, (m, title) in zip(axes, models):
        style(ax)
        xs = [i for i, c in enumerate(cfgs) if (c, m) in allrows]
        r = [allrows[(cfgs[i], m)] for i in xs]
        y = [100 * float(x["spfm"]) for x in r]
        lo = [100 * (float(x["spfm"]) - float(x["spfm_lo"])) for x in r]
        hi = [100 * (float(x["spfm_hi"]) - float(x["spfm"])) for x in r]
        ax.errorbar(xs, y, yerr=[lo, hi], fmt="o", color=BLUE, ecolor=BLUE, elinewidth=1.5,
                    capsize=3, markersize=6, zorder=3)
        for a, v in ASIL:
            ax.axhline(100 * v, color=MUTED, linewidth=0.8, linestyle=(0, (4, 3)), zorder=1)
        ax.set_xticks(range(len(cfgs)))
        ax.set_xticklabels(cfgs, rotation=30, ha="right", color=INK)
        ax.set_title(title, fontsize=9.5, color=INK, loc="left")
    for a, v in ASIL:
        axes[-1].annotate(f"ASIL {a}", xy=(1, 100 * v), xycoords=("axes fraction", "data"),
                          xytext=(4, 0), textcoords="offset points", va="center",
                          fontsize=8, color=MUTED)
    axes[0].set_ylabel("SPFM (%), 95 % Wilson interval", color=INK, fontsize=9)
    lo_all = min(100 * float(r["spfm_lo"]) for r in allrows.values())
    axes[0].set_ylim(max(0, lo_all - 5), 100.5)
    fig.suptitle("Single-point fault metric by safety configuration", x=0.01, ha="left",
                 fontsize=11, color=INK, fontweight="bold")
    fig.tight_layout()
    fig.savefig(RES / "fig_spfm.png", dpi=160)
    plt.close(fig)


def fig_tradeoff(summ, area):
    pts = []
    for r in summ:
        if r["workload"] == "ALL" and r["model"] == "seu" and r["config"] in area:
            pts.append((100 * area[r["config"]]["cell_overhead"], 100 * float(r["spfm"]),
                        r["config"]))
    if not pts:
        return
    fig, ax = plt.subplots(figsize=(5.6, 3.6), facecolor=SURF)
    style(ax)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=48, color=BLUE, zorder=3)
    for x, y, c in pts:
        ax.annotate(c, (x, y), xytext=(6, -3), textcoords="offset points", fontsize=8.5, color=INK)
    ax.set_xlabel("Area overhead vs baseline (synthesised cells, %)", color=INK, fontsize=9)
    ax.set_ylabel("SEU SPFM (%)", color=INK, fontsize=9)
    ax.set_title("What each mechanism costs and buys (SEU in flip-flops)", loc="left",
                 fontsize=10.5, color=INK, fontweight="bold")
    fig.tight_layout()
    fig.savefig(RES / "fig_tradeoff.png", dpi=160)
    plt.close(fig)


def results_md(summ, units, lat, area):
    L = ["# Results", "",
         "<!-- GENERATED by analysis/report.py from results/*.csv. Do not edit by hand. -->", "",
         "Every number on this page is computed from the raw per-fault CSVs in",
         "`results/raw/` by `analysis/metrics.py` and `analysis/report.py`. The command",
         "that produced each raw file, its seed and git revision are in the `.json` next",
         "to it. Intervals are 95 % Wilson score intervals.", ""]
    L += ["## Configurations", "",
          "| Config | RF ECC | Pipeline parity | Memory ECC | Lockstep | Description |",
          "|---|---|---|---|---|---|"]
    yn = lambda v: "yes" if v else "-"
    for c, (rf, par, mem, dcls, d) in CONFIGS.items():
        L.append(f"| `{c}` | {yn(rf)} | {yn(par)} | {yn(mem)} | {yn(dcls)} | {d} |")
    L += ["", "## Hardware metrics (all workloads pooled)", "",
          "SPFM = 1 - residual/N. LFM = 1 - latent/(N - residual), where every undetected",
          "fault inside safety-mechanism hardware counts as latent (conservative). DC =",
          "detected / (detected + residual). ASIL reference values (ISO 26262-5): SPFM",
          ">= 90/97/99 % and LFM >= 60/80/90 % for ASIL B/C/D.", ""]
    for m, title in MODELS:
        rows = [r for r in summ if r["model"] == m and r["workload"] == "ALL"]
        if not rows:
            continue
        L += [f"### {title}", "",
              "| Config | N | Residual | Detected | Latent | SPFM [95 % CI] | LFM | DC |",
              "|---|---:|---:|---:|---:|---|---|---|"]
        for r in sorted(rows, key=lambda r: list(CONFIGS).index(r["config"])):
            L.append(f"| `{r['config']}` | {r['n']} | {r['residual']} | {r['detected']} | "
                     f"{r['latent']} | {pct(r['spfm'])} [{pct(r['spfm_lo'])}, {pct(r['spfm_hi'])}] | "
                     f"{pct(r['lfm'])} | {pct(r['dc'])} |")
        L.append("")
    L += ["![SPFM by configuration](../results/fig_spfm.png)", ""]
    L += ["## Per workload", "", "SPFM per workload shows how much the result depends on",
          "the program running. A single workload is never quoted alone.", "",
          "| Config | Model | Workload | N | Residual | SPFM [95 % CI] |", "|---|---|---|---:|---:|---|"]
    for r in summ:
        if r["workload"] != "ALL":
            L.append(f"| `{r['config']}` | {r['model']} | {r['workload']} | {r['n']} | "
                     f"{r['residual']} | {pct(r['spfm'])} [{pct(r['spfm_lo'])}, {pct(r['spfm_hi'])}] |")
    L += ["", "## Where the residual faults are", "",
          "Residual (undetected, state-corrupting) faults by functional unit, SEU model.", "",
          "| Config | Unit | N | Residual | Detected | Safe + detected-safe | Latent |",
          "|---|---|---:|---:|---:|---:|---:|"]
    for u in units:
        if u["model"] == "seu":
            L.append(f"| `{u['config']}` | {u['unit']} | {u['n']} | {u['residual']} | "
                     f"{u['detected']} | {int(u['safe']) + int(u['detected_safe'])} | {u['latent']} |")
    L += ["", "## Detection latency", "",
          "Cycles from the first corrupted architectural write to the first alarm, for",
          "detected faults (negative: the alarm fired before any corruption became",
          "visible).", "", "| Config | Model | Detected | Median | 95th pct | Max |",
          "|---|---|---:|---:|---:|---:|"]
    by = {}
    for r in lat:
        by.setdefault((r["config"], r["model"]), []).append(int(r["latency_cycles"]))
    for (c, m), v in sorted(by.items(), key=lambda kv: (list(CONFIGS).index(kv[0][0]), kv[0][1])):
        v.sort()
        q = lambda f: v[min(len(v) - 1, int(f * (len(v) - 1) + 0.5))]
        L.append(f"| `{c}` | {m} | {len(v)} | {q(0.5)} | {q(0.95)} | {v[-1]} |")
    L += ["", "## Area", "", "Yosys generic-gate synthesis, cells = gates + flip-flops. Memories",
          "are outside the netlist and not included (the ECC check bits add 7/32 = 21.9 %",
          "to each memory array).", "",
          "| Config | Cells | Flip-flops | Gates | SM flip-flops | Cell overhead | Flop overhead |",
          "|---|---:|---:|---:|---:|---:|---:|"]
    for c, a in area.items():
        L.append(f"| `{c}` | {a['cells']} | {a['flops']} | {a['gates']} | {a['sm_flops']} | "
                 f"{pct(a['cell_overhead'], 1)} | {pct(a['flop_overhead'], 1)} |")
    L += ["", "![Area vs SPFM](../results/fig_tradeoff.png)", ""]
    (DOCS / "results.md").write_text("\n".join(L))


def main():
    summ = read(RES / "summary.csv")
    units = read(RES / "units.csv")
    lat = read(RES / "latency.csv")
    area = area_table()
    fig_spfm(summ)
    fig_tradeoff(summ, area)
    results_md(summ, units, lat, area)
    print("wrote results/area.csv, results/fig_spfm.png, results/fig_tradeoff.png, docs/results.md")


if __name__ == "__main__":
    main()
