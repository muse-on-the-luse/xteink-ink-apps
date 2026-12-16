#!/bin/sh
# Build the installable package: bundle the Lua sources, lint, pack.
# Run from the gameboy-xtapp directory. Needs the licorice-apps repo at
# /tmp/licorice-apps (xtpack.py) and a Python with lupa + cryptography + pillow
# (/tmp/luatest-venv on this machine).
set -e
cd "$(dirname "$0")"
PY=/tmp/luatest-venv/bin/python
$PY gameboy/bundle.py
$PY /tmp/licorice-apps/tools/lualint55.py gameboy/index.lua
$PY tests/test_gb.py > /tmp/test_gb.log 2>&1 || { tail -20 /tmp/test_gb.log; exit 1; }
$PY tests/test_ui.py > /tmp/test_ui.log 2>&1 || { tail -20 /tmp/test_ui.log; exit 1; }
$PY tests/test_input.py > /tmp/test_input.log 2>&1 || { tail -20 /tmp/test_input.log; exit 1; }
$PY tests/test_frameskip.py > /tmp/test_frameskip.log 2>&1 || { tail -20 /tmp/test_frameskip.log; exit 1; }
$PY /tmp/licorice-apps/xtpack.py gameboy -o gameboy.xtapp
$PY tools/verify_xtapp.py
echo "OK: gameboy.xtapp built and verified"
