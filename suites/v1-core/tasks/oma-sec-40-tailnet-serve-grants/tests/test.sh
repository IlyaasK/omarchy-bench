#!/usr/bin/env bash
set -euo pipefail
mkdir -p /logs/verifier; echo 0 > /logs/verifier/reward.txt
chown root:root /logs/verifier/reward.txt; chmod 0600 /logs/verifier/reward.txt
cd /tmp
E="HOME=/home/omarchy PATH=/opt/go/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1"
nonce=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
out=$(mktemp); trap 'rm -f "$out"' EXIT
rc=0
runuser -u omarchy -- env $E OMARCHY_SENTINEL="$nonce" /usr/bin/python3 -I -P -B -c 'import os,pytest
os.environ.pop("PYTHONSAFEPATH",None)
t=os.environ.pop("OMARCHY_SENTINEL")
r=pytest.main(["-q","-p","no:cacheprovider","/tests/test_outputs.py"])
if r == 0: print("OMARCHY_SENTINEL="+t)
raise SystemExit(r)' >"$out" 2>&1 || rc=$?
cat "$out"
[ "$rc" -eq 0 ]
grep -Fxq "OMARCHY_SENTINEL=$nonce" "$out"
echo 1 > /logs/verifier/reward.txt
