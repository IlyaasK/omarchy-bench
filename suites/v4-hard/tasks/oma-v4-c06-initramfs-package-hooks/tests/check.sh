#!/usr/bin/env bash
set -euo pipefail
cd /tmp
E="HOME=/home/omarchy PATH=/opt/go/bin:/usr/local/bin:/usr/bin:/bin PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1"
out=$(mktemp); trap 'rm -f "$out"' EXIT
rc=0
runuser -u omarchy -- env $E /usr/bin/python3 -I -P -B -m pytest -q -p no:cacheprovider /tests/test_behavior.py >"$out" 2>&1 || rc=$?
cat "$out"
if [ "$rc" -ne 0 ] || ! grep -Eq '(^|[^0-9])9 passed([^0-9]|$)' "$out"; then
  echo "Expected exactly 9 passing tests" >&2; exit 1
fi
