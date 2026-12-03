#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Assemble an Arch Linux ARM + KDE Plasma 6 rootfs.squashfs from pinned tarball + local .pkg.tar.zst.
set -euo pipefail

TARBALL=$1
JOBS=$2
USERNAME=$3
PASSWORD=$4
HOSTNAME_STR=$5
MIRRORS_STR=$6
PACKAGES_STR=$7

export LC_ALL=C.UTF-8
WORK_DIR=${WORK_DIR:-/work}
ROOT="$WORK_DIR/root"
mounted_proc=0
mounted_dev=0

kill_chroot_daemons() {
    local chroot_pids=""
    local proc_root
    local pid
    if [ -x "$ROOT/usr/bin/gpgconf" ]; then
        chroot "$ROOT" /usr/bin/gpgconf --homedir /etc/pacman.d/gnupg --kill all >/dev/null 2>&1 || true
    fi
    for proc_root in /proc/[0-9]*/root; do
        [ -L "$proc_root" ] || continue
        if [ "$(readlink -f "$proc_root" 2>/dev/null || true)" = "$ROOT" ]; then
            pid="${proc_root#/proc/}"
            pid="${pid%/root}"
            chroot_pids="$chroot_pids $pid"
        fi
    done
    if [ -n "$chroot_pids" ]; then
        kill -TERM $chroot_pids 2>/dev/null || true
        sleep 1
        kill -KILL $chroot_pids 2>/dev/null || true
    fi
    rm -f "$ROOT"/etc/pacman.d/gnupg/S.*
}

cleanup() {
    status=$?
    if [ "$mounted_proc" = 1 ] || [ "$mounted_dev" = 1 ]; then
        kill_chroot_daemons
    fi
    if [ "$mounted_proc" = 1 ]; then umount -R "$ROOT/proc" 2>/dev/null || umount -l "$ROOT/proc" || status=1; fi
    if [ "$mounted_dev" = 1 ]; then umount -R "$ROOT/dev" 2>/dev/null || umount -l "$ROOT/dev" || status=1; fi
    if [ "$status" = 0 ]; then
        rm -rf "$ROOT"
    fi
    exit "$status"
}
trap cleanup EXIT

rm -rf "$ROOT"
mkdir -p "$ROOT"

echo "Extracting Arch Linux ARM tarball..."
bsdtar --exclude='./dev/*' --exclude='dev/*' -xpf "$TARBALL" -C "$ROOT"
mkdir -p "$ROOT/dev" "$ROOT/proc" "$ROOT/sys" "$ROOT/run" "$ROOT/tmp"
chmod 1777 "$ROOT/tmp"

mkdir -p "$ROOT/etc/pacman.d"
: > "$ROOT/etc/pacman.d/mirrorlist"
for m in $MIRRORS_STR; do
    printf 'Server = %s\n' "$m" >> "$ROOT/etc/pacman.d/mirrorlist"
done

sed -i -e 's/^[[:space:]]*CheckSpace/#CheckSpace/' \
    -e 's/^[[:space:]]*Architecture.*/Architecture = aarch64/' \
    "$ROOT/etc/pacman.conf"

rm -f "$ROOT/etc/resolv.conf"
cp /etc/resolv.conf "$ROOT/etc/resolv.conf"
if [ -f /etc/ssl/certs/ca-certificates.crt ]; then
    mkdir -p "$ROOT/etc/ssl/certs"
    rm -f "$ROOT/etc/ssl/certs/ca-certificates.crt"
    cp /etc/ssl/certs/ca-certificates.crt "$ROOT/etc/ssl/certs/ca-certificates.crt"
fi

mkdir -p "$ROOT/work-repo"
cp -a "$WORK_DIR"/repo/*.pkg.tar.zst "$ROOT/work-repo/"

mount --rbind /dev "$ROOT/dev"
mount --make-rslave "$ROOT/dev"
mounted_dev=1
mount -t proc proc "$ROOT/proc"
mounted_proc=1

run_in_root() {
    QEMU_CPU=max,pauth-impdef=on chroot "$ROOT" /usr/bin/env -i \
        PATH=/usr/local/sbin:/usr/local/bin:/usr/bin:/bin \
        HOME=/root LC_ALL=C.UTF-8 \
        ${http_proxy:+http_proxy="$http_proxy"} \
        ${https_proxy:+https_proxy="$https_proxy"} \
        ${HTTP_PROXY:+HTTP_PROXY="$HTTP_PROXY"} \
        ${HTTPS_PROXY:+HTTPS_PROXY="$HTTPS_PROXY"} \
        ${no_proxy:+no_proxy="$no_proxy"} \
        ${NO_PROXY:+NO_PROXY="$NO_PROXY"} \
        ERHAI_USER="$USERNAME" \
        ERHAI_PASS="$PASSWORD" \
        ERHAI_HOST="$HOSTNAME_STR" \
        ERHAI_PACKAGES="$PACKAGES_STR" \
        /bin/bash -euo pipefail -c "$1"
}

echo "Initializing pacman keyring and updating base system..."
run_in_root '
    pacman-key --init
    pacman-key --populate archlinuxarm
    pacman -Rdd --noconfirm linux-aarch64 $(pacman -Qq | grep "^linux-firmware" || true) 2>/dev/null || true
    pacman --disable-sandbox -Syu --noconfirm
'

echo "Installing KDE Plasma 6 and runtime packages..."
run_in_root 'pacman --disable-sandbox -S --needed --noconfirm $ERHAI_PACKAGES'

echo "Installing erhai Arch device packages..."
run_in_root '
    pacman --disable-sandbox -U --noconfirm /work-repo/*.pkg.tar.zst
    rm -rf /work-repo
'

echo "Configuring locales, chrony, user account and systemd services..."
run_in_root '
    sed -i -e "s/^#en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/" -e "s/^#zh_CN.UTF-8 UTF-8/zh_CN.UTF-8 UTF-8/" /etc/locale.gen
    locale-gen
    printf "LANG=en_US.UTF-8\n" > /etc/locale.conf
    printf "%s\n" "$ERHAI_HOST" > /etc/hostname

    if [ -f /etc/chrony.conf ] && ! grep -q "^confdir /etc/chrony.d" /etc/chrony.conf; then
        printf "\nconfdir /etc/chrony.d\n" >> /etc/chrony.conf
    fi

    mkdir -p /etc/sudoers.d
    printf "%%wheel ALL=(ALL:ALL) ALL\n" > /etc/sudoers.d/10-wheel
    chmod 0440 /etc/sudoers.d/10-wheel

    if id -u alarm >/dev/null 2>&1 && [ "$ERHAI_USER" != alarm ]; then
        userdel -r alarm || true
    fi
    if ! id -u "$ERHAI_USER" >/dev/null 2>&1; then
        useradd -m -G wheel,video,audio,input,render -s /bin/bash "$ERHAI_USER"
    else
        usermod -aG wheel,video,audio,input,render "$ERHAI_USER"
    fi
    printf "%s:%s\n" "$ERHAI_USER" "$ERHAI_PASS" | chpasswd

    systemctl enable plasmalogin.service NetworkManager.service bluetooth.service chronyd.service tuned.service tuned-ppd.service
    systemctl disable systemd-timesyncd.service 2>/dev/null || true
    pacman -Scc --noconfirm
'

sed -i 's/^#CheckSpace/CheckSpace/' "$ROOT/etc/pacman.conf"

run_in_root 'pacman -Q' > "$WORK_DIR/rootfs-packages.txt"

for path in var/lib/erhai/bt-address var/lib/erhai/wifi-address \
            var/lib/erhai/sensors/persist/registry var/lib/erhai/switch/android \
            var/lib/erhai/switch/state.json; do
    if [ -e "$ROOT/$path" ]; then
        echo "Unexpected machine state in root: $path" >&2
        exit 1
    fi
done
: > "$ROOT/etc/machine-id"

if [ ! -f "$ROOT/var/lib/erhai/switch/ubuntu/SHA256SUMS" ]; then
    echo "Missing staged boot triplet under /var/lib/erhai/switch/ubuntu" >&2
    exit 1
fi

kill_chroot_daemons
umount -R "$ROOT/proc" 2>/dev/null || umount -l "$ROOT/proc"
mounted_proc=0
umount -R "$ROOT/dev" 2>/dev/null || umount -l "$ROOT/dev"
mounted_dev=0

echo "Building rootfs.squashfs (zstd)..."
mksquashfs "$ROOT" "$WORK_DIR/rootfs.squashfs" -noappend -comp zstd -processors "$JOBS" -no-progress
