#!/usr/bin/env python3
"""Synthesise one safety configuration and build its fault-injection harness.

    scripts/build_netlist.py <config> [...] [--no-synth]

build_nets() (used by fi/campaign.py for the nsa model) builds a variant with
stuck-at saboteurs on a sampled subset of gate outputs.

Flow:  sv2v (SystemVerilog -> Verilog)  ->  Yosys synth (generic gates,
       hierarchy kept through technology mapping, flattened afterwards)
       ->  fi/instrument.py (saboteurs)  ->  Verilator + fi/harness.cpp

Outputs in build/fi_<config>/: harness, sites.csv, area.json, netlist.json.

Verilator runs with -fno-dfg: its DFG optimiser needed more than 6 GB on the
largest (full) netlist; without it peak memory is ~0.5 GB and simulation is
in fact slightly faster on these flat gate netlists.
"""
import subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fi"))
from configs import synth_params, top, EXTRA_FILES   # noqa: E402

SYNTH = """\
read_verilog {rtl}
chparam {chparams} {top}
hierarchy -check -top {top}
synth -top {top}
dfflegalize -cell $_DFF_P_ 01 -cell $_DFF_PN0_ 01 -cell $_DFF_PN1_ 01
opt_clean
flatten
opt_clean
stat
write_json {json}
"""


def build_nets(cfg, gate_indices, tag):
    """Model with stuck-at saboteurs on the given gate outputs only."""
    out = ROOT / "build" / f"fi_{cfg}"
    net = out / f"net_{tag}"
    if (net / "obj" / "harness").exists():
        return net / "obj" / "harness"
    net.mkdir(parents=True, exist_ok=True)
    (net / "nets.txt").write_text("\n".join(map(str, gate_indices)) + "\n")
    subprocess.run([sys.executable, str(ROOT / "fi/instrument.py"), str(out / "netlist.json"),
                    str(net), "--nets", str(net / "nets.txt")], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "0", "-O3", "-fno-dfg", "-Wno-fatal",
                    "-Wno-lint", "--x-assign", "0", "--x-initial", "0", "--top-module", "fi_top",
                    "--Mdir", str(net / "obj"), "-o", "harness", "-MAKEFLAGS", "OPT_FAST=-O2",
                    "-CFLAGS", f"-O2 -DFI_NETLIST -DFI_NETS -I{ROOT}/fi -I{net}",
                    str(net / "fi_top.v"), str(ROOT / "fi/harness.cpp")],
                   check=True, stdout=subprocess.DEVNULL)
    return net / "obj" / "harness"


def build(cfg):
    out = ROOT / "build" / f"fi_{cfg}"
    out.mkdir(parents=True, exist_ok=True)
    files = [str(ROOT / f) for f in (ROOT / "rtl/files.f").read_text().split()]
    files += [str(ROOT / f) for f in EXTRA_FILES.get(top(cfg), [])]   # appended: v1.0 unchanged
    rtl = out / "rtl.v"
    with open(rtl, "w") as f:
        subprocess.run(["sv2v", f"-I{ROOT}/core/rtl/include", *files], stdout=f, check=True)
    chp = " ".join(f"-set {k} {v}" for k, v in synth_params(cfg).items())
    (out / "synth.ys").write_text(SYNTH.format(rtl=rtl, chparams=chp, top=top(cfg),
                                               json=out / "netlist.json"))
    if "--no-synth" not in sys.argv or not (out / "netlist.json").exists():
        subprocess.run(["yosys", "-q", "-l", str(out / "synth.log"), "-s", str(out / "synth.ys")],
                       check=True, stdout=subprocess.DEVNULL)
    subprocess.run([sys.executable, str(ROOT / "fi/instrument.py"), str(out / "netlist.json"),
                    str(out)], check=True)
    cmd = ["verilator", "--cc", "--exe", "--build", "-j", "0", "-O3", "-fno-dfg", "-Wno-fatal", "-Wno-lint",
           "-Wno-UNOPTFLAT", "--x-assign", "0", "--x-initial", "0",
           "--top-module", "fi_top", "--Mdir", str(out / "obj"), "-o", "harness",
           "-MAKEFLAGS", "OPT_FAST=-O2", "-CFLAGS", f"-O2 -DFI_NETLIST -I{ROOT}/fi -I{out}", str(out / "fi_top.v"),
           str(ROOT / "fi/harness.cpp")]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    return out / "obj" / "harness"


if __name__ == "__main__":
    for c in [a for a in sys.argv[1:] if not a.startswith("--")]:
        print(build(c))
