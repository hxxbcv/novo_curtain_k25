"""NOVO K25 窗帘 —— Home Assistant 集成入口。"""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SCAN_INTERVAL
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

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "client": client,
        "coordinator": coordinator,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _warm_up() -> None:
        try:
            await coordinator.async_refresh()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("后台预热 K25 会话失败（将按轮询重试）: %s", err)

    hass.async_create_task(_warm_up())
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
