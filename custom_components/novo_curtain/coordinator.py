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

    async def _async_update_data(self) -> dict:
        try:
            return await self.client.get_state()
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"读取 K25 状态失败: {err}") from err
