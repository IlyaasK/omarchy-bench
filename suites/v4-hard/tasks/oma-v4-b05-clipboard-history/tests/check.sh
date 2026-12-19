#!/bin/bash
set -euo pipefail
export PATH=/opt/go/bin:/usr/local/bin:/usr/bin:/bin GOROOT=/opt/go GOMAXPROCS=2 GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local GOFLAGS="-mod=vendor -buildvcs=false -p=2"
export HOME=/home/omarchy PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
cd /home/omarchy/elephant
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
pkg=./internal/providers/clipboard
# Overlay the verifier sources without changing the checkout.
/usr/bin/python3 -I -P -B - "$PWD" "$pkg" "$temp/overlay.json" <<'PYTHON'
import json,sys
from pathlib import Path
src=Path(sys.argv[1])/sys.argv[2]
Path(sys.argv[3]).write_text(json.dumps({"Replace":{str(src/f.name):str(f) for f in Path("/tests").glob("*_test.go")}}))
PYTHON
go test -vet=off -overlay "$temp/overlay.json" -c -o "$temp/check" "$pkg"
for name in TestActivateRemoveDoesNotDeadlock TestEditsPersist TestClearRetainsPinnedImage TestDeleteImageChangesMode; do
  "$temp/check" -test.v -test.timeout=6s -test.run="^${name}$"
done
# Exercise the installed protocol using freshly linked binaries.
mkdir -p "$temp/plugins"
go build -trimpath -o "$temp/elephant" ./cmd/elephant
go build -trimpath -buildmode=plugin -o "$temp/plugins/clipboard.so" "$pkg"
/usr/bin/python3 -I -P -B /tests/launcher.py "$temp"
