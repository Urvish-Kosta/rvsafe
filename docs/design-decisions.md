# Design decisions, and how to defend them

Each decision below gives what was chosen, why, the alternative that was
rejected, and the question an interviewer is likely to ask about it.

---

## 1. Inject faults into the synthesised netlist, not the RTL

**Chosen:** Yosys synthesises the design to generic gates, and saboteurs are
inserted into that netlist.

**Why:** RTL signals are not hardware. One RTL `logic [31:0]` may become 32
flops, fewer (constant bits optimised away) or none (pure wiring), and the
fault population must be the real storage elements. In the baseline netlist
Yosys kept 100 of the 105 IF/ID bits, because `pc[1:0]` is constant. RTL-level
injection would have counted 5 fault sites that do not exist. The netlist also
gives area numbers that are consistent with the fault population.

**Rejected:** RTL injection through Verilator's public signal access. Simpler,
but the site population is wrong, and comb-logic faults cannot be modelled.

**Likely question:** *"Your netlist is generic gates, not a real library. Do
your numbers hold for silicon?"* The structure (which flops exist, which logic
cones feed them) is technology-independent. Absolute FIT rates are not, which
is why the metrics use uniform weighting and say so. A real flow would weight
each site by its cell's FIT from the foundry.

---

## 2. Saboteurs on the flop D side, nets only where sampled

**Chosen:** SEU and stuck-at controls sit inside each flop's update. Gate-
output stuck-at multiplexers are added only for the nets sampled for that
campaign.

**Why:** a multiplexer on every one of ~30k gate outputs made Verilator about
50x slower. It can no longer collapse the gate network into expressions.
Sampling first and instrumenting only the sample keeps full speed and still
gives an unbiased estimate, because the sampling frame (`sites_net.csv`)
contains every net.

**Likely question:** *"Why not a commercial fault simulator?"* Commercial
tools (Cadence Xcelium Safety, Synopsys VC Z01X) do concurrent fault
simulation and are far faster. This project is deliberately open-source and
reproducible by anyone. The methodology is the same; the throughput is not.

---

## 3. Compare architectural writes, not cycles

**Chosen:** a fault is "dangerous" if any register-file write, memory write
or the exit value differs from the golden run, in program order, or if the
run hangs.

**Why:** the safety goal is about results, not timing. A branch-predictor
upset delays execution but writes the same values. Classifying it as
dangerous would be wrong. Self-check K2 confirms that no BPU upset ever
corrupts architectural state.

**Likely question:** *"What if timing matters in a real-time system?"* Then
the safety goal includes a deadline. You would add a watchdog as a mechanism
and treat a timeout as a failure. The harness already classifies hangs as
divergence.

---

## 4. Uniform weighting, ASIL values only as reference lines

**Why:** ISO 26262 weights every element by its failure rate in FIT. Without a
technology library there is no honest FIT number. Uniform weighting (one site,
one vote) is a stated assumption, not a hidden one. Calling the design "ASIL
D" would be wrong on two counts: no FIT data, and no safety case.

**Likely question:** *"So what does your SPFM mean?"* It is the fraction of
single faults that do not silently corrupt architectural state, measured on
this netlist with these workloads. It is a valid comparison *between*
configurations, which is the purpose of the study.

---

## 5. Hsiao code instead of extended Hamming

**Why:** both are SEC-DED with 7 check bits for 32 data bits. Hsiao chooses
only odd-weight columns, so the double-error flag is just "even-weight
syndrome", and balances the row weights (13-14 here) for shorter, equal-depth
XOR trees. It is the industry default for SRAM ECC.

**Likely question:** *"Why no scrubbing?"* Scrubbing (writing the corrected
word back) prevents single errors from accumulating into double errors. It
needs a free write port cycle or a background engine. Left out for scope, and
documented as a limitation.

---

## 6. Parity on pipeline registers, per group

**Why:** one bit per stage is the cheapest detection there is: 5 flops plus
XOR trees. It detects every single upset in pipeline state. It cannot correct,
and it does not cover the branch predictor, the MDU or counters.

**Proof:** a parity scheme that raises false alarms is worse than none.
`formal/parity_sat.ys` proves by unbounded induction that `alarm_par` is never
set in any reachable state of the full core.

**Likely question:** *"Why not ECC on pipeline registers too?"* Correction
needs the decoder inside the critical path of every stage. Parity plus
re-execution or reset is the usual trade-off.

---

## 7. Dual-core lockstep with a 2-cycle delay

**Why lockstep:** it is the only mechanism here that covers combinational
logic and everything inside the core at once. That is why safety MCUs use it
for their CPU cores.

**Why the delay:** a single fault hits one core whatever the delay. The delay
targets common-cause faults (clock glitch, supply droop) that hit both cores
at once. Time diversity puts the two copies in different states, so they are
unlikely to fail identically.

**Cost:** roughly double the logic (exact overhead in `docs/results.md`), and up to 2 cycles before detection, during
which a corrupt store can reach memory. That is why lockstep is paired with
memory ECC and a reaction path that does not trust memory written just before
the alarm.

**Likely question:** *"What does lockstep NOT cover?"* Anything outside the
sphere of replication: here the memory arrays (covered by ECC), and the
ECC encode/decode and store-merge logic between the cores and memory. That
logic exists once and gives both cores the same (possibly wrong) value. The
exhaustive boundary campaign (`fi/boundary_campaign.py`) puts numbers on the
gap: residual faults on the corrected instruction bus, the corrected
load-data bus and the store-data path. Uniform sampling almost never hits
these few gates, which is why the targeted campaign exists. v1.1 fixes it
(section 12).

---

## 8. LFM as a range: conservative, then a double-fault check

**Chosen:** the single-fault LFM counts every undetected fault in
safety-mechanism hardware as latent. `fi/latent_campaign.py` then tests each
of those flip-flop stuck-at faults (A) together with K = 8 mission-logic SEUs
(B) that are known to be detected. A is confirmed latent only if some B
escapes.

**Why both:** the conservative value is easy to defend but misleading for
lockstep, because half of the flops are the shadow core and most of their
faults are simply masked. The double-fault run shows whether those faults
actually weaken detection. With finitely many partners it is an upper bound,
so the honest statement is a range.

**Likely question:** *"Why did the double-fault campaign find almost nothing
latent?"* A masked stuck-at in the shadow core leaves its outputs unchanged.
It does not stop the comparator from seeing a main-core divergence. Truly
latent faults sit in the detection path itself: the comparator output and the
alarm OR, which are gates, not flops. That is why real designs send the alarm
as a two-rail signal and self-test the comparator at start-up.

---

## 9. Statistical fault injection with Wilson intervals

**Why:** exhaustive injection (every flop × every cycle) is about 10^8 runs
per workload. Sampling with a known confidence interval is the accepted
method (Leveugle et al., DATE 2009). Wilson intervals behave correctly near
0 % and 100 %, where the normal approximation fails, and that is exactly
where SPFM lives.

---

## 10. How the harness itself was verified

A fault-injection harness that mislabels faults produces precise-looking
garbage. The checks with known answers (K1-K7, `tests/fi_selfcheck.py`) are
the most important tests in the repository. Two real bugs were caught this
way during development (both in `CHANGELOG.md`):

* A stuck-at pilot returned 200/200 faults masked. The rate was implausible;
  the cause was a Verilator initialiser resetting the fault controls.
* K7 (checkpoint soundness) passed with zero early stops. A condition typo
  had disabled early stopping for SEUs. K7 now fails if no early stop occurs.

**Likely question:** *"How do you know your classifier is right?"* Start with
this section.

---

## 11. Upstream bug found on the way

The upstream core had only been simulated. Synthesis exposed that two
pipeline registers mixed an asynchronous reset with synchronous flush
conditions in one `if`. See `docs/core-changes.md`; the upstream fix is a
patch with cycle-identical benchmarks. It is a good interview story:
simulation-only verification has blind spots, and here synthesis was a free
extra check.

---

## 12. Closing the boundary gap (v1.1, `rtl/rvsafe_top_e2e.sv`)

**Chosen:** move the memory interface into the lockstep sphere. Each lane
decodes the raw codewords itself, merges and encodes its own store word, and
the comparator checks the *encoded* word that goes to memory.

**Why not just triplicate the decoders and vote?** Voting corrects, but it
adds a voter (a new single point) and more area. Lockstep only needs to
*detect*, so a second copy plus the existing comparator is enough.

**Why a separate top module instead of a parameter?** Adding a branch to
`rvsafe_top` would renumber the synthesised netlist of the five v1.0
configurations, so their committed results could no longer be reproduced bit
for bit. The new top reuses every submodule. The v1.0 `dcls` netlist was
rebuilt after the change and compared: identical.

**Result:** the exhaustive boundary campaign goes from a significant number
of residual faults (v1.0) to none (v1.1). Exact counts are in
`docs/results.md`. The faults that used to slip through are now detected.

**Likely question:** *"What is still a single point of failure?"* The memory
arrays (covered by ECC), the ports, and the alarm OR. Real designs send the
alarm as a two-rail (complementary) pair into an independent safety
controller, so a stuck alarm line is itself detectable.
