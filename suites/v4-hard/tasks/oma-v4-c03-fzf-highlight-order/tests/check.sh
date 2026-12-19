#!/usr/bin/env bash
set -euo pipefail
cd /home/omarchy/fzf
export HOME=/home/omarchy
export PATH=/opt/go/bin:/usr/local/bin:/usr/bin:/bin
export GOROOT=/opt/go GOMAXPROCS=2 GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local GOFLAGS=-mod=vendor CGO_ENABLED=0
export PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
bin=$(mktemp)
trap 'rm -f "$bin"' EXIT
go build -buildvcs=false -o "$bin" .
target=core_color/view/server.txt
prior=completion/keybinding/client/handler/writer_index.txt
actual=$(printf '%s\n' irrelevant "$prior" "$target" | "$bin" --algo=v2 --no-sort --filter='co/')
[[ "$actual" == "$(printf '%s\n' "$prior" "$target")" ]]
echo "PASS fzf filter"
go test -buildvcs=false -count=1 -v -timeout=90s -overlay=/tests/overlay.json ./src/algo -run '^Test'
