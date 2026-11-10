# Safety concept

This page explains what each safety mechanism protects, what it cannot
protect, and why it is built the way it is. It follows the vocabulary of
ISO 26262-5 (hardware level) and ISO 26262-11 (semiconductors). It is **not**
an ISO 26262 work product. There is no item definition, no hazard analysis,
no safety goal and no FMEDA with real failure rates. What it does is apply the
standard's hardware-metric methodology to an open RTL design and measure the
results honestly.

## Assumed safety goal

The core must not silently produce a wrong architectural result. Every
register-file write, every memory write and the program's exit status must
either match fault-free execution, or a safety mechanism must raise an alarm.
A system integrator would connect the alarm to a reset or a safe-state
controller. That reaction path is outside the scope of this project.

## Fault models

| Model | Where | Physical cause it stands for |
|---|---|---|
| SEU | any flip-flop of the synthesised netlist, one clock edge | particle strike (soft error) in a sequential element |
| Stuck-at, flip-flop | any flip-flop, from reset | permanent defect or wear-out in a storage element |
| Stuck-at, gate output | any gate output net, from reset | permanent defect in combinational logic |
| Memory bit flip | any bit of a memory word the program uses | soft error in SRAM |

All faults are single faults. Multi-bit upsets and common-cause faults are not
injected (see *Limitations*).

## Mechanisms

### SEC-DED ECC on register file and memories (`sm_secded`, `sm_regfile`)

* (39,32) Hsiao code: 7 check bits per 32-bit word. Every data column of the
  parity-check matrix has odd weight 3 and every check column has weight 1.
  Any single error therefore gives an odd-weight syndrome, which the decoder
  can locate and correct. Any double error gives an even-weight syndrome,
  which is flagged as uncorrectable.
* The matrix is generated once (`scripts/gen_hsiao.py`) and shared by the RTL
  and the C++ memory model.
* Proven exhaustively with formal verification (`formal/secded.sby`): correct
  for every data word, with no error, any single-bit error (all 39 positions)
  and any double-bit error (all pairs).
* **Limitation:** there is no scrubbing. A corrected word stays wrong in
  storage until it is rewritten, so a second upset in the same word becomes
  uncorrectable.
* **Limitation:** faults in the decoder's output path, after correction, are
  not covered by ECC. That is why ECC alone does not reach high SPFM on logic.

### Even parity on pipeline registers (`sm_parity`)

* One parity bit per pipeline group: PC, IF/ID, ID/EX, EX/MEM, MEM/WB. The
  parity flop stores `^d` at every clock edge, and the checker compares it
  with `^q` every cycle.
* Proven never to raise a false alarm in any reachable state of the full core
  (unbounded temporal induction, `formal/parity_sat.ys`).
* Detects any odd number of flipped bits in a group. Detection only: the
  alarm says "this state is wrong", and recovery is the system's job.
* **Not covered:** the branch predictor, the multiplier/divider internals, the
  CSR and performance counters, and all combinational logic. Parity protects
  storage, not computation.

### Dual-core lockstep, DCLS (`sm_dcls`, `rvsafe_top`)

* A second core (`u_sm_shadow`) receives exactly the same inputs as the main
  core, delayed by 2 cycles. The main core's outputs (fetch address, data
  memory address, data, strobes, register-file write port) are delayed by 2
  cycles and compared with the shadow's outputs every cycle.
* Covers every fault in either core, whether combinational or sequential,
  transient or permanent, as soon as it changes an output.
* **Why the 2-cycle delay:** a single fault hits one core regardless of the
  delay. The delay protects against *common-cause* faults, such as a clock
  glitch or supply droop that hits both cores at once. With time diversity
  the two copies are in different states when the disturbance hits, so they
  are unlikely to fail identically. That is the standard argument for
  delayed lockstep in automotive microcontrollers.
* **Cost of the delay:** a fault in the main core may write a corrupt value to
  memory up to 2 cycles before the comparator fires. `results/latency.csv`
  measures this latency.
* **Not covered:** the memory arrays and the logic between the cores and
  memory (ECC encode/decode, store merge) sit outside the lockstep sphere.
  Memory ECC covers the arrays. The logic in between exists once and feeds
  both cores the same value, so a fault there is invisible to the comparator.
  `fi/boundary_campaign.py` injects stuck-at faults exhaustively on this logic
  and finds residual faults on the corrected instruction and load-data buses
  and on the store-data path (see `docs/results.md`). v1.1 closes this gap
  (next section).

### v1.1: lockstep with the memory interface inside the sphere (`rvsafe_top_e2e`)

* Each lane has its own SEC-DED decoders, store merge and encoder. The shadow
  lane receives the raw 39-bit codewords, delayed by 2 cycles, and decodes
  them itself.
* The comparator checks the main lane's encoded store word (exactly what is
  written to memory) against the shadow's, plus addresses, strobes and the
  register-file write port.
* A fault in either lane's decode, merge or encode logic now makes the lanes
  disagree, so the comparator fires. Rerun on the new top, the exhaustive
  boundary campaign finds no residual fault.
* **Cost:** a second set of decoders and one encoder (see the area table).
* **Still single-instance:** the memory arrays (ECC-protected), the top-level
  ports and the 6-bit alarm OR. A stuck-at-0 on the alarm output hides every
  detection. That is a latent fault, the reason real designs drive the alarm
  as a two-rail (complementary) signal into the safety controller.
* Bounded proof (`formal/dcls.sby`): from reset, for any instruction and data
  stream, a fault-free pair never mismatches for 10 cycles (reset, delay
  alignment and the first instructions through every stage). Deeper bounds were
  intractable; every fault-free simulation run checks the same property.

## How the metrics are computed

| Class | Architectural state corrupted? | Alarm? |
|---|---|---|
| safe | no | no |
| detected-safe | no | yes |
| detected | yes | yes |
| residual | yes | no |
| latent | no (and the site is inside a safety mechanism) | no |

* SPFM = 1 - residual / N
* LFM = 1 - latent / (N - residual)
* DC (alarm coverage) = (detected + detected-safe) / (detected + detected-safe + residual).
  ECC corrects an error before it becomes visible, so its catches appear as
  detected-safe. Some detected-safe faults would have been masked anyway, so
  this is an upper estimate. SPFM is the primary metric.

All sites are weighted uniformly: one flip-flop, one gate or one memory bit
each counts once. ISO 26262 weights by failure rate (FIT). Without technology
data, uniform weighting is the stated assumption. The ASIL thresholds appear
only as reference lines.

**LFM is a range.** The single-fault LFM counts every undetected fault in
safety-mechanism hardware as latent, even if a second fault would still be
caught (lower bound). `fi/latent_campaign.py` checks this directly: each such
flip-flop stuck-at fault is injected together with mission-logic SEUs that the
single-fault campaign saw detected. A fault counts as confirmed latent only if
a partner then escapes. Only a sample of partners is tried, so this gives an
upper bound. Both are in `docs/results.md`. Not covered by the double-fault
campaign: gate-level faults in mechanism logic, for example the alarm OR.

## Limitations

* Simulation of a synthesised generic-gate netlist. No timing, no layout, no
  technology library, no FIT rates.
* Single faults only. No multi-bit upsets, no common-cause faults.
* Transients in combinational logic (SETs) are not injected.
* Gate-output stuck-at faults are sampled more lightly than flip-flop faults.
  Instrumenting every net slows simulation by about 50x, so only the sampled
  nets are instrumented.
* The fault-reaction path (reset controller, safe state) is outside the scope.
* Results depend on the workload. They are reported per workload as well as
  pooled, and the workloads are the upstream test programs, not automotive
  software.
