# Arch Linux ARM + KDE Plasma 6 for OnePlus Pad 2 Pro (`erhai`)

基于 [onepluspad-2pro-mainline](https://github.com/yzddmr6/onepluspad-2pro-mainline) 的硬件适配成果，为 **一加平板 2 Pro（OPD2413 / SM8750P）** 适配 **Arch Linux ARM（aarch64）+ KDE Plasma 6（Wayland）** 的完整构建与打包流程。

> [!IMPORTANT]
> 本项目复用同级目录 `../onepluspad-2pro-mainline` 中钉死的内核清单、固件集、原厂启动输入、AudioReach 拓扑源码、Mesa/Sensors/Iris-VAAPI 补丁集以及双系统切换与分区安装工具，保持上游 `main` 分支完整可同步。

## 架构设计对比

| 层级 | 上游 Ubuntu + GNOME | 本仓 Arch Linux ARM + KDE Plasma 6 |
|---|---|---|
| 基础根系统 | Ubuntu 26.04 ARM64 ISO squashfs + APT | `ArchLinuxARM-aarch64-latest.tar.gz` + `pacman` |
| 设备包格式 | `.deb` (`dpkg-deb` / `dpkg-shlibdeps`) | `.pkg.tar.zst` (`tools/build-pkgs.py` + `tools/lib/arch_pkg.py`) |
| 目录布局 | `/usr/sbin` + `/usr/lib/aarch64-linux-gnu/dri` | Arch usr-merge：全部二进制放入 `/usr/bin`，VA-API 驱动放入 `/usr/lib/dri` |
| 桌面环境 | GNOME Shell 50 + GDM + `piano-osk-guard` | KDE Plasma 6（Wayland）+ `plasma-login-manager` + `plasma-keyboard` |
| 电源键与锁屏 | `org.gnome.ScreenSaver` + `Mutter.DisplayConfig` | `org.freedesktop.ScreenSaver`（KScreenLocker）+ PowerDevil `PowerButtonAction=0` |
| 显示电源管理 | `gsd-backlight-compat.so` (`LD_PRELOAD`) | 默认 `compat`（`erhai-display-power` 控制 `bl_power` + `environment.d` 禁用 PowerDevil 空闲 DPMS）；可通过 `erhai-display-power-mode standard` 切换 KWin DPMS（`kscreen-doctor --dpms`） |
| Mesa 图形栈 | `/opt/piano/mesa-26.2.6`（`-Dglvnd=disabled`） | `/opt/piano/mesa-26.2.6`（**`-Dglvnd=enabled`**，注册 `00_piano_mesa.json` 与 `00_piano_freedreno.json` 以兼容 Qt6/KWin） |
| Firefox | `erhai-firefox`（替换 Snap 为 Mozilla APT） | Arch 原生 `firefox` + `erhai-video-defaults` 硬件解码预设 |
| 系统“关于”信息 | 重新编译 `gnome-control-center`（`erhai-settings`） | 原生 `/etc/xdg/kcm-about-distrorc` + `/usr/lib/erhai/about-device-info` |
| 更新提醒 | `dpkg --compare-versions` | `vercmp`（`pacman`）与纯 Python 版本比较后备 |
| 固件包冲突处理 | `erhai-firmware` | `conflicts`/`provides=('linux-firmware-qcom' 'linux-firmware-atheros')` |
| 双系统切换兼容 | `erhai.boot=mainline` + `/var/lib/erhai/switch/ubuntu` | **保持完全一致**，无需修改 Android 端 KernelSU 模块与 UFS 分区结构 |
| 手写笔与充电 | `erhai-pen` + `tablet-charge` | 原生 `erhai-pen.service` 自动连接 OnePlus Pencil + `tablet-charge-sample` 记录充电指标 |
| 调试通道与安全 | Dropbear SSH 密钥认证 | `erhai-debug` 提供 Dropbear SSH 密钥登录，支持 `tools/authorize-setup-ssh.py` 注入公钥 |
| 根文件系统检查 | `root-fsck` | `initramfs` 挂载读写根分区前执行 `root-fsck` 自检 |

## 目录结构

- `docs/BUILD.md`：完整构建流程说明
- `initramfs/init-ncm`：支持在 RAM 会话安装 `erhai-debug.pkg.tar.zst`（`pacman -U`）的 initramfs 入口
- `packaging/arch-desktop/source.json`：Arch Linux ARM rootfs 镜像来源与 KDE Plasma 6 软件包清单
- `packaging/erhai-display-power/`：KDE 版背光熄屏服务与 `erhai-display-power-mode`
- `packaging/erhai-device-support/`：KDE 版 `erhai-power-key`、PowerDevil/KScreenLocker/KInfoCenter 配置、systemd 单元与 udev 规则
- `packaging/erhai-release-notifier/`：基于 `vercmp` 的版本检查与桌面通知
- `packaging/install-scripts/`：各 Arch 软件包对应的 `.install` 生命周期钩子
- `tools/`：输入准备、内核/initramfs/启动镜像构建、Arch 打包、Mesa/Sensors/Iris-VAAPI 构建、Arch+KDE rootfs 装配与设备安装脚本
- `tests/`：离线单元测试套件

## 当前状态与边界

- **已完成**：全部 Arch Linux ARM + KDE Plasma 6 打包工具链、KDE 电源键/显示电源/更新提醒/桌面配置适配、initramfs/rootfs 装配流程及离线单元测试。
- **尚未实机验收**（需在 OPD2413 真机上验证）：`plasma-login-manager` 与 `plasma-keyboard` 触控体验、`kscreenlocker` 电源键锁屏休眠唤醒、`kscreen-doctor --dpms` 在 `standard` 模式下的熄屏/亮屏表现，以及 `/opt/piano/mesa-26.2.6` 在 `glvnd=enabled` 下运行 `kwin_wayland` 的实机渲染表现。
