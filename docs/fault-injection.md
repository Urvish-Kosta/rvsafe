# Fault-injection methodology

## Flow

```
rtl/*.sv ──sv2v──► Verilog ──Yosys synth──► generic-gate netlist (JSON)
                                                │
                              fi/instrument.py  │  saboteurs added after synthesis
                                                ▼
                                fi_top.v ──Verilator──► harness (C++)
                                                          │
       workloads/build/*.hex ─────────────────────────────┤ golden run, then one
                                                          │ simulation per fault
                                                          ▼
                     results/raw/<cfg>/<workload>_<model>.csv  (one row per fault)
                                                          │
                  analysis/metrics.py ──► summary.csv ──► analysis/report.py
                                                          ──► docs/results.md, figures
```

Faults go into the **synthesised netlist**, not the RTL. The netlist is what
silicon would be, its flip-flops are the real storage elements, and the area
numbers come from the same netlist.

## Saboteurs

`fi/instrument.py` reads the Yosys JSON netlist (gates `$_AND_ … $_MUX_` and
flops `$_DFF_P_ / $_DFF_PN0_ / $_DFF_PN1_` after `dfflegalize`) and emits
Verilog with:

* `fi_seu[k]`: XORed into flip-flop *k*'s D input. The harness raises it for
  exactly one clock edge, which flips the stored value (an SEU).
* `fi_sa_en[k]`, `fi_sa_val`: forces flip-flop *k*'s stored value, including
  during reset (a permanent stuck-at of the register bit).
* `fi_nsa_en[slot]`: forces one gate output net (a stuck-at in combinational
  logic). Only sampled nets get this saboteur; see below.

The controls are internal variables written through Verilator's public
interface, not ports. If they were ports, every `eval()` would re-evaluate all
logic.

Every site is tagged with its **region** (`sm` if its instance path contains
a component starting with `u_sm`, the naming rule for all safety-mechanism
instances; otherwise `mission`) and its **unit** (branch predictor, register
file, MDU, pipeline, shadow core, …).

### Why gate-output stuck-at faults are sampled before instrumentation

A multiplexer on every gate output (~30 000 nets) stops Verilator from
collapsing the gate network into expressions. Simulation then ran about 50x
slower. The campaign therefore samples *n* nets first (seeded RNG) and builds
a model with saboteurs on only those nets. The sampling frame is
`sites_net.csv`, which lists every gate output, so the estimate stays
unbiased.

## What is observed

The harness records the **architectural event stream**: every register-file
write `(rd, data)`, every data-memory word write `(index, data)`, and the exit
value written to `tohost`. All are recorded in program order. A faulty run
diverges at the first event that differs from the golden run, or when it fails
to terminate within 2× the golden cycle count plus 1000 cycles (hang).
Timing is deliberately not compared. A branch-predictor upset that only delays
execution is masked, which is the correct classification.

The alarm vector is sampled every cycle. Any set bit marks the fault as
detected (or detected-safe). After a divergence the run continues for 1000
cycles (`--window`), so that a late alarm still counts. After the exit store
the run continues for 16 cycles, so that a delayed lockstep comparison still
fires.

## Early classification of masked faults

During the golden run the harness stores a checkpoint every 256 cycles: the
full flip-flop state of the netlist, the data memory and the event count. A
transient fault (SEU or memory flip) whose run matches a checkpoint exactly is
identical to the golden run from then on, so it is classified as masked and
the simulation stops. Stuck-at faults are never stopped early, because the
fault persists.

Self-check K7 (`tests/fi_selfcheck.py`) runs the same faults with and without
checkpoints and requires identical verdicts.

## Sampling and statistics

Statistical fault injection (Leveugle et al., DATE 2009): sites and injection
cycles are drawn uniformly at random with a seed derived from
`(seed, config, workload, model)`, so any subset can be re-run exactly. Memory
faults are drawn only from words the golden run actually fetched or accessed.
Unused words would mask every upset and inflate the result. Every proportion
is reported with a 95 % Wilson score interval.

## Known-answer self-checks (`tests/fi_selfcheck.py`)

| Check | Known answer |
|---|---|
| K1 | Gate-level netlist reproduces the RTL golden event stream, every workload, every config |
| K2 | No SEU in the branch predictor corrupts architectural state |
| K3 | `pc_if[2]` stuck at 0 or 1 corrupts execution and raises no alarm in the baseline |
| K4 | With register-file ECC, no single storage upset corrupts state |
| K5 | With memory ECC, no single memory upset corrupts state |
| K6 | With lockstep, no SEU in the main core is residual |
| K7 | Checkpoint early-stop gives exactly the verdicts of full simulation |
| K8 | A fault paired with a partner that can never fire gets its single-fault verdict (double-fault path) |

## Targeted campaigns

Two campaigns are deliberately not uniform samples. They are reported
separately in `docs/results.md` and never pooled into the SPFM.

* `fi/boundary_campaign.py`: stuck-at-0 and stuck-at-1 on **every** gate
  output outside the cores (memory ECC, store merge, alarm logic) of the
  lockstep configurations. Uniform sampling almost never hits these gates.
* `fi/latent_campaign.py`: double faults. Each mechanism-flip-flop stuck-at
  that the single-fault campaign classified as latent (A) is injected
  together with K mission-logic SEUs that were detected on their own (B).
  The harness accepts `<fault> + <fault>` per line. Single-fault result files
  keep their v1.0 format, so committed results stay reproducible.
