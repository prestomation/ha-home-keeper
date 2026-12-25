#!/usr/bin/env bash
set -euo pipefail

npm ci
npm ci --prefix custom_components/home_keeper/frontend
pip install -r requirements-test.txt
pip install -r requirements-ha-test.txt
