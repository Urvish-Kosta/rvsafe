# Changelog

All notable changes. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.1.0]

### Added
- `dcls_e2e` configuration (`rtl/rvsafe_top_e2e.sv`): lockstep with the
  memory interface inside the sphere. Each lane decodes the raw codewords,
  merges and encodes its own store word, and the comparator checks the
  encoded word written to memory. Closes the gap found by the v1.0 boundary
  campaign: the exhaustive boundary stuck-at campaign finds no residual fault.
- Double-fault campaign (`fi/latent_campaign.py`) and harness support for
  two simultaneous faults (`<fault> + <fault>`). The LFM is now reported as a
  range: conservative single-fault value and a double-fault upper bound.
  Single-fault result files keep their exact v1.0 format.
- Per-configuration top module (`fi/configs.py: TOPS`). v1.0 netlists
  verified bit-identical after the change, so committed results stay
  reproducible.

## [1.0.0]

### Added
- Hardened RV32IM core (`rtl/rvsafe_core.sv`, `rtl/rvsafe_top.sv`) derived from
  riscv-rv32im-core v1.0.0, with parameter-selected safety mechanisms:
  SEC-DED ECC on register file and memories, pipeline-register parity and
  2-cycle delayed dual-core lockstep. Five configurations (`fi/configs.py`).
- Gate-level fault injection: Yosys synthesis, saboteur instrumentation of the
  netlist (`fi/instrument.py`), Verilator harness with golden-run comparison
  and checkpoint-based early classification (`fi/harness.cpp`).
- Fault models: SEU and stuck-at in every flip-flop, stuck-at on sampled gate
  outputs, single-bit upsets in used memory words.
- Classifier and ISO 26262-5 style metrics (SPFM, LFM, DC) with Wilson
  intervals; generated report (`docs/results.md`) and figures.
- Formal proofs: exhaustive SEC-DED, unbounded pipeline-parity no-false-alarm,
  bounded lockstep no-false-mismatch.
- Equivalence check of every configuration against the unmodified upstream core.
- Exhaustive stuck-at campaign on the logic outside the lockstep sphere
  (`fi/boundary_campaign.py`): finds residual faults on the corrected
  instruction/load-data buses and the store-data path that random sampling
  almost never hits.
- Known-answer self-checks of the fault-injection harness (K1-K7).

### Changed
- DC is reported as alarm coverage, (detected + detected-safe) / (detected +
  detected-safe + residual). The first definition counted only alarms raised
  after corruption and scored a correcting mechanism (ECC) at 0 %.

### Fixed
- **Upstream core not synthesisable.** `core_pipe.sv` wrote ID/EX and EX/MEM
  with `if (!rst_n || redirect || ...)` under an asynchronous sensitivity list.
  Rewritten in `rvsafe_core.sv`; a minimal patch for the upstream repository
  is in `docs/upstream/` (all upstream tests pass, benchmarks cycle-identical).
- **Early-stop for masked faults never fired for SEUs** (harness compared only
  the first character of the fault kind). Verdicts were unaffected, but
  self-check K7 passed vacuously; K7 now requires that early stops occur.
- **Fault controls reset by Verilator initialisers.** The `= '0` initialisers
  ran after the harness had set the stuck-at enables, so the first stuck-at
  pilot reported 200/200 faults as masked. Initialisers removed; caught by the
  implausible pilot result before any campaign was run.
- **Verilator out of memory (> 6 GB) on the largest netlist.** One always block
  per flip-flop and the DFG optimiser; fixed with one block per reset domain
  and `-fno-dfg` (peak ~0.5 GB, and faster).
