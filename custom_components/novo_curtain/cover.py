"""Cover 实体：NOVO K25 窗帘。"""
from __future__ import annotations

import logging

from homeassistant.components.cover import (
    ATTR_POSITION,
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, STATUS_CLOSING, STATUS_OPENING, STATUS_STOP
from .coordinator import NovoCurtainCoordinator
from .k25 import K25Client

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([NovoCurtainCover(data["coordinator"], data["client"], entry)])


class NovoCurtainCover(CoordinatorEntity[NovoCurtainCoordinator], CoverEntity):
    """NOVO K25 窗帘实体。"""

    _attr_has_entity_name = True
    _attr_translation_key = "curtain"
    _attr_device_class = CoverDeviceClass.CURTAIN
    _attr_supported_features = (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.STOP
        | CoverEntityFeature.SET_POSITION
    )

    def __init__(
        self, coordinator: NovoCurtainCoordinator, client: K25Client, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._client = client
        self._attr_unique_id = f"{entry.entry_id}_cover"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.unique_id or entry.entry_id)},
            "name": "NOVO K25",
            "manufacturer": "NOVO / Xiaomi BLE Mesh",
            "model": "novo.curtain.k25",
        }

    @property
    def _data(self) -> dict:
        return self.coordinator.data or {}

    @property
    def current_cover_position(self) -> int | None:
        pos = self._data.get("position")
        return pos if isinstance(pos, int) else None

    @property
    def is_closed(self) -> bool | None:
        pos = self.current_cover_position
        return None if pos is None else pos == 0

    @property
    def is_opening(self) -> bool:
        return self._data.get("status") == STATUS_OPENING

    @property
    def is_closing(self) -> bool:
        return self._data.get("status") == STATUS_CLOSING

    def _optimistic(self, position: int | None = None, status: int | None = None) -> None:
        """命令发出前先更新一次界面，避免“点了没反应”的观感。"""
        data = dict(self.coordinator.data or {})
        if position is not None:
            data["position"] = position
        if status is not None:
            data["status"] = status
        if data:
            self.coordinator.async_set_updated_data(data)

    async def _run_and_refresh(self, coro) -> None:
        try:
            # BLE 建链/登录最多可能花十几秒（弱信号），期间先保持实体在 written 状态
            self.async_write_ha_state()
            result = await coro
        except Exception as err:  # noqa: BLE001
            _LOGGER.error("控制 K25 失败: %s", err)
            return
        # 命令已在同一连接内读回状态，直接写入协调器；
        # 不再触发额外的一次 BLE 连接（连续连接会让代理返回 133）。
        if isinstance(result, dict):
            self.coordinator.async_set_updated_data(result)

    async def async_open_cover(self, **kwargs) -> None:
        self._optimistic(position=100, status=STATUS_OPENING)
        await self._run_and_refresh(self._client.open_cover())

    async def async_close_cover(self, **kwargs) -> None:
        self._optimistic(position=0, status=STATUS_CLOSING)
        await self._run_and_refresh(self._client.close_cover())

    async def async_stop_cover(self, **kwargs) -> None:
        self._optimistic(status=STATUS_STOP)
        await self._run_and_refresh(self._client.stop_cover())

    async def async_set_cover_position(self, **kwargs) -> None:
        pos = kwargs.get(ATTR_POSITION)
        if pos is None:
            return
        self._optimistic(position=int(pos))
        await self._run_and_refresh(self._client.set_position(int(pos)))
