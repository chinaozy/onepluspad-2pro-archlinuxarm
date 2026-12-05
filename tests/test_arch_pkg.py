# SPDX-License-Identifier: GPL-2.0-only
"""Tests for deterministic Arch .pkg.tar.zst generation and build-pkgs.py."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tools'))

from lib.arch_pkg import build_pkg_tar_zst  # noqa: E402


class ArchPkgTest(unittest.TestCase):
    def test_rejects_usr_sbin_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / 'stage'
            (stage / 'usr/sbin').mkdir(parents=True)
            (stage / 'usr/sbin/bad').write_text('#!/bin/sh\n')
            with self.assertRaisesRegex(ValueError, 'forbidden usr-merge path: /usr/sbin'):
                build_pkg_tar_zst(
                    stage,
                    Path(tmp) / 'bad-1.0-1-any.pkg.tar.zst',
                    pkgname='bad',
                    pkgver='1.0-1',
                    pkgdesc='bad',
                    arch='any',
                )

    def test_pacman_parses_generated_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / 'stage'
            (stage / 'usr/bin').mkdir(parents=True)
            prog = stage / 'usr/bin/erhai-test'
            prog.write_text('#!/bin/sh\necho ok\n')
            prog.chmod(0o755)
            (stage / 'etc/erhai').mkdir(parents=True)
            (stage / 'etc/erhai/test.conf').write_text('key=value\n')

            pkg = root / 'erhai-test-1.0-1-any.pkg.tar.zst'
            build_pkg_tar_zst(
                stage,
                pkg,
                pkgname='erhai-test',
                pkgver='1.0-1',
                pkgdesc='Test package for pacman parsing',
                arch='any',
                epoch=1700000000,
                depends=('systemd', 'python'),
                provides=('erhai-virtual',),
                install_script='post_install() {\n  echo installed\n}\n',
            )
            self.assertTrue(pkg.is_file())
            info = subprocess.check_output(['pacman', '-Qpi', str(pkg)], text=True)
            self.assertIn('erhai-test', info)
            self.assertIn('1.0-1', info)
            self.assertIn('erhai-virtual', info)
            files = subprocess.check_output(['pacman', '-Qpl', str(pkg)], text=True)
            self.assertIn('erhai-test /usr/bin/erhai-test', files)
            self.assertIn('erhai-test /etc/erhai/test.conf', files)

    def test_build_pkgs_produces_valid_arch_packages(self):
        version = (REPO / 'packaging/VERSION').read_text().strip().splitlines()[-1]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'pkgs'
            subprocess.run(
                [
                    sys.executable,
                    str(REPO / 'tools/build-pkgs.py'),
                    '--release-version',
                    version,
                    '--output',
                    str(out),
                    '--only',
                    'erhai-firmware',
                    '--only',
                    'erhai-display-power',
                    '--only',
                    'erhai-device-support',
                    '--only',
                    'erhai-video-defaults',
                    '--only',
                    'erhai-release-notifier',
                    '--only',
                    'erhai-debug',
                ],
                check=True,
            )
            pkgs = sorted(out.glob('*.pkg.tar.zst'))
            self.assertEqual(len(pkgs), 6)
            for pkg in pkgs:
                files = subprocess.check_output(['pacman', '-Qpl', str(pkg)], text=True)
                self.assertNotIn('/usr/sbin/', files, f'{pkg.name} must not ship /usr/sbin/')

            support = next(out.glob('erhai-device-support-*.pkg.tar.zst'))
            support_info = subprocess.check_output(['pacman', '-Qpi', str(support)], text=True)
            for dep in (
                'python-numpy',
                'gst-python',
                'gtk4',
                'libcamera',
                'gst-plugin-libcamera',
                'gst-plugin-gtk4',
            ):
                self.assertIn(dep, support_info)
            support_files = subprocess.check_output(['pacman', '-Qpl', str(support)], text=True)
            for expected in (
                '/usr/bin/erhai-cover',
                '/usr/bin/erhai-bt-address',
                '/usr/bin/erhai-wifi-address',
                '/usr/bin/erhai-switch',
                '/usr/bin/switch-common.sh',
                '/usr/bin/erhai-switch-install-linux-images',
                '/usr/lib/systemd/system/erhai-pen.service',
                '/usr/lib/systemd/system/tablet-charge-events.service',
                '/usr/lib/systemd/system/tablet-charge-sample.timer',
                '/usr/lib/systemd/logind.conf.d/95-tablet-charge.conf',
                '/usr/lib/sysctl.d/50-erhai-uclamp.conf',
                '/usr/libexec/erhai-focus-camera',
                '/usr/libexec/erhai-pen-connect',
                '/usr/lib/udev/hwdb.d/90-erhai-pencil-button.hwdb',
                '/usr/lib/systemd/system/bluetooth.service.d/10-erhai-experimental.conf',
                '/usr/lib/systemd/system/erhai-pen.service.d/10-state-dir.conf',
                '/etc/xdg/powerdevilrc',
                '/etc/xdg/kscreenlockerrc',
                '/etc/xdg/kcm-about-distrorc',
                '/etc/chrony.d/90-erhai-nts-bootstrap.conf',
                '/usr/share/mainline-release/version',
            ):
                self.assertIn(expected, support_files)
            for retired in (
                '/usr/bin/erhai-power-key',
                '/usr/lib/systemd/system/erhai-power-key@.service',
                '/usr/lib/udev/rules.d/82-erhai-power-key.rules',
                '/usr/lib/systemd/system-sleep/erhai-suspend-cycle.sh',
                '/usr/share/gdm/dconf/50-erhai-device-settings',
                '/usr/share/gnome-settings-daemon/ambient-brightness-curve',
                '/usr/lib/tmpfiles.d/erhai-kernel-retention.conf',
            ):
                self.assertNotIn(retired, support_files)
            self.assertNotIn('piano-osk-guard', support_files)
            self.assertNotIn('flash-kernel', support_files)

            display_power = next(out.glob('erhai-display-power-*.pkg.tar.zst'))
            dp_files = subprocess.check_output(['pacman', '-Qpl', str(display_power)], text=True)
            self.assertIn('/usr/share/doc/erhai-display-power/copyright', dp_files)
            self.assertNotIn('erhai-display-power-mode', dp_files)

            audio_install = REPO / 'packaging/install-scripts/erhai-audio.install'
            subprocess.run(['bash', '-n', str(audio_install)], check=True)
            self.assertIn('systemctl --global enable erhai-speaker-rotation.service', audio_install.read_text())


if __name__ == '__main__':
    unittest.main()
