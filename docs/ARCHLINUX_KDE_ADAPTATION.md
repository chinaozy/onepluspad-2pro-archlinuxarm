# OnePlus Pad 2 Pro (`erhai`) 适配 Arch Linux ARM + KDE Plasma 差异与架构报告

本报告系统性归纳整理了本项目为在 **一加平板 2 Pro（OnePlus Pad 2 Pro / 研发代号 `erhai` / 型号 OPD2413 / 高通骁龙 8 至尊版 SM8750P）** 上适配 **Arch Linux ARM（aarch64）+ KDE Plasma 6（Wayland）** 所实施的工程架构改造与变更，详细对比了与上游基础项目（[onepluspad-2pro-mainline](https://github.com/yzddmr6/onepluspad-2pro-mainline)，基于 Ubuntu 26.04 + GNOME）的关键差异。

---

## 1. 架构改造与关键差异全景

| 架构层级 | 上游项目（Ubuntu + GNOME） | 本工作区（Arch Linux ARM + KDE Plasma 6） | 核心技术差异与适配原因 |
|---|---|---|---|
| **基础根文件系统** | Ubuntu 26.04 aarch64 ISO + squashfs | `ArchLinuxARM-aarch64-latest.tar.gz` 纯净 bootstrap | 切换为 Arch Linux ARM 滚动发行版，解构 Debian 系列 debootstrap 逻辑，建立 Arch 专属 rootfs 组装管线。 |
| **软件包管理与格式** | Debian `.deb`（`dpkg-deb`, `dpkg-shlibdeps`） | Arch `.pkg.tar.zst`（`tools/lib/arch_pkg.py` + `pacman`） | 自研 `arch_pkg.py`，实现全自动 ELF 依赖解析、Arch 官方包名映射、`.PKGINFO` 元数据生成与 Zstandard 高压缩打包。 |
| **系统目录布局** | 经典 Debian FHS：`/usr/sbin`，`/usr/lib/aarch64-linux-gnu` | 严格遵守 Arch **Usr-Merge** 规范 | 所有管理工具统一存放在 `/usr/bin`；VA-API 动态驱动由 `/usr/lib/aarch64-linux-gnu/dri` 调整至 `/usr/lib/dri`。 |
| **桌面环境** | GNOME Shell 50 + GDM + `mutter` | **KDE Plasma 6 (Wayland) + SDDM** | 针对触控与大屏平板优化 KDE Plasma 6 原生 Wayland 会话，搭配 `plasma-login-manager` 与 `plasma-keyboard`。 |
| **Mesa 图形栈** | `/opt/piano/mesa-26.2.6`（`-Dglvnd=disabled`） | `/opt/piano/mesa-26.2.6`（**`-Dglvnd=enabled`**） | **Qt6 / KWin 强依赖 `libglvnd`**。启用 glvnd 并注入 `00_piano_mesa.json` 和 `00_piano_freedreno.json` ICD 配置，保证 Wayland 合成器正常硬件加速。 |
| **显示电源与息屏管理** | `gsd-backlight-compat.so` (LD_PRELOAD) | `erhai-display-power`（支持 `compat` 与 `standard` 模式） | 适配 PowerDevil 与 KWin 的 Wayland 状态控制。默认 `compat` 模式接管底层 `bl_power`，并可通过模式命令切换 KWin 原生 DPMS。 |
| **电源按键与锁屏响应** | 监听 GNOME ScreenSaver 与 Mutter DBus | 监听 `org.freedesktop.ScreenSaver` (KScreenLocker) | 适配 KDE 锁屏协议；配置 PowerDevil `PowerButtonAction=0` 避免 systemd-logind 与桌面环境电源键冲突。 |
| **内核安全模块 (LSM)** | 依赖 AppArmor | 启用 **Landlock + AppArmor** | Arch 的 `pacman` 沙箱机制强制要求内核提供 Landlock LSM 支持（`CONFIG_SECURITY_LANDLOCK=y`）。 |
| **系统更新提醒** | 基于 APT 与 `dpkg --compare-versions` | 基于 ALPM `vercmp` 规则与 Python 回退 | 将版本比较与桌面通知解耦为适配 Arch 滚动更新特性的服务逻辑。 |
| **双系统切换兼容性** | 内核三元组 + KernelSU/Magisk 模块 | **保持 100% 协议兼容** | 保留 `/var/lib/erhai/switch/` 结构与 `erhai.boot=mainline` 传参，无须修改 Android 侧分区及 KernelSU 切换脚本。 |

---

## 2. 核心模块适配与工程实现

### 2.1 Arch Linux ARM Rootfs 构建管线

上游采用基于 Ubuntu squashfs 的提取修改模式，本项目完全重新设计了基于 Arch Linux ARM 的构建工具链：
1. **源码下载与验证**：在 `packaging/arch-desktop/source.json` 中固化 Arch Linux ARM 官方镜像源、SHA256 校验和以及必备包清单（包含 `base`, `linux-firmware`, `plasma-meta`, `sddm`, `pipewire`, `wireplumber` 等）。
2. **离线组装工具**：
   - [tools/lib/arch_buildroot.py](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/tools/lib/arch_buildroot.py)：通过 Python 跨架构挂载维护命名空间，初始化 pacman 数据库并配置官方源。
   - [tools/lib/arch-rootfs.sh](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/tools/lib/arch-rootfs.sh)：配置本地化语言（`zh_CN.UTF-8`）、时区（`Asia/Shanghai`）、主机名（`erhai`）与默认管理用户 `erhai`。
   - [tools/build-arch-rootfs.py](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/tools/build-arch-rootfs.py)：封装整体构建流程，自动打入定制内核模块、高通专有固件与专属硬件支持包。

### 2.2 Arch PKGBUILD 自动化打包链

为了脱离 Ubuntu 的 `dpkg-deb` 工具链，在 [tools/lib/arch_pkg.py](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/tools/lib/arch_pkg.py) 中构建了原生的 Arch 打包器：
- **动态依赖解析**：扫描编译产物中的 ELF 文件，使用 `objdump`/`patchelf` 分析 `DT_NEEDED`，并映射为 Arch Linux ARM 官方包名。
- **元数据封装**：生成标准 `.PKGINFO`，自动处理 package name, version, architecture (`aarch64`), license, depends, conflicts 等元数据。
- **打包格式**：输出 `.pkg.tar.zst`，集成 `packaging/install-scripts/*.install` 作为安装/更新/卸载生命周期钩子。

涉及的 Arch 专属定制包包括：
- `erhai-device-support.pkg.tar.zst`：包含 KDE 电源键服务、KScreenLocker 配置、udev 规则与 fastrpc 组权限。
- `erhai-display-power.pkg.tar.zst`：包含 KDE 显示电源适配脚本与服务。
- `erhai-release-notifier.pkg.tar.zst`：基于 `vercmp` 的桌面更新通知。
- `erhai-firmware.pkg.tar.zst`：一加平板 2 Pro 专有外设与高通子系统固件。

### 2.3 Mesa 专用图形栈与 libglvnd 适配

在一加平板 2 Pro（Adreno 830 / A830）上运行现代桌面 Wayland 合成器需要特定的 Mesa 补丁支持：
- **上游配置**：针对 GNOME Mutter 构建时关闭了 glvnd (`-Dglvnd=disabled`)，直接替换系统 GLES/EGL 库。
- **Arch + KDE 适配**：KDE Plasma 6 (KWin) 和 Qt6 强依赖 `libglvnd` 进行 EGL/GL 分发。因此在 [tools/build-mesa.py](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/tools/build-mesa.py) 中：
  1. 将 Meson 构建参数调整为 `-Dglvnd=enabled`。
  2. 安装生成独立的 ICD 声明文件：`/usr/share/glvnd/egl_vendor.d/00_piano_mesa.json` 与 `/usr/share/vulkan/icd.d/00_piano_freedreno.json`。
  3. 保障 KWin Wayland 启动时通过 glvnd 优先载入 `/opt/piano/mesa-26.2.6`，完美激活 Freedreno 硬件加速与旋转渲染。

### 2.4 安装器与 Sparse 镜像生成工具改造

在安装器与镜像安装脚本中解决了多项针对 Arch 主机和 Arch 目标根系统的适配：
- [tools/lib/install-images.sh](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/tools/lib/install-images.sh)：
  - 支持 `WORK_DIR` 与 `INPUT_FILE` 外部变量覆盖，脱离上游强绑定的容器环境 `/work`。
  - 动态查询 `e2fsck` 与 `mke2fs` 命令路径，不再硬编码 `/usr/sbin/`。
  - 格式化时自动将 `/home` 目录独立制作到 `linux_data.raw`，保证双分区镜像构建正确。
  - 自动继承并匹配 `fastrpc` 组 GID，确保传感器与算法库权限正确。
- [initramfs/init-ncm](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/initramfs/init-ncm)：
  - 在 RAM 临时启动模式下，检测到 `pacman` 时自动调用 `pacman -U` 注入 `erhai-debug.pkg.tar.zst`，实现一键 SSH 授权连接。

---

## 3. 当前已知遗留问题与待完善项

1. **电源键熄屏后唤醒黑屏**：
   - **现象**：点按电源按键熄屏后，再次点按电源键无法重新点亮屏幕输出，当前需通过重力传感器旋转机身改变屏幕输出方向才能触发重绘恢复。
   - **状态**：前期尝试在内核 DPU CRTC（`dpu_crtc.c`）中增加状态激活模式提交（`mode_changed = true`）的补丁**未生效**。该问题涉及 KWin Wayland 的 DPMS 控制、面板背光控制器（`bl_power`）以及 DSI 链路底层状态机的深层协同，仍需进一步排查。
2. **手写笔（OnePlus Stylo 2）连接稳定性**：
   - **现象**：系统刚启动时手写笔短暂可用，但在使用一段时间后可能断开连接且无法自动重连。

---

## 4. 关联文档索引

- **项目修复与补丁规范文档**：[SESSION_FIXES_AND_PATCHES.md](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/docs/SESSION_FIXES_AND_PATCHES.md)
- **编译与镜像构建指南**：[BUILD.md](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/docs/BUILD.md)
- **导出内核补丁目录**：[patches/kernel/](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel)
- **导出工具补丁目录**：[patches/tools/](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/tools)
