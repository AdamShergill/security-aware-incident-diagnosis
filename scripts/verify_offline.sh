#!/usr/bin/env bash
# Run the same checks as CI, even if the caller has enabled live tests.
set -euo pipefail
cd "$(dirname "$0")/.."
unset COMP8800_LIVE
python3 -m unittest discover -s tests -q
python3 -m evaluation.verify_replay | tail -n 1
python3 -m evaluation.verify_results
python3 -m evaluation.baselines
python3 -m evaluation.counter_sensitivity
