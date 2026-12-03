# 一加平板 2 Pro（`erhai`）手写笔系统排查、修复与上游基线对比技术全景文档

本文档系统性汇总针对 **一加平板 2 Pro（OnePlus Pad 2 Pro / 代号 `erhai` / 型号 OPD2413 / SM8750P 平台）** 在适配 **Arch Linux ARM + KDE Plasma 6** 环境下，针对 **一加手写笔 2（OnePlus Pencil 2 / Stylo 2）** 无线充电状态异常、EPT 周期故障、休眠功耗、BLE 发现与 GATT 握手、久置唤醒以及侧键键位冲突等全链路问题的深入技术分析、修复方案与真机实测结果。

文档以 **上游基线（`onepluspad-2pro-mainline` `v1.0.1` 与 `linux-sm8750` 提交 `923afcd8b90b`）** 为基准，对比设备树、内核驱动与用户态服务的全部改造点。

---

## 1. 手写笔系统整体架构与交互原理

在 `erhai` 平板中，手写笔系统并非孤立的蓝牙外设或纯被动电容笔，而是由**无线充电线圈近场带内通信（CPS8601）+ 蓝牙低功耗（BLE GATT/HOGP）连接 + TDDI 主动电容触控数字化仪（NT36536）**三大硬件模块协同构成的闭环系统。

```mermaid
flowchart TD
    subgraph Hardware["硬件层 (Physical & Hardware)"]
        Pen["OnePlus Pencil 2 (内置 MCU / IMU / 电池 / 笔尖 Tx)"]
        Coil["磁吸无线充电线圈 (TX Coil)"]
        CPS8601["CPS8601 充电管理 MCU (I2C: 0x41)"]
        NT36536["Novatek NT36536 TDDI 触控芯片"]
        BT["高通 WCN7860 蓝牙/Wi-Fi 芯片"]
    end

    subgraph Kernel["内核驱动层 (Linux Kernel Drivers)"]
        HBOOST["PMIC GLINK / HBOOST (7V / 10V 升压轨)"]
        CPS_DRV["cps8601.c 驱动<br/>(ASK 解调 / FSK 调制 / EPT 恢复 / sleep_gpiod)"]
        PSY["Power Supply 与 Sysfs<br/>(pen_address, present, pen_soc)"]
        NVT_DRV["nt36536.c 触控驱动<br/>(Type5 pen_scan 0x18 / 灵敏度 0x25 0x03)"]
    end

    subgraph Userspace["用户空间与桌面 (Userspace & Desktop)"]
        PEN_SVC["erhai-pen-connect (Python 守护进程)<br/>(ConnectDevice / 5 组 GATT / hall_in|out / 120s 电量轮询)"]
        BLUEZ["BlueZ (bluetoothd --experimental)<br/>D-Bus / GATT 接口"]
        HWDB["90-erhai-pencil-button.hwdb<br/>(KEY_F21 -> KEY_F19)"]
        KDE["KDE Plasma 6 桌面与输入系统"]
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
   - 手写笔蓝牙广播携带 `AD flags = 0x04`（BR/EDR Not Supported）等私有形态特性，常规 `StartDiscovery` 容易漏检；启用 `bluetoothd --experimental` 后，守护进程通过 `Adapter1.ConnectDevice(public)` 直接以已获取的 MAC 发起定向连接。
   - 连接建立后订阅 5 组 GATT 特征（`18093046`、`180937bc`、`1809396a`、`180938ac`、`00002a19`），按顺序发送 `2c` 初始化帧及 `hall_in`（`2c 38 01 01`）/ `hall_out`（`2c 39 01 01`）通知笔身当前磁吸状态，并每 120 秒轮询一次电量（BAS `00002a19` + `2c 08 01 01`）。
3. **主动笔触控定位与侧键映射（NT36536 TDDI + udev hwdb）**：
   - NT36536 使用 Type5 笔扫描指令（`0x18`）与灵敏度指令（`0x25 0x03`）接收笔尖主动电容信号。
   - 笔身侧键默认上报 `0x70070 -> KEY_F21`，与 KDE Plasma 全局 `XF86TouchpadToggle` 热键冲突；通过 hwdb 将其重映射为无冲突的 `KEY_F19`。

---

## 2. 与上游基线（`onepluspad-2pro-mainline` `v1.0.1`）的差异对比

### 2.1 设备树（DTS）差异

* 涉及文件：`arch/arm64/boot/dts/qcom/sm8750-erhai.dts`
* 对应内核补丁：[0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch](../patches/kernel/0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch)

| 配置维度 | 上游基线（`v1.0.1` / `923afcd8b90b`） | 本项目修复 | 影响说明 |
|---|---|---|---|
| **GPIO 172 pinctrl** | `pen-charger@41` 仅声明 `int-gpios`，未配置 `pinctrl-0` | 新增 `wls_charge_int_default`（`gpio172`、`bias-pull-up`、`drive-strength = <2>`）并绑定至 `pen-charger@41` | 修复开漏中断线被外部下拉锁死导致磁吸/脱离事件丢失的问题。 |

### 2.2 `cps8601` 无线充电驱动差异

* 涉及文件：`drivers/power/supply/cps8601.c`
* 对应内核补丁：
  - [0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch](../patches/kernel/0002-power-supply-cps8601-run-initial-q-cali-send-wake-FS.patch)
  - [0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch](../patches/kernel/0004-power-supply-cps8601-align-sleep-EPT-hboost-and-wake.patch)

通过反汇编原厂 Android `oplus_wireless_pen.ko` 对齐以下核心逻辑：
1. **初始化 Q-cali 校准与释放 `sleep_gpiod`（TLMM 106）**：
   - 在 `cps8601_init_work()` 中主动执行 `cps8601_q_cali(chip)`，并在初始化就绪后将 `sleep_gpiod` 拉低为 `0`（对齐原厂 `init_work_func`），防止 MCU 一直处于强制唤醒状态而导致满电后残留 ~1W 功耗与 `EPT 0x200` 高频循环。
2. **修正唤醒 FSK 序列与发送时机**：
   - 移除了早期误将 `0x4b=0x1f / 0x4c=0xac / BIT(4)` 硬件关断锁死序列作为唤醒包的问题；
   - 改为与原厂一致的 `CTRL(0x0b) |= BIT(5)` 读改写，且**仅在触发 EPT 故障恢复摘笔时发送**，避免正常摘笔无条件触发 EPT。
3. **16 位 EPT 检测与空闲重武装恢复**：
   - 将 `CPS8601_REG_CHG_STATUS`（`0x3e`）由 8 位读取修正为 16 位读取，准确识别 `0x0200` / `0x0800` 等故障掩码（`0x0ec0`）；
   - 发生 EPT 故障时置位 `off_state_gpiod` 并调度 `ept_recover_work`，在脱磁空闲后重新武装扫描。
4. **满电停充与 `hboost` 降压**：
   - 当 `pen_soc >= 100` 时置位 `off_state_gpiod = 1` 切断 TX 充电、`cps8601_attach_work()` 将 `hboost` 从 `160`（10V）降回 `100`（7V），并对 `pen full` 日志去重；`RX_ATTACH`/`RX_DETACH` 正确更新 `present`、`pen_soc`、`scan_gpiod` 与 uevent 通知。

### 2.3 触控驱动（NT36536）差异

* 涉及文件：`drivers/input/touchscreen/nt36536/nt36536.c`、`drivers/input/touchscreen/nt36536/nt36536.h`
* 对应内核补丁：[0005-input-touchscreen-nt36536-use-type5-pen-scan-and-sen.patch](../patches/kernel/0005-input-touchscreen-nt36536-use-type5-pen-scan-and-sen.patch)

- 引入 `nvt_ext_cmd_arg(u8 sub_cmd, u8 arg)`，将笔扫描控制切换为原厂 Type5 命令 `0x18` 并下发笔灵敏度命令 `0x25 0x03`。
- **关于亮屏重载固件**：NT36536 为无内置 Flash 的纯 SRAM TDDI 芯片，熄屏断电会清空 SRAM，`nvt_ts_resume()` 重新下发固件（~245 ms）为硬件强制必需流程，不可移除。

### 2.4 用户空间连接服务与键位适配差异

* 涉及文件：
  - [erhai-pen-connect](../packaging/erhai-device-support/tree/usr/libexec/erhai-pen-connect)
  - [10-erhai-experimental.conf](../packaging/erhai-device-support/tree/usr/lib/systemd/system/bluetooth.service.d/10-erhai-experimental.conf)
  - [10-state-dir.conf](../packaging/erhai-device-support/tree/usr/lib/systemd/system/erhai-pen.service.d/10-state-dir.conf)
  - [90-erhai-pencil-button.hwdb](../packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/90-erhai-pencil-button.hwdb)

| 核心维度 | 上游基线（`v1.0.1`） | 本项目最终实现 |
|---|---|---|
| **BLE 发现与直连** | 仅在吸附窗口运行 `StartDiscovery` 扫描 | 启用 `bluetoothd --experimental`，优先使用 `Adapter1.ConnectDevice(public)` 直连已知/缓存 MAC；吸附休眠时先发 `wake FSK` |
| **GATT 初始化与状态同步** | 未向笔身发送原厂专有 `2c` 帧与 `hall` 状态 | 自动订阅 `18093046`、`180937bc`、`1809396a`、`180938ac`、`00002a19` 五组特征，按序发送 `2c` 初始化帧及 `hall_in`（`2c 38 01 01`）/ `hall_out`（`2c 39 01 01`），并对 `2c 90` 休眠心跳与 `1809396a` 去重 |
| **电量轮询与 MAC 持久化** | 仅被动读取短暂吸附帧 | 通过 `StateDirectory=erhai-pen` 持久化 `/var/lib/erhai-pen/pen_mac`；每 120 秒轮询一次 BAS `00002a19` 与 `2c 08 01 01`（仅电量变化时输出 INFO 日志） |
| **笔身侧键映射** | 默认 `KEY_F21`（在 KDE 下触发触控板切换） | 通过 `90-erhai-pencil-button.hwdb` 将 `KEYBOARD_KEY_70070` 重映射为 `f19` |

---

## 3. 已实施修复与实机验证汇总表

| 序号 | 修复项目 | 所属模块 / 文件 | 核心目的 | 真机实测结果与状态 |
|---|---|---|---|---|
| **1** | GPIO 172 DTS 上拉配置 | `sm8750-erhai.dts`（补丁 `0002`） | 解决开漏中断被下拉锁死问题 | 中断引脚电平正常，磁吸/脱离实时触发 (**已验证**) |
| **2** | 初始 Q-cali 与 `sleep_gpiod` 释放 | `cps8601.c`（补丁 `0002`、`0004`） | 初始化谐振校准并消除待机 ~1W 功耗与 EPT 死循环 | 满电与休眠功耗恢复正常，EPT 76Hz 循环消除 (**已验证**) |
| **3** | 16 位 EPT 检测、`hboost` 降压与 `wake FSK` 对齐 | `cps8601.c`（补丁 `0004`） | 防止误发关断序列，满电停充并将 10V 降回 7V，EPT 后自恢复 | 吸附充电、满电停充及 EPT 恢复工作正常 (**已验证**) |
| **4** | Type5 笔扫描与灵敏度命令 | `nt36536.c` / `.h`（补丁 `0005`） | 对齐原厂 TDDI 主动笔扫描与灵敏度指令 | 书写流畅，长期静置后直接唤醒书写稳定 (**已验证**) |
| **5** | `ConnectDevice` + GATT 握手 + `hall` 帧 + 电量轮询 | `erhai-pen-connect` + systemd drop-in | 解决 `AD flags = 0x04` 漏检、自动重连与电量同步 | 自动配对/直连、吸附休眠同步与 120s 电量更新正常 (**已验证**) |
| **6** | 笔身侧键重映射 | `90-erhai-pencil-button.hwdb` | 消除 KDE 下侧键误触发触控板开关的问题 | 侧键稳定上报 `KEY_F19`，无全局快捷键冲突 (**已验证**) |
