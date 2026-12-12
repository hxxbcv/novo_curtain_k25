"""配置流程：录入代理地址、PSK、设备 MAC 与登录密钥。"""
from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SCAN_INTERVAL

from .const import (
    CONF_ADDRESS_TYPE,
    CONF_LOGIN_KEY,
    CONF_MAC,
    CONF_PSK,
    DEFAULT_ADDRESS_TYPE,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .k25 import K25Client, mac_to_int

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
        vol.Optional(CONF_PSK, default=""): str,
        vol.Required(CONF_MAC): str,
        vol.Required(CONF_LOGIN_KEY): str,
        vol.Optional(CONF_ADDRESS_TYPE, default=DEFAULT_ADDRESS_TYPE): vol.In([0, 1]),
        vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): int,
    }
)


class NovoCurtainConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """单设备配置流程。"""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                mac_hex = mac_to_int(user_input[CONF_MAC])
                key = bytes.fromhex(user_input[CONF_LOGIN_KEY].replace(" ", ""))
                if len(key) != 32:
                    raise ValueError("登录密钥应为 32 字节(64 hex)")
                client = K25Client(
                    host=user_input[CONF_HOST],
                    port=int(user_input[CONF_PORT]),
                    psk=user_input.get(CONF_PSK) or None,
                    mac_hex=mac_hex,
                    login_key=key,
                    address_type=int(user_input[CONF_ADDRESS_TYPE]),
                )
                await client.get_state()  # 真机校验
            except ValueError as err:
                _LOGGER.error("配置校验失败: %s", err)
                errors["base"] = "invalid_auth"
            except Exception as err:  # noqa: BLE001
                _LOGGER.error("连接设备失败: %s", err)
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(f"{mac_hex:012x}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="NOVO K25 Curtain", data=user_input
                )
        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )
