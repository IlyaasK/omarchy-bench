#!/usr/bin/env bash
set -euo pipefail
mkdir -p /logs/verifier; echo 0 > /logs/verifier/reward.txt
chown root:root /logs/verifier/reward.txt; chmod 0600 /logs/verifier/reward.txt
status=0
cd /tmp
E="HOME=/home/omarchy PATH=/opt/go/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1"
runuser -u omarchy -- env $E /usr/bin/python3 -I -P -B -m pytest -p no:cacheprovider -q /tests/test_outputs.py || status=1
actual_hash=$(tar --sort=name --mtime=@0 --numeric-owner --format=gnu -cf - -C /usr/share omarchy | sha256sum | awk '{print $1}')
if [[ "$actual_hash" != "$(cat /tests/share.sha256)" ]]; then
  echo 'System tree integrity failed'; status=1
else
  echo 'System tree integrity passed'
fi
if [[ $status -ne 0 ]]; then exit 1; fi
printf '1\n' > /logs/verifier/reward.txt
