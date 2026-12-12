"""数据轮询协调器：短连接周期读取窗帘状态。"""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN
from .k25 import K25Client

_LOGGER = logging.getLogger(__name__)


class NovoCurtainCoordinator(DataUpdateCoordinator[dict]):
    """按 scan_interval 周期短连接读取 K25 状态。"""

    def __init__(self, hass: HomeAssistant, client: K25Client, scan_interval: int) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client

    async def async_warm_up(self) -> dict | None:
        """HA 启动完成后调用：建立常驻会话并取一次状态（会真正发起 BLE 连接）。"""
        try:
            data = await self.client.get_state()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("预热 K25 会话失败: %s", err)
            return None
        if isinstance(data, dict) and data:
            self.async_set_updated_data(data)
        return data

    async def _async_update_data(self) -> dict:
        # 关键：只有已存在常驻会话时才读状态；
        # 绝不在此主动建链，否则会和用户点击的命令抢同一条 BLE 链路 → 一分钟延迟 / 133。
        if not self.client.is_warm:
            return self.data or {}
        try:
            return await self.client.get_state()
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"读取 K25 状态失败: {err}") from err
