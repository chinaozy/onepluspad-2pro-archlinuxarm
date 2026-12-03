#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build the Arch Linux ARM (.pkg.tar.zst) erhai device packages without root.

Packages built here:
    erhai-firmware           verified firmware closure from upstream packaging/firmware/
    erhai-audio              AudioReach topology, UCM2, WirePlumber & speaker toggle
    erhai-display-power      empty transitional package retiring backlight-only blanking
    erhai-device-support     PowerDevil/KScreenLocker, stylus BLE/hwdb, cover, BT/Wi-Fi MAC, TuneD, zram, switch & configs
    erhai-video-defaults     GStreamer VA-API rank & Firefox video preferences
    erhai-release-notifier   GitHub release check & desktop notification service
    erhai-debug              opt-in USB NCM debug channel (omitted unless --debug or --only)
    erhai-kernel-image-*     versioned kernel modules & signed AVB boot triplet
    erhai-kernel             kernel selector activating the boot triplet on install
    erhai-device             device metapackage tying the hardware layer together
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

from lib.arch_pkg import build_pkg_tar_zst
from lib.arch_workspace import (
    ARCH_REPO,
    WS,
    die,
    git_source_epoch,
    require_upstream,
    sha256_file,
)

UPSTREAM = require_upstream()
sys.path.insert(0, str(UPSTREAM / 'tools'))
from lib.abl_layout import (  # noqa: E402
    LayoutError,
    add_arguments as add_layout_arguments,
    check_choice,
    sink_layout,
    vendor_boot_dtb,
)

# Import upstream's topology verification helpers without executing its main().
_deb_spec = importlib.util.spec_from_file_location('upstream_build_debs', UPSTREAM / 'tools/build-debs.py')
_upstream_debs = importlib.util.module_from_spec(_deb_spec)
_deb_spec.loader.exec_module(_upstream_debs)

PACKAGES = (
    'erhai-display-power',
    'erhai-device-support',
    'erhai-firmware',
    'erhai-audio',
    'erhai-video-defaults',
    'erhai-release-notifier',
    'erhai-kernel',
    'erhai-debug',
    'erhai-device',
)
PARTS = ('boot', 'init_boot', 'vendor_boot')
MAINTAINER = 'erhai-archlinuxarm <noreply@example.invalid>'


def install_file(source, target, mode):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    target.chmod(mode)


def copy_tree(source, root, *, skip=()):
    """Copy a packaging tree preserving executable bits and normalizing /usr/sbin -> /usr/bin."""
    source = Path(source)
    for entry in sorted(source.rglob('*')):
        if entry.is_dir():
            continue
        if entry.is_symlink():
            die(f'packaging tree carries a symlink, which is not packed: {entry}')
        if '__pycache__' in entry.parts or entry.suffix == '.pyc':
            continue
        rel = entry.relative_to(source).as_posix()
        if rel in skip:
            continue
        if rel.startswith('usr/sbin/'):
            rel = 'usr/bin/' + rel.removeprefix('usr/sbin/')
        mode = 0o755 if entry.stat().st_mode & 0o100 else 0o644
        install_file(entry, root / rel, mode)


def read_release_counter():
    version_file = ARCH_REPO / 'packaging/VERSION'
    lines = [line.strip() for line in version_file.read_text().splitlines()]
    values = [line for line in lines if line and not line.startswith('#')]
    if len(values) != 1 or not re.fullmatch(r'[0-9][0-9A-Za-z.]*', values[0]):
        die(f'Invalid packaging/VERSION: {values!r}')
    return values[0]


def stage_firmware(root):
    manifest = json.loads((UPSTREAM / 'packaging/firmware-manifest.json').read_text())
    fw_src = UPSTREAM / 'packaging/firmware'
    base = root / 'usr/lib/firmware'
    for spec in manifest['files']:
        source = fw_src / spec['install']
        if not source.is_file():
            die(f'missing upstream firmware: {spec["install"]}')
        if source.stat().st_size != spec['size'] or sha256_file(source) != spec['sha256']:
            die(f'firmware verification failed: {spec["install"]}')
        install_file(source, base / spec['install'], 0o644)
    print(f'  firmware: {len(manifest["files"])} verified blobs')


def stage_audio(root, archive_override=None):
    inputs = UPSTREAM / 'packaging/audio'
    source = json.loads((inputs / 'source.json').read_text())
    archive = archive_override or (WS / 'cache' / source['archive'])
    if not archive.is_file():
        archive = UPSTREAM / source['bundled_archive']
    if not archive.is_file() or sha256_file(archive) != source['sha256']:
        die(f'audio source archive missing or mismatched: {archive}')
    for tool_name in ('m4', 'alsatplg'):
        if shutil.which(tool_name) is None:
            die(f'{tool_name} is required to build the audio topology')
    with tempfile.TemporaryDirectory(prefix='erhai-audio.') as tmp:
        work = Path(tmp)
        with tarfile.open(archive) as tar:
            tar.extractall(work, filter='data')
        upstream = work / source['directory']
        recipe = inputs / (source['model'] + '.m4')
        conf = work / 'topology.conf'
        conf.write_text(
            subprocess.check_output(['m4', '-I', str(inputs), '-I', str(upstream), str(recipe)], text=True)
        )
        _upstream_debs.check_topology(conf.read_text(), source['kernel_dai_widgets'])
        target = root / 'usr/lib/firmware/qcom' / source['driver'] / (source['model'] + '-tplg.bin')
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['alsatplg', '-c', str(conf), '-o', str(target)], check=True)
        target.chmod(0o644)
        for widget, params in _upstream_debs.check_module_configs(target.read_bytes()).items():
            for shape, slots in _upstream_debs.describe_chmixer(params).items():
                print(f'  topology: {widget} chmixer {shape}: {slots}')
        doc = root / 'usr/share/doc/erhai-audio'
        install_file(upstream / 'LICENSE.BSD-3-Clause', doc / 'LICENSE', 0o644)
    copy_tree(UPSTREAM / 'packaging/erhai-audio/tree', root)
    if (ARCH_REPO / 'packaging/erhai-audio/tree').is_dir():
        copy_tree(ARCH_REPO / 'packaging/erhai-audio/tree', root)


def stage_device_support(root, release_version):
    # Shared upstream files, excluding Ubuntu/GNOME-only items.
    skip = (
        'etc/chrony/conf.d/90-erhai-nts-bootstrap.conf',
        'etc/flash-kernel/machine',
        'usr/libexec/erhai-kernel-retention',
        'usr/libexec/erhai-retire-legacy-debug',
        'usr/libexec/erhai-physical-platform',
        'usr/lib/tmpfiles.d/erhai-kernel-retention.conf',
        'usr/share/gdm/dconf/50-erhai-device-settings',
        'usr/share/gnome-settings-daemon/ambient-brightness-curve',
        'usr/share/glib-2.0/schemas/90_erhai-power.gschema.override',
        'usr/share/glib-2.0/schemas/95_erhai-desktop.gschema.override',
        'usr/share/glib-2.0/schemas/io.github.yzddmr6.erhai.desktop.gschema.xml',
        'usr/share/gnome-shell/extensions/piano-osk-guard@io.github.piano/extension.js',
        'usr/share/gnome-shell/extensions/piano-osk-guard@io.github.piano/metadata.json',
        'usr/share/gnome-shell/extensions/erhai-torch@erhai.local/extension.js',
        'usr/share/gnome-shell/extensions/erhai-torch@erhai.local/metadata.json',
        'etc/systemd/user/snap.prompting-client.daemon.service.d/90-erhai-kernel.conf',
        'etc/xdg/autostart/erhai-gunyahvm-favorite.desktop',
        'usr/libexec/erhai/gunyahvm-favorite',
        'usr/share/doc/erhai-device-support/gunyahvm-favorite.COPYING',
        'usr/sbin/erhai-remove-generic-kernels',
    )
    copy_tree(UPSTREAM / 'packaging/erhai-device-support/tree', root, skip=skip)
    shared_charge_skip = (
        'usr/lib/systemd/user/org.gnome.SettingsDaemon.Power.target.d/50-tablet-charge-idle.conf',
        'usr/lib/systemd/user/tablet-charge-idle.service',
        'usr/libexec/tablet-charge-idle',
        'usr/share/glib-2.0/schemas/95_tablet-charge.gschema.override',
        'usr/share/glib-2.0/schemas/org.gnome.shell.extensions.tablet-charge.gschema.xml',
        'usr/share/gnome-shell/extensions/charge-indicator@tablet-linux/extension.js',
        'usr/share/gnome-shell/extensions/charge-indicator@tablet-linux/metadata.json',
        'usr/share/gnome-shell/extensions/charge-indicator@tablet-linux/reasons.js',
        'usr/share/ubuntu/gnome-shell/modes/ubuntu.json',
    )
    copy_tree(UPSTREAM / 'packaging/shared-charge', root, skip=shared_charge_skip)
    install_file(
        UPSTREAM / 'packaging/erhai-device-support/tree/usr/libexec/erhai-physical-platform',
        root / 'usr/lib/erhai/erhai-physical-platform',
        0o755,
    )
    # Chrony drop-in under Arch's /etc/chrony.d/
    install_file(
        UPSTREAM / 'packaging/erhai-device-support/tree/etc/chrony/conf.d/90-erhai-nts-bootstrap.conf',
        root / 'etc/chrony.d/90-erhai-nts-bootstrap.conf',
        0o644,
    )
    # Dual-boot switcher binaries in /usr/bin
    install_file(UPSTREAM / 'switch/switch-common.sh', root / 'usr/bin/switch-common.sh', 0o755)
    install_file(UPSTREAM / 'switch/erhai-switch', root / 'usr/bin/erhai-switch', 0o755)
    install_file(
        UPSTREAM / 'switch/erhai-switch-install-ubuntu-images',
        root / 'usr/bin/erhai-switch-install-linux-images',
        0o755,
    )
    (root / 'usr/bin/erhai-switch-install-ubuntu-images').symlink_to('erhai-switch-install-linux-images')
    (root / 'var/lib/erhai/switch').mkdir(parents=True, exist_ok=True)
    # Apply Arch + KDE overrides on top
    copy_tree(ARCH_REPO / 'packaging/erhai-device-support/tree', root)
    rel_file = root / 'usr/share/mainline-release/version'
    rel_file.parent.mkdir(parents=True, exist_ok=True)
    rel_file.write_text(release_version + '\n')
    rel_file.chmod(0o644)


def stage_display_power(root):
    install_file(
        UPSTREAM / 'packaging/erhai-display-power/copyright',
        root / 'usr/share/doc/erhai-display-power/copyright',
        0o644,
    )


def stage_video_defaults(root):
    copy_tree(UPSTREAM / 'packaging/erhai-video-defaults/tree', root)


def stage_release_notifier(root):
    copy_tree(ARCH_REPO / 'packaging/erhai-release-notifier/tree', root)


def stage_debug(root):
    copy_tree(UPSTREAM / 'packaging/erhai-debug/tree', root)


def checked_sink_layout(path, wanted, in_vendor_boot=False):
    if not path.is_file():
        die(f'{path} is missing')
    try:
        blob = path.read_bytes()
        return check_choice(sink_layout(vendor_boot_dtb(blob) if in_vendor_boot else blob), wanted)
    except LayoutError as error:
        die(f'{path}: {error}')


def keeps_boot_voltages(kernel_out, build):
    """Whether the built kernel reports a regulator voltage the bootloader left instead of replaying it."""
    config = set((Path(kernel_out) / '.config').read_text().splitlines())
    system_map = Path(kernel_out) / 'System.map'
    if sha256_file(system_map) != build['module_metadata']['System.map']:
        die('System.map does not match the kernel build')
    symbols = {line.split()[2] for line in system_map.read_text().splitlines() if line.count(' ') >= 2}
    return (
        'CONFIG_REGULATOR_QCOM_RPMH=y' in config
        and 'rpmh_regulator_vrm_get_voltage' in symbols
        and 'rpmh_regulator_vrm_get_voltage_sel' not in symbols
    )


def build_triplet(args, work):
    if args.triplet_signed:
        signed = args.triplet_signed.resolve()
        for name in PARTS:
            if not (signed / f'{name}.img').is_file():
                die(f'{signed} has no {name}.img')
        if not (signed / 'SHA256SUMS').is_file():
            die(f'{signed} has no SHA256SUMS')
        return signed, None
    if not args.avb_key or not args.avb_key.is_file():
        die('--avb-key is required to sign a freshly built triplet')
    unsigned = work / 'triplet'
    command = [
        sys.executable,
        str(ARCH_REPO / 'tools/build-mainline-gki.py'),
        '--output',
        str(unsigned),
        '--profile',
        'persistent',
        '--kernel-out',
        str(args.kernel_out),
        '--dtb',
        str(args.dtb),
        '--initramfs',
        str(args.initramfs),
    ]
    if args.debug:
        command += ['--cmdline-extra', 'erhai.debug=1']
    if args.sink_layout:
        command += [f'--{args.sink_layout}-sink']
    print('  packaging the GKI triplet')
    subprocess.run(command, check=True)

    signed = work / 'triplet-avb'
    signer = [
        sys.executable,
        str(ARCH_REPO / 'tools/sign-boot-triplet.py'),
        '--triplet',
        str(unsigned),
        '--stock',
        str(args.stock),
        '--key',
        str(args.avb_key),
        '--output',
        str(signed),
    ]
    if args.avbtool:
        signer += ['--avbtool', str(args.avbtool)]
    print('  adding the AVB hash footers')
    subprocess.run(signer, check=True)
    return signed, json.loads((unsigned / 'manifest.json').read_text())


def stage_kernel(root, args, work, release):
    config = (Path(args.kernel_out) / '.config').read_text().splitlines()
    if not (
        {'CONFIG_SWAP=y', 'CONFIG_ZRAM_BACKEND_ZSTD=y'} <= set(config)
        and any(f'CONFIG_ZRAM={mode}' in config for mode in ('y', 'm'))
    ):
        die('erhai-kernel-zram requires CONFIG_SWAP, CONFIG_ZRAM and its zstd backend')
    if args.triplet_signed:
        die('versioned module payloads require a fresh source-bound triplet')
    modules_stage = work / 'modules'
    subprocess.run(
        [
            sys.executable,
            str(UPSTREAM / 'tools/stage-kernel-modules.py'),
            '--kernel-source',
            str(WS / 'kernel/linux'),
            '--kernel-out',
            str(args.kernel_out),
            '--output',
            str(modules_stage),
        ],
        check=True,
    )
    module_meta = json.loads((modules_stage / 'modules-manifest.json').read_text())
    if module_meta['kernel_release'] != release:
        die('module tree and boot images have different releases')
    for name in module_meta['files_sha256']:
        install_file(modules_stage / name, root / name, 0o644)
    module_record = root / 'usr/lib/erhai/boot' / release / 'modules.json'
    install_file(modules_stage / 'modules-manifest.json', module_record, 0o644)
    signed, unsigned_manifest = build_triplet(args, work)
    build = json.loads((Path(args.kernel_out) / 'build-result.json').read_text())
    if (
        unsigned_manifest['kernel_commit'] != module_meta['kernel_commit']
        or unsigned_manifest['inputs_sha256']['Image'] != build['files']['arch/arm64/boot/Image']
    ):
        die('signed images do not match the module build')
    signed_manifest = json.loads((signed / 'manifest.json').read_text())
    layout = checked_sink_layout(signed / 'vendor_boot.img', args.sink_layout, True)
    images = root / 'usr/lib/erhai/boot' / release
    images.mkdir(parents=True, exist_ok=True)
    for name in PARTS:
        install_file(signed / f'{name}.img', images / f'{name}.img', 0o644)
    install_file(signed / 'SHA256SUMS', images / 'SHA256SUMS', 0o644)
    cmdline = (unsigned_manifest or {}).get('cmdline')
    meta = {
        'package': 'erhai-kernel-image-' + release,
        'kernel_release': release,
        'kernel_commit': (unsigned_manifest or {}).get('kernel_commit'),
        'cmdline': cmdline,
        'debug_channel': bool(cmdline and 'erhai.debug=1' in cmdline),
        'abl_sink_layout': layout,
        'abl_display_handover': keeps_boot_voltages(args.kernel_out, build),
        'kernel_modules': {
            'count': module_meta['module_count'],
            'vermagic': module_meta['vermagic'],
            'manifest_sha256': sha256_file(module_record),
        },
        'images_sha256': {
            name: signed_manifest['partitions'][name]['output_sha256'] for name in PARTS
        },
    }
    (images / 'meta.json').write_text(json.dumps(meta, indent=2) + '\n')
    (images / 'meta.json').chmod(0o644)
    return meta


def tree_digest(root):
    digest = hashlib.sha256()
    for entry in sorted(root.rglob('*')):
        rel = entry.relative_to(root).as_posix()
        if entry.is_symlink():
            digest.update(f'l {rel} {os.readlink(entry)}\n'.encode())
        elif entry.is_dir():
            digest.update(f'd {rel} {entry.stat().st_mode & 0o7777:o}\n'.encode())
        else:
            digest.update(f'f {rel} {entry.stat().st_mode & 0o7777:o} {sha256_file(entry)}\n'.encode())
    return digest.hexdigest()


def load_install_script(name, release=''):
    path = ARCH_REPO / 'packaging/install-scripts' / f'{name}.install'
    if not path.is_file():
        return None
    return path.read_text().replace('@KERNEL_RELEASE@', release)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release-version', help='Project release (without v), required for erhai-device-support')
    parser.add_argument('--output', type=Path, default=WS / 'out/arch-device-packages')
    parser.add_argument('--kernel-out', type=Path, default=WS / 'out/kernel')
    parser.add_argument('--dtb', type=Path, default=WS / 'out/abl-dtb/erhai-abl.dtb')
    parser.add_argument('--initramfs', type=Path, default=WS / 'out/initramfs/initramfs-ncm.cpio.gz')
    parser.add_argument('--stock', type=Path, default=WS / 'cache/stock-c34/images')
    parser.add_argument('--avb-key', type=Path)
    parser.add_argument('--avbtool', type=Path)
    parser.add_argument('--triplet-signed', type=Path)
    add_layout_arguments(parser)
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('--audio-source', type=Path)
    parser.add_argument('--only', choices=PACKAGES, action='append')
    args = parser.parse_args()

    wanted = tuple(args.only) if args.only else tuple(
        pkg for pkg in PACKAGES if args.debug or pkg != 'erhai-debug'
    )
    if 'erhai-device-support' in wanted:
        if not args.release_version or not re.fullmatch(r'[0-9][0-9A-Za-z.+~\-]*', args.release_version):
            parser.error('--release-version is required for erhai-device-support')

    release = None
    if 'erhai-kernel' in wanted:
        release_file = Path(args.kernel_out) / 'include/config/kernel.release'
        release = release_file.read_text().strip() if release_file.is_file() else None
        if not release or not re.fullmatch(r'[a-z0-9.+-]{1,64}', release):
            die(f'missing or invalid kernel release at {release_file}; build the kernel first')
        if args.triplet_signed:
            checked_sink_layout(args.triplet_signed / 'vendor_boot.img', args.sink_layout, True)
        else:
            checked_sink_layout(args.dtb, args.sink_layout)
    image_package = 'erhai-kernel-image-' + release if release else ''

    out_dir = args.output.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='erhai-arch-pkgs.'))
    try:
        roots = {}
        kernel_meta = None
        for pkg in wanted:
            print(f'staging {pkg}')
            root = work / pkg / 'root'
            root.mkdir(parents=True)
            if pkg == 'erhai-firmware':
                stage_firmware(root)
            elif pkg == 'erhai-audio':
                stage_audio(root, args.audio_source)
            elif pkg == 'erhai-display-power':
                stage_display_power(root)
            elif pkg == 'erhai-device-support':
                stage_device_support(root, args.release_version)
            elif pkg == 'erhai-video-defaults':
                stage_video_defaults(root)
            elif pkg == 'erhai-release-notifier':
                stage_release_notifier(root)
            elif pkg == 'erhai-debug':
                stage_debug(root)
            elif pkg == 'erhai-kernel':
                image_root = work / image_package / 'root'
                image_root.mkdir(parents=True)
                kernel_meta = stage_kernel(image_root, args, work, release)
                roots[image_package] = image_root
            roots[pkg] = root

        base_ver = read_release_counter()
        seed = ''.join(f'{pkg} {tree_digest(roots[pkg])}\n' for pkg in sorted(roots))
        build_id = hashlib.sha256(seed.encode()).hexdigest()[:8]
        commit = (kernel_meta or {}).get('kernel_commit')
        # Arch pkgver cannot contain hyphens or ~; '+' and '.g<commit>' are valid.
        pkgver_base = f'{base_ver}.g{commit[:12]}.{build_id}' if commit else f'{base_ver}.{build_id}'
        if args.debug:
            pkgver_base = f'{pkgver_base}.dbg'
        pkgver = f'{pkgver_base}-1'
        epoch = int(git_source_epoch(WS / 'kernel/linux' if kernel_meta else None))

        specs = {
            'erhai-firmware': {
                'arch': 'any',
                'pkgdesc': 'OnePlus Pad 2 Pro (erhai) hardware firmware closure',
                'licenses': ('custom',),
                'provides': ('linux-firmware-qcom', 'linux-firmware-atheros'),
                'conflicts': ('linux-firmware-qcom', 'linux-firmware-atheros'),
            },
            'erhai-audio': {
                'arch': 'any',
                'pkgdesc': 'OnePlus Pad 2 Pro AudioReach topology, UCM2 and speaker policy',
                'licenses': ('GPL-2.0-only', 'BSD-3-Clause'),
                'depends': ('alsa-utils', 'alsa-ucm-conf', 'wireplumber', 'pipewire'),
                'install': load_install_script('erhai-audio'),
            },
            'erhai-display-power': {
                'arch': 'any',
                'pkgdesc': 'Transitional package retiring backlight-only blanking on OnePlus Pad 2 Pro',
                'licenses': ('MIT',),
                'depends': ('systemd',),
                'install': load_install_script('erhai-display-power'),
            },
            'erhai-device-support': {
                'arch': 'any',
                'pkgdesc': 'OnePlus Pad 2 Pro (erhai) KDE Plasma device integration and dual-boot switcher',
                'depends': (
                    'systemd',
                    'python',
                    'python-gobject',
                    'python-pyudev',
                    'bluez',
                    'glib2',
                    'tuned-ppd',
                    'zram-generator',
                    'libkscreen',
                    'networkmanager',
                    'chrony',
                    'polkit',
                    'erhai-kernel-zram',
                ),
                'optdepends': (
                    'python-numpy: hardware camera auto-focus calculation',
                    'gst-python: hardware camera live preview pipeline',
                    'gtk4: hardware camera interactive GUI',
                    'libcamera: raw sensor capture integration',
                ),
                'install': load_install_script('erhai-device-support'),
            },
            'erhai-video-defaults': {
                'arch': 'any',
                'pkgdesc': 'GStreamer VA-API rank and Firefox hardware video defaults for Qualcomm Iris',
                'depends': ('gst-plugin-va',),
            },
            'erhai-release-notifier': {
                'arch': 'any',
                'pkgdesc': 'Daily GitHub release checker and desktop notification service',
                'licenses': ('MIT',),
                'depends': ('python', 'python-gobject', 'systemd', 'pacman', 'xdg-desktop-portal-kde'),
                'install': load_install_script('erhai-release-notifier'),
            },
            'erhai-debug': {
                'arch': 'any',
                'pkgdesc': 'Opt-in USB NCM key-authenticated SSH diagnostic channel',
                'depends': ('dropbear', 'busybox', 'systemd', 'iproute2', 'networkmanager'),
                'install': load_install_script('erhai-debug'),
            },
            'erhai-kernel': {
                'arch': 'aarch64',
                'pkgdesc': 'OnePlus Pad 2 Pro mainline kernel selector and active-slot image activator',
                'depends': (
                    f'{image_package}={pkgver}',
                    'erhai-device-support',
                    *(('erhai-debug',) if args.debug else ()),
                ),
                'provides': ('linux',),
                'install': load_install_script('erhai-kernel', release or ''),
            },
            'erhai-device': {
                'arch': 'aarch64',
                'pkgdesc': 'OnePlus Pad 2 Pro (erhai) Arch Linux ARM + KDE metapackage',
                'depends': (
                    'erhai-release-notifier',
                    'erhai-device-support',
                    'erhai-firmware',
                    'erhai-audio',
                    'erhai-video-defaults',
                    'erhai-kernel',
                ),
                'optdepends': (
                    'erhai-mesa: patched Adreno 830 Freedreno/Turnip Mesa drivers',
                    'erhai-sensors: Qualcomm Sensor Core rotation, light, gyro and compass',
                    'erhai-iris-vaapi: Qualcomm Iris VA-API hardware video decoding',
                ),
            },
        }
        if image_package:
            specs[image_package] = {
                'arch': 'aarch64',
                'pkgdesc': f'OnePlus Pad 2 Pro mainline kernel {release} modules and signed boot triplet',
                'depends': ('kmod',),
                'provides': ('erhai-kernel-zram',),
                'install': load_install_script('erhai-kernel-image', release),
            }

        built = {}
        for pkg in sorted(roots):
            spec = specs[pkg]
            arch = spec['arch']
            pkg_file = out_dir / f'{pkg}-{pkgver}-{arch}.pkg.tar.zst'
            build_pkg_tar_zst(
                roots[pkg],
                pkg_file,
                pkgname=pkg,
                pkgver=pkgver,
                pkgdesc=spec['pkgdesc'],
                arch=arch,
                epoch=epoch,
                packager=MAINTAINER,
                licenses=spec.get('licenses', ('GPL-2.0-only',)),
                depends=spec.get('depends', ()),
                optdepends=spec.get('optdepends', ()),
                conflicts=spec.get('conflicts', ()),
                provides=spec.get('provides', ()),
                install_script=spec.get('install'),
            )
            built[pkg] = {'file': pkg_file.name, 'sha256': sha256_file(pkg_file), 'arch': arch}
            print(f'  built {pkg_file.name}')

        manifest = {
            'status': 'OFFLINE_CANDIDATE',
            'pkgver': pkgver,
            'debug': args.debug,
            'packages': built,
        }
        (out_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    main()
