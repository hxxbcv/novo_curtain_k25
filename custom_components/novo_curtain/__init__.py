"""NOVO K25 窗帘 —— Home Assistant 集成入口。"""
from __future__ import annotations

import asyncio
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    EVENT_HOMEASSISTANT_STARTED,
)
from homeassistant.core import HomeAssistant

from .const import (
    CONF_ADDRESS_TYPE,
    CONF_LOGIN_KEY,
    CONF_MAC,
    CONF_PSK,
    DEFAULT_ADDRESS_TYPE,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import NovoCurtainCoordinator
from .k25 import K25Client, mac_to_int

_LOGGER = logging.getLogger(__name__)

NovoCurtainConfigEntry = ConfigEntry


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """建立客户端与协调器，转发到 cover 平台。"""
    data = entry.data
    client = K25Client(
        host=data[CONF_HOST],
        port=int(data.get(CONF_PORT, DEFAULT_PORT)),
        psk=data.get(CONF_PSK) or None,
        mac_hex=mac_to_int(data[CONF_MAC]),
        login_key=bytes.fromhex(data[CONF_LOGIN_KEY].replace(" ", "")),
        address_type=int(data.get(CONF_ADDRESS_TYPE, DEFAULT_ADDRESS_TYPE)),
    )
    coordinator = NovoCurtainCoordinator(
        hass, client, int(data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
    )
    # 关键：不要在 setup 里同步做第一次 BLE 连接+登录（会阻塞 HA 启动 ~30s）。
    # 先用空数据让实体就绪（状态显示为 unknown），再在后台预热会话。
    coordinator.async_set_updated_data({})

    # 常驻长连接：登录会话永不过期，后台每 25s 心跳保活
    client.keepalive_interval = 25.0

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "client": client,
        "coordinator": coordinator,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _warm_up(*_args) -> None:
        # 等 HA 完全启动、ESPHome 代理初始化完成后再动蓝牙，
        # 避免在启动阶段和 ESPHome 集成抢同一个代理/蓝牙栈（否则会拖慢整体启动）。
        await asyncio.sleep(8)
        # 后台无限重试：窗帘靠电池供电、RSSI 常常只有 -85~-90dBm，
        # 一次失败就放弃会导致实体永远“未知”。这里会一直重试直到长连接建立。
        backoff = 5
        while True:
            data = await coordinator.async_warm_up()
            if data:
                _LOGGER.info("K25 常驻长连接已建立: %s", data)
                return
            _LOGGER.debug("K25 预热未成功，%ss 后重试", backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 120)

    if hass.is_running:
        # 集成热重载（HA 已在运行）：安全地调度到事件循环
        entry.async_create_task(hass, _warm_up())
    else:
        # HA 正在启动：注册异步监听，绝不在非事件循环线程里 create_task
        entry.async_on_unload(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _warm_up)
        )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载条目。"""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        data = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if data:
            try:
                await data["client"].close()
            except Exception:  # noqa: BLE001
                pass
    return unload_ok
