#!/usr/bin/env bash
# The component tier: the real integration in Home Assistant's own test harness
# (tests/component). It needs a Home Assistant new enough to import the integration,
# so the `component` job in test.yml runs it on Python 3.14.
#
# --confcutdir keeps tests/conftest.py out: it puts stub parent packages in
# sys.modules for the pure core, and the real package cannot load beside them.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export HK_HYPOTHESIS_PROFILE="${HK_HYPOTHESIS_PROFILE:-ci}"
python -m pytest tests/component --confcutdir=tests/component -p no:cacheprovider "$@"
