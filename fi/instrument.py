#!/usr/bin/env python3
"""Turn a Yosys gate-level JSON netlist into a fault-injectable Verilog model.

Input : the flattened netlist of rvsafe_top produced by fi/synth.ys (simple
        gate cells $_AND_ ... $_MUX_ and flops $_DFF_P_/$_DFF_PN0_/$_DFF_PN1_).
Output: fi_top.v  - same ports as rvsafe_top, plus internal public variables
            fi_seu[NF-1:0]   one per flip-flop: XORed into its D input (SEU)
            fi_sa_en[NF-1:0] one per flip-flop: its stored value is forced to
            fi_sa_val        (permanent stuck-at of the register bit)
        sites.csv - one row per flip-flop: index, region, unit, name
        area.json - cell counts of the uninstrumented netlist

With --nets <file>, the listed gate outputs additionally get a stuck-at
multiplexer (fi_nsa_en[slot]). Putting a multiplexer on every one of ~30k gate
outputs made simulation ~50x slower (Verilator can no longer collapse the gate
network into expressions), so the campaign samples the nets first and
instruments only the sampled ones ("sampled instrumentation"). sites_net.csv
always lists every gate output: it is the sampling frame.

The saboteurs are inserted here, after synthesis, so the area numbers and the
logic under test are the real synthesised netlist, not an RTL approximation.

Region: a site belongs to a safety mechanism ("sm") when the instance path of
its driving cell contains a component starting with "u_sm" (every safety
mechanism instance in rtl/ follows that naming rule); otherwise "mission".
"""
import json, sys
from collections import Counter
from pathlib import Path

GATES = {
    "$_NOT_":    ("~{A}",),
    "$_BUF_":    ("{A}",),
    "$_AND_":    ("{A} & {B}",),
    "$_NAND_":   ("~({A} & {B})",),
    "$_OR_":     ("{A} | {B}",),
    "$_NOR_":    ("~({A} | {B})",),
    "$_XOR_":    ("{A} ^ {B}",),
    "$_XNOR_":   ("~({A} ^ {B})",),
    "$_ANDNOT_": ("{A} & ~{B}",),
    "$_ORNOT_":  ("{A} | ~{B}",),
    "$_MUX_":    ("{S} ? {B} : {A}",),
    "$_NMUX_":   ("~({S} ? {B} : {A})",),
    "$_AOI3_":   ("~(({A} & {B}) | {C})",),
    "$_OAI3_":   ("~(({A} | {B}) & {C})",),
    "$_AOI4_":   ("~(({A} & {B}) | ({C} & {D}))",),
    "$_OAI4_":   ("~(({A} | {B}) & ({C} | {D}))",),
}
FLOPS = {"$_DFF_P_": None, "$_DFF_PN0_": "0", "$_DFF_PN1_": "1"}


def path_of(cell_name):
    """Instance path of a flattened cell: '$flatten\\u_main.\\u_bpu.$auto$..' -> [u_main, u_bpu]."""
    name = cell_name[len("$flatten"):] if cell_name.startswith("$flatten") else cell_name
    return [x.lstrip("\\") for x in name.split(".") if x.lstrip("\\").startswith(("u_", "g_"))]


def unit_of(cell_name):
    """Coarse functional unit, for per-unit breakdowns in the report."""
    p = path_of(cell_name)
    core = "shadow" if "u_sm_shadow" in p else ("main" if "u_main" in p else "top")
    for key, unit in (("u_bpu", "bpu"), ("u_rf", "regfile"), ("u_mdu", "mdu"),
                      ("u_sm_par", "parity"), ("u_sm_dly", "dcls"), ("u_sm_dcls", "dcls")):
        if any(x.startswith(key) for x in p):
            return f"{core}.{unit}" if core != "top" else unit
    return f"{core}.pipeline" if core != "top" else "top"


def region_of(cell_name):
    return "sm" if any(p.startswith("u_sm") for p in path_of(cell_name)) else "mission"


def main(json_path, out_dir, nets=None, top="rvsafe_top"):
    """nets: None, or the list of gate indices that get a stuck-at saboteur."""
    nl = json.loads(Path(json_path).read_text())
    if top not in nl["modules"]:          # e.g. rvsafe_top_e2e: the flattened
        (top,) = nl["modules"].keys()     # netlist holds exactly one module
    mod = nl["modules"][top]
    out = Path(out_dir)

    # best human-readable name per net bit
    names = {}
    for nm, info in mod["netnames"].items():
        hidden = info.get("hide_name", 0)
        for k, b in enumerate(info["bits"]):
            if isinstance(b, int):
                label = nm if len(info["bits"]) == 1 else f"{nm}[{k}]"
                cur = names.get(b)
                # prefer visible names, then hierarchical (internal) over port
                # aliases, then shorter
                rank = (hidden, "." not in label, len(label))
                if cur is None or rank < cur[2]:
                    names[b] = (hidden, label, rank)

    def ref(b):
        if isinstance(b, int):
            return f"n{b}"
        return {"0": "1'b0", "1": "1'b1"}.get(b, "1'b0")   # x/z -> 0

    ports_in, ports_out, port_decl = [], [], []
    clk_bit = None
    for pn, p in mod["ports"].items():
        w = len(p["bits"])
        rng = f"[{w-1}:0] " if w > 1 else ""
        port_decl.append(f"    {p['direction']} wire {rng}{pn}")
        for k, b in enumerate(p["bits"]):
            sel = f"{pn}[{k}]" if w > 1 else pn
            if p["direction"] == "input":
                ports_in.append((b, sel))
                if pn == "clk":
                    clk_bit = b
            else:
                ports_out.append((b, sel))

    gates, flops, counts = [], [], Counter()
    for cname, c in mod["cells"].items():
        t = c["type"]
        counts[t] += 1
        conn = {k: v[0] for k, v in c["connections"].items()}
        if t in GATES:
            gates.append((cname, t, conn))
        elif t in FLOPS:
            if conn["C"] != clk_bit:
                sys.exit(f"flop {cname} not clocked by clk")
            flops.append((cname, t, conn))
        else:
            sys.exit(f"unsupported cell type {t} ({cname}); extend instrument.py")

    nf = len(flops)
    lines = ["// AUTO-GENERATED by fi/instrument.py -- fault-injectable netlist",
             "/* verilator lint_off UNUSEDSIGNAL */",
             "/* verilator lint_off UNDRIVEN */",
             "module fi_top ("] + [",\n".join(port_decl)] + [");",
             "    // Fault controls are internal variables written by the harness",
             "    // through Verilator's public interface (fi/harness.cpp).",
             f"    reg fi_seu [{nf}] /*verilator public_flat_rw*/;",
             f"    reg fi_sa_en [{nf}] /*verilator public_flat_rw*/;",
             "    reg fi_sa_val /*verilator public_flat_rw*/;",
             *([f"    reg fi_nsa_en [{len(nets)}] /*verilator public_flat_rw*/;"] if nets else []),
             "    // (no initialisers: an initial block would overwrite what the harness",
             "    //  sets before the first eval; --x-initial 0 zeroes them instead)"]

    all_bits = set()
    for _, _, conn in gates + flops:
        all_bits.update(b for b in conn.values() if isinstance(b, int))
    all_bits.update(b for b, _ in ports_in + ports_out if isinstance(b, int))
    lines += [f"    wire n{b};" for b in sorted(all_bits)]
    for b, sel in ports_in:
        lines.append(f"    assign n{b} = {sel};")
    net_sites = []
    slot = {g: i for i, g in enumerate(nets or [])}
    all_net_sites = [(g, region_of(c), unit_of(c), names.get(cn["Y"], (1, c, None))[1])
                     for g, (c, _, cn) in enumerate(gates)]
    for g, (cname, t, conn) in enumerate(gates):
        expr = GATES[t][0].format(**{k: ref(v) for k, v in conn.items()})
        if nets and g in slot:   # stuck-at saboteur on a sampled gate output
            lines.append(f"    assign n{conn['Y']} = fi_nsa_en[{slot[g]}] ? fi_sa_val : ({expr});")
            net_sites.append((g, region_of(cname), unit_of(cname),
                              names.get(conn["Y"], (1, cname, None))[1]))
        else:
            lines.append(f"    assign n{conn['Y']} = {expr};")

    # Saboteurs sit inside each flop's update, on the D side, so the
    # combinational logic stays untouched (Verilator can inline it; a mux on
    # every net made simulation ~90x slower):
    #   SEU      : stored value <= D ^ fi_seu[k]   (pulsed for one clock edge)
    #   stuck-at : stored value <= fi_sa_val       (from reset onwards)
    # One always block per reset domain rather than one per flop: one block
    # per flop made Verilator exceed 6 GB on the largest configuration. (A
    # single unpacked array for all flops also fits, but simulates ~1.8x
    # slower because Verilator then tracks the array as one variable.)
    sites, domains = [], {}
    for k, (cname, t, conn) in enumerate(flops):
        key = (FLOPS[t] is not None, ref(conn["R"]) if FLOPS[t] is not None else None)
        domains.setdefault(key, []).append(k)
        sites.append((k, region_of(cname), unit_of(cname), names.get(conn["Q"], (1, cname, None))[1]))
    lines += [f"    reg r{k} /*verilator public_flat_rd*/;" for k in range(nf)]
    for (has_rst, rnet), ks in domains.items():
        upd = [f"        r{k} <= fi_sa_en[{k}] ? fi_sa_val : ({ref(flops[k][2]['D'])} ^ fi_seu[{k}]);"
               for k in ks]
        if not has_rst:
            lines += ["    always @(posedge clk) begin"] + upd + ["    end"]
        else:
            rst = [f"        r{k} <= fi_sa_en[{k}] ? fi_sa_val : 1'b{FLOPS[flops[k][1]]};" for k in ks]
            lines += [f"    always @(posedge clk or negedge {rnet}) begin", f"      if (!{rnet}) begin"] + \
                     rst + ["      end else begin"] + upd + ["      end", "    end"]
    for k, (cname, t, conn) in enumerate(flops):
        lines.append(f"    assign n{conn['Q']} = r{k};")
    for b, sel in ports_out:
        lines.append(f"    assign {sel} = {ref(b)};")
    lines += ["endmodule", ""]
    (out / "fi_top.v").write_text("\n".join(lines))

    # C++ accessor used by the harness to compare full flop state with a golden
    # checkpoint (early classification of masked faults).
    inc = ["// AUTO-GENERATED by fi/instrument.py", f"#define FI_NFLOPS {nf}",
           "static inline void fi_read_state(const Vfi_top___024root* R, uint64_t* v) {",
           f"    for (int i = 0; i < {(nf + 63) // 64}; ++i) v[i] = 0;",
           ] + [f"    v[{k >> 6}] |= (uint64_t)(R->fi_top__DOT__r{k} & 1) << {k & 63};" for k in range(nf)] + [
           "}", ""]
    (out / "fi_state.inc").write_text("\n".join(inc))

    with open(out / "sites_net.csv", "w") as f:   # every gate output (sampling frame)
        f.write("index,region,unit,name\n")
        for k, reg, unit, nm in all_net_sites:
            f.write(f"{k},{reg},{unit},\"{nm}\"\n")
    with open(out / "sites.csv", "w") as f:
        f.write("index,region,unit,name\n")
        for k, reg, unit, nm in sites:
            f.write(f"{k},{reg},{unit},\"{nm}\"\n")

    area = {
        "cells": sum(counts.values()),
        "flops": sum(v for t, v in counts.items() if t in FLOPS),
        "gates": sum(v for t, v in counts.items() if t in GATES),
        "by_type": dict(sorted(counts.items())),
        "sm_flops": sum(1 for s in sites if s[1] == "sm"),
    }
    (out / "area.json").write_text(json.dumps(area, indent=2))
    print(f"flops={nf} gates={area['gates']} sm_flops={area['sm_flops']}")


if __name__ == "__main__":
    # instrument.py <netlist.json> <out_dir> [--nets <file with gate indices>]
    a = sys.argv[1:]
    nets = None
    if "--nets" in a:
        i = a.index("--nets")
        nets = [int(x) for x in Path(a[i + 1]).read_text().split()]
        a = a[:i] + a[i + 2:]
    main(*a, nets=nets)
