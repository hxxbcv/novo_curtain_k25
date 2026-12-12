# NOVO K25 窗帘 —— Home Assistant 本地集成

> 简体中文 | [English](README.en.md)

让 **乐屋 / NOVO K25** 管状窗帘电机（小米 BLE Mesh，`novo.curtain.k25`，米家名“高端AI智能卷帘”）
在 Home Assistant 里获得**本地直连**控制——**不依赖米家云、不需要额外买小米 Mesh 网关**。
通过现有的 ESPHome / Kiosk Satellite 蓝牙代理直接与该设备建立 BLE 连接。

> 这是一个社区逆向工程项目，与 NOVO、小米官方均无关联，也未获其背书或支持。请自行承担使用风险。

## 功能

- `cover` 实体，支持 **打开 / 关闭 / 停止**
- **设置开合百分比**（0–100；0 = 全遮，100 = 全开）
- **读取**当前位置、运行状态
- 全程本地，每次操作/轮询走一次短 BLE 连接

## 前置条件

- Home Assistant 2024.1 或更新版本。
- 一台 HA 可访问的 ESPHome / Kiosk Satellite 蓝牙代理，且**开启了主动 GATT 连接**
  （Kiosk Satellite ≥ 2026.8.53，或任意 ESP32 代理）。
- 该窗帘的 **32 字节登录密钥**（获取方法见 [docs/GET_LOGIN_KEY.md](docs/GET_LOGIN_KEY.md)）。
- `aioesphomeapi`（HA 的 ESPHome 集成已自带；`manifest.json` 中已声明）。

## 安装

### 手动
1. 把 `custom_components/novo_curtain/` 复制到 HA 的 `config/custom_components/` 目录；
2. 重启 Home Assistant；
3. **设置 → 设备与服务 → 添加集成 → “NOVO K25 Curtain”**。

### HACS（自定义仓库）
1. HACS → 集成 → 右上角 ⋮ → 自定义仓库 → 填入本仓库地址，类别选 *Integration*；
2. 安装 “NOVO K25 Curtain”，重启后按上面步骤添加集成。

## 配置项

| 字段 | 说明 | 示例 |
|---|---|---|
| host | 蓝牙代理 IP 地址 | `<YOUR_PROXY_IP>` |
| port | ESPHome API 端口 | `6053` |
| psk | ESPHome API 加密密钥（无则留空） | |
| mac | 窗帘 BLE MAC 地址 | `<DEVICE_MAC>` |
| login_key | 32 字节登录密钥，64 位十六进制 | `<LOGIN_KEY_HEX>` |
| address_type | 0 = 公共地址 | `0` |
| scan_interval | 轮询间隔（秒） | `30` |

提交表单时会先做一次真实登录校验，通过后才创建条目。

## 工作原理

每次操作走一次短连接：BLE 连接 → 发现小米 FE95 服务句柄（`0x0010` 认证通道、`0x0016` 传输通道）
→ ECDH(secp256r1) + HKDF 登录 → 在 `0x001a` / `0x001b` 上用 AES-128-CCM 承载 **MIoT-BLE Spec v2**
帧（`set_properties` / `get_properties`）控制电机与读取状态。完整协议说明见 [docs/PROTOCOL.md](docs/PROTOCOL.md)。

## 已知限制

- 老款安卓蓝牙代理（Android ≤ 11，例如被复用的平板）最多支持 **2 条并发 BLE 连接**。
  不要同时用米家 App 或手机连接该设备。
- 两次连接过于频繁会触发设备/代理的短暂冷却。集成已内置重试与退避，必要时调大 `scan_interval`。
- 状态以轮询为主。后续可利用 `0x001b` 上的 `properties_changed` 扩展为实时推送。


## 故障排查

**点击一次后再次点击无反应 / 日志出现 `BLE 连接失败 error=133`、代理 `EOF received`**
- 这是蓝牙代理（尤其被复用的安卓平板，Android ≤11 只有 2 条 BLE 连接）**链路未及时释放或并发连接过多**导致的。
  0.1.1 起已做优化：复用同一条 ESPHome API 连接、每次操作后等待释放、连续连接自动冷却重试、操作后直接用本次回读的状态刷新实体（不再额外发起一次连接）。
- 仍然偶发时：把 `scan_interval` 调大（如 60–120 秒）；确保**手机米家 App、iPhone、其它 BLE 工具没有同时连接该窗帘**；K92 上不要跑其它占 BLE 的程序。
- 首次点击若失败，实体通常会在数秒后自动重试成功；持续失败请重启一次集成。

## 免责声明

本项目仅用于你所拥有硬件的互操作性逆向。不提供任何担保。请勿用它访问你无权控制的设备。

## 许可证

MIT —— 详见 [LICENSE](LICENSE)。
