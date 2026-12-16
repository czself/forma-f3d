#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS OPENAI_API_KEY FORMA_AI_COMMAND
export LP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1
for suite in studio mesh workbench assembly feature conversion properties review paper finish layout gallery markup pdf view_state layout_extra pair body section selection library dim manual signal_log shortcuts; do
    echo "---- $suite ----"
    if test -n "${FORMA_SHOTS:-}" && test "$suite" != studio; then
        timeout 260 python3 -u "tests/${suite}_smoke.py" "$FORMA_SHOTS"
    else
        timeout 260 python3 -u "tests/${suite}_smoke.py"
    fi
done
