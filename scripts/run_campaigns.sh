#!/usr/bin/env bash
# Full campaign behind every published number (several hours on 2 cores).
# Re-running it with the same seed reproduces results/raw/ exactly.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
WL=bench_mixed,bench_sieve,bench_crc32
for cfg in base ecc ecc_par dcls full dcls_e2e; do
  python3 fi/campaign.py --configs $cfg --workloads $WL --models seu -n 1000 --seed 1 --no-synth
  python3 fi/campaign.py --configs $cfg --workloads $WL --models mem -n 600  --seed 1 --no-synth
  python3 fi/campaign.py --configs $cfg --workloads $WL --models sa  -n 400  --seed 1 --no-synth
  python3 fi/campaign.py --configs $cfg --workloads $WL --models nsa -n 300  --seed 1 --no-synth
done
python3 fi/boundary_campaign.py --configs dcls,full,dcls_e2e --workload bench_mixed
python3 fi/latent_campaign.py --configs dcls,full,dcls_e2e --workload bench_mixed
python3 analysis/metrics.py
python3 analysis/report.py
