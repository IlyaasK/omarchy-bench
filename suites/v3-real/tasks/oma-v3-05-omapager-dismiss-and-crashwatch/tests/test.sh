#!/usr/bin/env bash
set -euo pipefail
mkdir -p /logs/verifier; echo 0 > /logs/verifier/reward.txt
chown root:root /logs/verifier/reward.txt; chmod 0600 /logs/verifier/reward.txt
cd /tmp
E="HOME=/home/omarchy PATH=/opt/go/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1"
out=$(mktemp); trap 'rm -f "$out"' EXIT
rc=0
runuser -u omarchy -- env $E /usr/bin/python3 -I -P -B -m pytest -q -rP -p no:cacheprovider /tests >"$out" 2>&1 || rc=$?
cat "$out"
if [ "$rc" -ne 0 ] || ! grep -Eq '(^|[^0-9])17 passed([^0-9]|$)' "$out"; then
  echo "Expected exactly 17 passing tests" >&2; exit 1
fi
echo 1 > /logs/verifier/reward.txt
