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
    # Independent y-axes: the unprotected memory panel sits near 45 %, and a
    # shared axis would squash the differences near 100 % in every other panel.
    fig, axes = plt.subplots(1, len(models), figsize=(3.2 * len(models), 3.6), sharey=False,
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
        lo_m = min(100 * float(x["spfm_lo"]) for x in r)
        ax.set_ylim(max(0, min(lo_m, 90) - 3), 100.6)
    # ASIL reference labels once, on the panel with the most vertical room per %
    ref_ax = min(axes, key=lambda a: a.get_ylim()[1] - a.get_ylim()[0])
    for a, v in ASIL:
        ref_ax.annotate(f"ASIL {a}", xy=(0.0, 100 * v), xycoords=("axes fraction", "data"),
                        xytext=(3, 2), textcoords="offset points", va="bottom",
                        fontsize=7.5, color=MUTED)
    axes[0].set_ylabel("SPFM (%), 95 % Wilson interval", color=INK, fontsize=9)
    fig.suptitle("Single-point fault metric by safety configuration (y-axis range differs per panel)", x=0.01, ha="left",
                 fontsize=11, color=INK, fontweight="bold")
    fig.tight_layout()
    fig.savefig(RES / "fig_spfm.png", dpi=160)
    plt.close(fig)


def fig_tradeoff(summ, area):
    """Area overhead vs SPFM, for a storage fault model and a logic fault model:
    the SEU panel alone would suggest parity is as good as lockstep."""
    panels = [("seu", "SEU in flip-flops"), ("nsa", "Stuck-at on gate outputs")]
    fig, axes = plt.subplots(1, 2, figsize=(8.4, 3.6), facecolor=SURF)
    for ax, (m, title) in zip(axes, panels):
        style(ax)
        ax.grid(axis="x", color=GRID, linewidth=0.8)
        pts = [(100 * area[r["config"]]["cell_overhead"], 100 * float(r["spfm"]), r["config"])
               for r in summ if r["workload"] == "ALL" and r["model"] == m and r["config"] in area]
        ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=44, color=BLUE, zorder=3)
        # hand-placed labels where points nearly coincide
        place = {"ecc": ((-6, 5), "right"), "dcls": ((-6, 6), "right"),
                 "dcls_e2e": ((-4, -14), "right"), "full": ((6, 5), "left")}
        for x, y, c in pts:
            off, ha = place.get(c, ((6, -3), "left"))
            ax.annotate(c, (x, y), xytext=off, textcoords="offset points", fontsize=8.5,
                        color=INK, ha=ha)
        ax.set_title(title, loc="left", fontsize=9.5, color=INK)
        ax.set_xlabel("Area overhead vs baseline (cells, %)", color=INK, fontsize=9)
        ax.set_xlim(-8, 135)
    axes[0].set_ylabel("SPFM (%)", color=INK, fontsize=9)
    fig.suptitle("What each mechanism costs and buys", x=0.01, ha="left", fontsize=11,
                 color=INK, fontweight="bold")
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
          "fault inside safety-mechanism hardware counts as latent (conservative). DC is",
          "alarm coverage, (detected + detected-safe) / (detected + detected-safe +",
          "residual): an upper estimate, because some detected-safe faults would have been",
          "masked anyway. ASIL reference values (ISO 26262-5): SPFM",
          ">= 90/97/99 % and LFM >= 60/80/90 % for ASIL B/C/D.", ""]
    for m, title in MODELS:
        rows = [r for r in summ if r["model"] == m and r["workload"] == "ALL"]
        if not rows:
            continue
        L += [f"### {title}", "",
              "| Config | N | Residual | Detected | Detected-safe | Latent | SPFM [95 % CI] | LFM | DC |",
              "|---|---:|---:|---:|---:|---:|---|---|---|"]
        for r in sorted(rows, key=lambda r: list(CONFIGS).index(r["config"])):
            L.append(f"| `{r['config']}` | {r['n']} | {r['residual']} | {r['detected']} | "
                     f"{r['detected_safe']} | {r['latent']} | {pct(r['spfm'])} [{pct(r['spfm_lo'])}, {pct(r['spfm_hi'])}] | "
                     f"{pct(r['lfm'])} | {pct(r['dc'])} |")
        L.append("")
    L += ["![SPFM by configuration](../results/fig_spfm.png)", ""]
    L += ["## SPFM without the branch predictor", "",
          "With uniform weighting, the branch predictor dominates the flip-flop count",
          "(its BTB and pattern tables), and none of its faults can corrupt architectural",
          "state (self-check K2). It therefore lifts every flip-flop-level SPFM, even in",
          "the baseline. The table repeats the metric over all other sites, which is",
          "the fairer view of how much each mechanism protects.", "",
          "| Config | Model | N (non-BPU) | Residual | SPFM excl. BPU [95 % CI] |",
          "|---|---|---:|---:|---|"]
    acc = {}
    for u in units:
        if u["model"] in ("seu", "sa", "nsa") and not u["unit"].endswith(".bpu"):
            a = acc.setdefault((u["config"], u["model"]), [0, 0])
            a[0] += int(u["n"]); a[1] += int(u["residual"])
    sys.path.insert(0, str(ROOT / "analysis"))
    from metrics import wilson
    for (c, m), (n, res) in sorted(acc.items(), key=lambda kv: (list(CONFIGS).index(kv[0][0]), kv[0][1])):
        p_, lo, hi = wilson(n - res, n)
        L.append(f"| `{c}` | {m} | {n} | {res} | {pct(p_)} [{pct(lo)}, {pct(hi)}] |")
    L += ["", "## Per workload", "", "SPFM per workload shows how much the result depends on",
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
    bdir = ROOT / "results" / "boundary"
    if bdir.exists() and any(bdir.glob("*.csv")):
        L += ["", "## Outside the lockstep sphere (exhaustive)", "",
              "Lockstep replicates the core, but the logic between the cores and the memories",
              "(ECC encode/decode, store merge, alarm OR) exists once. `fi/boundary_campaign.py`",
              "injects stuck-at-0 and stuck-at-1 on every one of these gate outputs (a targeted",
              "population, reported separately and never pooled into the SPFM above).", "",
              "| Config | Workload | Gates | Faults | Residual | Detected | Detected-safe | Safe |",
              "|---|---|---:|---:|---:|---:|---:|---:|"]
        resid_names = {}
        for f in sorted(bdir.glob("*.csv")):
            meta = json.loads(f.with_suffix(".json").read_text())
            c = {"residual": 0, "detected": 0, "detected_safe": 0, "safe": 0}
            for r in csv.DictReader(open(f)):
                dv, al = int(r["first_div"]) >= 0, int(r["alarm_cyc"]) >= 0
                k = ("detected" if al else "residual") if dv else ("detected_safe" if al else "safe")
                c[k] += 1
                if k == "residual":
                    nm = r["name"].split("[")[0]
                    resid_names.setdefault(meta["config"], {}).setdefault(nm, 0)
                    resid_names[meta["config"]][nm] += 1
            L.append(f"| `{meta['config']}` | {meta['workload']} | {meta['gates']} | "
                     f"{meta['faults']} | {c['residual']} | {c['detected']} | "
                     f"{c['detected_safe']} | {c['safe']} |")
        for cfg, names in resid_names.items():
            top = sorted(names.items(), key=lambda kv: -kv[1])[:8]
            L += ["", f"Residual faults in `{cfg}` by signal (top {len(top)}): " +
                  ", ".join(f"`{n}` ({k})" for n, k in top) + "."]
    ldir = ROOT / "results" / "latent"
    if ldir.exists() and any(ldir.glob("*.csv")):
        L += ["", "## Are the latent faults really latent? (double-fault campaign)", "",
              "The LFM above counts every undetected fault in mechanism hardware as latent.",
              "`fi/latent_campaign.py` tests each such flip-flop stuck-at fault A together with",
              "K mission-logic SEUs B that the single-fault campaign saw detected. A is",
              "*confirmed latent* if, with A present, some B becomes residual. Only K partners",
              "are tried, so the confirmed fraction is a lower bound and the double-fault",
              "LFM an upper bound; the single-fault LFM is the matching lower bound.", "",
              "| Config | Workload | Latent candidates (A) | Partners per A | Confirmed latent | "
              "LFM, single-fault (lower bound) | LFM, double-fault (upper bound) |",
              "|---|---|---:|---:|---:|---|---|"]
        for f in sorted(ldir.glob("*.csv")):
            meta = json.loads(f.with_suffix(".json").read_text())
            conf = set()
            for r in csv.DictReader(open(f)):
                if int(r["first_div"]) >= 0 and int(r["alarm_cyc"]) < 0:
                    conf.add((r["kind"], r["site"]))
            row = next((r for r in summ if r["config"] == meta["config"] and r["model"] == "sa"
                        and r["workload"] == meta["workload"]), None)
            if not row:
                continue
            n, res, lat = int(row["n"]), int(row["residual"]), int(row["latent"])
            cand = meta["latent_candidates"]
            frac = len(conf) / cand if cand else 0.0
            lfm_hi = 1 - lat * frac / (n - res) if n - res else float("nan")
            L.append(f"| `{meta['config']}` | {meta['workload']} | {cand} | {meta['k']} | "
                     f"{len(conf)} | {pct(row['lfm'])} | {pct(lfm_hi)} |")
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


def readme_block(summ, area):
    """Headline table between the RESULTS markers in README.md."""
    allr = {(r["config"], r["model"]): r for r in summ if r["workload"] == "ALL"}
    cfgs = [c for c in CONFIGS if any((c, m) in allr for m, _ in MODELS)]
    hdr = "| Config | " + " | ".join(t.split(" (")[0].replace("Transient bit flip", "SEU")
                                    .replace("Permanent stuck-at in flip-flops", "Stuck-at, flops")
                                    .replace("Permanent stuck-at on gate outputs", "Stuck-at, gates")
                                    .replace("Bit flip in memory words", "Memory upset")
                                    for _, t in MODELS) + " | Area (cells) |"
    L = ["<!-- RESULTS:BEGIN (generated by analysis/report.py) -->",
         "SPFM per fault model (95 % Wilson interval in docs/results.md); area relative to `base`.", "",
         hdr, "|---|" + "---:|" * (len(MODELS) + 1)]
    for c in cfgs:
        cells = [pct(allr[(c, m)]["spfm"], 1) if (c, m) in allr else "-" for m, _ in MODELS]
        ar = area.get(c)
        a = "baseline" if c == "base" else (f"+{100 * ar['cell_overhead']:.0f} %" if ar else "-")
        L.append(f"| `{c}` | " + " | ".join(cells) + f" | {a} |")
    L.append("<!-- RESULTS:END -->")
    rd = ROOT / "README.md"
    txt = rd.read_text()
    b, e = txt.index("<!-- RESULTS:BEGIN"), txt.index("<!-- RESULTS:END -->") + len("<!-- RESULTS:END -->")
    rd.write_text(txt[:b] + "\n".join(L) + txt[e:])


def main():
    summ = read(RES / "summary.csv")
    units = read(RES / "units.csv")
    lat = read(RES / "latency.csv")
    area = area_table()
    fig_spfm(summ)
    fig_tradeoff(summ, area)
    results_md(summ, units, lat, area)
    readme_block(summ, area)
    print("wrote results/area.csv, results/fig_spfm.png, results/fig_tradeoff.png, docs/results.md")


if __name__ == "__main__":
    main()
