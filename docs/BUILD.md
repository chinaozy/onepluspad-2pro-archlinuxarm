# Arch Linux ARM + KDE Plasma 6 构建指南

本文档说明如何在 Linux（Arch Linux x86_64 推荐）主机上，基于同级上游仓库 `../onepluspad-2pro-mainline`（当前基线 **`v1.0.2`**）构建适用于一加平板 2 Pro（OPD2413 / `erhai`）的 Arch Linux ARM + KDE Plasma 6 软件包、启动镜像及根文件系统。

## 1. 主机环境依赖

- Git、Python 3.11+、GNU Make、Bash、M4、`alsa-utils`（`alsatplg`）
- Cross 工具链：`aarch64-linux-gnu-gcc`、`aarch64-linux-gnu-binutils`
- 内核构建依赖：`bc`、`bison`、`flex`、`openssl`、`libelf`、`kmod`、`dtc`、`pahole`（上游 `v1.0.2` 启用 BTF 类型信息生成必需）、`libxml2-legacy`（供上游钉死的 LLVM 18 / `bindgen` 动态链接使用）、`ccache`（可选）
- 打包与编译：`meson`、`ninja`、`patch`、`pkgconf`、`python-mako`、`python-yaml`、`glslang`、`zstd`、`libarchive`（`bsdtar`）、`squashfs-tools`、`e2fsprogs`
- ARM64 用户态执行（构建 `erhai-sensors` 与装配 `rootfs.squashfs` 必需）：
  - `qemu-user-static` 与 `qemu-user-static-binfmt`（确保 `/proc/sys/fs/binfmt_misc/qemu-aarch64` 已注册）
  - 容器运行时：`podman`（推荐 rootless）或 `docker`，也可使用本机 `unshare`（`--runner native`）
- 刷机工具：`android-tools`（`adb`、`fastboot`）

在 Arch Linux 主机上可参考安装：

```sh
sudo pacman -S --needed git python base-devel bc bison flex openssl libelf kmod dtc \
  pahole libxml2-legacy m4 alsa-utils meson ninja patch pkgconf python-mako python-yaml \
  glslang zstd libarchive squashfs-tools e2fsprogs aarch64-linux-gnu-gcc \
  qemu-user-static qemu-user-static-binfmt podman android-tools
sudo systemctl restart systemd-binfmt
```

## 2. 目录布局与源码准备

默认约定本仓库与上游 `onepluspad-2pro-mainline` 位于同一父目录（可用 `ERHAI_UPSTREAM` 覆盖上游路径，用 `ERHAI_WORKSPACE` 指定工作区）：

```text
erhai-linux/
  onepluspad-2pro-mainline/      # 上游仓库（保持 main 干净）
  onepluspad-2pro-archlinuxarm/  # 本仓库
    kernel/linux/                # 按上游 kernel/source.json 钉死提交并应用 patches/kernel/*.patch 的内核源码
    patches/kernel/              # 仅保留内核补丁（0001-0004）
    cache/                       # 下载与解包的构建缓存（含 tools/rust-toolchain）
    out/                         # 构建产物
```

检出匹配的内核源码、应用下游内核补丁并准备全部输入（包括上游 `kernel/rust-toolchain.json` 钉死的 Rust 工具链）：

```sh
cd onepluspad-2pro-archlinuxarm
git clone --filter=blob:none https://github.com/yzddmr6/linux-sm8750.git kernel/linux
kernel_commit=$(python3 -c 'import json; print(json.load(open("../onepluspad-2pro-mainline/kernel/source.json"))["kernel"]["commit"])')
git -C kernel/linux checkout "$kernel_commit"

# 应用本仓库 patches/kernel/ 下的全部内核补丁（0001-0004）
git -C kernel/linux am "$PWD"/patches/kernel/*.patch

# 准备基础工具、原厂启动输入与 Rust 内核工具链；加上 --desktop 同时下载并校验 ArchLinuxARM-aarch64-latest.tar.gz
python3 tools/prepare-inputs.py --desktop
```

> [!NOTE]
> - `patches/` 目录**仅保留内核补丁**；`tools/build-kernel.sh` 要求 `kernel/linux` 为已提交且无未跟踪/未暂存修改的干净 Git 树，因此请使用 `git am` 应用补丁（已默认导出 `ALLOW_UNPINNED_KERNEL=1`）。
> - **临时工作区复用本地内核仓库**：若在已有 `--filter=blob:none` 的 `kernel/linux` 上新建隔离 `ERHAI_WORKSPACE` 构建，**勿使用 `git clone --shared`**（会禁用延迟获取并触发全量对象重打包，耗时且占用数 GiB 内存），应改用 `git -C kernel/linux worktree add --detach "$ERHAI_WORKSPACE/kernel/linux" "$kernel_commit"`，再执行 `git -C "$ERHAI_WORKSPACE/kernel/linux" am "$PWD"/patches/kernel/*.patch`；测试完毕后用 `git -C kernel/linux worktree remove --force "$ERHAI_WORKSPACE/kernel/linux"` 清理。
> - 如需使用国内镜像加速下载 Arch Linux ARM tarball，可传入 `--mirror-url`（例如中山大学镜像 `https://mirror.sysu.edu.cn/archlinuxarm/os/ArchLinuxARM-aarch64-latest.tar.gz`，或清华/北外镜像）。
> - 若宿主机配置了 `HTTP_PROXY`/`HTTPS_PROXY` 代理访问海外源码，拉取国内镜像时建议先 `env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY` 或设置 `no_proxy`（包含 `mirror.sysu.edu.cn,mirrors.bfsu.edu.cn,mirrors.ustc.edu.cn`），避免国内镜像走代理严重限速或超时。
> - 若仅做无内核输入检查，可向 `prepare-inputs.py` 传入 `--skip-rust-toolchain`。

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
RELEASE_VERSION=$(grep -vE '^\s*(#|$)' packaging/VERSION)
python3 tools/build-pkgs.py --release-version "$RELEASE_VERSION" \
  --output out/arch-device-packages \
  --kernel-out "$PWD/out/kernel" \
  --dtb "$PWD/out/abl-dtb/erhai-abl.dtb" \
  --initramfs "$PWD/out/initramfs/initramfs-ncm.cpio.gz" \
  --avb-key keys/boot.pem \
  --avbtool "$PWD/cache/tools/avbtool.py"
```

如需构建含 USB NCM 调试通道的开发包（用于首次 RAM 启动引导），额外加入 `--debug`。上游已升级为基于 Dropbear 的密钥认证 SSH 服务（默认端口 22）：

```sh
python3 tools/build-pkgs.py --only erhai-debug --output out/arch-debug-package
```

构建 RAM 启动镜像后，可通过 `tools/authorize-setup-ssh.py` 将宿主机 Ed25519 公钥注入启动镜像（若 `~/.ssh/id_ed25519` 设有口令，请在测试前先执行 `ssh-add ~/.ssh/id_ed25519` 加载到代理，或另行生成无口令的临时密钥 `ssh-keygen -t ed25519 -f keys/setup-ssh -N ''`）：

```sh
python3 tools/authorize-setup-ssh.py out/ram-desktop/boot-mainline.img ~/.ssh/id_ed25519.pub out/ram-desktop/boot-mainline-auth.img
```

## 4. 构建图形驱动、VA-API 与传感器软件包

> [!TIP]
> 若宿主机同时启用了 `HTTP_PROXY`/`HTTPS_PROXY` 下载 GitHub/Mesa3D 源码，建议同时导出 `no_proxy=mirror.sysu.edu.cn,mirrors.bfsu.edu.cn,mirrors.ustc.edu.cn` 与同名大写 `NO_PROXY`，确保构建根内的 `pacman` 直连国内 Arch Linux ARM 镜像。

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

输出产物为 `out/desktop-root/rootfs.squashfs` 与 `out/desktop-root/manifest.json`，格式与上游保持一致。默认容器模式会透传宿主机代理环境变量；若宿主机已安装 `squashfs-tools`、`e2fsprogs`、`zstd`、`libarchive` 并注册 `qemu-aarch64` binfmt（搭配 `podman` 提供 `podman unshare` 完整 subuid 映射），推荐使用 `--runner native` 直接在本机 `unshare` 中装配，可省去容器镜像内的宿主软件包更新与下载。

## 6. 离线校验与单元测试

在提交或打包前，建议运行全量离线单元测试与语法检查：

```sh
python3 -m unittest discover -s tests -v
```

## 7. RAM 临时启动与安装到 `linux_rootfs` / `linux_data`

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
- 如需自定义比例，可在平板 RAM 桌面中传入 `--android-gib` 与 `--root-gib`（不小于 `16 GiB` Android / `24 GiB` Linux 根分区 / `8 GiB` Linux 数据分区，其中 `--android-gib 16` 可为仅 Linux 留出最大空间）。

在主机上导出工具并开启分段 HTTP 服务（首次分区与切换流程其余步骤与上游 `../onepluspad-2pro-mainline/docs/FLASHING.md` 相同）：

```sh
ln -sf "$PWD/tools/prepare-dualboot.py" out/desktop-root/prepare-dualboot.py
mkdir -p out/desktop-root/rootfs.squashfs.parts
split -b 64M -d out/desktop-root/rootfs.squashfs out/desktop-root/rootfs.squashfs.parts/part
python3 -m http.server 8088 --bind 0.0.0.0 --directory out/desktop-root
```

在平板端备份当前启动三件套后进入 Fastboot：
> [!IMPORTANT]
> **ColorOS 17 注意事项**：ColorOS 17 默认禁用了传统 Bootloader `fastboot` 模式（`adb reboot bootloader` 不可用），通过 `adb reboot fastboot` 进入的 **`fastbootd`**（`is-userspace: yes`）仅支持分区操作（如 `fastboot erase userdata`/`metadata`/`frp` 等），会拒绝 `fastboot boot`（`FAILED (remote: 'Unrecognized command boot')`）。
> **恢复 `fastboot` 方法**：ColorOS 17 用户需通过刷入 **`16.0.10.600(CN01)` C.35 版本的 `abl` 分区**，或进行官方 **“深度测试”** 解锁以恢复完整 Bootloader `fastboot` 功能，随后方可执行下述 `fastboot boot` 无刷写 RAM 临时引导。

随后执行 `fastboot boot out/ram-desktop/boot-mainline-auth.img`。平板端枚举出 USB NCM 网卡后，在主机通过 `ip -br link` 找到新增网卡接口（若 NetworkManager 未自动连接，可执行 `nmcli device connect <USB_IFACE>` 通过内置 `udhcpd` 自动获取 `192.168.77.10/24`，或手动 `sudo ip address replace 192.168.77.10/24 dev <USB_IFACE>`）。待 RAM 桌面就绪后通过 `ssh root@192.168.77.2` 获取并执行（**应用前请先备份 `/run/erhai-gpt-backup.*` 到电脑，应用 `--erase-android` 后须在 Fastboot / `fastbootd` 擦除 `userdata`、`metadata` 与 `frp`**；双系统分区与安装现已解除电量限制，任何电量均可操作；另注：纯 RAM 模式下因尚未导入本机传感器校准，开机后 `erhai-sensors-gate.service` 处于失败状态属正常现象，写入双系统分区时会自动导入）：

```sh
/usr/bin/busybox wget -O /run/prepare-dualboot.py http://192.168.77.10:8088/prepare-dualboot.py
python3 /run/prepare-dualboot.py
# 将 /run/erhai-gpt-backup.bin 与 .json 备份到电脑后再应用（若未恢复 Bootloader fastboot 可改用 reboot fastboot）：
python3 /run/prepare-dualboot.py --erase-android && reboot bootloader
```

### 安装至已划分双系统分区的平板

与上游流程完全一致，使用本仓库适配后的 `tools/install.py`（已内置 `bsdtar` 解包与 `rpath-link` 支持的 `tools/lib/install_tools.py`，默认自动优先使用 `podman unshare` / `unshare` + `squashfs-tools`/`e2fsprogs`，缺失时回退容器）：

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
> 自上游 v1.0.0 起，`erhai-display-power` 已退役为过渡空包，显示电源管理直接使用原生 KWin Wayland DPMS 熄屏路径，不再需要切换 `compat`/`standard` 模式。
