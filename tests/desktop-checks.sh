#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS OPENAI_API_KEY FORMA_AI_COMMAND
export LP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1
static=""
if { command -v gmsh >/dev/null && command -v ccx >/dev/null; } ||
        { test -x ../fea/usr/bin/gmsh && test -x ../fea/usr/bin/ccx; }; then
    static="static"
fi
for suite in studio mesh mesh_dim workbench assembly feature conversion properties review paper finish layout gallery markup pdf view_state layout_extra pair body section selection library dim manual signal_log shortcuts feature_extra sw_drawing mate sheet constraints motion $static; do
    echo "---- $suite ----"
    if test -n "${FORMA_SHOTS:-}" && test "$suite" != studio; then
        timeout 260 python3 -u "tests/${suite}_smoke.py" "$FORMA_SHOTS"
    else
        timeout 260 python3 -u "tests/${suite}_smoke.py"
    fi
done
