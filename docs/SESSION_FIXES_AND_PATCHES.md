# OnePlus Pad 2 Pro (`erhai`) 移植项目修复与补丁规范文档

本文档系统性记录针对 **一加平板 2 Pro（OPD2413 / 高通 SM8750P）** 移植并适配 **Arch Linux ARM + KDE Plasma 6 (Wayland)** 过程中，**由本移植项目独立排查、开发与维护**的全部关键故障修复、内核驱动补丁及用户空间策略文件。

> [!NOTE]
> - 本文档仅收录本移植项目（`onepluspad-2pro-archlinuxarm`）针对 Arch Linux ARM 与 KDE Plasma 6 桌面环境所做的专属修复与补丁；来自上游项目（`onepluspad-2pro-mainline`，当前对齐 **`v1.0.1`**）的原生功能或常规更新内容不在此重复记录。
> - `patches/` 目录**仅保留面向 `kernel/linux` 的内核补丁**（`patches/kernel/0001`–`0005`）；其余构建工具、initramfs 与用户空间脚本修改均已直接合入本仓库文件。

---

## 1. 本项目修复概览汇总表

| 序号 | 故障表现 / 适配诉求 | 根本原因定位 | 影响模块 | 解决状态与文件引用 |
|---|---|---|---|---|
| **1** | 初次安装时执行 `tools/install.py` 报错 `FileNotFoundError: 'dpkg-deb'` | Arch Linux 宿主系统默认未安装 Debian `dpkg` 工具链，安装脚本无法解压 `.deb` 包生成 `ext2simg` 依赖的 sysroot | `tools/lib/install_tools.py`<br>`tools/lib/arch_workspace.py`<br>`tools/install.py` | **已解决（已合入本仓库）**<br>[install_tools.py](../tools/lib/install_tools.py) |
| **2** | 引导失败，启动停留在 `root fsck failed: read-write boot stopped` | `initramfs` 中的 `root-fsck` 脚本硬编码调用 `/usr/sbin/e2fsck`，在 Arch usr-merge 环境中失效且缺少非零预检容错 | `initramfs/root-fsck` | **已解决（已合入本仓库）**<br>[root-fsck](../initramfs/root-fsck) |
| **3** | Pacman 无法运作：`restricting filesystem access failed because landlock is not supported by the kernel!` | 原上游内核未默认启用 Landlock LSM（注：上游自 v0.12.2/v1.0.0 `linux-sm8750` 起已内置启用 Landlock） | `arch/arm64/configs/sm8750-snap.config` | **上游已合并（下游补丁已移除）** |
| **4** | 系统关机或重启卡死在 `shutdown[1]: Shutting down / Rebooting`，需强制长按按键关机 | 关机时内核解绑声卡及 HDMI codec 驱动，`hdmi-codec.c` 中发生空指针解引用崩溃（Kernel Oops），阻断关机流程 | `sound/soc/codecs/hdmi-codec.c` | **已解决（内核补丁 0001）**<br>[0001-ASoC-hdmi-codec-guard-against-NULL-card-dapm-during-.patch](../patches/kernel/0001-ASoC-hdmi-codec-guard-against-NULL-card-dapm-during-.patch) |
| **5** | 板载扬声器（6 功放）与麦克风完全无法出声及录音，`aplay -l` 列表为空 | **Linux 6.14/7.4 ASoC 核心层上游严重回归**：`devm_kzalloc_flex` 导致 `rtd->num_components` 预置，所有 DAI Link 探测时循环立即退出（0 components probed），致使拓扑固件与功放未加载；叠加平板无 3.5mm 耳机孔导致 jack 报错中断 | `sound/soc/soc-core.c`<br>`sound/soc/qcom/common.c`<br>`sound/soc/qcom/sc8280xp.c`<br>`arch/arm64/boot/dts/qcom/sm8750-erhai.dts` | **已解决（内核补丁 0003）**<br>[0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch](../patches/kernel/0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch) |
| **6** | 手写笔充电芯片初始化校验与摘笔唤醒基础设施 | 初始化阶段触发 Q-cali 校准，摘笔时预留 wake FSK 入口，并为 GPIO 172 配置上拉 pinctrl | `drivers/power/supply/cps8601.c`<br>`arch/arm64/boot/dts/qcom/sm8750-erhai.dts` | **已解决（内核补丁 0002）**<br>[0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch](../patches/kernel/0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch) |
| **7** | 旋转扬声器竖屏模式（90°/270°）声道翻转与 KDE 桌面环境旋转未联动 | 原服务仅监听 GNOME Mutter DBus，未适配 KDE KScreen 与 SensorProxy；此前下游误覆写 `config.json` 并反转了 KScreen/SensorProxy 的 90°/270° 映射，且用户服务缺少 `WAYLAND_DISPLAY` 导致 `kscreen-doctor` 崩溃 | `erhai-audio` | **已解决（已合入本仓库）**<br>[erhai-speaker-rotation](../packaging/erhai-audio/tree/usr/libexec/erhai-speaker-rotation) |
| **8** | 一加手写笔 2（OnePlus Pencil 2）停放唤醒失效、BLE 自动连接、侧键及满电/EPT 功耗异常 | 1) 摘笔 `wake_fsk` 误触 MCU 关断序列并无条件触发 EPT；`sleep_gpiod` 未在 init 后拉低且 `0x3e` 误按 8 位读取导致 EPT 76Hz 死循环；满电后 `hboost` 未降回 7V<br>2) 手写笔广播含 `AD flags = 0x04` 导致 `StartDiscovery` 找不到；缺少 GATT 握手及周期电量轮询<br>3) 侧键 `KEY_F21` 与 KDE 触控板切换热键冲突 | `drivers/power/supply/cps8601.c`<br>`drivers/input/touchscreen/nt36536/`<br>`erhai-device-support` | **已解决（已实机验证）**<br>[0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch](../patches/kernel/0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch)<br>[0005-input-touchscreen-nt36536-use-type5-pen-scan-and-sen.patch](../patches/kernel/0005-input-touchscreen-nt36536-use-type5-pen-scan-and-sen.patch)<br>[erhai-pen-connect](../packaging/erhai-device-support/tree/usr/libexec/erhai-pen-connect)<br>[90-erhai-pencil-button.hwdb](../packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/90-erhai-pencil-button.hwdb) |

---

## 2. 详细故障排查与修复说明

### 2.1 安装器 `dpkg-deb` 缺失阻断（Arch 宿主环境构建工具修复）

* **故障原因**：
  在执行 `tools/install.py` 制作 `linux_rootfs.simg` 镜像时，需要动态编译调用 `ext2simg()`。上游实现 `tools/lib/install_tools.py` 硬编码调用 Debian 工具 `dpkg-deb -x` 来解压下载的 Android sparse 相关 `.deb` 预编译包。在 Arch Linux 宿主主机上通常未安装 `dpkg`，导致抛出 `FileNotFoundError: 'dpkg-deb'`。
* **修复方案**：
  已在仓库内直接维护 [install_tools.py](../tools/lib/install_tools.py) 与共享解包函数 `extract_deb_tree()`（位于 [arch_workspace.py](../tools/lib/arch_workspace.py)）：当系统不存在 `dpkg-deb` 时，自动使用 `bsdtar -tf` 定位 deb 包内部的 `data.tar.*` 成员，并通过管道解包至目标 sysroot；同时补充 `libbase.so.0`、`liblog.so.0` 与 `-Wl,-rpath-link` 参数，确保链接器在 Arch 环境下正确解析依赖。同时调整 [install.py](../tools/install.py) 导入顺序，优先加载本仓库的 `lib.install_tools`。

### 2.2 引导启动时 root-fsck 阻断读写挂载（Arch usr-merge 启动脚本修复）

* **故障原因**：
  `initramfs/root-fsck` 脚本中硬编码调用 `/usr/sbin/e2fsck`。在 Arch Linux 环境（全面实施 usr-merge）中，二进制位于 `/usr/bin/e2fsck`。此外，`e2fsck -p` 正常修正日志错误时返回退出码 1 或 2，原有逻辑将所有非 0 状态均作为致命故障挂起系统。
* **修复方案**：
  在 [initramfs/root-fsck](../initramfs/root-fsck) 中增加多路径探测候选列表（`/usr/sbin/e2fsck /usr/bin/e2fsck /sbin/e2fsck /bin/e2fsck`），并放宽预检容错策略：若二进制文件缺失则打印警告放行，避免造成开机死锁。

### 2.3 Pacman 报 Landlock 不支持（上游已吸收）

* **故障原因**：
  用户在设备终端运行 `pacman -Syu` 或安装软件包时抛出安全沙箱阻断错误：
  ```text
  error: restricting filesystem access failed because landlock is not supported by the kernel!
  ```
  Arch Linux 官方构建的 pacman 6.x 默认启用了 Landlock 沙箱机制，早期上游内核配置未开启 Landlock LSM。
* **当前状态**：
  上游 `linux-sm8750`（自 v0.12.2 / v1.0.0 起）已在 `arch/arm64/configs/sm8750-snap.config` 中原生启用 `CONFIG_SECURITY_LANDLOCK=y` 与 `CONFIG_SECURITY_PATH=y`，并将 `landlock` 纳入 `CONFIG_LSM`，因此本仓库已无需保留对应下游内核补丁。

### 2.4 关机/重启卡在 shutdown 界面（HDMI Codec 驱动解绑崩溃修复）

* **故障原因**：
  执行 `reboot` 或 `poweroff` 时，系统在最后阶段卡死在 `shutdown[1]: Shutting down / Rebooting`，设备无法自动断电或重启。排查发现，在关机解绑声卡与 HDMI codec 驱动时，`hdmi_dai_proc_new()` / `hdmi_dai_probe()` 及注销回调访问未绑定的 card/DAPM 指针，发生空指针解引用崩溃（Kernel Oops），阻断了 shutdown 流程。
* **修复方案**：
  在 `sound/soc/codecs/hdmi-codec.c` 中对 `component->card` 与 `dapm` 增加空指针保护，并在 remove/注销路径检查探针状态，避免访问未绑定或已释放的资源。
* **对应补丁**：[0001-ASoC-hdmi-codec-guard-against-NULL-card-dapm-during-.patch](../patches/kernel/0001-ASoC-hdmi-codec-guard-against-NULL-card-dapm-during-.patch)。

### 2.5 板载扬声器与麦克风完全失效（ASoC 核心层回归与声卡驱动链全链路修复）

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
* **对应补丁**：[0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch](../patches/kernel/0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch)。

### 2.6 手写笔充电芯片驱动初始化与中断唤醒（CPS8601 驱动与 DTS 基础修复）

* **故障原因**：
  一加手写笔（OnePlus Pencil 2）采用 CPS8601 无线充电控制芯片。设备开机时缺少 Q-cali 品质因子校准支持，设备树中未为 `pen-charger@41` 分配 GPIO 172 中断 pinctrl 引脚配置，导致开漏中断线被外部拉低锁死，磁吸/脱离事件无法触发中断。
* **修复方案**：
  1. 在 `drivers/power/supply/cps8601.c` 中添加 Q-cali 首次校准调用；
  2. 在 `arch/arm64/boot/dts/qcom/sm8750-erhai.dts` 中增加 `wls_charge_int_default` pinctrl 引脚定义（配置上拉及 2mA 驱动能力），并绑定到 `pen-charger@41`。
* **对应补丁**：[0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch](../patches/kernel/0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch) 与后续对齐补丁 [0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch](../patches/kernel/0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch)。

### 2.7 旋转扬声器 KDE Plasma 6 桌面适配与竖屏声道映射对齐

* **故障原因**：
  1. **KDE 桌面环境联动缺失与环境变量问题**：上游 `erhai-speaker-rotation` 仅监听 GNOME Mutter 的 `org.gnome.Mutter.DisplayConfig` 信号，在 Arch ARM + KDE Plasma 6 环境下无法感知屏幕旋转；同时 `erhai-speaker-rotation.service` 启动时 systemd 用户环境尚未注入 `WAYLAND_DISPLAY`，直接调用 `kscreen-doctor -j` 会因无法加载 Qt `xcb` 插件发生 `SIGABRT` 崩溃。
  2. **竖屏 90°/270° 路由与检测映射错误**：上游 `config.json` 的四方向路由矩阵本身已与物理扬声器拓扑（`amp_channels = [top-left, top-right, bottom-left, bottom-right]`）严格对齐（`0°: [0, 1, 2, 3]`、`90°: [1, 3, 0, 2]`、`180°: [3, 2, 1, 0]`、`270°: [2, 0, 3, 1]`）。此前下游误覆写 `config.json` 为 `[3, 1, 2, 0]` / `[0, 2, 1, 3]` 且在 `erhai-speaker-rotation` 中将 KScreen（`Left=2` 与 `Right=8`）和 `SensorProxy`（`left-up` 与 `right-up`）的 90°/270° 映射写反，导致竖屏时左右声道翻转。
* **修复方案**：
  1. **恢复使用上游 `config.json`**：
     移除下游对 `config.json` 的覆写，直接沿用上游 `onepluspad-2pro-mainline` 的物理路由矩阵（`0°: [0, 1, 2, 3]`、`90°: [1, 3, 0, 2]`、`180°: [3, 2, 1, 0]`、`270°: [2, 0, 3, 1]`）。
  2. **KDE Plasma 6 多后端检测、Wayland Socket 自动发现与延迟重同步**：
     在 [erhai-speaker-rotation](../packaging/erhai-audio/tree/usr/libexec/erhai-speaker-rotation) 中：
     - 优先使用已有 `WAYLAND_DISPLAY`/`DISPLAY`，若缺失则自动扫描 `$XDG_RUNTIME_DIR/wayland-*` Unix socket 并设置 `QT_QPA_PLATFORM=wayland`，无可用显示后端时安全跳过 `kscreen-doctor` 避免 Qt6 `SIGABRT`。
     - `kscreen-doctor -j` 优先匹配内置面板（`type == 7` 或 `DSI-`/`eDP-`/`LVDS-`）并修正映射为 `{1: 0, 2: 1, 4: 2, 8: 3}`（`normal=1 -> 0°`, `left=2 -> 90°`, `inverted=4 -> 180°`, `right=8 -> 270°`）；`net.hadess.SensorProxy` 回退映射修正为 `{"normal": 0, "left-up": 1, "bottom-up": 2, "right-up": 3}`。
     - 收到 `AccelerometerOrientation` 变更信号时除立即更新外，额外安排 300 ms 延迟复检以确保 KWin 完成旋转应用后由 `kscreen-doctor -j` 读到最新状态，并在 `set_matrix()` 中保留 PipeWire 重启期间 `pw-dump` 瞬态空输出的容错防护。
  3. **用户服务全局自动启用**：
     在 [erhai-audio.install](../packaging/install-scripts/erhai-audio.install) 的 `post_install()`/`pre_remove()` 中补充 `systemctl --global enable/disable erhai-speaker-rotation.service`，修复 Arch 下 `pacman -U` 安装后未创建用户全局启用链接导致开机不自启的问题。

### 2.8 一加手写笔 2（OnePlus Pencil 2）完整链路修复与原厂行为对齐

通过抓包与反汇编原厂 Android `oplus_wireless_pen.ko` 及 `OplusStylusService`，将 Linux 内核驱动与用户态服务对齐如下（详见 [STYLUS_ANALYSIS_AND_FIXES.md](STYLUS_ANALYSIS_AND_FIXES.md)）：

* **故障原因与修复方案**：
  1. **`cps8601` 无线充电芯片驱动对齐（[0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch](../patches/kernel/0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch)）**：
     - **唤醒 FSK 序列修正**：移除 `cps8601_send_wake_fsk()` 中会锁死 MCU 的 `0x4b=0x1f / 0x4c=0xac / BIT(4)` 关机序列，改为与原厂一致的 `CTRL(0x0b) |= BIT(5)` 读改写，且仅在 EPT 故障恢复摘笔时发送。
     - **初始化后释放 `sleep_gpiod`（TLMM 106）**：原厂 `init_work_func` 在就绪后将 `GP_0`（`sleep_gpiod`）拉低为 `0`，此前驱动未拉低导致 MCU 永久强制唤醒，造成满电后残留 ~1W 功耗与 `EPT 0x200` 高频死循环。
     - **16 位 EPT 检测与自动恢复**：将 `CPS8601_REG_CHG_STATUS`（`0x3e`）由 8 位读取修正为 16 位读取，正确识别 `0x0200`/`0x0800` 等故障掩码（`0x0ec0`）；触发 EPT 时拉高 `off_state_gpiod` 并安排 `ept_recover_work` 在脱磁空闲后重武装扫描。
     - **满电停充与降压**：`pen_soc >= 100` 时置位 `off_state_gpiod = 1` 切断 TX 充电、`cps8601_attach_work()` 将 `hboost` 从 `160`（10V）降回 `100`（7V），并去重 `pen full` 日志；`RX_ATTACH`/`RX_DETACH` 正确更新 `present`、`pen_soc`、`scan_gpiod` 与 uevent 通知。
  2. **用户空间 BLE/GATT 守护进程（[erhai-pen-connect](../packaging/erhai-device-support/tree/usr/libexec/erhai-pen-connect)）**：
     - 通过 [10-erhai-experimental.conf](../packaging/erhai-device-support/tree/usr/lib/systemd/system/bluetooth.service.d/10-erhai-experimental.conf) 启用 `bluetoothd --experimental`，使用 `Adapter1.ConnectDevice(public)` 并在吸附休眠时触发 `wake FSK`，绕过手写笔 `AD flags = 0x04` 不可被 `StartDiscovery` 发现的问题。
     - 自动订阅 5 组 GATT 特征（`18093046`、`180937bc`、`1809396a`、`180938ac`、`00002a19`），按顺序发送 `2c` 初始化帧及 `hall_in`（`2c 38 01 01`）/ `hall_out`（`2c 39 01 01`），并对 `2c 90` 休眠心跳与 `1809396a` 去重；增加每 120 秒读取 BAS `00002a19` 与发送 `2c 08 01 01` 的周期电量轮询（仅变化时打 INFO 日志），并通过 [10-state-dir.conf](../packaging/erhai-device-support/tree/usr/lib/systemd/system/erhai-pen.service.d/10-state-dir.conf) 持久化配对 MAC。
  3. **笔身侧键重映射（[90-erhai-pencil-button.hwdb](../packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/90-erhai-pencil-button.hwdb)）**：
     - 将 HID `0x70070` 从冲突的 `KEY_F21`（KDE 中绑定为触控板切换 `XF86TouchpadToggle`）重映射为无冲突的 `KEY_F19`。
  4. **TDDI 触摸与主动笔扫描说明（[0005-input-touchscreen-nt36536-use-type5-pen-scan-and-sen.patch](../patches/kernel/0005-input-touchscreen-nt36536-use-type5-pen-scan-and-sen.patch)）**：
     - 已将原厂 Type5 笔扫描命令 `0x18` 与灵敏度命令 `0x25 0x03` 导出为独立内核补丁并在统一内核构建中合入。
     - **关于亮屏触发 `nvt_update_firmware`**：NT36536 为无内置 Flash 的纯 SRAM TDDI 芯片，熄屏断电复位会清空 SRAM 固件，每次 `nvt_ts_resume()` 通过 SPI 重新下发（~245 ms）为硬件强制必需步骤，与原厂驱动一致，不可移除。

---

## 3. 本移植项目补丁与关键修改文件清单

本项目开发并维护的全部专属内核补丁与核心仓库文件索引如下：

### 3.1 内核源码驱动与配置补丁（仅存放在 `patches/kernel/`）

* **Patch 1：HDMI Codec 空指针保护**：
  - 引用文件：[0001-ASoC-hdmi-codec-guard-against-NULL-card-dapm-during-.patch](../patches/kernel/0001-ASoC-hdmi-codec-guard-against-NULL-card-dapm-during-.patch)
  - 适用路径：`sound/soc/codecs/hdmi-codec.c`（DAPM card 空指针检查及移除流程保护）

* **Patch 2：手写笔充电初始化校准、摘笔 FSK 入口与中断 pinctrl**：
  - 引用文件：[0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch](../patches/kernel/0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch)
  - 适用路径：
    - `arch/arm64/boot/dts/qcom/sm8750-erhai.dts`（CPS8601 GPIO 172 中断 pinctrl 配置）
    - `drivers/power/supply/cps8601.c`（初始化 Q-cali 校准与 wake FSK 入口）

* **Patch 3：ASoC 核心层回归与音频驱动链路修复**：
  - 引用文件：[0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch](../patches/kernel/0003-ASoC-fix-component-probing-regression-and-OnePlus-Pa.patch)
  - 适用路径：
    - `sound/soc/soc-core.c`（分配后立即重置 `rtd->num_components = 0`，解决核心层探测回归）
    - `sound/soc/qcom/common.c`（容忍平板无 3.5mm 耳机孔的 jack 注册失败）
    - `sound/soc/qcom/sc8280xp.c`（增加 `erhai_priv_data` 并匹配兼容项）
    - `arch/arm64/boot/dts/qcom/sm8750-erhai.dts`（绑定 `"qcom,sm8750-erhai-sndcard"`）
    - `sound/soc/qcom/qdsp6/q6apm.c` / `sound/soc/qcom/qdsp6/topology.c`（拓扑调试支持）

* **Patch 4：`cps8601` 休眠、16 位 EPT 异常恢复、hboost 降压与唤醒 FSK 对齐（基于 Patch 2）**：
  - 引用文件：[0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch](../patches/kernel/0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch)
  - 适用路径：`drivers/power/supply/cps8601.c`（初始化后释放 `sleep_gpiod`、16 位 EPT 检测与空闲重武装扫描、`pen_soc >= 100` 关断线圈并降 `hboost` 至 7V、`CTRL |= BIT(5)` 仅用于 EPT 摘笔唤醒）

* **Patch 5：`nt36536` 原厂 Type5 主动笔扫描与灵敏度命令**：
  - 引用文件：[0005-input-touchscreen-nt36536-use-type5-pen-scan-and-sen.patch](../patches/kernel/0005-input-touchscreen-nt36536-use-type5-pen-scan-and-sen.patch)
  - 适用路径：`drivers/input/touchscreen/nt36536/nt36536.c` / `drivers/input/touchscreen/nt36536/nt36536.h`（Type5 `0x18` 笔扫描命令与 `0x25 0x03` 笔灵敏度配置）

### 3.2 直接合入本仓库的关键工具与用户空间策略文件

* **构建与安装工具层**：
  - `ext2simg` 编译与 `bsdtar` 解包适配：[tools/lib/install_tools.py](../tools/lib/install_tools.py)、[tools/lib/arch_workspace.py](../tools/lib/arch_workspace.py)、[tools/install.py](../tools/install.py)
  - 256 GB / 512 GB 双系统分区适配：[tools/prepare-dualboot.py](../tools/prepare-dualboot.py)
  - 输入准备（含 Rust 内核工具链自动化准备）：[tools/prepare-inputs.py](../tools/prepare-inputs.py)
* **手写笔与蓝牙适配**：
  - 手写笔蓝牙/GATT 守护进程：[packaging/erhai-device-support/tree/usr/libexec/erhai-pen-connect](../packaging/erhai-device-support/tree/usr/libexec/erhai-pen-connect)
  - BlueZ 实验性接口覆盖配置（`ConnectDevice`）：[packaging/erhai-device-support/tree/usr/lib/systemd/system/bluetooth.service.d/10-erhai-experimental.conf](../packaging/erhai-device-support/tree/usr/lib/systemd/system/bluetooth.service.d/10-erhai-experimental.conf)
  - 守护进程状态目录声明：[packaging/erhai-device-support/tree/usr/lib/systemd/system/erhai-pen.service.d/10-state-dir.conf](../packaging/erhai-device-support/tree/usr/lib/systemd/system/erhai-pen.service.d/10-state-dir.conf)
  - 笔身侧键 hwdb 键位重映射（`KEY_F21 -> KEY_F19`）：[packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/90-erhai-pencil-button.hwdb](../packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/90-erhai-pencil-button.hwdb)
  - 安装钩子脚本：[packaging/install-scripts/erhai-device-support.install](../packaging/install-scripts/erhai-device-support.install)
* **音频与旋转扬声器**：
  - 旋转监听守护进程脚本（KDE KScreen/SensorProxy 适配）：[packaging/erhai-audio/tree/usr/libexec/erhai-speaker-rotation](../packaging/erhai-audio/tree/usr/libexec/erhai-speaker-rotation)
  - 用户系统服务预设：[packaging/erhai-audio/tree/usr/lib/systemd/user-preset/50-erhai-audio.preset](../packaging/erhai-audio/tree/usr/lib/systemd/user-preset/50-erhai-audio.preset)
  - 安装钩子脚本：[packaging/install-scripts/erhai-audio.install](../packaging/install-scripts/erhai-audio.install)
* **启动与引导层**：
  - 引导校验修复：[initramfs/root-fsck](../initramfs/root-fsck)
  - Arch 调试包注入与长会话支持：[initramfs/init-ncm](../initramfs/init-ncm)
