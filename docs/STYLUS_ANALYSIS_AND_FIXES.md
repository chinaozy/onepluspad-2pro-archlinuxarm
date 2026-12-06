# 一加平板 2 Pro（`erhai`）手写笔系统排查、修复与上游基线对比技术全景文档

本文档系统性汇总针对 **一加平板 2 Pro（OnePlus Pad 2 Pro / 代号 `erhai` / 型号 OPD2413 / SM8750P 平台）** 在适配 **Arch Linux ARM + KDE Plasma 6** 环境下，针对实体测试笔 **一加智能手写笔（蓝牙名 `OnePlus Pencil`，海外未发售，对应换皮产品 `OPPO Pencil 2`，固件 `4D45.04`）** 无线充电状态异常、EPT 周期故障、休眠功耗、BLE 发现与 GATT 握手、久置唤醒以及侧键键位冲突等全链路问题的深入技术分析、修复方案与真机实测结果。

> **型号与互通说明**：本平板除实测使用的 **一加智能手写笔（`OnePlus Pencil` / 换皮 `OPPO Pencil 2`）** 外，原厂另外支持 **一加智能手写笔 Pro（海外名 `OnePlus Stylo 2` / 换皮 `OPPO Pencil 2 Pro`）**。由于手头仅持有 `OnePlus Pencil`（`4D45.04`），一加智能手写笔 Pro（`OnePlus Stylo 2` / `OPPO Pencil 2 Pro`）与 `OPPO Pencil 2` 等换皮型号之间是否能够在当前 Linux 栈上互通使用，目前**尚未经实机验证**（相关换皮与面板模式背景可参考 [oppo-oneplus-hyperos-pencil-fix](https://github.com/AHin16/oppo-oneplus-hyperos-pencil-fix)）。

文档以 **上游基线（`onepluspad-2pro-mainline` `v1.0.2` 与 `linux-sm8750` 提交 `e87020348141`）** 为基准，对比设备树、内核驱动与用户态服务的全部改造点。

---

## 1. 手写笔系统整体架构与交互原理

在 `erhai` 平板中，手写笔系统并非孤立的蓝牙外设或纯被动电容笔，而是由**无线充电线圈近场带内通信（CPS8601）+ 蓝牙低功耗（BLE GATT/HOGP）连接 + TDDI 主动电容触控数字化仪（NT36536）**三大硬件模块协同构成的闭环系统。

```mermaid
flowchart TD
    subgraph Hardware["硬件层 (Physical & Hardware)"]
        Pen["一加智能手写笔 (OnePlus Pencil / 换皮 OPPO Pencil 2)"]
        Coil["磁吸无线充电线圈 (TX Coil)"]
        CPS8601["CPS8601 充电管理 MCU (I2C: 0x41)"]
        NT36536["Novatek NT36536 TDDI 触控芯片"]
        BT["高通 WCN7860 蓝牙/Wi-Fi 芯片"]
    end

    subgraph Kernel["内核驱动层 (Linux Kernel Drivers)"]
        HBOOST["PMIC GLINK / HBOOST (7V / 10V 升压轨)"]
        CPS_DRV["cps8601.c 驱动<br/>(ASK 解调 / FSK 调制 / EPT 恢复 / sleep_gpiod)"]
        PSY["Power Supply 与 Sysfs<br/>(pen_address, present, pen_soc)"]
        NVT_DRV["nt36536 触控驱动<br/>(pen_type 1..6 -> 0x10..0x19)"]
    end

    subgraph Userspace["用户空间与桌面 (Userspace & Desktop)"]
        PEN_SVC["erhai-pen-connect (Python 守护进程)<br/>(ConnectDevice / 18093046 / hall / pen_type)"]
        BLUEZ["BlueZ (bluetoothd --experimental)<br/>D-Bus / GATT / BAS 接口"]
        HWDB["90-erhai-pencil-button.hwdb<br/>(KEY_F21 -> KEY_F18 / XF86Launch9)"]
        KDE["桌面与输入系统 (KDE / GNOME)"]
    end

    Pen -- "磁吸耦合 / ASK 反向散射 / 唤醒 FSK" --> Coil
    Coil --> CPS8601
    HBOOST -->|7V 待机 / 10V 充电| CPS8601
    CPS8601 -->|I2C 0x41 / GPIO 172 中断| CPS_DRV
    CPS_DRV --> PSY

    Pen -. "笔尖高频编码发射 (Tx)" .-> NT36536
    NT36536 --> NVT_DRV
    NVT_DRV -->|Linux Input / evdev| HWDB
    HWDB --> KDE

    PSY -->|udev uevent| PEN_SVC
    PEN_SVC -->|ConnectDevice + GATT 握手| BLUEZ
    BLUEZ <-->|BLE HOGP / 专有 2c 帧 / BAS| BT
    BT <-. "2.4GHz 蓝牙射频链路" .-> Pen
```

### 1.1 三大子系统协同机制
1. **磁吸与近场通信（CPS8601）**：
   - 手写笔吸附至线圈位时，谐振频率变化触发 `RX_ATTACH`，`cps8601` 通过 `pmic_glink` 开启 `hboost` 升压并解调手写笔回传的 ASK `0xc1` 校验帧与 `0xb6`/`0xb7` 地址帧，拼接出静态 BLE MAC 地址。
   - 笔身满电（`pen_soc >= 100`）时置位 `off_state_gpiod = 1` 切断无线充电并把 `hboost` 降回 7V，避免过充与额外发热。
2. **蓝牙低功耗绑定与 GATT 保活（BlueZ + `erhai-pen-connect`）**：
   - 手写笔蓝牙广播携带 `AD flags = 0x04`（未置位 Discoverable 位）等私有形态特性，常规 `StartDiscovery` 会忽略该设备；启用 `bluetoothd --experimental` 后，守护进程通过 `Adapter1.ConnectDevice(..., public)` 直接发起定向连接（并移除 `StartDiscovery` 回退与用户态 `fsk` 触发）。
   - `Paired=True` 且 `ServicesResolved=True` 后按特征值 `Flags` 订阅 `18093046` Notify、串行下发 `query_fw_version`（`2c060105`）及 `hall_in`（`2c 38 01 01`）/ `hall_out`（`2c 39 01 01`），并将 `2c 06 01` 返回的固件版本动态同步写入 `nt36536` `pen_type` sysfs；标准 BAS 电量由 BlueZ 与 UPower 原生维护。
3. **主动笔触控定位与侧键映射（NT36536 TDDI + udev hwdb）**：
   - NT36536 通过 `pen_type`（1–6，默认 1）映射原厂扩展主机命令 `0x7F` 子命令（`OnePlus Pencil` `4D45.04` 对应 Type 5 `0x18`）。
   - 笔身侧键默认上报 `0x70070 -> KEY_F21`，触发桌面全局 `XF86TouchpadToggle` 触控板切换（而 `KEY_F19` 在默认 XKB `inet(evdev)` 下为 `NoSymbol`）；通过 `evdev:input:b0005v330Ap0001*` 将其重映射为 `KEY_F18`（`XF86Launch9`，无系统冲突且可直接绑定）。

---

## 2. 与上游基线（`onepluspad-2pro-mainline` `v1.0.2`）的差异对比

### 2.1 设备树（DTS）与上电顺序（`v1.0.2` 上游已吸收）

* 涉及文件：`arch/arm64/boot/dts/qcom/sm8750-erhai.dts`、`drivers/power/supply/cps8601.c`
* 上游在 `v1.0.2`（`linux-sm8750` 提交 `158aae032479`，见 [issue #34](https://github.com/yzddmr6/onepluspad-2pro-mainline/issues/34#issuecomment-7384065283)）中已合入以下原厂对齐修复，本仓对应 DTS 补丁已移除：
  - **GPIO 172 上拉 pinctrl**：`pen_charger_int_default`（`gpio172`、`bias-pull-up`、`drive-strength = <2>`）已绑定至 `pen-charger@41`；
  - **原厂上电与固件自愈顺序**：`cps8601_power_on()` 先拉高 `sleep_gpiod`（领先 `sw_en` 20 ms），在读 Chip ID 前先执行 `cps8601_fw_check()` 并缓存固件镜像；
  - **`off_state_gpiod` 极性与 `sleep_gpiod` 释放**：修正 `off_state` 仅在注册 IRQ 期间置高禁止充电，初始化完成后释放 `sleep_gpiod = 0` 并执行 `cps8601_hw_reset()`；`cps8601_q_cali()` 改为使用 `sleep_gpiod` 而非驱动 `int_gpiod`；`hboost` 检查 ADSP `ret_code == 0`。

### 2.2 `cps8601` 无线充电驱动对齐修复（`0003`–`0006`，对应 PR #16）

* 涉及文件：`drivers/power/supply/cps8601.c`
* 对应内核补丁：[0003](../patches/kernel/0003-power-supply-cps8601-fix-wake-FSK-command-register.patch) / [0004](../patches/kernel/0004-power-supply-cps8601-restore-7-V-rail-and-emit-ueven.patch) / [0005](../patches/kernel/0005-power-supply-cps8601-read-16-bit-CHG_STATUS-and-hand.patch) / [0006](../patches/kernel/0006-power-supply-cps8601-inhibit-charging-at-full-SOC.patch)

在保留上游 `v1.0.2` 上电与固件核对修复的基础上，最终随 PR 对齐的 4 个单主题补丁覆盖以下修复：
1. **修正唤醒 FSK 寄存器（`0003`）**：改用 `regmap_write_bits(CTRL 0x0b, CPS8601_CMD_WAKE_FSK = BIT(5))` 对齐原厂 `oplus_wireless_pen.ko` (`cps_wls_irq_handler`)，替换锁死 MCU 的 `0x4b/0x4c/BIT(4)` 卸载序列。
2. **恢复 7 V 电源轨与 uevent 通知（`0004`）**：`RX_DETACH` 时将 `hboost` 降回 `7 V`（`hboost 100`），规范化 GPIO 复位、对称取消过期重试、先于 `RX_DETACH` 处理 `RX_FRAME`/`CHG_STATE`，在每次 `present` 跳变发送 `KOBJ_CHANGE` uevent，并使用 `READ_ONCE`/`WRITE_ONCE`。
3. **16 位 `CHG_STATUS` 与 EPT 恢复（`0005`）**：将 `0x3e` 修正为 16 位读取（`cps8601_read16()`），覆盖 `0x0ec0` 高字节 EPT 位，在 `RX_DETACH` 释放 `off_state_gpiod` 前发送 wake FSK。
4. **满电停充抑制（`0006`）**：`present` 在位且 `pen_soc >= 100` 时拉高 `off_state_gpiod` 抑制充电（维持 `10 V` 至取笔）并去重 `pen full` 日志。

### 2.3 触控驱动（NT36536）差异（`0007`，对应 PR #17）

* 涉及文件：`Documentation/ABI/testing/sysfs-driver-input-nt36536`、`drivers/input/touchscreen/nt36536/nt36536.{c,h}`
* 对应内核补丁：[0007-Input-nt36536-support-pen_type-sysfs-for-Type-1-6-st.patch](../patches/kernel/0007-Input-nt36536-support-pen_type-sysfs-for-Type-1-6-st.patch)

- 保持默认 `pen_type = 1`（`0x10`）兼容未配置用户态的场景，新增 `pen_type` sysfs（`1..6`）并在 `nvt_restore_pen_scan()` 中恢复配置值（用户态检测到 `4D45.04` 后自动写入 `5` 启用 `0x18`）。
- **关于亮屏重载固件**：NT36536 为无内置 Flash 的纯 SRAM TDDI 芯片，熄屏断电会清空 SRAM，`nvt_ts_resume()` 重新下发固件（~245 ms）为硬件强制必需流程，不可移除。

### 2.4 用户空间连接服务与键位适配差异

* 涉及文件：
  - [erhai-pen-connect](../packaging/erhai-device-support/tree/usr/libexec/erhai-pen-connect)
  - [erhai-pen.service](../packaging/erhai-device-support/tree/usr/lib/systemd/system/erhai-pen.service)
  - [10-erhai-experimental.conf](../packaging/erhai-device-support/tree/usr/lib/systemd/system/bluetooth.service.d/10-erhai-experimental.conf)
  - [10-state-dir.conf](../packaging/erhai-device-support/tree/usr/lib/systemd/system/erhai-pen.service.d/10-state-dir.conf)
  - [90-erhai-pencil-button.hwdb](../packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/90-erhai-pencil-button.hwdb)

| 核心维度 | 上游基线（`v1.0.2`） | 本项目最终实现（已与 PR #39 / #40 对齐） |
|---|---|---|
| **BLE 发现与直连** | 仅在吸附窗口运行 `StartDiscovery` 扫描 | 启用 `bluetoothd --experimental`，使用 `Adapter1.ConnectDevice(..., public)` 直连且不回退 `StartDiscovery`，并移除用户态 `fsk` 触发；`erhai-pen.service` 对齐 `WantedBy/PartOf=bluetooth.service` |
| **GATT 初始化与状态同步** | 未向笔身发送原厂专有 `2c` 帧或同步 `pen_type` | `Paired=True` 且 `ServicesResolved=True` 后按 `Flags` 订阅 `18093046` Notify，串行发送 `query_fw_version`（`2c060105`）及 `hall_in` / `hall_out`，独立 `gatt_retry_id` 退避（2 次 / 300 ms），并将固件版本动态同步至 `nt36536` `pen_type` |
| **电量维护与状态持久化** | 仅被动读取短暂吸附帧 | 通过 `StateDirectory=erhai-pen`（`0700` / `0077`）持久化 `/var/lib/erhai-pen/{address,pen_type}`（`InterfacesRemoved` 或换笔时统一清理并重置 `pen_type=1`）；BAS 电量交由 BlueZ / UPower 原生暴露 |
| **笔身侧键映射** | 默认 `KEY_F21`（在桌面下触发触控板切换） | 通过 `90-erhai-pencil-button.hwdb`（`evdev:input:b0005v330Ap0001*`）将 `KEYBOARD_KEY_70070` 重映射为 `f18`（`XF86Launch9`） |

---

## 3. 已实施修复与实机验证汇总表

| 序号 | 修复项目 | 所属模块 / 文件 | 核心目的 | 真机实测结果与状态 |
|---|---|---|---|---|
| **1** | GPIO 172 DTS 上拉与原厂上电顺序 | `sm8750-erhai.dts`、`cps8601.c`（上游 `v1.0.2`） | 解决开漏中断被下拉锁死与部分机型 `chip id mismatch: 0x0` | 中断引脚电平正常，原厂上电与 `sleep_gpiod` 释放已并入上游 (**已合入 v1.0.2**) |
| **2** | 唤醒 FSK `BIT(5)`、`7 V` 回落与 uevent | `cps8601.c`（补丁 `0003` / `0004`） | 避免 MCU 关断锁死，取笔后降压并保证每次吸附/脱离触发 uevent | 吸附充电、满电/取笔与 uevent 切换稳定 (**PR #16 已提交**) |
| **3** | 16 位 `CHG_STATUS` EPT 与满电停充 | `cps8601.c`（补丁 `0005` / `0006`） | 正确读取高字节 EPT 故障位并在 `pen_soc >= 100` 抑制充电 | 满电停充与周期充断控制正常 (**PR #16 已提交**) |
| **4** | 动态 `pen_type`（1..6）sysfs 与恢复 | `nt36536.{c,h}`（补丁 `0007`） | 按固件切换 `0x7F` 扫描子命令并在恢复后保持不丢失 | 一加智能手写笔（`OnePlus Pencil` / `4D45.04`, Type 5 `0x18`）书写、压感与唤醒恢复正常；Pro/换皮型号未实机验证 (**PR #17 已更新**) |
| **5** | `ConnectDevice` + `18093046` + `hall` + `pen_type` | `erhai-pen-connect` + systemd 单元/迁移 | 解决 `AD flags = 0x04` 漏检、满电重连、`deb-systemd-helper`/systemd 迁移与笔型同步 | 自动配对/直连、升级迁移与 `pen_type=5` 同步已在 Arch 与 Ubuntu RAM 实测正常 (**PR #39 已更新**) |
| **6** | 笔身侧键重映射 | `90-erhai-pencil-button.hwdb` | 消除侧键误触发触控板开关，且在默认 XKB 下可绑定 | 侧键稳定映射 `KEY_F18` / `XF86Launch9`，无误触且可绑定 (**PR #40 已提交**) |
