#!/bin/bash
set -euo pipefail
export PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd /home/omarchy/uwsm
meson setup "$work/build" --prefix="$work/install" -Dman-pages=disabled -Duuctl=enabled >/dev/null
meson install -C "$work/build" >/dev/null
cd "$work"
export UWSM_PREFIX="$work/install"
/usr/bin/python3 -I -P -B -m pytest -q -p no:cacheprovider /tests/behavior.py
