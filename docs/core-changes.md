# Changes against the upstream core

`rtl/rvsafe_core.sv` is derived from `core/rtl/core/core_pipe.sv`
(riscv-rv32im-core v1.0.0, vendored unchanged in `core/`). All other upstream
RTL (`alu`, `imm_gen`, `control`, `mdu`, `bpu`, `riscv_pkg`) is used as is.

| # | Change | Why | How it is checked |
|---|---|---|---|
| 1 | Pipeline registers written as next-state logic (`*_d`) plus a plain flop | Upstream's ID/EX and EX/MEM blocks are not synthesisable (see below). Parity also needs the next-state value. | `tests/equiv_upstream.py` |
| 2 | Pipeline registers grouped into packed structs (`rvsafe_pkg`) | One parity bit per group, covering only architecturally relevant fields | same |
| 3 | Instruction/data memory moved out of the core to ports | The netlist under fault injection contains logic only; memories carry their own ECC in `rvsafe_top` | same |
| 4 | Sub-word store merge moved from `dmem.sv` to `rvsafe_top` | The memory always receives a full (encodable) word | same |
| 5 | `regfile` replaced by `sm_regfile` | Optional SEC-DED; with `ECC=0` identical to upstream | same |
| 6 | Reset added to `ifid.pred_npc`, `ifid.pidx`, `idex.pidx` (upstream: not reset) | Deterministic state for the gate-level model; these fields are only read when the matching `valid` bit is set, so behaviour is unchanged | same |
| 7 | Debug-only trace copies (`*_instr`, `exmem_pc`, `memwb_pc`, `memwb_mem_*`) kept outside the parity groups; perf-counter output ports removed | They never affect architectural state; synthesis removes them when the trace ports are left open | same |
| 8 | New ports `obs_rf_*` (register-file write port) and alarm outputs | Observation points for the classifier; alarms for the mechanisms | - |

## The upstream synthesis bug

Upstream writes two pipeline registers as

```systemverilog
always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n || redirect || load_use_stall) begin
        ... bubble ...
```

Simulators accept this and behave as intended. A synthesis tool must map the
first branch to the flop's asynchronous reset, but the condition also contains
synchronous signals. Yosys rejects it ("Multiple edge sensitive events found
for this signal"). Some commercial tools infer an asynchronous clear driven by
combinational logic instead, which is a glitch hazard. The upstream core had
only been simulated, so this never surfaced.

`docs/upstream/0001-core_pipe-make-ID-EX-and-EX-MEM-registers-synthesisable.patch`
is a minimal fix for the upstream repository. It separates the asynchronous
reset from the synchronous bubble. It was checked against the upstream test
flow: all ISA tests pass, and every benchmark reports cycle-identical numbers
in all three branch-predictor modes.

## Equivalence evidence

`tests/equiv_upstream.py` runs every upstream ISA test and benchmark (18
programs) on the unmodified upstream pipeline and on `rvsafe_top` in each of
the five safety configurations. It compares the complete architectural write
streams: every register-file write, every memory word written, and the exit
value. All configurations match upstream exactly, and none raises an alarm in
a fault-free run.
