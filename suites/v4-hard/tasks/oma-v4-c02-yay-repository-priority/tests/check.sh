#!/usr/bin/env bash
set -euo pipefail
cd /home/omarchy/yay
export HOME=/home/omarchy
export PATH=/opt/go/bin:/usr/local/bin:/usr/bin:/bin
export GOROOT=/opt/go GOMAXPROCS=2 GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local GOFLAGS=-mod=vendor CGO_ENABLED=0
export PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
/usr/bin/python3 -I -P -B /tests/cli.py
go test -buildvcs=false -count=1 -v -timeout=90s -overlay=/tests/overlay.json ./pkg/query -run '^(TestSeparateSourceScore|TestSourceQueryBuilderExactMatchSortsByRepoOrder|TestSourceQueryBuilderSamePkgNameAcrossRepos|TestSourceQueryBuilderTieDoesNotSeparateSources|TestMixedScoreHistory)'
