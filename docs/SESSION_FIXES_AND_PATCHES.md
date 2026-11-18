# OnePlus Pad 2 Pro (`erhai`) 修复与补丁规范文档

本文档系统性记录了针对 **一加平板 2 Pro（OPD2413 / 高通 SM8750P）** 运行 **Arch Linux ARM + KDE Plasma 6 (Wayland)** 项目中，所排查、修复与维护的全部关键故障、补丁文件以及系统策略适配方案，作为本项目的标准修复与补丁参考规范。

---

## 1. 修复概览汇总表

| 序号 | 故障表现 / 适配诉求 | 根本原因定位 | 影响模块 | 解决状态与文件引用 |
|---|---|---|---|---|
| **1** | 初次安装时执行 `tools/install.py` 报错 `FileNotFoundError: 'dpkg-deb'` | Arch Linux 宿主系统默认未安装 Debian `dpkg` 工具链，安装脚本无法解压 `.deb` 包生成 `ext2simg` 依赖的 sysroot | `tools/lib/install_tools.py` | **已解决**<br>[0001-install_tools-add-bsdtar-fallback-and-rpath-link.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/tools/0001-install_tools-add-bsdtar-fallback-and-rpath-link.patch) |
| **2** | 引导失败，启动停留在 `root fsck failed: read-write boot stopped` | `initramfs` 中的 `root-fsck` 脚本硬编码调用 `/usr/sbin/e2fsck`，在 Arch usr-merge 环境中失效且缺少非零预检容错 | `initramfs/root-fsck` | **已解决**<br>[root-fsck](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/initramfs/root-fsck) |
| **3** | Pacman 无法运作：`restricting filesystem access failed because landlock is not supported by the kernel!` | Arch Linux 官方 `pacman` 开启了安全沙箱，而原内核构建配置中未启用 Landlock LSM | `arch/arm64/configs/sm8750-snap.config` | **已解决**<br>[0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch) |
| **4** | 系统关机或重启卡死在 `shutdown[1]: Shutting down / Rebooting`，需强制长按按键关机 | 关机时内核解绑声卡及 HDMI codec 驱动，`hdmi-codec.c` 中发生空指针解引用崩溃（Kernel Oops），阻断关机流程 | `sound/soc/codecs/hdmi-codec.c` | **已解决**<br>[0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch)<br>[0002-erhai-fix-soundcard-probe-oops-and-enable-cps8601-in.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0002-erhai-fix-soundcard-probe-oops-and-enable-cps8601-in.patch) |
| **5** | 板载扬声器（6 功放）与麦克风完全无法出声及录音，`aplay -l` 列表为空 | **Linux 6.14/7.4 ASoC 核心层上游严重回归**：`devm_kzalloc_flex` 导致 `rtd->num_components` 预置，所有 DAI Link 探测时循环立即退出（0 components probed），致使拓扑固件与功放未加载；叠加平板无 3.5mm 耳机孔导致 jack 报错中断 | `sound/soc/soc-core.c`<br>`sound/soc/qcom/common.c`<br>`sound/soc/qcom/sc8280xp.c`<br>`arch/arm64/boot/dts/qcom/sm8750-erhai.dts` | **已解决**<br>[0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch) |
| **6** | 手写笔充电芯片初始化失败、无吸附中断且无法在待机时唤醒 | 驱动层缺少 Q-cali 支持，设备树未配置 GPIO 172 中断 pinctrl，未声明 wakeup source | `drivers/power/supply/cps8601.c`<br>`arch/arm64/boot/dts/qcom/sm8750-erhai.dts` | **已解决**<br>[0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch)<br>[0002-erhai-fix-soundcard-probe-oops-and-enable-cps8601-in.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0002-erhai-fix-soundcard-probe-oops-and-enable-cps8601-in.patch) |
| **7** | 手写笔无线充电缺少微码固件，内核报错无法匹配固件版本 | 缺少厂商无线手写笔充电控制器微码固件，导致 Q-cali 失败或芯片降级工作 | `erhai-firmware` | **已解决**<br>[cps8601_firmware.bin](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-firmware/tree/usr/lib/firmware/wireless_pen/24926/cps8601_firmware.bin) |
| **8** | 官方磁吸 Pogo 键盘无独立 Esc 键（`~` 键需作为 Esc）、触摸板手势异常 | 键盘发送特定 HID 扫描码，需要系统级 hwdb 重映射及 libinput quirks 修正设备分类与多点触控行为 | `erhai-device-support` | **已解决**<br>[99-erhai-pogo-esc.hwdb](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/99-erhai-pogo-esc.hwdb)<br>[31-erhai-pogo-keyboard.quirks](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/lib/udev/rules.d/31-erhai-pogo-keyboard.quirks) |
| **9** | 电池长期插电缺少保护、充放电行为控制不可用 | 内核已提供标准 `power_supply` 接口，但用户空间缺少管理工具与状态持久化机制 | `erhai-device-support` | **已解决**<br>[tablet-charge-behaviour](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/libexec/tablet-charge-behaviour)<br>[81-tablet-charge-behaviour.rules](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/lib/udev/rules.d/81-tablet-charge-behaviour.rules) |
| **10** | 旋转扬声器竖屏模式（90°/270°）前/后声道上下颠倒，KDE 桌面环境下旋转未正确联动 | 旋转矩阵中 90° 与 270° 映射将屏幕上方物理喇叭配置给了后声道；原服务仅监听 GNOME Mutter DBus，未适配 KDE KScreen 与 SensorProxy | `erhai-audio` | **已解决**<br>[config.json](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-audio/tree/usr/share/erhai-audio/speaker-rotation/config.json)<br>[erhai-speaker-rotation](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-audio/tree/usr/libexec/erhai-speaker-rotation) |
| **11** | 点按电源键熄屏后，按电源键唤醒为黑屏状态，必须旋转屏幕改变方向才能恢复显示 | DPU DRM 驱动中 CRTC 从 inactive 切换至 active 唤醒时未设置 `mode_changed = true`，导致硬件未触发流水线重新 commit | `drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.c` | **未成功解决 / 待排查**<br>⚠️ 真机实测该补丁未能成功修复该问题，点按电源按键熄屏后仍无法重新点亮屏幕。集成于补丁 [0001](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch) |

---

## 2. 详细故障排查与修复说明

### 2.1 安装器 `dpkg-deb` 缺失阻断（工具层修复）

* **故障原因**：
  在执行 `tools/install.py` 制作 `linux_rootfs.simg` 镜像时，需要动态编译调用 `ext2simg()`。在原有逻辑中，`tools/lib/install_tools.py` 硬编码调用 Debian 工具 `dpkg-deb -x` 来解压下载的 Android sparse 相关 `.deb` 预编译包。在 Arch Linux 宿主主机上通常未安装 `dpkg`，导致抛出 `FileNotFoundError: 'dpkg-deb'`。
* **修复方案**：
  在 [install_tools.py](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/tools/lib/install_tools.py) 中引入 `bsdtar` 自动后备支持：当系统不存在 `dpkg-deb` 时，使用 `bsdtar -tf` 定位 deb 包内部的 `data.tar.*` 成员，并通过管道解包至目标 sysroot。同时补充编译参数 `-Wl,-rpath-link`，确保动态链接器能在非标准路径中正确解析依赖。
* **对应补丁文件**：[0001-install_tools-add-bsdtar-fallback-and-rpath-link.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/tools/0001-install_tools-add-bsdtar-fallback-and-rpath-link.patch)

### 2.2 引导启动时 root-fsck 阻断读写挂载（initramfs 修复）

* **故障原因**：
  `initramfs/root-fsck` 脚本中硬编码调用 `/usr/sbin/e2fsck`。在 Arch Linux 环境（全面实施 usr-merge）中，二进制通常位于 `/usr/bin/e2fsck`。此外，`e2fsck -p` 正常修正日志错误时返回退出码 1 或 2，原有逻辑将所有非 0 状态均作为致命故障挂起系统。
* **修复方案**：
  在 [initramfs/root-fsck](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/initramfs/root-fsck) 中增加多路径探测候选列表（`/usr/sbin/e2fsck /usr/bin/e2fsck /sbin/e2fsck /bin/e2fsck`），并放宽预检容错策略：若二进制文件缺失则打印警告放行，避免造成开机死锁。

### 2.3 Pacman 报 Landlock 不支持（内核安全配置修复）

* **故障原因**：
  用户在设备终端运行 `pacman -Syu` 或安装软件包时抛出安全沙箱阻断错误：
  ```text
  error: restricting filesystem access failed because landlock is not supported by the kernel!
  ```
  Arch Linux 官方构建的 pacman 6.x 默认启用了 Landlock 沙箱机制，而设备原内核配置文件中未开启 Landlock LSM。
* **修复方案**：
  在内核配置文件 `arch/arm64/configs/sm8750-snap.config` 中启用配置：
  ```kconfig
  CONFIG_SECURITY_LANDLOCK=y
  CONFIG_SECURITY_PATH=y
  CONFIG_LSM="landlock,lockdown,yama,loadpin,safesetid,apparmor,ipe,bpf"
  ```
* **对应补丁**：参见内核补丁 [0001](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch)。

### 2.4 关机/重启卡在 shutdown 界面（HDMI Codec 驱动修复）

* **故障原因**：
  执行 `reboot` 或 `poweroff` 时，系统在最后阶段卡死在 `shutdown[1]: Shutting down / Rebooting`，设备无法自动断电或重启。排查发现，在关机解绑声卡与 HDMI codec 驱动时，`hdmi_dai_probe()` 及注销回调访问未绑定的 DAPM 卡指针，发生空指针解引用崩溃（Kernel Oops），阻断了 shutdown 流程。
* **修复方案**：
  在 `sound/soc/codecs/hdmi-codec.c` 中：
  1. 调用 `snd_soc_dapm_add_routes()` 前严谨检查 `if (dapm && snd_soc_dapm_to_card(dapm))`；
  2. 在 `hdmi_codec_remove()` 及驱动注销流程中添加 DAI probe 状态判断，避免重复释放未初始化的资源。
* **对应补丁**：参见内核补丁 [0001](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch) 与 [0002](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0002-erhai-fix-soundcard-probe-oops-and-enable-cps8601-in.patch)。

### 2.5 板载扬声器与麦克风完全失效（ASoC 核心层与高通声卡驱动修复）

* **故障现象**：
  声卡虽能识别为 `OnePlus-Pad-2-Pro`，但 `aplay -l` 与 `arecord -l` 列表为空，设备中只有 5 个混音器控制（仅有 DP 相关项），6 颗 AW88261 功放与 WCD9390 芯片未加载，AudioReach DSP 拓扑固件未初始化。
* **深度排查与根本原因**：
  1. **上游内核 6.14/7.4 ASoC 核心层致命回归**：
     在 `sound/soc/soc-core.c` 的 `soc_new_pcm_runtime()` 中引入了 `devm_kzalloc_flex()`。因为结构体 `snd_soc_pcm_runtime` 的 `components[]` 字段带有编译期属性 `__counted_by(num_components)`，内核分配器会自动将 `rtd->num_components` 初始化为计数值（即 3 或 4）。
     随后 `snd_soc_rtd_add_component()` 假定该字段起始为 0，直接执行 `rtd->num_components++`，导致组件被填在数组末尾，而前面的 `components[0]` 为空指针。
     后续声卡初始化执行宏 `for_each_rtd_components()` 时在 `i = 0` 处立即读到 `NULL` 发生 break 退出，导致**所有 DAI Link 探测的组件数量为 0**，拓扑固件未载入，功放芯片未注册。
  2. **平板无 3.5mm 耳机孔引发的注册失败**：
     在 `sound/soc/qcom/common.c` 中，`qcom_snd_headset_jack_setup()` 和 `qcom_snd_wcd_jack_setup()` 对 `snd_soc_component_set_jack()` 失败直接报错返回 `-22 (-EINVAL)`。由于平板没有耳机插孔（MBHC 未配置），造成整个声卡初始化流程回滚。
* **修复方案**：
  1. **ASoC 核心修复**：在 `sound/soc/soc-core.c` 分配完后立即重置 `rtd->num_components = 0;`；
  2. **高通音频助手修复**：在 `sound/soc/qcom/common.c` 中，当 jack 设置失败时打印警告并返回 0（非致命），允许无耳机孔的平板配置正常运行；
  3. **机器驱动适配**：在 `sound/soc/qcom/sc8280xp.c` 中新增 `erhai_priv_data`（设置 `.wcd_jack = false`），并匹配兼容节点 `"qcom,sm8750-erhai-sndcard"`；
  4. **设备树更新**：在 `arch/arm64/boot/dts/qcom/sm8750-erhai.dts` 中加入该兼容项。
* **对应补丁**：参见内核补丁 [0003](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch)。

### 2.6 手写笔充电芯片驱动、中断配置与固件集成

* **故障原因**：
  一加手写笔（OnePlus Stylo 2）采用 CPS8601 无线充电控制芯片。设备开机时缺少 Q-cali 品质因子校准支持，设备树中未为 `pen-charger@41` 分配 GPIO 172 中断 pinctrl 引脚配置，且未启用 `enable_irq_wake`，导致手写笔取下或吸附时无法触发中断，无法待机唤醒系统。同时固件包中缺少微码固件。
* **修复方案**：
  1. **内核与 DTS 修复**：
     - 在 `drivers/power/supply/cps8601.c` 中添加 Q-cali 首次校准调用，并在 probe 阶段调用 `device_init_wakeup` 与 `enable_irq_wake`；
     - 在 `arch/arm64/boot/dts/qcom/sm8750-erhai.dts` 中增加 `wls_charge_int_default` pinctrl 引脚定义（配置上拉及驱动能力），并绑定到 `pen-charger@41`。
  2. **固件集成**：
     - 在 [erhai-firmware](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-firmware/tree/usr/lib/firmware/wireless_pen/24926/cps8601_firmware.bin) 中集成固件二进制 `wireless_pen/24926/cps8601_firmware.bin`。
* **对应补丁**：参见内核补丁 [0001](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch)、[0002](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0002-erhai-fix-soundcard-probe-oops-and-enable-cps8601-in.patch) 与固件包。

### 2.7 物理键盘 Esc 键映射与触摸板行为支持

* **需求与原因**：
  平板专用磁吸 Pogo 键盘无独立物理 Esc 键，原厂设计为波浪号/反引号键复合发送，需要内核与用户空间协同将该键正确映射为 `KEY_ESC`。同时该磁吸外设集成触摸板，需要 libinput 正确识别其设备特性。
* **修复方案**：
  1. 在 [99-erhai-pogo-esc.hwdb](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/99-erhai-pogo-esc.hwdb) 中配置针对厂商 ID `0005:22D9:3869.*` 的重映射规则，并在软件包安装脚本中触发 `systemd-hwdb update` 和 `udevadm trigger`；
  2. 在 [31-erhai-pogo-keyboard.quirks](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/lib/udev/rules.d/31-erhai-pogo-keyboard.quirks) 中配置 libinput 特性覆盖规则。

### 2.8 电池健康管理与充电行为控制

* **需求与方案**：
  SM8750 SPMI 电池管理驱动在内核中已提供标准 `/sys/class/power_supply/*/charge_behaviour` 接口（支持 `auto` 正常充电与 `inhibit-charge` 停止充电/直供电模式）。
* **用户空间实现**：
  在 `erhai-device-support` 中集成命令行管理工具 [tablet-charge-behaviour](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/libexec/tablet-charge-behaviour)、系统服务及 udev 规则 [81-tablet-charge-behaviour.rules](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/lib/udev/rules.d/81-tablet-charge-behaviour.rules)，实现开机与插拔电源时自动恢复用户设定的充电控制状态。

### 2.9 旋转扬声器竖屏方位校正与桌面适配

* **故障原因**：
  1. **竖屏方位颠倒**：在上游原始的声道重定向矩阵中，横屏模式（0° 与 180°）和左右声道方位正确；但在竖屏模式（90° 与 270°）下，矩阵将屏幕上方物理喇叭分配给了后声道（RL/RR），将下方物理喇叭分配给了前声道（FL/FR），导致竖屏状态下前/后声道上下颠倒。
  2. **KDE 桌面环境联动缺失**：上游脚本仅监听 GNOME Mutter 的 `org.gnome.Mutter.DisplayConfig` 信号，在 Arch ARM + KDE Plasma 6 环境下无法感知屏幕旋转。
* **修复方案**：
  1. **修正路由矩阵**：
     在 [config.json](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-audio/tree/usr/share/erhai-audio/speaker-rotation/config.json) 中对 90° 与 270° 路由矩阵进行前后声道对调修正（保持左右方位不变）：
     - `0°`（横屏）：`[0, 1, 2, 3]`（上：FL/FR，下：RL/RR，左：FL/RL，右：FR/RR）
     - `90°`（竖屏）：修正为 **`[3, 1, 2, 0]`**（上：FL/FR，下：RL/RR，左：FL/RL，右：FR/RR）
     - `180°`（倒置横屏）：保持 `[3, 2, 1, 0]`
     - `270°`（反向竖屏）：修正为 **`[0, 2, 1, 3]`**（上：FL/FR，下：RL/RR，左：FL/RL，右：FR/RR）
  2. **KDE Plasma 6 多后端检测与容错支持**：
     在 [erhai-speaker-rotation](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-audio/tree/usr/libexec/erhai-speaker-rotation) 中增加对 `kscreen-doctor -j` 及 `net.hadess.SensorProxy`（加速度计方位变化通知）的监听与支持，并在 `set_matrix` 中增加针对 PipeWire 服务重启期间 `pw-dump` 瞬态空输出的安全防护。
* **架构设计说明（双输出通道）**：
  PipeWire 官方 smart filter 设计中，`erhai-speaker-rotation-input` 作为主处理 Sink（“Internal speakers”），底层 `alsa_output.platform-sound.HiFi__Speaker__sink` 作为物理硬件后端（“内置音频 Speakers”）。此前曾尝试通过将滤波器捕获节点改为内部内部节点以隐藏多余通道，但由于该修改导致较多 PulseAudio/应用兼容性问题，已按要求回滚，保持上游原生的双通道架构。

### 2.10 【遗留问题记录】电源键熄屏后唤醒黑屏（DRM DPU 显示驱动尝试）

> [!WARNING]
> **已知遗留故障**：
> 在 `drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.c` 中增加 `if (new_crtc_state->active && !old_crtc_state->active) new_crtc_state->mode_changed = true;` 后，**经真机实测验证该改动未能成功修复点按电源键后无法点亮屏幕的问题**。
> **故障特征**：按电源键熄屏后再按电源键，屏幕依旧保持黑屏状态，仅能通过旋转平板依靠重力传感器切换横竖屏重新触发合成器提交流水线来点亮画面。该问题可能与面板背光驱动状态机、DSI 链路低功耗休眠唤醒序列或 KWin Wayland DPMS 状态协同逻辑有关，后续需进一步排查根因。

---

## 3. 补丁与关键修改文件清单

本项目维护的所有补丁和核心适配配置文件均持久化保存在代码仓库中，各模块文件索引如下：

### 3.1 构建与安装工具层补丁

* **`ext2simg` 编译与解包工具链适配**：
  - 引用文件：[patches/tools/0001-install_tools-add-bsdtar-fallback-and-rpath-link.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/tools/0001-install_tools-add-bsdtar-fallback-and-rpath-link.patch)
  - 适用路径：`tools/lib/install_tools.py`
  - 变更摘要：增加 `bsdtar` 自动解包 deb 机制与链接器 `-Wl,-rpath-link` 支持。

### 3.2 内核源码驱动与配置补丁

* **Patch 1：安全配置、显示驱动尝试、HDMI Codec 保护与手写笔校准**：
  - 引用文件：[patches/kernel/0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0001-erhai-fix-landlock-hdmi-oops-dpu-wake-modeset-and-cp.patch)
  - 适用路径：
    - `arch/arm64/configs/sm8750-snap.config`（启用 Landlock LSM）
    - `drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.c`（唤醒模式标记变更尝试，待优化）
    - `drivers/power/supply/cps8601.c`（初始化工作队列中加入 Q-cali）
    - `sound/soc/codecs/hdmi-codec.c`（DAPM card 空指针检查）

* **Patch 2：关机死锁修复与手写笔中断唤醒支持**：
  - 引用文件：[patches/kernel/0002-erhai-fix-soundcard-probe-oops-and-enable-cps8601-in.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0002-erhai-fix-soundcard-probe-oops-and-enable-cps8601-in.patch)
  - 适用路径：
    - `arch/arm64/boot/dts/qcom/sm8750-erhai.dts`（CPS8601 GPIO 172 中断 pinctrl 配置）
    - `drivers/power/supply/cps8601.c`（中断使能唤醒源）
    - `sound/soc/codecs/hdmi-codec.c`（移除流程空指针保护）

* **Patch 3：ASoC 核心层回归与音频驱动链路修复**：
  - 引用文件：[patches/kernel/0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/patches/kernel/0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch)
  - 适用路径：
    - `sound/soc/soc-core.c`（分配后立即重置 `rtd->num_components = 0`）
    - `sound/soc/qcom/common.c`（容忍平板无 3.5mm 耳机孔的 jack 注册失败）
    - `sound/soc/qcom/sc8280xp.c`（增加 `erhai_priv_data` 并匹配兼容项）
    - `arch/arm64/boot/dts/qcom/sm8750-erhai.dts`（绑定 `"qcom,sm8750-erhai-sndcard"`）
    - `sound/soc/qcom/qdsp6/q6apm.c` / `sound/soc/qcom/qdsp6/topology.c`（拓扑调试日志支持）

### 3.3 关键系统与用户空间策略文件

* **音频与旋转扬声器**：
  - 扬声器多声道定向矩阵配置文件：[packaging/erhai-audio/tree/usr/share/erhai-audio/speaker-rotation/config.json](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-audio/tree/usr/share/erhai-audio/speaker-rotation/config.json)
  - 旋转监听守护进程脚本：[packaging/erhai-audio/tree/usr/libexec/erhai-speaker-rotation](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-audio/tree/usr/libexec/erhai-speaker-rotation)
  - 用户系统服务预设：[packaging/erhai-audio/tree/usr/lib/systemd/user-preset/50-erhai-audio.preset](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-audio/tree/usr/lib/systemd/user-preset/50-erhai-audio.preset)
* **固件与硬件支持**：
  - 手写笔充电固件：`packaging/erhai-firmware/tree/usr/lib/firmware/wireless_pen/24926/cps8601_firmware.bin`
  - 键盘 Esc 键映射规则：[packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/99-erhai-pogo-esc.hwdb](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/99-erhai-pogo-esc.hwdb)
  - 触摸板特性规则：[packaging/erhai-device-support/tree/usr/lib/udev/rules.d/31-erhai-pogo-keyboard.quirks](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/lib/udev/rules.d/31-erhai-pogo-keyboard.quirks)
  - 充电控制助手与 udev 规则：[packaging/erhai-device-support/tree/usr/libexec/tablet-charge-behaviour](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/libexec/tablet-charge-behaviour)、[packaging/erhai-device-support/tree/usr/lib/udev/rules.d/81-tablet-charge-behaviour.rules](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/packaging/erhai-device-support/tree/usr/lib/udev/rules.d/81-tablet-charge-behaviour.rules)
* **启动与引导层**：
  - 引导校验修复：[initramfs/root-fsck](file:///data/Projects/erhai-linux/onepluspad-2pro-archlinuxarm/initramfs/root-fsck)
