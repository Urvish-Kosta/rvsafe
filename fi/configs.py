"""Safety configurations evaluated by the campaigns (single source of truth)."""
CONFIGS = {
    #  name        RF_ECC PIPE_PAR MEM_ECC DCLS   description
    "base":      (0, 0, 0, 0, "unhardened baseline"),
    "ecc":       (1, 0, 1, 0, "SEC-DED on register file and memories"),
    "ecc_par":   (1, 1, 1, 0, "ECC + parity on pipeline registers"),
    "dcls":      (0, 0, 1, 1, "dual-core lockstep + memory ECC"),
    "full":      (1, 1, 1, 1, "all mechanisms"),
}

def params(name):
    rf, par, mem, dcls, _ = CONFIGS[name]
    return {"RF_ECC": rf, "PIPE_PAR": par, "MEM_ECC": mem, "DCLS": dcls}
