#!/usr/bin/env bash
# The full tests, as GitHub runs them before a merge (.github/workflows/tests.yml).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m unittest discover -p 'test_*.py'
