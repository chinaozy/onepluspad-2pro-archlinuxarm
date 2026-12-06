# Arch Linux ARM + KDE Plasma 6 for OnePlus Pad 2 Pro (`erhai`)

基于 [onepluspad-2pro-mainline](https://github.com/yzddmr6/onepluspad-2pro-mainline)（当前对齐基线 **`v1.0.2`**）的硬件适配成果，为 **一加平板 2 Pro（OPD2413 / SM8750P）** 适配 **Arch Linux ARM（aarch64）+ KDE Plasma 6（Wayland）** 的完整构建与打包流程。

> [!IMPORTANT]
> 本项目复用同级目录 `../onepluspad-2pro-mainline` 中钉死的内核清单、固件集、原厂启动输入、AudioReach 拓扑源码、Mesa/Sensors/Iris-VAAPI 补丁集以及双系统切换与分区安装工具，保持上游 `main` 分支完整可同步。

## 架构设计对比

| 层级 | 上游 Ubuntu + GNOME (`v1.0.2`) | 本仓 Arch Linux ARM + KDE Plasma 6 |
| --- | --- | --- |
| 基础根系统 | Ubuntu 26.04 ARM64 ISO squashfs + APT | `ArchLinuxARM-aarch64-latest.tar.gz` + `pacman` |
| 设备包格式 | `.deb` (`dpkg-deb` / `dpkg-shlibdeps`) | `.pkg.tar.zst` (`tools/build-pkgs.py` + `tools/lib/arch_pkg.py`) |
| 目录布局 | `/usr/sbin` + `/usr/lib/aarch64-linux-gnu/dri` | Arch usr-merge：全部二进制放入 `/usr/bin`，VA-API 驱动放入 `/usr/lib/dri` |
| 桌面环境 | GNOME Shell 50 + GDM + `mutter` | KDE Plasma 6（Wayland）+ `plasma-login-manager` + `plasma-keyboard` |
| 电源键与锁屏 | GNOME Settings Daemon 原生接管 | KDE PowerDevil 原生接管（默认 `PowerButtonAction=64` 熄屏，由 KDE 系统设置控制）+ KScreenLocker |
| 显示电源管理 | GNOME 原生显示电源路径（`erhai-display-power` 已转为过渡空包） | 原生 KWin Wayland DPMS + `erhai-display-power` 空过渡包清理旧版覆写 |
| Mesa 图形栈 | `/opt/piano/mesa-26.2.6`（`-Dglvnd=disabled`） | `/opt/piano/mesa-26.2.6`（**`-Dglvnd=enabled`**，注册 `00_piano_mesa.json` 与 `00_piano_freedreno.json` 以兼容 Qt6/KWin） |
| 音频与旋转扬声器 | Mutter DBus 监听 | 6 功放/WCD9390 链路修复 + 竖屏 90°/270° 前后声道修正 + KDE KScreen / SensorProxy 旋转监听 |
| Firefox | `erhai-firefox`（替换 Snap 为 Mozilla APT） | Arch 原生 `firefox` + `erhai-video-defaults` 硬件解码预设 |
| 系统“关于”信息 | 重新编译 `gnome-control-center`（`erhai-settings`） | 原生 `/etc/xdg/kcm-about-distrorc` + `/usr/lib/erhai/about-device-info` |
| 更新提醒 | `dpkg --compare-versions` | `vercmp`（`pacman`）与纯 Python 版本比较后备 |
| 固件包冲突处理 | `erhai-firmware` | `conflicts`/`provides=('linux-firmware-qcom' 'linux-firmware-atheros')` |
| 双系统切换兼容 | `erhai.boot=mainline` + `/var/lib/erhai/switch/ubuntu` | **保持完全一致**，无需修改 Android 端 KernelSU 模块与 UFS 分区结构（支持 256 GB 与 512 GB 机型） |
| 手写笔与充电 | `erhai-pen` + `tablet-charge` | `cps8601`/`nt36536` 内核对齐补丁 + `erhai-pen-connect` BLE/GATT（`bluetoothd --experimental`）+ `90-erhai-pencil-button.hwdb`（侧键 `KEY_F21 -> KEY_F19`）+ `tablet-charge-sample` |
| 调试通道与安全 | Dropbear SSH 密钥认证 | `erhai-debug` 提供 Dropbear SSH 密钥登录，支持 `tools/authorize-setup-ssh.py` 注入公钥 |
| 根文件系统检查 | `root-fsck` | `initramfs` 挂载读写根分区前执行 `root-fsck` 自检（兼容 Arch `/usr/bin/e2fsck`） |

## 目录结构

- `docs/`：项目文档目录
  - [BUILD.md](docs/BUILD.md)：完整构建流程与干净环境准备指南
  - [ARCHLINUX_KDE_ADAPTATION.md](docs/ARCHLINUX_KDE_ADAPTATION.md)：Arch Linux ARM + KDE Plasma 6 架构差异报告
  - [SESSION_FIXES_AND_PATCHES.md](docs/SESSION_FIXES_AND_PATCHES.md)：下游移植修复与内核补丁规范文档
  - [STYLUS_ANALYSIS_AND_FIXES.md](docs/STYLUS_ANALYSIS_AND_FIXES.md)：一加智能手写笔（`OnePlus Pencil`，对应换皮 `OPPO Pencil 2`）全链路分析与修复技术文档
- `initramfs/`：Arch 版 `init-ncm`（支持 `pacman -U` 注入 `erhai-debug.pkg.tar.zst`、临时会话最长 86400s）与 `root-fsck`
- `packaging/`：Arch 设备软件包配置与构建元数据
  - `VERSION`：与上游 `v1.0.2` 对齐的发布版本号
  - `arch-desktop/source.json`：Arch Linux ARM rootfs 镜像来源与 KDE Plasma 6 软件包清单
  - `erhai-audio/`：旋转扬声器多声道矩阵（`config.json`）、KDE/SensorProxy 监听脚本（`erhai-speaker-rotation`）与用户服务预设
  - `erhai-device-support/`：PowerDevil / KScreenLocker / KInfoCenter 配置、BlueZ/erhai-pen drop-in、`erhai-pen-connect`、侧键 hwdb、`erhai-bt/wifi`、桌面切换入口
  - `erhai-release-notifier/`：基于 `vercmp` 的版本检查与桌面通知
  - `install-scripts/`：各 Arch 软件包（含空过渡包 `erhai-display-power`）对应的 `.install` 生命周期钩子
- `patches/kernel/`：仅保留面向 `kernel/linux` 的下游内核补丁（`0001`–`0007`，其余工具与用户空间适配均已直接合入本仓库）
- `tools/`：输入准备（含 Rust 内核工具链）、内核/initramfs/启动镜像构建、Arch 打包、Mesa/Sensors/Iris-VAAPI 构建、Arch+KDE rootfs 装配、`ext2simg` 构建及设备安装脚本
- `tests/`：离线单元测试套件

## 当前状态与边界

- **已完成并实机验证（基于上游 `v1.0.2` + 下游 7 个内核补丁）**：
  - 完整的 Arch Linux ARM + KDE Plasma 6 构建、打包、initramfs/rootfs 装配与 256 GB / 512 GB 双系统分区安装流程；
  - KDE Plasma 6 Wayland + `/opt/piano/mesa-26.2.6`（`glvnd=enabled`）桌面环境，PowerDevil 原生电源键响应与 KWin DPMS 熄屏/亮屏；
  - 6 功放扬声器与麦克风驱动链路、竖屏声道旋转方位及 KDE 屏幕旋转联动；
  - 一加智能手写笔（蓝牙名 `OnePlus Pencil`，海外未发售，对应换皮产品 `OPPO Pencil 2`）无线充电、停放唤醒、BLE/GATT 自动重连、`pen_type` 同步与侧键重映射（注：平板另支持一加智能手写笔 Pro / `OnePlus Stylo 2` / 换皮 `OPPO Pencil 2 Pro`，不同换皮型号与 Pro 笔尚未实机验证互通）；
  - 关机/重启 `hdmi-codec` 空指针保护，支持正常关机与重启。
- **后续演进方向**：随上游 `onepluspad-2pro-mainline` / `linux-sm8750` 版本更新持续同步。
