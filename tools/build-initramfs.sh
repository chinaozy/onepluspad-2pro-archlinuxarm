#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
umask 022

repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
upstream=${ERHAI_UPSTREAM:-"$(cd -- "$repo/.." && pwd)/onepluspad-2pro-mainline"}
ws=${ERHAI_WORKSPACE:-$repo}

[[ -f $upstream/packaging/firmware-manifest.json ]] || {
	echo "Upstream repo not found at $upstream (set ERHAI_UPSTREAM)" >&2
	exit 1
}

busybox=${BUSYBOX:-"$ws/cache/busybox-arm64"}
out=${OUT_DIR:-"$ws/out/initramfs"}
if [[ -n ${GEN_INIT_CPIO:-} && -x $GEN_INIT_CPIO ]]; then
	gen_init_cpio=$GEN_INIT_CPIO
elif [[ -x $ws/out/kernel/scripts/gen_init_cpio ]]; then
	gen_init_cpio=$ws/out/kernel/scripts/gen_init_cpio
elif [[ -x $ws/out/kernel/usr/gen_init_cpio ]]; then
	gen_init_cpio=$ws/out/kernel/usr/gen_init_cpio
else
	gen_init_cpio=${GEN_INIT_CPIO:-"$ws/out/kernel/scripts/gen_init_cpio"}
fi
expected=52151e7f322f926b64049cdaa1410dc3ea6485525e0624b05813791c219ae933
[[ $(sha256sum "$busybox" | cut -d' ' -f1) == "$expected" ]] || {
	echo 'Expected the pinned ARM64 static BusyBox; run tools/prepare-inputs.py first.' >&2
	exit 1
}
[[ -x $gen_init_cpio ]] || {
	echo "gen_init_cpio not found at $gen_init_cpio" >&2
	exit 1
}

mkdir -p "$out"
out=$(realpath "$out")
profile=${PROFILE:-ncm}
case "$profile" in
acm)
	init_src="$upstream/initramfs/init"
	usb_src="$upstream/initramfs/usb-acm"
	apps='sh mount mkdir cat uname sleep setsid cttyhack getty ln ls dmesg poweroff reboot'
	image_name=initramfs.cpio.gz
	;;
ncm)
	init_src="$repo/initramfs/init-ncm"
	usb_src="$upstream/initramfs/usb-ncm"
	apps='sh mount mkdir cat cp uname sleep ip ln touch chmod sed udhcpd dmesg reboot poweroff ls dd sha256sum sync tr date mv fdisk readlink timeout devmem awk od grep'
	ncm_helper="$upstream/packaging/erhai-debug/tree/usr/libexec/erhai-ncm"
	ncm_config="$upstream/packaging/erhai-debug/tree/usr/lib/erhai/debug/udhcpd.conf"
	image_name=initramfs-ncm.cpio.gz

	wb_src="$upstream/tools/wb-capture.c"
	wb_inc="$ws/kernel/linux"
	if [[ -f $wb_src && -d $wb_inc/include/uapi/drm ]]; then
		wb_bin="$out/wb-capture"
		"${CROSS_COMPILE:-aarch64-linux-gnu-}"gcc -static -O2 -Wall -Wextra \
			-I"$wb_inc/include/uapi" -I"$wb_inc/arch/arm64/include/uapi" \
			-o "$wb_bin" "$wb_src"
		extra_bins="$wb_bin"
	elif [[ ${WB_CAPTURE:-auto} == on ]]; then
		echo "wb-capture requested but kernel uapi headers not found at $wb_inc" >&2
		exit 1
	else
		echo "note: kernel uapi headers not found; building without wb-capture" >&2
	fi

	firmware="$upstream/packaging/firmware"
	python3 - "$upstream" <<'PY'
import hashlib, json, pathlib, sys
repo = pathlib.Path(sys.argv[1])
manifest = json.loads((repo / 'packaging/firmware-manifest.json').read_text())
for entry in manifest['files']:
    path = repo / 'packaging/firmware' / entry['install']
    data = path.read_bytes()
    if len(data) != entry['size'] or hashlib.sha256(data).hexdigest() != entry['sha256']:
        raise SystemExit(f'Firmware does not match manifest: {entry["install"]}')
PY
	identity_src="$upstream/packaging/erhai-device-support/tree/usr/libexec/erhai-physical-platform"
	extra_bins="${extra_bins:-} $identity_src"
	fw_files="$firmware/novatek/nt36536-xn242.bin"
	adsp_src="$firmware/qcom/sm8750/erhai"
	adsp_dst=/lib/firmware/qcom/sm8750/erhai
	gpu_src="$firmware/qcom"
	wifi_src="$firmware/ath12k/WCN7860/hw2.0"
	bt_src="$firmware/qca"
	;;
*)
	echo "Unknown PROFILE '$profile' (acm|ncm)." >&2
	exit 1
	;;
esac

exec 9>"$out/.build.lock"
flock -n 9 || { echo 'Initramfs output is already in use.' >&2; exit 1; }
stage=$(mktemp -d "$out/stage.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT

arch_tarball="${ARCH_TARBALL:-$ws/cache/archlinuxarm/ArchLinuxARM-aarch64-latest.tar.gz}"
if [[ $profile == ncm && -f "$arch_tarball" ]]; then
	mkdir -p "$stage/fsck/usr/bin" "$stage/fsck/usr/lib"
	tar -xzf "$arch_tarball" -C "$stage/fsck" \
		--wildcards \
		'./usr/bin/fsck.ext2' './usr/bin/e2fsck' \
		'./usr/lib/libext2fs.so*' './usr/lib/libcom_err.so*' './usr/lib/libblkid.so*' \
		'./usr/lib/libuuid.so*' './usr/lib/libe2p.so*' './usr/lib/libc.so*' './usr/lib/ld-linux-aarch64.so*' 2>/dev/null || true
fi
{
	sha256sum "$init_src" "$usb_src" | cut -d' ' -f1
	[[ -z ${wb_bin:-} ]] || sha256sum "$wb_src" | cut -d' ' -f1
	[[ -z ${identity_src:-} ]] || sha256sum "$identity_src" | cut -d' ' -f1
	[[ -z ${ncm_helper:-} ]] || sha256sum "$ncm_helper" "$ncm_config" | cut -d' ' -f1
	[[ ! -f $repo/initramfs/root-fsck ]] || sha256sum "$repo/initramfs/root-fsck" | cut -d' ' -f1
	printf '%s\n' "$expected"
} | sha256sum | cut -d' ' -f1 >"$stage/build-id"

{
	for d in / /bin /dev /proc /sys /run /etc; do
		printf 'dir %s 0755 0 0\n' "$d"
	done
	printf 'nod /dev/console 0600 0 0 c 5 1\n'
	printf 'nod /dev/null 0666 0 0 c 1 3\n'
	printf 'file /init %s 0755 0 0\n' "$init_src"
	printf 'file /bin/%s %s 0755 0 0\n' "$(basename -- "$usb_src")" "$usb_src"
	printf 'file /bin/busybox %s 0755 0 0\n' "$busybox"
	for b in ${extra_bins:-}; do
		printf 'file /bin/%s %s 0755 0 0\n' "$(basename -- "$b")" "$b"
	done
	printf 'file /etc/build-id %s 0644 0 0\n' "$stage/build-id"
	if [[ -n ${ncm_helper:-} ]]; then
		for d in /usr /usr/libexec /usr/lib /usr/lib/erhai /usr/lib/erhai/debug; do
			printf 'dir %s 0755 0 0\n' "$d"
		done
		printf 'file /usr/libexec/erhai-ncm %s 0755 0 0\n' "$ncm_helper"
		printf 'file /usr/lib/erhai/debug/udhcpd.conf %s 0644 0 0\n' "$ncm_config"
	fi
	if [[ -n ${fw_files:-} ]]; then
		printf 'dir /lib 0755 0 0\n'
		printf 'dir /lib/firmware 0755 0 0\n'
		printf 'dir /lib/firmware/novatek 0755 0 0\n'
	fi
	for fw in ${fw_files:-}; do
		[[ -f $fw ]] || { echo "Firmware blob not found: $fw" >&2; exit 1; }
		printf 'file /lib/firmware/novatek/%s %s 0644 0 0\n' "$(basename -- "$fw")" "$fw"
	done
	if [[ -n ${gpu_src:-} ]]; then
		for f in gen80000_sqe.fw gen80000_gmu.bin gen80000_aqe.fw sm8750/gen80000_zap.mbn \
			sm8750/erhai/gen80000_zap.mbn; do
			[[ -f $gpu_src/$f ]] || { echo "GPU firmware not found: $gpu_src/$f" >&2; exit 1; }
		done
		printf 'dir /lib 0755 0 0\n'
		printf 'dir /lib/firmware 0755 0 0\n'
		printf 'dir /lib/firmware/qcom 0755 0 0\n'
		printf 'dir /lib/firmware/qcom/sm8750 0755 0 0\n'
		printf 'dir /lib/firmware/qcom/sm8750/erhai 0755 0 0\n'
		for f in gen80000_sqe.fw gen80000_gmu.bin gen80000_aqe.fw sm8750/gen80000_zap.mbn \
			sm8750/erhai/gen80000_zap.mbn; do
			printf 'file /lib/firmware/qcom/%s %s 0644 0 0\n' "$f" "$gpu_src/$f"
		done
	fi
	if [[ -n ${wifi_src:-} ]]; then
		for f in amss.bin m3.bin board-2.bin regdb.bin qdss.cfg aux_ucode.bin bdwlan.elf; do
			[[ -f $wifi_src/$f ]] || { echo "WLAN firmware not found: $wifi_src/$f" >&2; exit 1; }
		done
		for d in /lib /lib/firmware /lib/firmware/ath12k /lib/firmware/ath12k/WCN7860 /lib/firmware/ath12k/WCN7860/hw2.0; do
			printf 'dir %s 0755 0 0\n' "$d"
		done
		for f in amss.bin m3.bin board-2.bin regdb.bin qdss.cfg aux_ucode.bin bdwlan.elf; do
			printf 'file /lib/firmware/ath12k/WCN7860/hw2.0/%s %s 0644 0 0\n' "$f" "$wifi_src/$f"
		done
		for f in gngbtfw20.mbn gngbtnv20.bin; do
			[[ -f $bt_src/$f ]] || { echo "BT firmware not found: $bt_src/$f" >&2; exit 1; }
		done
		printf 'dir /lib/firmware/qca 0755 0 0\n'
		for f in gngbtfw20.mbn gngbtnv20.bin; do
			printf 'file /lib/firmware/qca/%s %s 0644 0 0\n' "$f" "$bt_src/$f"
		done
	fi
	if [[ -n ${adsp_src:-} ]]; then
		[[ -f $adsp_src/adsp.mdt ]] || { echo "ADSP mdt not found: $adsp_src/adsp.mdt" >&2; exit 1; }
		for image in cdsp.mdt cdsp_dtb.mdt; do
			[[ -f $adsp_src/$image ]] || { echo "CDSP firmware missing: $image" >&2; exit 1; }
		done
		for d in /lib/firmware/qcom /lib/firmware/qcom/sm8750 "$adsp_dst"; do
			printf 'dir %s 0755 0 0\n' "$d"
		done
		for seg in "$adsp_src"/adsp.mdt "$adsp_src"/adsp.b* \
			"$adsp_src"/adsp_dtb.mdt "$adsp_src"/adsp_dtb.b* \
			"$adsp_src"/cdsp.mdt "$adsp_src"/cdsp.b* \
			"$adsp_src"/cdsp_dtb.mdt "$adsp_src"/cdsp_dtb.b*; do
			[[ -f $seg ]] || continue
			printf 'file %s/%s %s 0644 0 0\n' "$adsp_dst" "$(basename -- "$seg")" "$seg"
		done
		[[ -f $adsp_src/soccp.mbn ]] || { echo "SoCCP firmware not found: $adsp_src/soccp.mbn" >&2; exit 1; }
		printf 'file %s/soccp.mbn %s 0644 0 0\n' "$adsp_dst" "$adsp_src/soccp.mbn"
	fi
	if [[ $profile == ncm && -f $repo/initramfs/root-fsck ]]; then
		printf 'file /bin/root-fsck %s 0755 0 0\n' "$repo/initramfs/root-fsck"
		if [[ -d $stage/fsck/usr/bin ]]; then
			python3 - "$stage/fsck" <<'FSCK_CPIO'
import os, pathlib, sys
stage_fsck = pathlib.Path(sys.argv[1])
dirs = set(['/usr', '/usr/bin', '/usr/sbin', '/usr/lib', '/lib'])
for p in stage_fsck.rglob('*'):
    rel = p.relative_to(stage_fsck)
    dest = '/' + str(rel)
    if p.is_dir():
        dirs.add(dest)
for d in sorted(dirs):
    print(f'dir {d} 0755 0 0')
for p in sorted(stage_fsck.rglob('*')):
    rel = p.relative_to(stage_fsck)
    dest = '/' + str(rel)
    if p.is_symlink():
        target = os.readlink(p)
        print(f'slink {dest} {target} 0777 0 0')
    elif p.is_file():
        print(f'file {dest} {p} 0755 0 0')
print('slink /lib/ld-linux-aarch64.so.1 /usr/lib/ld-linux-aarch64.so.1 0777 0 0')
print('slink /usr/sbin/e2fsck /usr/bin/e2fsck 0777 0 0')
FSCK_CPIO
		fi
	fi
	for app in $apps; do
		printf 'slink /bin/%s busybox 0777 0 0\n' "$app"
	done
} >"$stage/cpio.list"

"$gen_init_cpio" -t 0 "$stage/cpio.list" 2>"$out/cpio.log" | gzip -n >"$out/$image_name"
sha256sum "$out/$image_name" >"$out/$image_name.sha256"
echo "Built $out/$image_name (profile $profile)"
