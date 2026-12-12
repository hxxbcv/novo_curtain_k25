# How to obtain the 32-byte login key

The integration needs a per-device **32-byte static login key**. It is derived by the Mi Home
app when it logs in to the Mesh device and is fixed for that device. It is **not** the cloud
`LTMK` (`/share/askbluetoothkey`) and **not** the 16-byte `bindkey`.

> Only do this on hardware you own. The key is a device secret — never commit it, never share it.

## Method A — Frida hook on the Mi Home app (root required)

You need a rooted Android phone that is **logged into the same Mi Home account and can control
the curtain**, plus a working `frida-server` matching your `frida` client.

1. Launch the Mi Home app and open the curtain control page once (so it performs a login).
2. Hook the app's HMAC/HKDF call. During login the app calls `Mac.getInstance("HmacSHA256")`
   with key material of the form `ikm = ECDH_shared(32) || static_key(32)`.
3. Log the `Mac.init` key on every login. The **first 32 bytes (ECDH shared secret) change on
   every session**; the **last 32 bytes are constant** across logins — that constant is the
   `static_login_key` you need.

The HKDF parameters you will see confirm you are on the right path:

```
salt = "miot-mesh-login-salt"
info = "miot-mesh-login-info"
```

A minimal hook (conceptual):

```js
// frida -U -f com.xiaomi.smarthome -l hook.js   (attach AFTER launch, not spawn-gated,
// spawning the app with full hooks can crash it)
Java.perform(function () {
  var Mac = Java.use("javax.crypto.Mac");
  Mac.init.overload("java.security.Key").implementation = function (key) {
    var k = key.getEncoded();
    if (k && k.length === 64) console.log("ikm=" + bytesToHex(k)); // shared||static
    return this.init(key);
  };
});
```

Then verify: run the integration's login and confirm the device answers `51 00 00 00`.

## Method B — instrument your own controller

If you are building the login yourself, you can compute the key once and store it. Once you have
`static_login_key`, `session = HKDF(ECDH_shared || static_login_key, "miot-mesh-login-salt",
"miot-mesh-login-info", 64)` and the confirm frame is described in
[PROTOCOL.md](PROTOCOL.md#2-login-handshake).

## Sanity checks

- Key must be **32 bytes (64 hex chars)**.
- If login returns `52 00 00 00` or the link drops right after the confirm frame, the key is wrong
  (common cause: using the cloud `LTMK` or the 16-byte `bindkey`).
