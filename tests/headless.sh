#!/bin/sh
# Run a command inside a private, invisible KDE session (own D-Bus, own
# Wayland display, own accessibility bus) so tests never touch the real desktop.
# Usage: tests/headless.sh COMMAND [ARGS...]
set -eu
if [ "${1:-}" != "--inner" ]; then
    run=$(mktemp -d)
    cleanup() {
        # Apps may still be writing as they close, so try a few times.
        for _ in 1 2 3 4 5; do
            rm -rf --one-file-system "$run" 2>/dev/null && return
            sleep 0.3
        done
        echo "Couldn't remove $run" >&2
    }
    trap cleanup EXIT
    mkdir -m 700 "$run/rt" "$run/home"
    unset DISPLAY WAYLAND_DISPLAY AT_SPI_BUS_ADDRESS
    # The runtime folder matters most: sharing it breaks the real desktop's
    # accessibility service. The rest keeps test apps out of real settings.
    export XDG_RUNTIME_DIR="$run/rt" HOME="$run/home" \
        XDG_CONFIG_HOME="$run/home/config" XDG_DATA_HOME="$run/home/data" \
        XDG_STATE_HOME="$run/home/state" XDG_CACHE_HOME="$run/home/cache"
    timeout "${HEADLESS_TIMEOUT:-90}" dbus-run-session -- "$0" --inner "$@"
    exit $?
fi
shift
kwin_wayland --virtual --no-lockscreen --socket wl-test >"$XDG_RUNTIME_DIR/kwin.log" 2>&1 &
kwin=$!
/usr/lib/at-spi-bus-launcher --launch-immediately >/dev/null 2>&1 &
launcher=$!
registry=
trap 'kill $registry $launcher $kwin 2>/dev/null || true' EXIT
i=0
while [ ! -S "$XDG_RUNTIME_DIR/wl-test" ]; do
    i=$((i + 1)); [ $i -lt 100 ] || { cat "$XDG_RUNTIME_DIR/kwin.log" >&2; exit 1; }
    sleep 0.1
done
AT_SPI_BUS_ADDRESS=$(gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus \
    --method org.a11y.Bus.GetAddress | sed "s/^('//; s/',)\$//")
export AT_SPI_BUS_ADDRESS WAYLAND_DISPLAY=wl-test QT_QPA_PLATFORM=wayland
# Services started on demand need the display too, or they crash.
dbus-update-activation-environment WAYLAND_DISPLAY QT_QPA_PLATFORM XDG_RUNTIME_DIR \
    HOME XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_CACHE_HOME
/usr/lib/at-spi2-registryd >/dev/null 2>&1 &
registry=$!
sleep 0.5
"$@"
