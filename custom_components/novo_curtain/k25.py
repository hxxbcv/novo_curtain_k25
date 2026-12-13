"""NOVO K25 窗帘 —— 米家 BLE Mesh 本地协议（经 ESPHome/Kiosk Bluetooth Proxy）。

协议来自真机抓包 + Frida 提取的登录密钥验证（见 docs/PROTOCOL.md）。
纯 BLE 直连：connect → 登录(ECDH+confirm) → 0xF0 协商 → 加密数据帧 → 断开。
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import struct
import time
import zlib
from contextlib import asynccontextmanager

try:
    from aioesphomeapi import APIClient
except ImportError:  # pragma: no cover
    APIClient = None

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.ciphers.aead import AESCCM

SALT = b"miot-mesh-login-salt"
INFO = b"miot-mesh-login-info"

# 2.p.4 运行状态
STATUS_MAP = {0: "closing", 1: "opening", 2: "stop"}


def mac_to_int(mac: str) -> int:
    """把 'AA:BB:CC:DD:EE:FF' 形式的 MAC 转成整数句柄（ESPHome 要求 int）。"""
    c = str(mac).replace(":", "").replace("-", "").replace(".", "").strip()
    if len(c) != 12:
        raise ValueError(f"非法 MAC 地址: {mac}")
    return int(c, 16)


# ---------------------------------------------------------------- 基础
def _fit(fn, **kw):
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return kw
    if any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values()):
        return kw
    return {k: v for k, v in kw.items() if k in sig.parameters}


def hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm, t, i = b"", b"", 1
    while len(okm) < length:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        okm += t
        i += 1
    return okm[:length]


def crc32_le(data: bytes) -> bytes:
    return struct.pack("<I", zlib.crc32(bytes(data)) & 0xFFFFFFFF)


def derive_session(shared: bytes, login_key: bytes) -> bytes:
    return hkdf_sha256(bytes(shared) + bytes(login_key), SALT, INFO, 64)


def make_confirm(session: bytes, dev_pub64: bytes) -> bytes:
    nonce = bytes(range(0x10, 0x1C))
    return AESCCM(session[16:32], tag_length=4).encrypt(nonce, crc32_le(dev_pub64), None)


def enc_record(session: bytes, counter: int, pt: bytes) -> bytes:
    nonce = session[36:40] + b"\x00\x00\x00\x00" + struct.pack("<I", counter)
    return struct.pack("<H", counter & 0xFFFF) + AESCCM(session[16:32], tag_length=4).encrypt(nonce, pt, None)


def dec_record(session: bytes, seq: int, rec: bytes) -> bytes:
    nonce = session[32:36] + b"\x00\x00\x00\x00" + struct.pack("<I", seq)
    return AESCCM(session[0:16], tag_length=4).decrypt(nonce, rec[2:], None)


def ec_new():
    return ec.generate_private_key(ec.SECP256R1())


def ec_pub64(priv) -> bytes:
    return priv.public_key().public_bytes(serialization.Encoding.X962,
                                          serialization.PublicFormat.UncompressedPoint)[1:]


def ec_shared(priv, dev_pub64: bytes) -> bytes:
    peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b"\x04" + dev_pub64)
    return priv.exchange(ec.ECDH(), peer)


# ---------------------------------------------------------------- MIoT-BLE spec v2 帧
def _hdr(total: int, tid: int, op: int) -> bytes:
    return struct.pack("<H", (2 << 12) | (total & 0x0FFF)) + struct.pack("<H", tid) + bytes([op])


def frame_exchange(tid: int = 1) -> bytes:
    return _hdr(5, tid, 0xF0)


def frame_get_status(tid: int = 2) -> bytes:
    # 读 2.p.2(位置) / 2.p.3(反向) / 2.p.4(状态)。2.p.1 只写不可读，故不查。
    body = bytes([3, 2, 2, 0, 2, 3, 0, 2, 4, 0])
    return _hdr(5 + len(body), tid, 0x02) + body


def frame_set(piid: int, val: int, tid: int = 3) -> bytes:
    # set_properties 单属性，value 为 uint8
    body = bytes([1, 2, piid & 0xFF, (piid >> 8) & 0xFF]) + struct.pack("<H", (1 << 12) | 1) + bytes([val & 0xFF])
    return _hdr(5 + len(body), tid, 0x00) + body


def parse_get_rsp(pt: bytes) -> dict[int, int]:
    """解析 get_rsp: count, 每项 siid(1) piid(2LE) code(2LE) type_len(2LE) value(len)。"""
    out: dict[int, int] = {}
    if len(pt) < 6 or pt[4] != 0x03:
        return out
    body = pt[5:]
    if not body:
        return out
    count = body[0]
    i = 1
    for _ in range(count):
        if i + 7 > len(body):
            break
        siid = body[i]
        piid = body[i + 1] | (body[i + 2] << 8)
        code = body[i + 3] | (body[i + 4] << 8)
        type_len = body[i + 5] | (body[i + 6] << 8)
        vlen = type_len & 0x0FFF
        val = body[i + 7:i + 7 + vlen]
        i += 7 + vlen
        if code != 0 or siid != 2 or not val:
            continue
        out[piid] = int.from_bytes(val, "big")
    return out


# ---------------------------------------------------------------- 连接内会话
class _Sess:
    def __init__(self, cli, addr):
        self.cli = cli
        self.addr = addr
        self.q: asyncio.Queue = asyncio.Queue()
        self.by_handle: dict[int, str] = {}
        self.h: dict[str, int] = {}
        self.dead = False

    def on_notify(self, handle: int, payload: bytes):
        self.q.put_nowait((self.by_handle.get(handle, f"{handle:04x}"), bytes(payload)))

    async def write(self, key: str, data: bytes):
        h = self.h[key]
        await self.cli.bluetooth_gatt_write(self.addr, h, data,
                                            **_fit(self.cli.bluetooth_gatt_write, response=False))

    async def wait(self, pred, timeout=8.0):
        end = asyncio.get_running_loop().time() + timeout
        while True:
            remain = end - asyncio.get_running_loop().time()
            if remain <= 0:
                return None
            try:
                key, data = await asyncio.wait_for(self.q.get(), remain)
            except asyncio.TimeoutError:
                return None
            if pred(key, data):
                return (key, data)

    async def mtu_pingpong(self):
        for _ in range(6):
            got = await self.wait(lambda k, d: k == "0016" and d[:3] == b"\x00\x00\x04", 6)
            if not got:
                return False
            _, d = got
            await self.write("0016", b"\x00\x00\x05" + d[3:])
            if len(d) > 200:
                return True
        return True

    async def parcel_send(self, pkg: int, payload: bytes, retries: int = 3):
        cnt = max(1, (len(payload) + 199) // 200)
        start = bytes([0, 0, 0, pkg, cnt, 0])
        ack = None
        for _ in range(retries):
            await self.write("0016", start)
            ack = await self.wait(lambda k, d: k == "0016" and d[:3] == b"\x00\x00\x01", 1.6)
            if ack:
                break
            await asyncio.sleep(0.7)
        if not ack:
            return False
        for idx in range(cnt):
            chunk = payload[idx * 200:(idx + 1) * 200]
            await self.write("0016", bytes([idx + 1, 0]) + chunk)
        return True

    async def recv_parcel(self, timeout=6.0):
        got = await self.wait(lambda k, d: k == "0016" and d[:3] == b"\x00\x00\x02", timeout)
        if not got:
            return None, None
        _, d = got
        await self.write("0016", b"\x00\x00\x03\x00")
        return d[3], d[4:]

    async def login_ok(self, timeout=6.0):
        got = await self.wait(lambda k, d: k == "0010" and d[:1] == b"\x51", timeout)
        return bool(got)

    async def data_send(self, rec: bytes):
        await self.write("001a", b"\x00\x00\x00\x00\x01\x00")
        if not await self.wait(lambda k, d: k == "001a" and d[:3] == b"\x00\x00\x01", 2.0):
            return False
        await self.write("001a", b"\x01\x00" + rec)
        await self.wait(lambda k, d: k == "001a" and d[:3] == b"\x00\x00\x01", 2.0)
        return True

    async def collect(self, session: bytes, timeout: float):
        """收集本轮下行帧；首帧最多等 1.0s，之后帧间静默 0.3s 即返回（降低时延）。"""
        out = []
        end = asyncio.get_running_loop().time() + timeout
        first = True
        while True:
            remain = end - asyncio.get_running_loop().time()
            if remain <= 0:
                break
            w = 1.0 if first else 0.3
            got = await self.wait(
                lambda k, d: k == "001b" and d[:3] == b"\x00\x00\x02" and len(d) >= 8,
                max(0.05, min(w, remain)))
            if not got:
                break
            first = False
            _, d = got
            seq = struct.unpack("<H", d[4:6])[0]
            rec = d[4:]
            await self.write("001b", b"\x00\x00\x03\x00")
            try:
                out.append(dec_record(session, seq, rec))
            except Exception:  # noqa: BLE001
                pass
        return out


def _uuid_matches(u: str, n: str) -> bool:
    u = u.lower().replace("-", "")
    n = n.lower().replace("-", "")
    if len(n) == 4:
        return u[:8] in ("0000" + n, n + "0000") or u[4:8] == n
    return u == n


def _fmt_uuid(u) -> str:
    if isinstance(u, str):
        return u.lower()
    raw = bytes(u)
    if len(raw) == 2:
        return f"{int.from_bytes(raw, 'little'):04x}"
    if len(raw) == 16:
        h = raw[::-1].hex()
        return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"
    return raw.hex()


# ---------------------------------------------------------------- 对外客户端
class K25Client:
    """常驻 BLE 会话的客户端。

    首次控制时建立一条 BLE 链路并完成登录，之后**复用同一条链路**下发命令，
    避免“每条命令都重连+重登录”带来的数秒时延与代理 133。
    空闲超过 idle_timeout 秒自动断开以释放代理的连接槽位。
    """

    def __init__(self, host: str, port: int, psk: str | None, mac_hex: int,
                 login_key: bytes, address_type: int = 0, idle_timeout: float = None):
        self.host = host
        self.port = port
        self.psk = psk
        self.addr = mac_hex
        self.login_key = login_key
        self.address_type = address_type
        self._lock = asyncio.Lock()
        self._cli = None          # 复用的 ESPHome API(TCP) 连接
        self._s = None            # 常驻 BLE 会话 _Sess
        self._keys = None         # 常驻 session keys
        self._ctr = 0             # 会话内上行计数器（同一登录会话必须连续递增）
        self._last = 0.0          # 上次建链时刻(monotonic)
        self._last_use = 0.0
        self._min_gap = 1.5       # 两次“新建 BLE 链路”的最小间隔（防 133）
        # 空闲超时：默认永不过期（长连接常驻），只有链路真的断了才重连
        self._idle = idle_timeout if idle_timeout else 10 ** 9
        self._retries = 2
        self.keepalive_interval = 25.0  # 后台心跳间隔(秒)，0=关闭
        self._ka = None

    @property
    def is_warm(self) -> bool:
        """当前是否已有一条可复用的常驻 BLE 会话。"""
        return (
            self._s is not None
            and not self._s.dead
            and (time.monotonic() - self._last_use) < self._idle
        )

    # -- 底层连接管理 -------------------------------------------------
    async def _ensure_cli(self):
        if self._cli is not None:
            return self._cli
        cli = APIClient(self.host, self.port, None, **_fit(APIClient.__init__, noise_psk=self.psk))
        try:
            await cli.connect(login=True)
        except TypeError:
            await cli.connect()
        self._cli = cli
        return cli

    async def _drop_cli(self):
        cli = self._cli
        self._cli = None
        if cli is not None:
            try:
                await cli.disconnect()
            except Exception:  # noqa: BLE001
                pass

    async def _drop_session(self):
        s = self._s
        self._s = None
        self._keys = None
        self._ctr = 0
        cli = self._cli
        if s is not None and cli is not None:
            try:
                await cli.bluetooth_device_disconnect(self.addr)
            except Exception:  # noqa: BLE001
                pass

    async def _invalidate(self):
        await self._drop_session()
        await self._drop_cli()

    async def _establish(self):
        """建立 BLE 链路 + 登录，成功后常驻。调用方需持锁。"""
        gap = self._min_gap - (time.monotonic() - self._last)
        if gap > 0:
            await asyncio.sleep(gap)
        cli = await self._ensure_cli()
        # 清掉代理上可能残留的旧链路
        try:
            await cli.bluetooth_device_disconnect(self.addr)
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(0.3)

        info = await cli.device_info()
        flags = getattr(info, "bluetooth_proxy_feature_flags", 0) or 0
        loop = asyncio.get_running_loop()
        st = loop.create_future()
        holder: dict = {}

        def on_state(connected, mtu, error):
            # 设备侧断开时，标记当前会话失效，下次访问自动重连
            if not connected and holder.get("s") is not None:
                holder["s"].dead = True
            if not st.done():
                st.set_result((connected, mtu, error))

        await cli.bluetooth_device_connect(
            self.addr, on_state,
            **_fit(cli.bluetooth_device_connect, timeout=12,
                  address_type=self.address_type, feature_flags=flags))
        connected, _mtu, error = await asyncio.wait_for(st, 12)
        if not connected or error:
            raise RuntimeError(f"BLE 连接失败 error={error}")

        svcs = await cli.bluetooth_gatt_get_services(self.addr)
        s = _Sess(cli, self.addr)
        holder["s"] = s
        for svc in svcs.services:
            for ch in svc.characteristics:
                cu = _fmt_uuid(ch.uuid)
                for w in ("0004", "0010", "0016", "0017", "0018", "001a", "001b", "001c"):
                    if w not in s.h and _uuid_matches(cu, w):
                        s.h[w] = ch.handle
                        s.by_handle[ch.handle] = w
        if "0010" not in s.h or "0016" not in s.h:
            raise RuntimeError(f"缺少关键特征: {s.h}")
        for w in ("0010", "0016", "001a", "001b"):
            if w in s.h:
                await cli.bluetooth_gatt_start_notify(self.addr, s.h[w], s.on_notify)

        priv = ec_new()
        await s.write("0010", b"\xa4")
        await s.mtu_pingpong()
        await asyncio.sleep(0.35)
        await s.write("0010", b"\x50\x00\x00\x00")
        await asyncio.sleep(0.25)
        if not await s.parcel_send(3, ec_pub64(priv)):
            await asyncio.sleep(0.4)
            if not s.dead:
                await s.write("0010", b"\x50\x00\x00\x00")
            await asyncio.sleep(0.4)
        if not await s.parcel_send(3, ec_pub64(priv)):
            raise RuntimeError("pkg3 公钥未被 ACK")
        pkg, dev = await s.recv_parcel(6)
        if pkg != 3 or not dev or len(dev) != 64:
            raise RuntimeError("未收到设备公钥")
        session = derive_session(ec_shared(priv, dev), self.login_key)
        if not await s.parcel_send(5, make_confirm(session, dev)):
            raise RuntimeError("confirm 未发出")
        if not await s.login_ok(6):
            raise RuntimeError("登录失败（未收到 0x51）")

        self._s = s
        self._keys = session
        self._ctr = 0
        self._last = time.monotonic()
        self._last_use = time.monotonic()
        self._start_keepalive()
        return s

    async def _get(self):
        """返回 (s, session)，必要时（重）建；空闲超时先断开。调用方需持锁。"""
        if self._s is not None and (
            self._s.dead or (time.monotonic() - self._last_use) > self._idle
        ):
            await self._drop_session()
        if self._s is None:
            await self._establish()
        self._last_use = time.monotonic()
        return self._s, self._keys

    # -- 命令 ---------------------------------------------------------
    async def _run(self, motor: int | None = None, position: int | None = None) -> dict:
        async with self._lock:
            last_err = None
            for attempt in range(self._retries):
                try:
                    s, session = await self._get()

                    async def send(pt):
                        rec = enc_record(session, self._ctr, pt)
                        self._ctr += 1
                        await s.data_send(rec)
                        return await s.collect(session, 1.2)

                    # 每个登录会话开头发一次 0xF0 协议协商
                    if self._ctr == 0:
                        await send(frame_exchange(1))
                    if motor is not None:
                        await send(frame_set(1, motor, 2))
                    if position is not None:
                        await send(frame_set(2, max(0, min(100, position)), 2))
                    vals: dict[int, int] = {}
                    await asyncio.sleep(0.15)
                    for gtid in (2, 3, 4, 5):
                        pts = await send(frame_get_status(gtid))
                        for pt in pts:
                            vals.update(parse_get_rsp(pt))
                        if vals.get(2) is not None or vals.get(4) is not None:
                            break
                        await asyncio.sleep(0.2)
                    if (
                        motor is None
                        and position is None
                        and vals.get(2) is None
                        and vals.get(4) is None
                    ):
                        raise RuntimeError("读状态无回执")
                    self._last_use = time.monotonic()
                    return {
                        "position": vals.get(2),
                        "status": vals.get(4),
                        "motor_reverse": vals.get(3),
                    }
                except Exception as err:  # noqa: BLE001
                    last_err = err
                    msg = str(err)
                    low = msg.lower()
                    await self._invalidate()
                    if ("133" in msg or "eof" in low or "connect" in low
                            or "timeout" in low or "error=19" in msg):
                        await asyncio.sleep(2.0 + attempt * 1.5)
                    else:
                        await asyncio.sleep(0.8 + attempt * 0.5)
            raise last_err if last_err else RuntimeError("K25 控制失败")

    async def get_state(self) -> dict:
        return await self._run()

    async def open_cover(self) -> dict:
        return await self._run(motor=1)

    async def close_cover(self) -> dict:
        return await self._run(motor=0)

    async def stop_cover(self) -> dict:
        return await self._run(motor=2)

    async def set_position(self, position: int) -> dict:
        return await self._run(position=position)

    # -- KEEPALIVE：让链路真正长期在线 --------------------------------------
    def _start_keepalive(self):
        """启动后台心跳任务（同一会话只跑一个）。"""
        old = getattr(self, "_ka", None)
        if old is not None and not old.done():
            return
        self._ka = asyncio.get_running_loop().create_task(self._keepalive_loop())

    async def _keepalive_loop(self):
        interval = self.keepalive_interval
        if not interval or interval <= 0:
            return
        while True:
            await asyncio.sleep(interval)
            if self._s is None or self._s.dead:
                return
            try:
                # 复用同一条链路轮询状态：既保活，又让状态保持刷新
                await self.get_state()
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("K25 keepalive 失败: %s", err)
                if self._s is None:
                    # 会话已断 → 下次用户操作或下一轮心跳重连
                    return

    async def close(self):
        ka = getattr(self, "_ka", None)
        self._ka = None
        if ka is not None and not ka.done():
            ka.cancel()
            try:
                await ka
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        async with self._lock:
            await self._invalidate()
