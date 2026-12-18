#!/usr/bin/env bash
set -euo pipefail

# Property-based tests draw their inputs rather than stating them, so on a shared
# runner they must be reproducible: the `ci` profile derandomizes the draw and turns
# the example database off. See tests/unit/conftest.py.
export HK_HYPOTHESIS_PROFILE="${HK_HYPOTHESIS_PROFILE:-ci}"

find custom_components -name "*.py" -exec python -m py_compile {} +
# tests/integration, tests/upgrade and tests/noise all drive a real Home Assistant
# container: the first needs one running, the second needs `bash ci/fetch-glues.sh`
# staged and boots two of its own, and the third boots its own through
# ci/test-noise.sh. None belongs in the unit lane. tests/component loads the real
# integration, which cannot load beside the stubs of tests/conftest.py, so
# ci/test-python-component.sh runs it on its own.
python -m pytest tests/ -v --ignore=tests/integration --ignore=tests/upgrade \
  --ignore=tests/noise --ignore=tests/component
