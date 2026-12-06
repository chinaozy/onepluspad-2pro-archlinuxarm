# OnePlus Pad 2 Pro (`erhai`) 适配 Arch Linux ARM + KDE Plasma 差异与架构报告

本报告系统性归纳整理了本项目为在 **一加平板 2 Pro（OnePlus Pad 2 Pro / 研发代号 `erhai` / 型号 OPD2413 / 高通骁龙 8 至尊版 SM8750P）** 上适配 **Arch Linux ARM（aarch64）+ KDE Plasma 6（Wayland）** 所实施的工程架构改造与变更，详细对比了与上游基础项目（[onepluspad-2pro-mainline](https://github.com/yzddmr6/onepluspad-2pro-mainline) `v1.0.2`，基于 Ubuntu 26.04 + GNOME）的关键差异。

---

## 1. 架构改造与关键差异全景

| 架构层级 | 上游项目（Ubuntu + GNOME `v1.0.2`） | 本工作区（Arch Linux ARM + KDE Plasma 6） | 核心技术差异与适配原因 |
|---|---|---|---|
| **基础根文件系统** | Ubuntu 26.04 aarch64 ISO + squashfs | `ArchLinuxARM-aarch64-latest.tar.gz` 纯净 bootstrap | 切换为 Arch Linux ARM 滚动发行版，建立基于 `pacman` 与 `qemu-aarch64` binfmt 的 Arch 专属 rootfs 组装管线。 |
| **软件包管理与格式** | Debian `.deb`（`dpkg-deb`, `dpkg-shlibdeps`） | Arch `.pkg.tar.zst`（`tools/lib/arch_pkg.py` + `pacman`） | 自研确定性 `arch_pkg.py`，生成 `.PKGINFO`、`.MTREE`（gzip）与 `.INSTALL` 生命周期脚本并校验 Arch usr-merge 约束，显式声明 Arch 包依赖。 |
| **系统目录布局** | 经典 Debian FHS：`/usr/sbin`，`/usr/lib/aarch64-linux-gnu` | 严格遵守 Arch **Usr-Merge** 规范 | 所有管理工具统一放入 `/usr/bin`；VA-API 动态驱动由 `/usr/lib/aarch64-linux-gnu/dri` 调整至 `/usr/lib/dri`；`root-fsck` 兼容探测 `/usr/bin/e2fsck`。 |
| **桌面环境** | GNOME Shell 50 + GDM + `mutter` | **KDE Plasma 6 (Wayland) + `plasma-login-manager` + `plasma-keyboard`** | 针对触控与大屏平板配置 KDE Plasma 6 原生 Wayland 会话，选用 `plasma-login-manager` 与 `plasma-keyboard`，跳过上游 GNOME 扩展、GDM 与 gschema 文件。 |
| **Mesa 图形栈** | `/opt/piano/mesa-26.2.6`（`-Dglvnd=disabled`） | `/opt/piano/mesa-26.2.6`（**`-Dglvnd=enabled`**） | **Qt6 / KWin 强依赖 `libglvnd`**。启用 `glvnd` 并注入 `00_piano_mesa.json` 与 `00_piano_freedreno.json` ICD 配置，保障 KWin Wayland 正常硬件加速。 |
| **显示电源与息屏管理** | GNOME 原生显示电源路径（`erhai-display-power` 已退役） | 原生 KWin Wayland DPMS / PowerDevil 熄屏 | 随上游 v1.0.0 内核恢复原生面板断电与熄屏，`erhai-display-power` 改为过渡清理包，显示电源由 PowerDevil 与 KWin 原生管理。 |
| **电源按键与锁屏响应** | GNOME Settings Daemon 原生接管电源键 | **KDE PowerDevil 原生接管电源键** | 退役独占 evdev 抓取的 `erhai-power-key`；保留 `logind` `HandlePowerKey=ignore`，由 `PowerDevil` 响应 `KEY_POWER`（默认 `PowerButtonAction=64` 熄屏）。 |
| **内核安全模块 (LSM)** | 上游 `linux-sm8750`（自 v0.12.2/v1.0.0 起已合并 Landlock） | 直接复用上游已启用的 Landlock + AppArmor 配置 | 满足 Arch `pacman` 沙箱对 `CONFIG_SECURITY_LANDLOCK=y` 的强需求，无需额外下游内核配置补丁。 |
| **系统更新提醒** | 基于 APT 与 `dpkg --compare-versions` | 基于 ALPM `vercmp` 与 Python 回退 | 将版本比较与 `xdg-desktop-portal-kde` 通知适配 Arch 滚动更新特性。 |
| **音频与旋转扬声器** | Mutter DBus 监听 | 6 功放/WCD9390 链路补丁 + 竖屏 90°/270° 修正 + KDE KScreen / SensorProxy 旋转监听 | 修正上游 ASoC `devm_kzalloc_flex` 回归与无耳机孔 jack 报错；修正竖屏矩阵前后声道颠倒并适配 KDE 旋转事件。 |
| **手写笔（一加智能手写笔 / `OnePlus Pencil`）** | 上游 `cps8601` / `nt36536` / `erhai-pen` | 对齐原厂 `cps8601`（`0003`–`0006`）、`nt36536` `pen_type`（`0007`）与全生命周期 `erhai-pen-connect` + 侧键 hwdb | 实测一加智能手写笔（海外未发售，对应换皮 `OPPO Pencil 2`）：修正 `wake FSK` `BIT(5)`、7 V `hboost` 回落与 uevent、16 位 `CHG_STATUS` EPT、满电停充，并为 `nt36536` 暴露动态 `pen_type`（1–6，`4D45.04` 对应 Type 5 `0x18`）；启用 `bluetoothd --experimental` 完成 `18093046` Notify、固件查询（`2c060105`）、Hall 帧与 `pen_type` 自动同步，移除用户态 `fsk` 触发，并重映射侧键 `KEY_F21 -> KEY_F18`（`XF86Launch9`）。一加智能手写笔 Pro（`OnePlus Stylo 2` / 换皮 `OPPO Pencil 2 Pro`）等跨型号互通未实机验证。 |
| **双系统分区与安装工具** | 仅 512 GB 分区表 + Debian 宿主机 `dpkg-deb` | 兼容 **256 GB 与 512 GB** 机型 + `bsdtar` 后备解包 | [prepare-dualboot.py](../tools/prepare-dualboot.py) 自动识别 256/512 GB UFS；[install_tools.py](../tools/lib/install_tools.py) 合入 `bsdtar` 解包与 `-Wl,-rpath-link` 支持 Arch 宿主机。 |
| **双系统切换兼容性** | 内核三元组 + KernelSU/Magisk 模块 | **保持 100% 协议兼容** | 保留 `/var/lib/erhai/switch/` 结构与 `erhai.boot=mainline` 传参，无须修改 Android 侧分区及 KernelSU 切换脚本。 |

---

## 2. 核心模块适配与工程实现

### 2.1 Arch Linux ARM Rootfs 构建管线

上游采用基于 Ubuntu squashfs 的提取修改模式，本项目完全重新设计了基于 Arch Linux ARM 的构建工具链：
1. **源码下载与验证**：在 [packaging/arch-desktop/source.json](../packaging/arch-desktop/source.json) 中固化 Arch Linux ARM 官方镜像源、MD5 校验 URL（`md5_url`）、pacman 镜像列表及目标软件包清单（包含 `base`、`plasma-desktop`、`kwin`、`plasma-login-manager`、`plasma-keyboard`、`powerdevil`、`pipewire`、`wireplumber` 等，并在装配阶段移除冲突的 `linux-aarch64` 与 `linux-firmware*` 以改用 `erhai-kernel` 与 `erhai-firmware`）。
2. **离线组装工具**：
   - [tools/lib/arch_buildroot.py](../tools/lib/arch_buildroot.py)：通过 `podman unshare` / `unshare` 与 `qemu-aarch64` binfmt 挂载并维护构建根，初始化 pacman 密钥环并安装构建依赖。
   - [tools/lib/arch-rootfs.sh](../tools/lib/arch-rootfs.sh)：同时兼容容器（`/work`）与本机 `unshare`（`WORK_DIR`）路径，生成 `en_US.UTF-8` 与 `zh_CN.UTF-8` locale（默认 `LANG=en_US.UTF-8`）、配置 `chrony`、主机名 `erhai` 与管理用户 `erhai`，并启用 `plasmalogin.service`、`NetworkManager.service`、`bluetooth.service`、`chronyd.service`、`tuned.service`、`tuned-ppd.service`。
   - [tools/build-arch-rootfs.py](../tools/build-arch-rootfs.py)：封装容器/本机双模式装配流程，打入全部 `erhai-*.pkg.tar.zst` 后压缩生成 `rootfs.squashfs` 与 `manifest.json`。

### 2.2 Arch `.pkg.tar.zst` 自动化打包链

为了脱离 Ubuntu 的 `dpkg-deb` 工具链，在 [tools/lib/arch_pkg.py](../tools/lib/arch_pkg.py) 与 [tools/build-pkgs.py](../tools/build-pkgs.py) 中构建了无 root 权限的确定性 Arch 打包器：
- **布局校验**：打包前调用 `validate_arch_layout()` 强制拒绝 `/bin`、`/sbin`、`/lib`、`/lib64`、`/usr/sbin`、`/usr/local/sbin` 等会与 Arch usr-merge 冲突的路径。
- **元数据与包体封装**：生成标准 `.PKGINFO`、gzip 压缩的 `.MTREE` 及 `.INSTALL` 生命周期脚本，自动收集 `/etc` 下文件进入 `backup` 数组，并通过 `zstd`（或 Python 3.14+ `compression.zstd` 后备）输出确定性 `.pkg.tar.zst`。

涉及的 Arch 核心定制包包括：
- `erhai-device-support`：包含 PowerDevil / KScreenLocker / KInfoCenter 配置、`erhai-pen-connect`、BlueZ/erhai-pen drop-in、手写笔侧键 hwdb、`erhai-bt/wifi` 地址服务与双系统切换入口（已排除上游 GDM/GNOME gschema 等无用文件）。
- `erhai-display-power`：空过渡包，升级时自动停用并清理旧版 `erhai-display-power` 单元与覆写配置。
- `erhai-audio`：AudioReach 编译拓扑、UCM2 及适配 KDE KScreen / SensorProxy 的扬声器旋转服务。
- `erhai-release-notifier`：基于 `vercmp` 的桌面更新通知。
- `erhai-firmware`：一加平板 2 Pro 专有外设与高通子系统固件（`conflicts`/`provides` 官方 `linux-firmware-qcom` 与 `linux-firmware-atheros`）。
- `erhai-kernel-image-*` / `erhai-kernel` / `erhai-device` / `erhai-debug`：版本化内核模块、AVB 签名启动三件套及可选 USB NCM 调试包。

### 2.3 Mesa 专用图形栈与 libglvnd 适配

在一加平板 2 Pro（Adreno 830 / A830）上运行现代桌面 Wayland 合成器需要特定的 Mesa 补丁支持：
- **上游配置**：针对 GNOME Mutter 构建时关闭了 glvnd（`-Dglvnd=disabled`），直接替换系统 GLES/EGL 库。
- **Arch + KDE 适配**：KDE Plasma 6（KWin）和 Qt6 强依赖 `libglvnd` 进行 EGL/GL 分发。因此在 [tools/build-mesa.py](../tools/build-mesa.py) 中：
  1. 将 Meson 构建参数调整为 `-Dglvnd=enabled`。
  2. 安装生成独立的 ICD 声明文件：`/usr/share/glvnd/egl_vendor.d/00_piano_mesa.json` 与 `/usr/share/vulkan/icd.d/00_piano_freedreno.json`，以及 `/etc/ld.so.conf.d/00-piano-mesa.conf`。
  3. 保障 KWin Wayland 启动时通过 glvnd 优先载入 `/opt/piano/mesa-26.2.6`，激活 Freedreno 硬件加速与旋转渲染。

### 2.4 安装器、Initramfs 与 Sparse 镜像工具改造

在安装器、initramfs 与镜像制作脚本中完成了针对 Arch 主机和 Arch 目标根系统的完整适配：
- [tools/lib/install_tools.py](../tools/lib/install_tools.py)：合入 `bsdtar` 自动解包 `.deb` 后备与 `-Wl,-rpath-link` 链接参数，使 Arch 宿主机无需安装 `dpkg` 即可编译出 `ext2simg`。
- [tools/lib/install-images.sh](../tools/lib/install-images.sh)：支持 `WORK_DIR` 与 `INPUT_FILE` 外部变量覆盖，动态定位 `erhai-sensors-import-registry`，自动将 `/home` 独立制作到 `linux_data.raw`，并继承 `fastrpc` 组 GID。
- [initramfs/init-ncm](../initramfs/init-ncm) 与 [initramfs/root-fsck](../initramfs/root-fsck)：RAM 临时启动模式下支持 `pacman -U` 注入 `erhai-debug.pkg.tar.zst`、最长 86400s 临时会话及失败自恢复重启；挂载读写根分区前多路径探测 `e2fsck` 执行自检。

---

## 3. 持续维护项与构建边界

1. **下游内核补丁随上游同步维护**：
   - 目前 [patches/kernel/](../patches/kernel) 中保留的 4 个内核补丁（HDMI Codec 空指针保护、`cps8601` Q-cali/16 位 EPT/hboost 降压/BIT(5) 唤醒 FSK 对齐、ASoC `devm_kzalloc_flex` 与 Erhai 声卡适配、`nt36536` Type5 主动笔扫描与灵敏度）均已变基并合并上游 `v1.0.2` 修复，验证可干净应用于当前 `v1.0.2` 基线内核提交 `e87020348141`。后续上游 `linux-sm8750` 升级内核版本时，需复核这些补丁是否已被上游吸收或需要顺延变基。
2. **宿主机共享库兼容**：
   - 上游 `kernel/rust-toolchain.json` 钉死的 Ubuntu `libllvm18` 依赖 `libxml2.so.2`；在较新 Arch Linux 主机上，需安装 `libxml2-legacy`（`tools/prepare-inputs.py` 亦会在缺失时自动检测提示或复用缓存 `libxml2_*.deb`）。

---

## 4. 关联文档索引

- **项目修复与补丁规范文档**：[SESSION_FIXES_AND_PATCHES.md](SESSION_FIXES_AND_PATCHES.md)
- **手写笔全链路分析与修复文档**：[STYLUS_ANALYSIS_AND_FIXES.md](STYLUS_ANALYSIS_AND_FIXES.md)
- **编译与镜像构建指南**：[BUILD.md](BUILD.md)
- **内核补丁目录**：[patches/kernel/](../patches/kernel)
