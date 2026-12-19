#!/usr/bin/env bash
set -euo pipefail
mkdir -p /logs/verifier; echo 0 > /logs/verifier/reward.txt
chown root:root /logs/verifier/reward.txt; chmod 0600 /logs/verifier/reward.txt
cd /tmp
E="HOME=/home/omarchy PATH=/opt/go/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1"
out=$(mktemp)
priv_sock=/run/oma-v306-priv.sock
priv_log=$(mktemp)
/usr/bin/python3 -I -P -B /tests/priv_helper.py "$priv_sock" >"$priv_log" 2>&1 &
priv_pid=$!
for _ in $(seq 1 100); do [ -S "$priv_sock" ] && break; sleep 0.05; done
if [ ! -S "$priv_sock" ]; then cat "$priv_log" >&2; exit 1; fi
trap 'kill "$priv_pid" 2>/dev/null || :; rm -f "$out" "$priv_log" "$priv_sock"' EXIT
rc=0
runuser -u omarchy -- env $E /usr/bin/python3 -I -P -B -m pytest -q -rP -p no:cacheprovider /tests >"$out" 2>&1 || rc=$?
cat "$out"
if [ "$rc" -ne 0 ] || ! grep -Eq '(^|[^0-9])11 passed([^0-9]|$)' "$out"; then
  echo "Expected exactly 11 passing tests" >&2; exit 1
fi
echo 1 > /logs/verifier/reward.txt
