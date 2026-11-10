#!/bin/sh
set -eu
target="$1"
for unit in drydock-bind.service drydock-log-mount.service drydock-logger.service; do
    mkdir -p "$target/etc/systemd/system/multi-user.target.wants"
    ln -sf "/usr/lib/systemd/system/$unit" \
        "$target/etc/systemd/system/multi-user.target.wants/$unit"
done
mkdir -p "$target/var/log/drydock"
