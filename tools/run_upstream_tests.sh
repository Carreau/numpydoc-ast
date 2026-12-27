#!/bin/sh
# Run numpydoc's test suite with this parser in place of numpydoc's own.
# Usage: tools/run_upstream_tests.sh NUMPYDOC_CHECKOUT [PYTEST_ARGUMENTS...]
# Needs numpydoc (installed from the checkout), pytest, pytest-cov and matplotlib.
set -eu
tools=$(cd "$(dirname "$0")" && pwd)
cd "$1"
shift
PYTHONPATH="$tools" exec "${PYTHON:-python}" -m pytest --no-cov -p upstream_plugin "$@" numpydoc
