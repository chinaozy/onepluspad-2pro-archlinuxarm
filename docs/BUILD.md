# Arch Linux ARM + KDE Plasma 6 构建指南

本文档说明如何在 Linux（Arch Linux x86_64 推荐）主机上，基于同级上游仓库 `../onepluspad-2pro-mainline` 构建适用于一加平板 2 Pro（OPD2413 / `erhai`）的 Arch Linux ARM + KDE Plasma 6 软件包、启动镜像及根文件系统。

## 1. 主机环境依赖

- Git、Python 3.11+、GNU Make、Bash、M4、`alsa-utils`（`alsatplg`）
- Cross 工具链：`aarch64-linux-gnu-gcc`、`aarch64-linux-gnu-binutils`
- 内核构建依赖：`bc`、`bison`、`flex`、`openssl`、`libelf`、`kmod`、`dtc`、`ccache`（可选）
- 打包与编译：`meson`、`ninja`、`patch`、`pkgconf`、`python-mako`、`python-yaml`、`glslang`、`zstd`、`libarchive`（`bsdtar`）、`squashfs-tools`、`e2fsprogs`
- ARM64 用户态执行（构建 `erhai-sensors` 与装配 `rootfs.squashfs` 必需）：
  - `qemu-user-static` 与 `qemu-user-static-binfmt`（确保 `/proc/sys/fs/binfmt_misc/qemu-aarch64` 已注册）
  - 容器运行时：`podman`（推荐 rootless）或 `docker`，也可使用本机 `unshare`
- 刷机工具：`android-tools`（`adb`、`fastboot`）

在 Arch Linux 主机上可参考安装：

```sh
sudo pacman -S --needed git python base-devel bc bison flex openssl libelf kmod dtc \
  m4 alsa-utils meson ninja patch pkgconf python-mako python-yaml glslang zstd \
  libarchive squashfs-tools e2fsprogs aarch64-linux-gnu-gcc \
  qemu-user-static qemu-user-static-binfmt podman android-tools
sudo systemctl restart systemd-binfmt
```

## 2. 目录布局与源码准备

默认约定本仓库与上游 `onepluspad-2pro-mainline` 位于同一父目录（可用 `ERHAI_UPSTREAM` 覆盖上游路径，用 `ERHAI_WORKSPACE` 指定工作区）：

```text
erhai-linux/
  onepluspad-2pro-mainline/      # 上游仓库（保持 main 干净）
  onepluspad-2pro-archlinuxarm/  # 本仓库
    kernel/linux/                # 按上游 kernel/source.json 钉死提交的内核源码
    cache/                       # 下载与解包的构建缓存
    out/                         # 构建产物
```

检出匹配的内核源码并准备输入：

```sh
cd /data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm
git clone --filter=blob:none https://github.com/yzddmr6/linux-sm8750-erhai.git kernel/linux
kernel_commit=$(python3 -c 'import json; print(json.load(open("../onepluspad-2pro-mainline/kernel/source.json"))["kernel"]["commit"])')
git -C kernel/linux checkout "$kernel_commit"

# 准备基础工具与原厂启动输入；加上 --desktop 同时下载并校验 ArchLinuxARM-aarch64-latest.tar.gz
python3 tools/prepare-inputs.py --desktop
```

> 如需使用国内镜像加速下载 Arch Linux ARM tarball，可传入 `--mirror-url`（例如清华大学或北外镜像的 `ArchLinuxARM-aarch64-latest.tar.gz` 地址）。

## 3. 构建内核、Initramfs 与设备软件包

```sh
# 1. 编译内核与模块
OUT_DIR="$PWD/out/kernel" tools/build-kernel.sh

# 2. 构建 Arch 版 NCM initramfs
PROFILE=ncm OUT_DIR="$PWD/out/initramfs" \
  GEN_INIT_CPIO="$PWD/out/kernel/scripts/gen_init_cpio" tools/build-initramfs.sh

# 3. 重建 ABL 兼容设备树
python3 tools/build-erhai-abl-symbols.py --output out/abl-dtb \
  --mainline-dtb "$PWD/out/kernel/arch/arm64/boot/dts/qcom/sm8750-erhai.dtb" \
  --dtc "$PWD/out/kernel/scripts/dtc/dtc" \
  --vendor-boot "$PWD/cache/stock-c34/images/vendor_boot.img" \
  --dtbo-img "$PWD/cache/stock-c34/images/dtbo.img"

# 4. 生成或复用 AVB 签名密钥（勿提交至 Git）
mkdir -p keys
test -f keys/boot.pem || openssl genpkey -algorithm RSA \
  -pkeyopt rsa_keygen_bits:4096 -out keys/boot.pem

# 5. 构建基础 Arch 设备软件包与内核镜像包（.pkg.tar.zst）
RELEASE_VERSION=$(cat packaging/VERSION)
python3 tools/build-pkgs.py --release-version "$RELEASE_VERSION" \
  --output out/arch-device-packages \
  --kernel-out "$PWD/out/kernel" \
  --dtb "$PWD/out/abl-dtb/erhai-abl.dtb" \
  --initramfs "$PWD/out/initramfs/initramfs-ncm.cpio.gz" \
  --avb-key keys/boot.pem \
  --avbtool "$PWD/cache/tools/avbtool.py"
```

如需构建含 USB NCM 调试通道的开发包（用于首次 RAM 启动引导），额外加入 `--debug`。上游现已升级为基于 Dropbear 的密钥认证 SSH 服务（默认端口 22）：

```sh
python3 tools/build-pkgs.py --only erhai-debug --output out/arch-debug-package
```

构建 RAM 启动镜像后，可通过 `tools/authorize-setup-ssh.py` 将宿主机 Ed25519 公钥注入启动镜像：

```sh
python3 tools/authorize-setup-ssh.py out/ram-desktop/boot-mainline.img ~/.ssh/id_ed25519.pub out/ram-desktop/boot-mainline-auth.img
```

## 4. 构建图形驱动、VA-API 与传感器软件包

```sh
# 1. Mesa 26.2.6 (Adreno 830 补丁集 + GLVND) -> out/arch-mesa-packages/erhai-mesa-*.pkg.tar.zst
python3 tools/build-mesa.py --output out/arch-mesa-packages

# 2. Qualcomm Iris VA-API (/usr/lib/dri/) -> out/arch-iris-vaapi/erhai-iris-vaapi-*.pkg.tar.zst
python3 tools/build-iris-vaapi.py --output out/arch-iris-vaapi

# 3. SSC 传感器栈 (需 qemu-aarch64 binfmt) -> out/arch-sensor-packages/erhai-sensors-*.pkg.tar.zst
python3 tools/build-sensors.py --output out/arch-sensor-packages
```

## 5. 装配 Arch Linux ARM + KDE Plasma 6 根文件系统

```sh
args=()
for pkg in \
  out/arch-device-packages/*.pkg.tar.zst \
  out/arch-mesa-packages/*.pkg.tar.zst \
  out/arch-iris-vaapi/*.pkg.tar.zst \
  out/arch-sensor-packages/*.pkg.tar.zst
do
  args+=(--device-pkg "$pkg")
done

python3 tools/build-arch-rootfs.py \
  --output out/desktop-root \
  --username erhai --password erhai \
  "${args[@]}"
```

输出产物为 `out/desktop-root/rootfs.squashfs` 与 `out/desktop-root/manifest.json`，格式与上游保持一致。

## 6. RAM 临时启动与安装到 `linux_rootfs` / `linux_data`

### 生成带调试通道的 RAM 启动镜像（用于首次分区或离线排查）

```sh
python3 tools/build-mainline-boot.py --output out/ram-desktop \
  --kernel-out "$PWD/out/kernel" \
  --dtb "$PWD/out/abl-dtb/erhai-abl.dtb" \
  --initramfs "$PWD/out/initramfs/initramfs-ncm.cpio.gz" \
  --profile desktop \
  --rootfs out/desktop-root/rootfs.squashfs \
  --rootfs-url http://192.168.77.10:8088/rootfs.squashfs \
  --debug-package out/arch-debug-package/erhai-debug-*.pkg.tar.zst \
  --cmdline-extra erhai.session=1800
```

### 首次准备双系统分区（兼容 256 GB 与 512 GB 原厂布局）

本仓库已提供适配 256 GB 与 512 GB OPD2413 的 `tools/prepare-dualboot.py`：
- **512 GB 机型**（默认）：Android `userdata` `200 GiB`、`linux_rootfs` `60 GiB`、其余空间分配给 `linux_data`。
- **256 GB 机型**（默认，`userdata` 约 `221.63 GiB`）：Android `userdata` `100 GiB`、`linux_rootfs` `40 GiB`、其余空间分配给 `linux_data`（约 `81.63 GiB`）。
- 如需自定义比例，可在平板 RAM 桌面中传入 `--android-gib` 与 `--root-gib`（不小于 `48 GiB` Android / `24 GiB` Linux 根分区 / `16 GiB` Linux 数据分区）。

在主机上导出工具并开启分段 HTTP 服务（首次分区与切换流程其余步骤与上游 `../onepluspad-2pro-mainline/docs/FLASHING.md` 相同）：

```sh
ln -sf "$PWD/tools/prepare-dualboot.py" out/desktop-root/prepare-dualboot.py
mkdir -p out/desktop-root/rootfs.squashfs.parts
split -b 64M -d out/desktop-root/rootfs.squashfs out/desktop-root/rootfs.squashfs.parts/part
python3 -m http.server 8088 --bind 0.0.0.0 --directory out/desktop-root
```

在平板端备份当前启动三件套后执行 `fastboot boot out/ram-desktop/boot-mainline-auth.img`，待 RAM 桌面就绪后通过 `ssh root@192.168.77.2` 获取并执行（**应用前请先备份 `/run/erhai-gpt-backup.*` 到电脑，应用 `--erase-android` 后须在 Fastboot 擦除 `userdata` 与 `metadata`**；双系统分区与安装现已解除电量限制，任何电量均可操作）：

```sh
/usr/bin/busybox wget -O /run/prepare-dualboot.py http://192.168.77.10:8088/prepare-dualboot.py
python3 /run/prepare-dualboot.py
# 将 /run/erhai-gpt-backup.bin 与 .json 备份到电脑后再应用：
python3 /run/prepare-dualboot.py --erase-android && reboot bootloader
```

### 安装至已划分双系统分区的平板

与上游流程完全一致，使用本仓库适配后的 `tools/install.py`（默认自动优先使用本机 `unshare` + `squashfs-tools`/`e2fsprogs` 或 `podman`/`docker`）：

```sh
device_serial=DEVICE_SERIAL
install_work="$PWD/out/install-device"
python3 tools/install.py --serial "$device_serial" --work "$install_work" --phase check-device
python3 tools/install.py --serial "$device_serial" --work "$install_work" --phase backup
python3 tools/install.py --serial "$device_serial" --work "$install_work" --phase prepare \
  --rootfs out/desktop-root/rootfs.squashfs
python3 tools/install.py --serial "$device_serial" --work "$install_work" --phase install --erase-linux
```

> [!NOTE]
> 安装后系统默认运行于 `compat` 显示电源模式（使用 `erhai-display-power` 控制 `bl_power`）。如需在平板上测试原生 KWin Wayland DPMS 熄屏路径，可在终端执行：
> `sudo erhai-display-power-mode standard --restart-powerdevil`
> 如需回退：`sudo erhai-display-power-mode compat --restart-powerdevil`。
