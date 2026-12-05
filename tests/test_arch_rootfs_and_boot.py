# SPDX-License-Identifier: GPL-2.0-only
"""Tests for Arch rootfs assembly inputs, shell syntax, and boot debug injection."""
import contextlib
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tools'))

from lib.arch_pkg import build_pkg_tar_zst  # noqa: E402
from lib.arch_workspace import extract_deb_member, extract_deb_tree  # noqa: E402

spec = importlib.util.spec_from_file_location('arch_rootfs', REPO / 'tools/build-arch-rootfs.py')
rootfs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rootfs)

boot_spec = importlib.util.spec_from_file_location('arch_boot', REPO / 'tools/build-mainline-boot.py')
boot = importlib.util.module_from_spec(boot_spec)
boot_spec.loader.exec_module(boot)


class ArchRootfsAndBootTest(unittest.TestCase):
    def test_shell_scripts_pass_syntax_check(self):
        for rel in (
            'initramfs/init-ncm',
            'tools/build-initramfs.sh',
            'tools/build-kernel.sh',
            'tools/lib/arch-rootfs.sh',
            'tools/lib/install-images.sh',
        ):
            shell = 'sh' if rel == 'initramfs/init-ncm' else 'bash'
            subprocess.run([shell, '-n', str(REPO / rel)], check=True)

    def test_init_ncm_supports_arch_debug_pkg(self):
        text = (REPO / 'initramfs/init-ncm').read_text()
        self.assertIn('/usr/lib/erhai/debug/erhai-debug.pkg.tar.zst', text)
        self.assertIn('pacman -U --noconfirm', text)
        self.assertIn('arm_recovery()', text)
        self.assertIn('86400', text)

    def test_build_execution_command_preserves_quoted_args(self):
        cmd, name = rootfs.build_execution_command(
            mode='podman',
            runtime_bin='/usr/bin/podman',
            host_image='docker.io/library/archlinux:latest',
            work_out=Path('/tmp/work'),
            tarball=Path('/tmp/ArchLinuxARM-aarch64-latest.tar.gz'),
            assembly_script=Path('/tmp/assemble.sh'),
            jobs=8,
            username='erhai',
            password='secret',
            hostname='erhai',
            mirrors=['https://m1/$arch/$repo', 'https://m2/$arch/$repo'],
            packages=['base', 'plasma-desktop'],
        )
        self.assertTrue(name.startswith('erhai-arch-rootfs-'))
        self.assertEqual(cmd[-2], 'https://m1/$arch/$repo https://m2/$arch/$repo')
        self.assertEqual(cmd[-1], 'base plasma-desktop')

    def test_refuses_mismatched_tarball_md5_before_container(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tarball = base / 'ArchLinuxARM-aarch64-latest.tar.gz'
            tarball.write_bytes(b'corrupt tarball')
            (base / 'ArchLinuxARM-aarch64-latest.tar.gz.md5').write_text(
                '00000000000000000000000000000000  ArchLinuxARM-aarch64-latest.tar.gz\n'
            )
            argv = [
                'build-arch-rootfs.py',
                '--tarball',
                str(tarball),
                '--device-pkg',
                'unused.pkg.tar.zst',
                '--output',
                str(base / 'out'),
            ]
            with (
                mock.patch.object(sys, 'argv', argv),
                mock.patch.object(rootfs.subprocess, 'run') as run_cmd,
                contextlib.redirect_stderr(io.StringIO()) as stderr,
                self.assertRaises(SystemExit) as raised,
            ):
                rootfs.main()
            self.assertEqual(raised.exception.code, 2)
            self.assertIn('does not match', stderr.getvalue())
            run_cmd.assert_not_called()

    def test_boot_builder_accepts_arch_debug_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / 'stage'
            (stage / 'usr/lib/systemd/system').mkdir(parents=True)
            (stage / 'usr/lib/systemd/system/erhai-debug.service').write_text('[Unit]\n')
            pkg = root / 'erhai-debug-0.10.2-1-any.pkg.tar.zst'
            build_pkg_tar_zst(
                stage,
                pkg,
                pkgname='erhai-debug',
                pkgver='0.10.2-1',
                pkgdesc='Debug package',
                arch='any',
            )
            meta = boot.read_debug_package_meta(pkg)
            self.assertEqual(meta['version'], '0.10.2-1')
            self.assertEqual(meta['path'], '/usr/lib/erhai/debug/erhai-debug.pkg.tar.zst')
            blob = boot.carried_package(pkg, meta['carried'])
            self.assertGreater(len(blob), 0)

    def test_extract_deb_member_with_bsdtar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload_dir = root / 'payload'
            (payload_dir / 'usr/bin').mkdir(parents=True)
            (payload_dir / 'usr/bin/busybox').write_bytes(b'BUSYBOX_BINARY_STUB')
            data_tar = root / 'data.tar.xz'
            subprocess.run(['bsdtar', '-cJf', str(data_tar), '-C', str(payload_dir), '.'], check=True)
            deb_bin = root / 'debian-binary'
            deb_bin.write_text('2.0\n')
            deb = root / 'test.deb'
            subprocess.run(['ar', 'rc', str(deb), str(deb_bin), str(data_tar)], check=True)

            out = root / 'extracted-busybox'
            with mock.patch('lib.arch_workspace.shutil.which', side_effect=lambda x: None if x == 'dpkg-deb' else f'/usr/bin/{x}'):
                extract_deb_member(deb, 'usr/bin/busybox', out)
            self.assertEqual(out.read_bytes(), b'BUSYBOX_BINARY_STUB')

    def test_extract_deb_tree_with_bsdtar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload_dir = root / 'payload'
            (payload_dir / 'usr/lib/test').mkdir(parents=True)
            (payload_dir / 'usr/lib/test/libfoo.so').write_bytes(b'ELF_STUB')
            data_tar = root / 'data.tar.xz'
            subprocess.run(['bsdtar', '-cJf', str(data_tar), '-C', str(payload_dir), '.'], check=True)
            deb_bin = root / 'debian-binary'
            deb_bin.write_text('2.0\n')
            deb = root / 'test.deb'
            subprocess.run(['ar', 'rc', str(deb), str(deb_bin), str(data_tar)], check=True)

            dest = root / 'sysroot'
            with mock.patch('lib.arch_workspace.shutil.which', side_effect=lambda x: None if x == 'dpkg-deb' else f'/usr/bin/{x}'):
                extract_deb_tree(deb, dest)
            self.assertEqual((dest / 'usr/lib/test/libfoo.so').read_bytes(), b'ELF_STUB')

    def test_native_execution_command_sets_work_dir(self):
        cmd, name = rootfs.build_execution_command(
            mode='native',
            runtime_bin=None,
            host_image='docker.io/library/archlinux:latest',
            work_out=Path('/tmp/work-native'),
            tarball=Path('/tmp/ArchLinuxARM-aarch64-latest.tar.gz'),
            assembly_script=Path('/tmp/assemble.sh'),
            jobs=4,
            username='erhai',
            password='secret',
            hostname='erhai',
            mirrors=['https://m1/$arch/$repo'],
            packages=['base'],
        )
        self.assertIsNone(name)
        self.assertIn('WORK_DIR=/tmp/work-native', cmd)

    def test_patches_only_kernel_and_local_install_tools_used(self):
        self.assertTrue((REPO / 'tools/lib/install_tools.py').is_file())
        self.assertFalse((REPO / 'patches/tools').exists())
        kernel_patches = sorted((REPO / 'patches/kernel').glob('*.patch'))
        self.assertGreaterEqual(len(kernel_patches), 1)
        ignored = subprocess.run(
            ['git', '-C', str(REPO), 'check-ignore', str(kernel_patches[0])],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(ignored.returncode, 0, 'patches/kernel/*.patch must not be gitignored')

        resolved = subprocess.check_output(
            [
                sys.executable,
                '-c',
                'import importlib.util, pathlib, sys; '
                f'sys.path.insert(0, {str(REPO / "tools")!r}); '
                f'spec = importlib.util.spec_from_file_location("arch_install", {str(REPO / "tools/install.py")!r}); '
                'mod = importlib.util.module_from_spec(spec); '
                'spec.loader.exec_module(mod); '
                'print(pathlib.Path(mod.ext2simg.__code__.co_filename).resolve())',
            ],
            text=True,
        ).strip()
        self.assertEqual(Path(resolved), (REPO / 'tools/lib/install_tools.py').resolve())

    def test_desktop_source_includes_camera_gstreamer_plugins(self):
        import json

        data = json.loads((REPO / 'packaging/arch-desktop/source.json').read_text())
        packages = set(data['packages'])
        self.assertIn('gst-plugin-libcamera', packages)
        self.assertIn('gst-plugin-gtk4', packages)


if __name__ == '__main__':
    unittest.main()
