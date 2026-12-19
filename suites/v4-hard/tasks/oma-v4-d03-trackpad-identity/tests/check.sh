#!/usr/bin/env bash
set -euo pipefail
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
export HOME="$stage/home" XDG_RUNTIME_DIR="$stage/runtime" XDG_CONFIG_HOME="$stage/config" PYTHONDONTWRITEBYTECODE=1 TZ=UTC
unset PYTHONSAFEPATH
mkdir -m 700 -p "$HOME" "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$stage/project"
cp -R /home/omarchy/project/. "$stage/project/"
cd "$stage/project"
cp -R /tests/upstream/. ./
git init -q && git add -f .
node test-selection.js
cp /tests/model.qml .
QT_FORCE_STDERR_LOGGING=1 QT_QPA_PLATFORM=offscreen timeout 10 qml6 model.qml 2>&1 | tee "$stage/model.log"
grep -q BENCH_PASS "$stage/model.log"
python3 -m unittest -q test_install.InstallationTests.test_spi_and_intel_apple_discovery_persist_without_touching_other_devices test_install.InstallationTests.test_legacy_spi_upgrade_preserves_preferences_across_process_restarts
python3 -m unittest -q test_trackpads
