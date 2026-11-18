#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Private per-device installation staging (supports WORK_DIR/INPUT_FILE overrides).
set -euo pipefail
root_bytes=$1
home_bytes=$2
owner=$3
test_recovery=$4
resume=$5

WORK_DIR=${WORK_DIR:-/work}
INPUT_FILE=${INPUT_FILE:-/input/rootfs.squashfs}
root=$WORK_DIR/install-root

if [ "$resume" = 1 ]; then
    cmp "$WORK_DIR/installation.json" "$root/var/lib/erhai/install/installation.json"
    test -z "$(find "$WORK_DIR/images" -mindepth 1 -print -quit)"
else
    test ! -e "$root"
    test ! -e "$WORK_DIR/images"
    unsquashfs -no-progress -processors 4 -d "$root" "$INPUT_FILE"
fi
mkdir -p "$WORK_DIR/images"

cat >"$root/etc/fstab" <<'EOF'
PARTLABEL=linux_rootfs / ext4 defaults,noatime 0 1
PARTLABEL=linux_data /home ext4 defaults,noatime 0 2
EOF
printf 'erhai\n' >"$root/etc/hostname"
printf '127.0.0.1 localhost\n127.0.1.1 erhai\n::1 localhost ip6-localhost ip6-loopback\n' >"$root/etc/hosts"
mkdir -p "$root/var/lib/erhai/install"
cp "$WORK_DIR/installation.json" "$root/var/lib/erhai/install/installation.json"

store=$root/var/lib/erhai/switch
test -f "$store/ubuntu/SHA256SUMS"
mkdir -p "$store/android"
cp "$WORK_DIR"/android/*.img "$WORK_DIR/android/SHA256SUMS" "$store/android/"
(cd "$store/android" && sha256sum -c SHA256SUMS)
(cd "$store/ubuntu" && sha256sum -c SHA256SUMS)
cp "$store/ubuntu/SHA256SUMS" "$WORK_DIR/ubuntu-SHA256SUMS"

mkdir -p "$root/run/erhai-install-inputs"
tar --no-same-owner -xf "$WORK_DIR/sensors.tar" -C "$root/run/erhai-install-inputs"
cp -a "$WORK_DIR/soc0" "$root/run/erhai-install-inputs/"
test ! -d "$root/run/systemd/system"

importer=
for candidate in "$root/usr/bin/erhai-sensors-import-registry" "$root/usr/sbin/erhai-sensors-import-registry"; do
    if [ -f "$candidate" ]; then
        importer=$candidate
        break
    fi
done
[ -n "$importer" ] || { echo "erhai-sensors-import-registry missing from rootfs" >&2; exit 1; }
python3 "$importer" --root "$root" --force \
    "$root/run/erhai-install-inputs/sensors" --socinfo "$root/run/erhai-install-inputs/soc0"
chmod -R g+rX "$root/var/lib/erhai/sensors" || true
# Ensure fastrpc group (GID from /etc/group in rootfs if present) can read sensor files
if grep -q '^fastrpc:' "$root/etc/group" 2>/dev/null; then
    fastrpc_gid=$(awk -F: '$1=="fastrpc"{print $3}' "$root/etc/group")
    chgrp -R "$fastrpc_gid" "$root/var/lib/erhai/sensors" || true
fi
rm -rf "$root/run/erhai-install-inputs"

if [ "$test_recovery" -gt 0 ]; then
    mkdir -p "$root/var/lib/erhai/install-check" "$root/etc/systemd/system/sysinit.target.wants"
    touch "$root/var/lib/erhai/install-check/armed"
    cat >"$root/etc/systemd/system/erhai-install-check.service" <<EOF
[Unit]
Description=Bound the first installed-candidate boot
ConditionPathExists=/var/lib/erhai/install-check/armed
DefaultDependencies=no
After=systemd-remount-fs.service
Before=local-fs.target
IgnoreOnIsolate=yes
[Service]
Type=simple
WorkingDirectory=/var/lib/erhai/install-check
ExecStart=/bin/sh -c 'rm armed; cat /proc/sys/kernel/random/boot_id > started; sleep $test_recovery; echo expired > expired; timeout -k 1 5 sync; /sbin/reboot -f -n bootloader'
TimeoutStopSec=5
EOF
    ln -s ../erhai-install-check.service "$root/etc/systemd/system/sysinit.target.wants/erhai-install-check.service"
fi

truncate -s "$root_bytes" "$WORK_DIR/images/linux_rootfs.raw"
truncate -s "$home_bytes" "$WORK_DIR/images/linux_data.raw"
mke2fs -q -t ext4 -F -b 4096 -m 0 -L ERHAI_ROOT \
    -E lazy_itable_init=0,lazy_journal_init=0 -d "$root" "$WORK_DIR/images/linux_rootfs.raw"
mke2fs -q -t ext4 -F -b 4096 -m 0 -L ERHAI_HOME \
    -E lazy_itable_init=0,lazy_journal_init=0 -d "$root/home" "$WORK_DIR/images/linux_data.raw"
e2fsck -fn "$WORK_DIR/images/linux_rootfs.raw"
e2fsck -fn "$WORK_DIR/images/linux_data.raw"
mke2fs -V 2>"$WORK_DIR/mke2fs-version.txt"
sha256sum "$(command -v mke2fs)" "$(command -v e2fsck)" > "$WORK_DIR/filesystem-tools.sha256"
if [ -n "$owner" ] && [ "$(id -u)" = 0 ]; then
    chown -R "$owner" "$WORK_DIR/images" "$WORK_DIR/ubuntu-SHA256SUMS"
fi
cp "$WORK_DIR/installation.json" "$WORK_DIR/filesystems-ready.json"
rm -rf "$root"
