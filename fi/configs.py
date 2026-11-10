"""Safety configurations evaluated by the campaigns (single source of truth)."""
CONFIGS = {
    #  name        RF_ECC PIPE_PAR MEM_ECC DCLS   description
    "base":      (0, 0, 0, 0, "unhardened baseline"),
    "ecc":       (1, 0, 1, 0, "SEC-DED on register file and memories"),
    "ecc_par":   (1, 1, 1, 0, "ECC + parity on pipeline registers"),
    "dcls":      (0, 0, 1, 1, "dual-core lockstep + memory ECC"),
    "full":      (1, 1, 1, 1, "all mechanisms"),
    # v1.1: closes the gap found by the boundary campaign (rtl/rvsafe_top_e2e.sv)
    "dcls_e2e":  (0, 0, 1, 1, "lockstep, memory ECC decode/encode duplicated per lane"),
}

# Top module per configuration (default rvsafe_top). The v1.1 top is a separate
# module so the v1.0 netlists, and the committed results, stay bit-identical.
TOPS = {"dcls_e2e": "rvsafe_top_e2e"}
EXTRA_FILES = {"rvsafe_top_e2e": ["rtl/rvsafe_top_e2e.sv"]}


def top(name):
    return TOPS.get(name, "rvsafe_top")


def synth_params(name):
    """Parameters that exist on this configuration's top module."""
    p = params(name)
    if top(name) == "rvsafe_top_e2e":   # MEM_ECC and DCLS are built in
        return {"RF_ECC": p["RF_ECC"], "PIPE_PAR": p["PIPE_PAR"]}
    return p

def params(name):
    rf, par, mem, dcls, _ = CONFIGS[name]
    return {"RF_ECC": rf, "PIPE_PAR": par, "MEM_ECC": mem, "DCLS": dcls}
