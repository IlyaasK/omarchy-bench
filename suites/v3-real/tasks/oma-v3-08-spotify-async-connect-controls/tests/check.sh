#!/bin/bash
set -euo pipefail
export PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export XDG_RUNTIME_DIR=$(mktemp -d)
trap 'rm -rf "$XDG_RUNTIME_DIR"' EXIT
export QT_QUICK_BACKEND=software QT_QPA_PLATFORM=offscreen
/usr/bin/python3 -I -P -B -m pytest -q -p no:cacheprovider /tests/fixtures/test_callback.py
bash /tests/fixtures/test-quickshell.sh
