#!/usr/bin/env bash
# Run every formal proof. The RTL is first converted to Verilog-2005 with sv2v
# (Yosys' own SystemVerilog front end does not accept the packages).
#
#   secded  exhaustive: encoder/decoder correct for all data, all 1- and 2-bit
#           errors (SymbiYosys, ABC PDR)
#   parity  unbounded: pipeline parity never raises a false alarm in any
#           reachable state of the full core (Yosys SAT, temporal induction)
#   dcls    bounded:   lockstep comparator never fires on a fault-free pair,
#           for any instruction/data stream, for 10 cycles from reset: reset,
#           delay alignment and the first instructions through every stage of
#           both cores. Each extra cycle roughly triples solver time on this
#           13k-flop design; depth 11 did not finish in 15 min. The same
#           property is also checked in simulation by every golden run
#           (SymbiYosys, ABC BMC3)
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
R=..
sv2v -I$R/core/rtl/include $(sed "s|^|$R/|" $R/rtl/files.f) > rtl.v
rc=0
for p in secded dcls; do
  if timeout 3600 sby -f $p.sby >/dev/null 2>&1; then
    echo "PASS  $p   ($(grep -h 'DONE' $p/logfile.txt | tail -1 | sed 's/.*DONE/DONE/'))"
  else
    echo "FAIL  $p   (see formal/$p/logfile.txt)"; rc=1
  fi
done
if timeout 3000 yosys -q -l parity_sat.log parity_sat.ys >/dev/null 2>&1 &&
   grep -q "Induction step proven: SUCCESS" parity_sat.log; then
  echo "PASS  parity   (temporal induction: SUCCESS)"
else
  echo "FAIL  parity   (see formal/parity_sat.log)"; rc=1
fi
exit $rc
