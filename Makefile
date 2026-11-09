# rvsafe -- top-level entry points. See README.md.
.PHONY: all workloads equiv netlists selfcheck formal campaign report test clean

all: workloads equiv

workloads:            ## build the upstream test programs and benchmarks
	./scripts/build_workloads.sh

equiv: workloads      ## every config == upstream core, no false alarms
	python3 tests/equiv_upstream.py

netlists:             ## synthesise + instrument all five configurations
	python3 scripts/build_netlist.py base ecc ecc_par dcls full

selfcheck:            ## known-answer checks of the fault-injection harness
	python3 tests/fi_selfcheck.py

formal:               ## SEC-DED, parity and lockstep proofs
	./formal/run_formal.sh

campaign:             ## the full campaign behind docs/results.md (hours)
	./scripts/run_campaigns.sh

report:               ## recompute metrics, tables and figures from results/raw
	python3 analysis/metrics.py && python3 analysis/report.py

test:                 ## fast checks (CI)
	python3 tests/test_metrics.py
	python3 tests/equiv_upstream.py base ecc_par dcls

clean:
	rm -rf build workloads/build formal/rtl.v formal/secded formal/dcls formal/*.log
