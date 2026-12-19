#!/usr/bin/env bash
set -euo pipefail
mkdir -p /logs/verifier; echo 0 > /logs/verifier/reward.txt
chown root:root /logs/verifier/reward.txt; chmod 0600 /logs/verifier/reward.txt
cd /tmp
E="HOME=/home/omarchy PATH=/opt/go/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1"
runuser -u omarchy -- env $E bash "/tests/boot-rebuild.sh"
runuser -u omarchy -- env $E bash "/tests/boot-sync.sh"
echo 1 > /logs/verifier/reward.txt
