#!/usr/bin/env python3
"""Build the RTL-level harness (golden runs, memory faults) for one config."""
import subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fi"))
from configs import synth_params, top, EXTRA_FILES

def build(cfg):
    out = ROOT / "build" / f"rtl_{cfg}"
    out.mkdir(parents=True, exist_ok=True)
    files = (ROOT / "rtl/files.f").read_text().split() + EXTRA_FILES.get(top(cfg), [])
    g = [f"-G{k}=1'b{v}" for k, v in synth_params(cfg).items()]
    cmd = ["verilator", "--cc", "--exe", "--build", "-j", "0", "-O3", "-Wall",
           "-Wno-fatal", "--top-module", top(cfg), "--prefix", "Vrvsafe_top", "-Icore/rtl/include", "-Ifi",
           "rtl/lint.vlt", *g, "--Mdir", str(out), "-o", "harness",
           "-CFLAGS", f"-O2 -I{ROOT}/fi", *files, str(ROOT / "fi/harness.cpp")]
    subprocess.run(cmd, cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    return out / "harness"

if __name__ == "__main__":
    for c in sys.argv[1:]:
        print(build(c))
