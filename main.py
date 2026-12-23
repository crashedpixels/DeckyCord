import asyncio
import base64
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
from typing import Any, Dict, List, Optional

import aiohttp
import decky
from aiohttp import web

DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_AUTH_BASE = "https://discord.com/api/v9"
DISCORD_GATEWAY_URL = "wss://gateway.discord.gg/?v=10&encoding=json"
DISCORD_REMOTE_AUTH_URL = "wss://remote-auth-gateway.discord.gg/?v=2"

BROWSER_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
DECK_API_PORT = 18767  # for DummyDeck
DECK_CODE_CHARS = "abcdefghjkmnpqrstuvwxyz23456789"  # none that look alike: it gets typed over
VOICE_CHANNEL_TYPES = (2, 13)  # voice, stage
DEFAULT_BOT_INTENTS = (1 << 0) | (1 << 7) | (1 << 9) | (1 << 12) | (1 << 15)


def _system_env() -> Dict[str, str]:
    """Our environment without Decky's bundled libraries, which break the system's own programs."""
    env = os.environ.copy()
    for var in ("LD_LIBRARY_PATH", "LD_PRELOAD", "OPENSSL_CONF"):
        env.pop(var, None)
    return env


def _lan_ip() -> str:
    """The address other devices reach us at. Connecting a UDP socket sends nothing."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _build_ssl_context() -> ssl.SSLContext:
    for ca_path in (
        "/etc/ssl/certs/ca-certificates.crt",
        "/etc/pki/tls/certs/ca-bundle.crt",
        "/etc/ssl/cert.pem",
    ):
        if os.path.exists(ca_path):
            return ssl.create_default_context(cafile=ca_path)
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


class Plugin:
    settings_path: str = ""
    settings: Dict[str, Any] = {
        "token": "",
        "auth_mode": "user",
        "companion_app": "native",
        "auto_launch_companion": False,
        "voice_volume": 100,
        "notify_messages": True,
        "notify_current_server_only": False,
        "notify_always_dms": False,
        "favorite_guilds": [],
        "deck_api": False,
        "deck_api_code": "",
    }

    _ssl_ctx: Optional[ssl.SSLContext] = None
    _http_session: Optional[aiohttp.ClientSession] = None
    _ws: Optional[aiohttp.ClientWebSocketResponse] = None
    _gateway_task: Optional[asyncio.Task] = None
    _heartbeat_task: Optional[asyncio.Task] = None
    _reconnect_task: Optional[asyncio.Task] = None
    _qr_task: Optional[asyncio.Task] = None
    _qr_state: Dict[str, Any] = {"state": "idle"}
    _companion_proc: Optional[subprocess.Popen] = None
    _voice_proc: Optional[subprocess.Popen] = None
    _voice_session_id: Optional[str] = None
    _voice_server: Dict[str, Any] = {}
    _voice_engine_state: str = "idle"
    _voice_engine_error: Optional[str] = None
    _deck_api: Optional[web.AppRunner] = None
    _deck_api_error: Optional[str] = None

    _connected: bool = False
    _status_text: str = "Disconnected"
    _last_error: Optional[str] = None
    _seq: Optional[int] = None
    _session_id: Optional[str] = None
    _resume_gateway_url: Optional[str] = None
    _current_user: Optional[Dict[str, Any]] = None

    _guilds: Dict[str, Dict[str, Any]] = {}
    _channels_by_guild: Dict[str, List[Dict[str, Any]]] = {}
    _dm_channels: List[Dict[str, Any]] = []
    _voice_states: Dict[str, Dict[str, Dict[str, Any]]] = {}
    _user_names: Dict[str, str] = {}

    _active_voice: Dict[str, Any] = {
        "guild_id": None,
        "channel_id": None,
        "channel_name": None,
        "self_mute": False,
        "self_deaf": False,
    }

    def _ensure_init(self) -> None:
        if not self.settings_path:
            settings_dir = (
                getattr(decky, "DECKY_PLUGIN_SETTINGS_DIR", None)
                or os.path.join(
                    getattr(decky, "DECKY_HOME", os.path.expanduser("~/homebrew")),
                    "settings",
                    "DeckyCord",
                )
            )
            self.settings_path = os.path.join(settings_dir, "settings.json")
        if self._ssl_ctx is None:
            self._ssl_ctx = _build_ssl_context()

    def _ensure_session(self) -> aiohttp.ClientSession:
        self._ensure_init()
        if not self._http_session or self._http_session.closed:
            connector = aiohttp.TCPConnector(ssl=self._ssl_ctx)
            self._http_session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=10),
            )
        return self._http_session

    async def _main(self) -> None:
        decky.logger.info("DeckyCord backend starting...")
        self._ensure_init()
        self._load_settings()
        self._ensure_session()
        await self._restart_deck_api()
        if self.settings.get("token"):
            self._start_gateway()

    async def _unload(self) -> None:
        decky.logger.info("DeckyCord backend unloading...")
        if self._qr_task and not self._qr_task.done():
            self._qr_task.cancel()
        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
        await self._stop_deck_api()
        await self._stop_gateway()
        if self._http_session and not self._http_session.closed:
            await self._http_session.close()
        self._stop_voice_sidecar()
        self._stop_companion_process()

    async def _uninstall(self) -> None:
        await self._unload()

    # ------------------------------------------------------------------
    # Settings & Login (QR Remote Auth + Credentials + Token)
    # ------------------------------------------------------------------

    @staticmethod
    def _clean_token(raw: str) -> str:
        t = str(raw).strip().strip('"').strip("'")
        if t.lower().startswith("bot "):
            t = t[4:].strip()
        return t

    def _load_settings(self) -> None:
        self._ensure_init()
        try:
            if os.path.exists(self.settings_path):
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        self.settings.update(data)
        except Exception as exc:
            decky.logger.error(f"Failed to load settings: {exc}")

    def _save_settings(self) -> None:
        self._ensure_init()
        try:
            os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
            # Holds the Discord token, so only the owner may read it
            fd = os.open(self.settings_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                os.fchmod(f.fileno(), 0o600)
                json.dump(self.settings, f, indent=2)
        except Exception as exc:
            decky.logger.error(f"Failed to save settings: {exc}")
            raise

    async def get_settings(self) -> Dict[str, Any]:
        self._ensure_init()
        raw = str(self.settings.get("token", ""))
        masked_token = ""
        if raw:
            masked_token = f"{raw[:6]}...{raw[-4:]}" if len(raw) > 12 else "••••••"
        return {
            "auth_mode": self.settings.get("auth_mode", "user"),
            "companion_app": self.settings.get("companion_app", "native"),
            "auto_launch_companion": bool(self.settings.get("auto_launch_companion", False)),
            "voice_volume": int(self.settings.get("voice_volume", 100)),
            "notify_messages": bool(self.settings.get("notify_messages", True)),
            "notify_current_server_only": bool(self.settings.get("notify_current_server_only", False)),
            "notify_always_dms": bool(self.settings.get("notify_always_dms", False)),
            "favorite_guilds": list(self.settings.get("favorite_guilds") or []),
            "has_token": bool(raw),
            "masked_token": masked_token,
            "deck_api": bool(self.settings.get("deck_api", False)),
            "deck_api_code": self.settings.get("deck_api_code", "") if self.settings.get("deck_api") else "",
            "deck_api_address": _lan_ip(),
            "deck_api_port": DECK_API_PORT,
            "deck_api_error": self._deck_api_error,
        }

    async def _set_qr_state(self, payload: Dict[str, Any]) -> None:
        self._qr_state = payload
        await decky.emit("discord_qr_auth", payload)

    async def get_qr_state(self) -> Dict[str, Any]:
        return self._qr_state

    async def start_qr_login(self) -> Dict[str, Any]:
        self._ensure_init()
        if self._qr_task and not self._qr_task.done():
            self._qr_task.cancel()
        await self._set_qr_state({"state": "starting"})
        self._qr_task = asyncio.create_task(self._qr_login_loop())
        return {"ok": True}

    async def cancel_qr_login(self) -> Dict[str, Any]:
        if self._qr_task and not self._qr_task.done():
            self._qr_task.cancel()
        await self._set_qr_state({"state": "cancelled"})
        return {"ok": True}

    async def _qr_login_loop(self) -> None:
        hb_task: Optional[asyncio.Task] = None
        try:
            with tempfile.TemporaryDirectory(prefix="deckycord_qr_") as tmpdir:
                try:
                    from cryptography.hazmat.primitives import hashes, serialization
                    from cryptography.hazmat.primitives.asymmetric import padding, rsa

                    priv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
                    pub_der_bytes = priv_key.public_key().public_bytes(
                        encoding=serialization.Encoding.DER,
                        format=serialization.PublicFormat.SubjectPublicKeyInfo,
                    )
                    pub_b64 = base64.b64encode(pub_der_bytes).decode("ascii")

                    def _oaep_decrypt(b64_payload: str) -> bytes:
                        return priv_key.decrypt(
                            base64.b64decode(b64_payload),
                            padding.OAEP(
                                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                                algorithm=hashes.SHA256(),
                                label=None,
                            ),
                        )
                except ImportError:
                    if not shutil.which("openssl"):
                        raise RuntimeError("Neither Python 'cryptography' nor 'openssl' CLI is available.")
                    clean_env = _system_env()

                    priv_pem = os.path.join(tmpdir, "priv.pem")
                    pub_der = os.path.join(tmpdir, "pub.der")

                    def _run_openssl(args: List[str]) -> bytes:
                        proc = subprocess.run(
                            args, env=clean_env, capture_output=True
                        )
                        if proc.returncode != 0:
                            err_txt = proc.stderr.decode("utf-8", errors="replace").strip()
                            raise RuntimeError(f"openssl failed: {err_txt or proc.returncode}")
                        return proc.stdout

                    _run_openssl(["openssl", "genrsa", "-out", priv_pem, "2048"])
                    _run_openssl(["openssl", "rsa", "-in", priv_pem, "-pubout", "-outform", "DER", "-out", pub_der])
                    with open(pub_der, "rb") as f:
                        pub_b64 = base64.b64encode(f.read()).decode("ascii")

                    def _oaep_decrypt(b64_payload: str) -> bytes:
                        enc_path = os.path.join(tmpdir, "enc.bin")
                        with open(enc_path, "wb") as ef:
                            ef.write(base64.b64decode(b64_payload))
                        return _run_openssl(
                            [
                                "openssl",
                                "pkeyutl",
                                "-decrypt",
                                "-inkey",
                                priv_pem,
                                "-in",
                                enc_path,
                                "-pkeyopt",
                                "rsa_padding_mode:oaep",
                                "-pkeyopt",
                                "rsa_oaep_md:sha256",
                            ]
                        )

                connector = aiohttp.TCPConnector(ssl=self._ssl_ctx)
                ws_headers = {
                    "Origin": "https://discord.com",
                    "User-Agent": BROWSER_USER_AGENT,
                }
                async with aiohttp.ClientSession(
                    connector=connector,
                    timeout=aiohttp.ClientTimeout(total=None, sock_connect=10),
                ) as qr_session:
                    async with qr_session.ws_connect(
                        DISCORD_REMOTE_AUTH_URL,
                        headers=ws_headers,
                    ) as ws:
                        async for msg in ws:
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                continue
                            data = json.loads(msg.data)
                            op = data.get("op")

                            if op == "hello":
                                interval = data.get("heartbeat_interval", 41250) / 1000.0

                                async def _qr_hb() -> None:
                                    try:
                                        while True:
                                            await asyncio.sleep(interval)
                                            await ws.send_json({"op": "heartbeat"})
                                    except asyncio.CancelledError:
                                        pass

                                hb_task = asyncio.create_task(_qr_hb())
                                await ws.send_json(
                                    {"op": "init", "encoded_public_key": pub_b64}
                                )

                            elif op == "nonce_proof":
                                decrypted = _oaep_decrypt(data["encrypted_nonce"])
                                digest = hashlib.sha256(decrypted).digest()
                                proof = (
                                    base64.urlsafe_b64encode(digest)
                                    .decode("ascii")
                                    .rstrip("=")
                                )
                                await ws.send_json({"op": "nonce_proof", "proof": proof})

                            elif op == "pending_remote_init":
                                fp = data.get("fingerprint", "")
                                await self._set_qr_state(
                                    {
                                        "state": "qr",
                                        "url": f"https://discord.com/ra/{fp}",
                                    }
                                )

                            elif op == "pending_ticket":
                                user_payload = data.get("encrypted_user_payload", "")
                                username = "Discord User"
                                try:
                                    raw_u = _oaep_decrypt(user_payload).decode("utf-8")
                                    parts = raw_u.split(":")
                                    if len(parts) >= 4:
                                        username = parts[3]
                                except Exception:
                                    pass
                                await self._set_qr_state(
                                    {"state": "scanned", "username": username}
                                )

                            elif op == "pending_login":
                                ticket = data.get("ticket")
                                if not ticket:
                                    await self._set_qr_state({"state": "error", "error": "Missing remote-auth ticket."})
                                    return
                                super_props = base64.b64encode(
                                    json.dumps(
                                        {
                                            "os": "Linux",
                                            "browser": "Chrome",
                                            "device": "",
                                            "system_locale": "en-US",
                                            "browser_user_agent": BROWSER_USER_AGENT,
                                            "browser_version": "120.0.0.0",
                                            "os_version": "",
                                            "referrer": "",
                                            "referring_domain": "",
                                            "referrer_current": "",
                                            "referring_domain_current": "",
                                            "release_channel": "stable",
                                            "client_build_number": 345678,
                                            "client_event_source": None,
                                        },
                                        separators=(",", ":"),
                                    ).encode("utf-8")
                                ).decode("ascii")
                                post_headers = {
                                    "Content-Type": "application/json",
                                    "Origin": "https://discord.com",
                                    "Referer": "https://discord.com/login",
                                    "User-Agent": BROWSER_USER_AGENT,
                                    "X-Discord-Locale": "en-US",
                                    "X-Super-Properties": super_props,
                                }
                                try:
                                    async with qr_session.get(
                                        f"{DISCORD_AUTH_BASE}/experiments",
                                        headers={
                                            "Origin": "https://discord.com",
                                            "Referer": "https://discord.com/login",
                                            "User-Agent": BROWSER_USER_AGENT,
                                            "X-Super-Properties": super_props,
                                        },
                                    ) as exp_resp:
                                        if exp_resp.status == 200:
                                            exp_json = await exp_resp.json(content_type=None)
                                            if isinstance(exp_json, dict) and exp_json.get("fingerprint"):
                                                post_headers["X-Fingerprint"] = exp_json["fingerprint"]
                                except Exception:
                                    pass
                                async with qr_session.post(
                                    f"{DISCORD_AUTH_BASE}/users/@me/remote-auth/login",
                                    json={"ticket": ticket},
                                    headers=post_headers,
                                ) as resp:
                                    rjson = await resp.json(content_type=None)
                                    enc_tok = rjson.get("encrypted_token") if isinstance(rjson, dict) else None
                                    if enc_tok:
                                        tok = _oaep_decrypt(enc_tok).decode("utf-8")
                                        self.settings["token"] = tok
                                        self.settings["auth_mode"] = "user"
                                        self._save_settings()
                                        self._trigger_reconnect()
                                        await self._set_qr_state({"state": "success"})
                                        return
                                    if isinstance(rjson, dict) and rjson.get("captcha_key"):
                                        err_msg = "Discord requested a CAPTCHA for QR login. Use Advanced Token sign-in instead."
                                    else:
                                        detail = (
                                            (rjson.get("message") or str(rjson.get("errors") or ""))
                                            if isinstance(rjson, dict)
                                            else ""
                                        )
                                        err_msg = f"Remote auth login failed (HTTP {resp.status}){': ' + detail if detail else ''}"
                                    decky.logger.error(f"QR pending_login failed ({resp.status}): {rjson}")
                                    await self._set_qr_state({"state": "error", "error": err_msg})
                                    return

                            elif op == "finish":
                                enc_tok = data.get("encrypted_token")
                                if enc_tok:
                                    tok = _oaep_decrypt(enc_tok).decode("utf-8")
                                    self.settings["token"] = tok
                                    self.settings["auth_mode"] = "user"
                                    self._save_settings()
                                    self._trigger_reconnect()
                                    await self._set_qr_state({"state": "success"})
                                    return

                            elif op == "cancel":
                                await self._set_qr_state({"state": "cancelled"})
                                return
                        if self._qr_state.get("state") not in ("success", "cancelled", "error"):
                            await self._set_qr_state(
                                {
                                    "state": "error",
                                    "error": f"QR session closed (code {ws.close_code}). Try again.",
                                }
                            )
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            decky.logger.error(f"QR auth error: {exc}")
            await self._set_qr_state({"state": "error", "error": str(exc)})
        finally:
            if hb_task and not hb_task.done():
                hb_task.cancel()

    async def login_with_credentials(self, email: str, password: str) -> Dict[str, Any]:
        self._ensure_init()
        session = self._ensure_session()
        headers = {
            "Content-Type": "application/json",
            "User-Agent": BROWSER_USER_AGENT,
        }
        body = {"login": email.strip(), "password": password, "undelete": False}
        try:
            async with session.post(
                f"{DISCORD_AUTH_BASE}/auth/login", headers=headers, json=body
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status == 200 and isinstance(data, dict):
                    if data.get("mfa") and data.get("ticket"):
                        return {
                            "ok": False,
                            "mfa_required": True,
                            "ticket": data["ticket"],
                        }
                    if data.get("token"):
                        self.settings["token"] = data["token"]
                        self.settings["auth_mode"] = "user"
                        self._save_settings()
                        self._trigger_reconnect()
                        return {"ok": True, "settings": await self.get_settings()}
                if isinstance(data, dict) and data.get("captcha_key"):
                    return {
                        "ok": False,
                        "error": "Discord requested a CAPTCHA. Use QR Code Sign-In instead.",
                    }
                err = (
                    data.get("message")
                    if isinstance(data, dict)
                    else f"Login failed (HTTP {resp.status})"
                )
                return {"ok": False, "error": err or "Invalid email or password."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def submit_mfa(self, ticket: str, code: str) -> Dict[str, Any]:
        self._ensure_init()
        session = self._ensure_session()
        headers = {
            "Content-Type": "application/json",
            "User-Agent": BROWSER_USER_AGENT,
        }
        body = {"code": code.strip(), "ticket": ticket}
        try:
            async with session.post(
                f"{DISCORD_AUTH_BASE}/auth/mfa/totp", headers=headers, json=body
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status == 200 and isinstance(data, dict) and data.get("token"):
                    self.settings["token"] = data["token"]
                    self.settings["auth_mode"] = "user"
                    self._save_settings()
                    self._trigger_reconnect()
                    return {"ok": True, "settings": await self.get_settings()}
                err = (
                    data.get("message")
                    if isinstance(data, dict)
                    else f"2FA failed (HTTP {resp.status})"
                )
                return {"ok": False, "error": err or "Invalid 2FA code."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _trigger_reconnect(self) -> None:
        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
        self._reconnect_task = asyncio.create_task(self._reconnect_with_check())

    def _get_real_user_home(self) -> str:
        home = getattr(decky, "DECKY_USER_HOME", "") or os.path.expanduser("~")
        if home == "/root" or not os.path.isdir(home):
            try:
                import pwd

                for pw in pwd.getpwall():
                    if pw.pw_uid >= 1000 and pw.pw_dir.startswith("/home/"):
                        return pw.pw_dir
            except Exception:
                pass
        return home

    def _decrypt_chromium_value(self, b64_payload: str, secret: bytes) -> Optional[str]:
        try:
            raw = base64.b64decode(b64_payload)
            if len(raw) <= 3 or raw[:3] not in (b"v10", b"v11"):
                return None
            ciphertext = raw[3:]
            key = hashlib.pbkdf2_hmac("sha1", secret, b"saltysalt", 1, 16)
            iv = b" " * 16
            decrypted: Optional[bytes] = None
            try:
                from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

                cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
                dec = cipher.decryptor()
                decrypted = dec.update(ciphertext) + dec.finalize()
            except ImportError:
                if shutil.which("openssl"):
                    clean_env = _system_env()
                    proc = subprocess.run(
                        [
                            "openssl",
                            "enc",
                            "-d",
                            "-aes-128-cbc",
                            "-nopad",
                            "-K",
                            key.hex(),
                            "-iv",
                            iv.hex(),
                        ],
                        input=ciphertext,
                        env=clean_env,
                        capture_output=True,
                    )
                    if proc.returncode == 0:
                        decrypted = proc.stdout
            if not decrypted:
                return None
            pad = decrypted[-1]
            if 1 <= pad <= 16:
                decrypted = decrypted[:-pad]
            text = decrypted.decode("utf-8", errors="ignore").strip()
            return text or None
        except Exception:
            return None

    async def import_local_session(self) -> Dict[str, Any]:
        self._ensure_init()
        user_home = self._get_real_user_home()
        search_dirs = [
            ("Native Discord", os.path.join(user_home, ".config", "discord", "Local Storage", "leveldb")),
            ("Native Discord PTB", os.path.join(user_home, ".config", "discordptb", "Local Storage", "leveldb")),
            ("Native Discord Canary", os.path.join(user_home, ".config", "discordcanary", "Local Storage", "leveldb")),
            ("Discord Flatpak", os.path.join(user_home, ".var", "app", "com.discordapp.Discord", "config", "discord", "Local Storage", "leveldb")),
            ("Vesktop Flatpak", os.path.join(user_home, ".var", "app", "dev.vencord.Vesktop", "config", "vesktop", "sessionData", "Local Storage", "leveldb")),
            ("Native Vesktop", os.path.join(user_home, ".config", "vesktop", "sessionData", "Local Storage", "leveldb")),
        ]

        secrets_to_try: List[bytes] = [b"peanuts"]
        if shutil.which("secret-tool"):
            bus_env = os.environ.copy()
            for var in ("LD_LIBRARY_PATH", "LD_PRELOAD"):
                bus_env.pop(var, None)
            if os.path.exists("/run/user/1000/bus"):
                bus_env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/run/user/1000/bus"
            for app_name in ("discord", "Discord", "chromium", "chrome", "vesktop"):
                try:
                    p = subprocess.run(
                        ["secret-tool", "lookup", "application", app_name],
                        env=bus_env,
                        capture_output=True,
                        timeout=1.5,
                    )
                    if p.returncode == 0 and p.stdout.strip():
                        secrets_to_try.append(p.stdout.strip())
                except Exception:
                    pass

        plain_re = re.compile(rb"([A-Za-z0-9_-]{24,28}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,45}|mfa\.[A-Za-z0-9_-]{84})")
        enc_re = re.compile(rb"dQw4w9WgXcQ:([A-Za-z0-9+/=]+)")

        candidates: List[tuple] = []
        seen_tokens = set()
        found_any_dir = False

        for label, ldb_dir in search_dirs:
            if not os.path.isdir(ldb_dir):
                continue
            found_any_dir = True
            try:
                files = [
                    os.path.join(ldb_dir, fn)
                    for fn in os.listdir(ldb_dir)
                    if fn.endswith((".ldb", ".log"))
                ]
                files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            except Exception:
                continue

            for fpath in files:
                try:
                    with open(fpath, "rb") as f:
                        blob = f.read()
                except Exception:
                    continue

                for m in enc_re.findall(blob):
                    b64_str = m.decode("ascii", errors="ignore")
                    for sec in secrets_to_try:
                        tok = self._decrypt_chromium_value(b64_str, sec)
                        if tok and tok not in seen_tokens:
                            seen_tokens.add(tok)
                            candidates.append((label, tok))

                for m in plain_re.findall(blob):
                    tok = m.decode("ascii", errors="ignore")
                    if tok and tok not in seen_tokens:
                        seen_tokens.add(tok)
                        candidates.append((label, tok))

        if not found_any_dir:
            return {
                "ok": False,
                "error": "No local Discord or Vesktop session folder found. Sign in to Discord on this device first.",
            }

        session = self._ensure_session()
        headers_base = {
            "Content-Type": "application/json",
            "User-Agent": BROWSER_USER_AGENT,
        }
        for label, tok in candidates:
            try:
                async with session.get(
                    f"{DISCORD_API_BASE}/users/@me",
                    headers={**headers_base, "Authorization": tok},
                ) as resp:
                    if resp.status == 200:
                        ujson = await resp.json(content_type=None)
                        uname = (
                            ujson.get("global_name") or ujson.get("username") or "Discord User"
                            if isinstance(ujson, dict)
                            else "Discord User"
                        )
                        self.settings["token"] = tok
                        self.settings["auth_mode"] = "user"
                        self._save_settings()
                        self._trigger_reconnect()
                        return {
                            "ok": True,
                            "source": label,
                            "username": uname,
                            "settings": await self.get_settings(),
                        }
            except Exception:
                continue

        return {
            "ok": False,
            "error": "Found local Discord files, but couldn't unlock an active session (encrypted by desktop keyring). Paste your token in Advanced or ~/deckycord_token.txt.",
        }

    async def load_token_from_file(self) -> Dict[str, Any]:
        self._ensure_init()
        user_home = getattr(decky, "DECKY_USER_HOME", os.path.expanduser("~"))
        candidates = [
            os.path.join(user_home, "deckycord_token.txt"),
            os.path.join(user_home, ".config", "deckycord_token.txt"),
        ]
        for path in candidates:
            if os.path.isfile(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        cleaned = self._clean_token(f.read())
                    if cleaned:
                        self.settings["token"] = cleaned
                        self._save_settings()
                        self._trigger_reconnect()
                        return {
                            "ok": True,
                            "settings": await self.get_settings(),
                            "path": path,
                        }
                except Exception as exc:
                    return {"ok": False, "error": f"Failed reading {path}: {exc}"}
        return {
            "ok": False,
            "error": f"File not found. Put your token in {candidates[0]}",
        }

    async def update_settings(self, new_settings: Dict[str, Any]) -> Dict[str, Any]:
        self._ensure_init()
        try:
            token_changed = False
            for key in (
                "token",
                "auth_mode",
                "companion_app",
                "auto_launch_companion",
                "voice_volume",
                "notify_messages",
                "notify_current_server_only",
                "notify_always_dms",
                "favorite_guilds",
                "deck_api",
            ):
                if key in new_settings:
                    val = new_settings[key]
                    if key == "token":
                        cleaned = self._clean_token(val)
                        if not cleaned:
                            continue
                        if cleaned != self.settings.get("token"):
                            token_changed = True
                        self.settings["token"] = cleaned
                    else:
                        if key == "auth_mode" and val != self.settings.get("auth_mode"):
                            token_changed = True
                        self.settings[key] = val

            self._save_settings()

            if token_changed:
                self._trigger_reconnect()
            if "deck_api" in new_settings:
                await self._restart_deck_api()

            return {"ok": True, "settings": await self.get_settings()}
        except Exception as exc:
            decky.logger.error(f"update_settings failed: {exc}")
            return {"ok": False, "error": str(exc)}

    async def _reconnect_with_check(self) -> None:
        try:
            self._session_id = None
            self._seq = None
            self._resume_gateway_url = None
            self._guilds.clear()
            self._channels_by_guild.clear()
            self._dm_channels.clear()
            await self._stop_gateway()

            if not self.settings.get("token"):
                return

            self._status_text = "Authenticating..."
            self._last_error = None
            await self._emit_status()

            check = await self._discord_request("GET", "/users/@me")
            if not check.get("ok"):
                err = check.get("error", "Invalid token or network error")
                self._last_error = err
                self._status_text = f"Auth Error: {err}"
                await self._emit_status()
                return

            self._last_error = None
            self._start_gateway()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self._last_error = str(exc)
            self._status_text = f"Error: {exc}"
            await self._emit_status()

    # ------------------------------------------------------------------
    # Discord Auth & REST Helpers
    # ------------------------------------------------------------------

    def _auth_header(self) -> Dict[str, str]:
        token = self._clean_token(self.settings.get("token", ""))
        if not token:
            return {}
        if self.settings.get("auth_mode") == "bot":
            return {"Authorization": f"Bot {token}"}
        return {"Authorization": token}

    async def _discord_request(
        self,
        method: str,
        path: str,
        json_body: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        session = self._ensure_session()
        headers = {
            **self._auth_header(),
            "Content-Type": "application/json",
            "User-Agent": BROWSER_USER_AGENT,
        }
        if "Authorization" not in headers:
            return {"ok": False, "error": "No Discord token configured."}

        url = f"{DISCORD_API_BASE}{path}"
        try:
            async with session.request(
                method, url, headers=headers, json=json_body, params=params
            ) as resp:
                text = await resp.text()
                data = json.loads(text) if text else None
                if 200 <= resp.status < 300:
                    return {"ok": True, "data": data}
                err_msg = (
                    data.get("message")
                    if isinstance(data, dict)
                    else f"HTTP {resp.status}"
                )
                return {"ok": False, "error": err_msg, "status": resp.status}
        except Exception as exc:
            decky.logger.error(f"Discord REST error ({method} {path}): {exc}")
            return {"ok": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # Discord Gateway (WebSocket v10)
    # ------------------------------------------------------------------

    def _start_gateway(self) -> None:
        if self._gateway_task and not self._gateway_task.done():
            return
        self._gateway_task = asyncio.create_task(self._gateway_loop())

    async def _stop_gateway(self) -> None:
        self._connected = False
        self._status_text = "Disconnected"
        if self._heartbeat_task and not self._heartbeat_task.done():
            self._heartbeat_task.cancel()
            try:
                await asyncio.wait_for(self._heartbeat_task, timeout=1.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        if self._ws and not self._ws.closed:
            try:
                await asyncio.wait_for(self._ws.close(), timeout=1.0)
            except Exception:
                pass
        if self._gateway_task and not self._gateway_task.done():
            self._gateway_task.cancel()
            try:
                await asyncio.wait_for(self._gateway_task, timeout=1.5)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        self._gateway_task = None
        self._heartbeat_task = None
        self._ws = None
        await self._emit_status()

    async def connect(self) -> Dict[str, Any]:
        if not self.settings.get("token"):
            return {"ok": False, "error": "Please sign in or set a token in Settings."}
        self._trigger_reconnect()
        return {"ok": True}

    async def disconnect(self) -> Dict[str, Any]:
        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
        await self._stop_gateway()
        return {"ok": True}

    async def logout(self) -> Dict[str, Any]:
        if self._qr_task and not self._qr_task.done():
            self._qr_task.cancel()
        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
        await self._stop_gateway()
        self.settings["token"] = ""
        self._save_settings()
        self._current_user = None
        self._last_error = None
        self._status_text = "Logged out"
        self._session_id = None
        self._seq = None
        self._resume_gateway_url = None
        self._guilds.clear()
        self._channels_by_guild.clear()
        self._dm_channels.clear()
        self._voice_states.clear()
        self._user_names.clear()
        self._active_voice = {
            "guild_id": None,
            "channel_id": None,
            "channel_name": None,
            "self_mute": False,
            "self_deaf": False,
        }
        await self._emit_status()
        return {"ok": True, "settings": await self.get_settings()}

    async def _emit_status(self) -> None:
        await decky.emit("discord_status", await self.get_status())

    async def _gateway_loop(self) -> None:
        backoff = 2
        while True:
            token = self._clean_token(self.settings.get("token", ""))
            if not token:
                self._status_text = "Missing Token"
                self._connected = False
                await self._emit_status()
                return

            gateway_url = self._resume_gateway_url or DISCORD_GATEWAY_URL
            if "v=10" not in gateway_url:
                sep = "&" if "?" in gateway_url else "?"
                gateway_url = f"{gateway_url}{sep}v=10&encoding=json"

            self._status_text = "Connecting..."
            await self._emit_status()

            fatal_close = False
            try:
                session = self._ensure_session()
                async with session.ws_connect(
                    gateway_url, max_msg_size=10 * 1024 * 1024
                ) as ws:
                    self._ws = ws
                    backoff = 2
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            payload = json.loads(msg.data)
                            await self._handle_gateway_payload(payload)
                        elif msg.type == aiohttp.WSMsgType.CLOSE:
                            code = msg.data
                            if code in (4004, 4010, 4011, 4012, 4013, 4014):
                                fatal_close = True
                                self._last_error = f"Gateway rejected connection (code {code})"
                                self._status_text = self._last_error
                            break
                        elif msg.type in (
                            aiohttp.WSMsgType.CLOSED,
                            aiohttp.WSMsgType.ERROR,
                        ):
                            break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = str(exc)
                self._status_text = f"Error: {exc}"

            self._connected = False
            if self._heartbeat_task and not self._heartbeat_task.done():
                self._heartbeat_task.cancel()
            await self._emit_status()
            if fatal_close:
                return
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    async def _handle_gateway_payload(self, payload: Dict[str, Any]) -> None:
        op = payload.get("op")
        s = payload.get("s")
        t = payload.get("t")
        d = payload.get("d")

        if s is not None:
            self._seq = s

        if op == 10:
            interval_ms = d.get("heartbeat_interval", 41250)
            if self._heartbeat_task and not self._heartbeat_task.done():
                self._heartbeat_task.cancel()
            self._heartbeat_task = asyncio.create_task(
                self._heartbeat_loop(interval_ms / 1000.0)
            )
            await self._send_identify_or_resume()

        elif op == 1:
            await self._send_ws({"op": 1, "d": self._seq})

        elif op == 7:
            if self._ws and not self._ws.closed:
                await self._ws.close()

        elif op == 9:
            if not bool(d):
                self._session_id = None
                self._seq = None
            await asyncio.sleep(1.5)
            await self._send_identify_or_resume()

        elif op == 0 and t:
            await self._handle_dispatch(t, d)

    async def _send_ws(self, data: Dict[str, Any]) -> None:
        if self._ws and not self._ws.closed:
            await self._ws.send_json(data)

    async def _heartbeat_loop(self, interval_sec: float) -> None:
        try:
            await asyncio.sleep(interval_sec * random.uniform(0.1, 0.9))
            while True:
                await self._send_ws({"op": 1, "d": self._seq})
                await asyncio.sleep(interval_sec)
        except asyncio.CancelledError:
            pass

    async def _send_identify_or_resume(self) -> None:
        token = self._clean_token(self.settings.get("token", ""))
        if self._session_id and self._seq is not None:
            await self._send_ws(
                {
                    "op": 6,
                    "d": {
                        "token": token,
                        "session_id": self._session_id,
                        "seq": self._seq,
                    },
                }
            )
            return

        if self.settings.get("auth_mode") == "bot":
            identify_d: Dict[str, Any] = {
                "token": token,
                "intents": DEFAULT_BOT_INTENTS,
                "properties": {
                    "os": "linux",
                    "browser": "DeckyCord",
                    "device": "SteamDeck",
                },
            }
        else:
            identify_d = {
                "token": token,
                "capabilities": 16381,
                "properties": {
                    "os": "Linux",
                    "browser": "Chrome",
                    "device": "",
                },
                "compress": False,
            }

        await self._send_ws({"op": 2, "d": identify_d})

    @staticmethod
    def _extract_guild_name(g: Dict[str, Any]) -> str:
        props = g.get("properties") or {}
        return g.get("name") or props.get("name") or "Unknown Server"

    @staticmethod
    def _extract_guild_icon(g: Dict[str, Any]) -> Optional[str]:
        props = g.get("properties") or {}
        return g.get("icon") or props.get("icon")

    def _cache_users_and_members(self, data: Dict[str, Any]) -> None:
        for u in data.get("users", []):
            uid = u.get("id")
            if uid:
                self._user_names[uid] = (
                    u.get("global_name") or u.get("username") or uid
                )
        for m in data.get("members", []):
            u = m.get("user") or {}
            uid = u.get("id") or m.get("user_id")
            if uid:
                self._user_names[uid] = (
                    m.get("nick")
                    or u.get("global_name")
                    or u.get("username")
                    or self._user_names.get(uid, uid)
                )

    async def _refresh_guild_names(self) -> None:
        res = await self._discord_request("GET", "/users/@me/guilds")
        if res.get("ok") and isinstance(res.get("data"), list):
            for g in res["data"]:
                gid = g.get("id")
                if gid:
                    existing = self._guilds.get(gid, {})
                    self._guilds[gid] = {
                        "id": gid,
                        "name": g.get("name") or existing.get("name") or "Unknown Server",
                        "icon": g.get("icon") or existing.get("icon"),
                    }
            await decky.emit("discord_guilds_updated", list(self._guilds.values()))

    async def _handle_dispatch(self, event_name: str, data: Any) -> None:
        if event_name == "READY":
            self._connected = True
            self._status_text = "Connected"
            self._last_error = None
            self._session_id = data.get("session_id")
            self._resume_gateway_url = data.get("resume_gateway_url")
            user = data.get("user") or {}
            self._current_user = {
                "id": user.get("id"),
                "username": user.get("username"),
                "global_name": user.get("global_name") or user.get("username"),
                "avatar": user.get("avatar"),
            }
            if user.get("id"):
                self._user_names[user["id"]] = self._current_user["global_name"]
            self._cache_users_and_members(data)

            missing_names = False
            for g in data.get("guilds", []):
                gid = g.get("id")
                if gid:
                    self._cache_users_and_members(g)
                    gname = self._extract_guild_name(g)
                    if gname == "Unknown Server":
                        missing_names = True
                    self._guilds[gid] = {
                        "id": gid,
                        "name": gname,
                        "icon": self._extract_guild_icon(g),
                    }
                    if "channels" in g:
                        self._channels_by_guild[gid] = self._normalize_channels(
                            g["channels"], gid
                        )
                    if "voice_states" in g:
                        self._ingest_voice_states(gid, g["voice_states"])

            self._dm_channels = [
                self._normalize_dm_channel(ch)
                for ch in data.get("private_channels", [])
            ]
            await self._emit_status()
            await decky.emit("discord_guilds_updated", list(self._guilds.values()))
            if missing_names or not self._guilds:
                asyncio.create_task(self._refresh_guild_names())

        elif event_name == "GUILD_CREATE":
            gid = data.get("id")
            if gid:
                self._cache_users_and_members(data)
                existing = self._guilds.get(gid, {})
                gname = self._extract_guild_name(data)
                if gname == "Unknown Server" and existing.get("name"):
                    gname = existing["name"]
                self._guilds[gid] = {
                    "id": gid,
                    "name": gname,
                    "icon": self._extract_guild_icon(data) or existing.get("icon"),
                }
                self._channels_by_guild[gid] = self._normalize_channels(
                    data.get("channels", []), gid
                )
                self._ingest_voice_states(gid, data.get("voice_states", []))
                await decky.emit("discord_guilds_updated", list(self._guilds.values()))

        elif event_name == "MESSAGE_CREATE":
            norm = self._normalize_message(data)
            if norm.get("author_id") and norm.get("author_name"):
                self._user_names[norm["author_id"]] = norm["author_name"]
            await decky.emit("discord_message", norm)

        elif event_name == "VOICE_STATE_UPDATE":
            gid = data.get("guild_id")
            uid = data.get("user_id")
            if gid and uid:
                guild_vs = self._voice_states.setdefault(gid, {})
                cid = data.get("channel_id")
                if cid:
                    member = data.get("member") or {}
                    user = member.get("user") or {}
                    uname = (
                        member.get("nick")
                        or user.get("global_name")
                        or user.get("username")
                        or self._user_names.get(uid)
                        or uid
                    )
                    self._user_names[uid] = uname
                    guild_vs[uid] = {
                        "user_id": uid,
                        "channel_id": cid,
                        "guild_id": gid,
                        "username": uname,
                        "self_mute": bool(data.get("self_mute")),
                        "self_deaf": bool(data.get("self_deaf")),
                        "mute": bool(data.get("mute")),
                        "deaf": bool(data.get("deaf")),
                    }
                else:
                    guild_vs.pop(uid, None)

                if self._current_user and uid == self._current_user.get("id"):
                    self._active_voice["guild_id"] = gid if cid else None
                    self._active_voice["channel_id"] = cid
                    self._active_voice["self_mute"] = bool(data.get("self_mute"))
                    self._active_voice["self_deaf"] = bool(data.get("self_deaf"))
                    if cid:
                        self._active_voice["channel_name"] = self._find_channel_name(
                            gid, cid
                        )
                        if data.get("session_id"):
                            self._voice_session_id = data.get("session_id")
                        await self._maybe_connect_voice_sidecar()
                    else:
                        self._active_voice["channel_name"] = None
                        self._voice_session_id = None
                        self._voice_server.clear()
                        self._send_voice_sidecar_cmd({"cmd": "disconnect"})
                    await self._emit_status()

                await decky.emit(
                    "discord_voice_state",
                    {
                        "guild_id": gid,
                        "participants": list(guild_vs.values()),
                    },
                )

        elif event_name == "VOICE_SERVER_UPDATE":
            gid = data.get("guild_id")
            endpoint = data.get("endpoint")
            token = data.get("token")
            if gid and endpoint and token:
                self._voice_server = {
                    "guild_id": gid,
                    "endpoint": endpoint,
                    "token": token,
                }
                await self._maybe_connect_voice_sidecar()

    # ------------------------------------------------------------------
    # Normalization Helpers
    # ------------------------------------------------------------------

    def _normalize_channels(
        self, channels: List[Dict[str, Any]], guild_id: str
    ) -> List[Dict[str, Any]]:
        result = []
        for ch in channels:
            ctype = ch.get("type", 0)
            if ctype in (0, 2, 4, 5, 13):
                result.append(
                    {
                        "id": ch.get("id"),
                        "guild_id": guild_id,
                        "name": ch.get("name", "channel"),
                        "type": ctype,
                        "position": ch.get("position", 0),
                        "parent_id": ch.get("parent_id"),
                    }
                )
        result.sort(key=lambda c: (c["type"], c["position"]))
        return result

    def _normalize_dm_channel(self, ch: Dict[str, Any]) -> Dict[str, Any]:
        recipients = ch.get("recipients") or []
        names: List[str] = []
        for r in recipients:
            rid = r.get("id")
            rname = r.get("global_name") or r.get("username")
            if rid and rname:
                self._user_names[rid] = rname
            if rname:
                names.append(rname)
        if not names:
            for rid in ch.get("recipient_ids") or []:
                names.append(self._user_names.get(rid, rid))
        label = ch.get("name") or (", ".join(names) if names else "Direct Message")
        last_msg_id = ch.get("last_message_id") or "0"
        return {
            "id": ch.get("id"),
            "guild_id": None,
            "name": label,
            "type": ch.get("type", 1),
            "position": -int(last_msg_id) if str(last_msg_id).isdigit() else 0,
            "parent_id": None,
        }

    def _normalize_message(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        author = msg.get("author") or {}
        member = msg.get("member") or {}
        attachments = [
            {"filename": a.get("filename", "file"), "url": a.get("url", "")}
            for a in msg.get("attachments", [])
        ]
        return {
            "id": msg.get("id"),
            "channel_id": msg.get("channel_id"),
            "guild_id": msg.get("guild_id"),
            "author_id": author.get("id"),
            "author_name": member.get("nick")
            or author.get("global_name")
            or author.get("username")
            or "Unknown",
            "content": msg.get("content", ""),
            "timestamp": msg.get("timestamp", ""),
            "attachments": attachments,
        }

    def _ingest_voice_states(
        self, guild_id: str, states: List[Dict[str, Any]]
    ) -> None:
        guild_vs: Dict[str, Dict[str, Any]] = {}
        for st in states:
            uid = st.get("user_id")
            cid = st.get("channel_id")
            if uid and cid:
                guild_vs[uid] = {
                    "user_id": uid,
                    "channel_id": cid,
                    "guild_id": guild_id,
                    "username": self._user_names.get(uid, uid),
                    "self_mute": bool(st.get("self_mute")),
                    "self_deaf": bool(st.get("self_deaf")),
                    "mute": bool(st.get("mute")),
                    "deaf": bool(st.get("deaf")),
                }
        self._voice_states[guild_id] = guild_vs

    def _find_channel_name(self, guild_id: str, channel_id: str) -> str:
        for ch in self._channels_by_guild.get(guild_id, []):
            if ch.get("id") == channel_id:
                return ch.get("name", channel_id)
        return channel_id

    # ------------------------------------------------------------------
    # Frontend Callable Methods: State, Guilds, Channels, Messages
    # ------------------------------------------------------------------

    async def get_status(self) -> Dict[str, Any]:
        return {
            "connected": self._connected,
            "status": self._status_text,
            "last_error": self._last_error,
            "user": self._current_user,
            "active_voice": self._active_voice,
            "companion_running": self._is_companion_running(),
            "voice_engine_available": bool(self._find_voice_sidecar_binary()),
            "voice_engine_state": self._voice_engine_state,
            "voice_engine_error": self._voice_engine_error,
        }

    async def get_guilds(self) -> List[Dict[str, Any]]:
        has_unknown = any(
            g.get("name") == "Unknown Server" for g in self._guilds.values()
        )
        if self._guilds and not has_unknown:
            return list(self._guilds.values())
        await self._refresh_guild_names()
        return list(self._guilds.values())

    async def get_channels(self, guild_id: str) -> List[Dict[str, Any]]:
        if guild_id in self._channels_by_guild and self._channels_by_guild[guild_id]:
            return self._channels_by_guild[guild_id]
        res = await self._discord_request("GET", f"/guilds/{guild_id}/channels")
        if res.get("ok") and isinstance(res.get("data"), list):
            normalized = self._normalize_channels(res["data"], guild_id)
            self._channels_by_guild[guild_id] = normalized
            return normalized
        return []

    async def get_dm_channels(self) -> List[Dict[str, Any]]:
        needs_fetch = not self._dm_channels or any(
            ch.get("name") in ("Direct Message", "") or str(ch.get("name", "")).isdigit()
            for ch in self._dm_channels
        )
        if needs_fetch:
            res = await self._discord_request("GET", "/users/@me/channels")
            if res.get("ok") and isinstance(res.get("data"), list):
                self._dm_channels = [
                    self._normalize_dm_channel(ch) for ch in res["data"]
                ]
        self._dm_channels.sort(key=lambda c: c.get("position", 0))
        return self._dm_channels

    async def get_messages(
        self, channel_id: str, limit: int = 35
    ) -> Dict[str, Any]:
        res = await self._discord_request(
            "GET", f"/channels/{channel_id}/messages", params={"limit": limit}
        )
        if not res.get("ok"):
            return {
                "ok": False,
                "error": res.get("error", "Failed to load messages"),
                "messages": [],
            }
        raw_msgs = res.get("data") or []
        msgs = [self._normalize_message(m) for m in reversed(raw_msgs)]
        return {"ok": True, "messages": msgs}

    async def send_message(self, channel_id: str, content: str) -> Dict[str, Any]:
        text = content.strip()
        if not text:
            return {"ok": False, "error": "Message cannot be empty."}
        res = await self._discord_request(
            "POST", f"/channels/{channel_id}/messages", json_body={"content": text}
        )
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error", "Failed to send message")}
        return {"ok": True, "message": self._normalize_message(res["data"])}

    # ------------------------------------------------------------------
    # Voice Channel & SteamOS PipeWire Audio Control
    # ------------------------------------------------------------------

    async def get_voice_participants(self, guild_id: str) -> List[Dict[str, Any]]:
        return list(self._voice_states.get(guild_id, {}).values())

    async def join_voice_channel(
        self, guild_id: str, channel_id: str, channel_name: str = ""
    ) -> Dict[str, Any]:
        if not self._connected or not self._ws or self._ws.closed:
            return {"ok": False, "error": "Not connected to Discord Gateway."}

        await self._send_ws(
            {
                "op": 4,
                "d": {
                    "guild_id": guild_id,
                    "channel_id": channel_id,
                    "self_mute": self._active_voice["self_mute"],
                    "self_deaf": self._active_voice["self_deaf"],
                },
            }
        )
        self._active_voice["guild_id"] = guild_id
        self._active_voice["channel_id"] = channel_id
        self._active_voice["channel_name"] = channel_name or self._find_channel_name(
            guild_id, channel_id
        )

        if self.settings.get("companion_app", "native") != "none":
            if self.settings.get("auto_launch_companion") and not self._is_companion_running():
                await self.launch_companion_client()
            if self._is_companion_running():
                self._open_channel_in_companion(guild_id, channel_id)

        await self._emit_status()
        return {"ok": True, "active_voice": self._active_voice}

    async def leave_voice_channel(self) -> Dict[str, Any]:
        gid = self._active_voice.get("guild_id")
        if gid and self._connected and self._ws and not self._ws.closed:
            await self._send_ws(
                {
                    "op": 4,
                    "d": {
                        "guild_id": gid,
                        "channel_id": None,
                        "self_mute": False,
                        "self_deaf": False,
                    },
                }
            )
        self._voice_session_id = None
        self._voice_server.clear()
        self._send_voice_sidecar_cmd({"cmd": "disconnect"})
        self._voice_engine_state = "idle"
        self._voice_engine_error = None
        self._active_voice.update(
            {
                "guild_id": None,
                "channel_id": None,
                "channel_name": None,
            }
        )
        await self._emit_status()
        return {"ok": True}

    async def set_voice_state(
        self, self_mute: bool, self_deaf: bool
    ) -> Dict[str, Any]:
        self._active_voice["self_mute"] = bool(self_mute)
        self._active_voice["self_deaf"] = bool(self_deaf)

        gid = self._active_voice.get("guild_id")
        cid = self._active_voice.get("channel_id")
        if gid and cid and self._connected and self._ws and not self._ws.closed:
            await self._send_ws(
                {
                    "op": 4,
                    "d": {
                        "guild_id": gid,
                        "channel_id": cid,
                        "self_mute": bool(self_mute),
                        "self_deaf": bool(self_deaf),
                    },
                }
            )

        self._send_voice_sidecar_cmd({"cmd": "set_mute", "self_mute": bool(self_mute), "self_deaf": bool(self_deaf)})
        self._set_system_mic_mute(bool(self_mute or self_deaf))
        await self._emit_status()
        return {"ok": True, "active_voice": self._active_voice}

    # ------------------------------------------------------------------
    # Local API for DummyDeck: mute, deafen, join and leave from its pads
    # ------------------------------------------------------------------

    async def _restart_deck_api(self) -> None:
        await self._stop_deck_api()
        if not self.settings.get("deck_api"):
            return
        if not self.settings.get("deck_api_code"):
            self.settings["deck_api_code"] = "".join(secrets.choice(DECK_CODE_CHARS) for _ in range(12))
            self._save_settings()

        app = web.Application(client_max_size=4096)
        app.router.add_get("/api/state", self._deck_api_state)
        app.router.add_post("/api/action", self._deck_api_action)
        runner = web.AppRunner(app, access_log=None)
        try:
            await runner.setup()
            await web.TCPSite(runner, "0.0.0.0", DECK_API_PORT).start()
            self._deck_api = runner
        except OSError as exc:
            await runner.cleanup()
            self._deck_api_error = f"Port {DECK_API_PORT} can't be used: {exc.strerror or exc}"
            decky.logger.error(self._deck_api_error)

    async def _stop_deck_api(self) -> None:
        self._deck_api_error = None
        if self._deck_api:
            await self._deck_api.cleanup()
            self._deck_api = None

    def _deck_api_allowed(self, request: web.Request) -> bool:
        # A custom header also keeps web pages out: browsers ask first, and we never say yes
        code = str(self.settings.get("deck_api_code", ""))
        given = request.headers.get("X-DeckyCord-Code", "")
        return bool(code) and secrets.compare_digest(given.encode(), code.encode())

    def _voice_channel_names(self) -> Dict[str, tuple]:
        """'Server / Channel' -> (guild id, channel id) for the voice channels we know."""
        names: Dict[str, tuple] = {}
        for gid, channels in self._channels_by_guild.items():
            guild = self._guilds.get(gid, {}).get("name", gid)
            for ch in channels:
                if ch["type"] in VOICE_CHANNEL_TYPES:
                    names.setdefault(f"{guild} / {ch['name']}", (gid, ch["id"]))
        return names

    def _deck_state(self) -> Dict[str, Any]:
        names = self._voice_channel_names()
        here = (self._active_voice["guild_id"], self._active_voice["channel_id"])
        return {
            "ok": True,
            "discord": self._connected,
            "mute": self._active_voice["self_mute"],
            "deaf": self._active_voice["self_deaf"],
            "channel": next((n for n, ids in names.items() if ids == here), self._active_voice["channel_name"]),
            "channels": sorted(names, key=str.lower),
        }

    async def _deck_api_state(self, request: web.Request) -> web.Response:
        if not self._deck_api_allowed(request):
            return web.json_response({"ok": False, "error": "Wrong code"}, status=401)
        return web.json_response(self._deck_state())

    async def _deck_api_action(self, request: web.Request) -> web.Response:
        if not self._deck_api_allowed(request):
            return web.json_response({"ok": False, "error": "Wrong code"}, status=401)
        try:
            body = await request.json()
            res = await self._deck_action(str(body["type"]), body)
        except (ValueError, TypeError, KeyError) as exc:
            return web.json_response({"ok": False, "error": f"Bad request: {exc}"}, status=400)
        if not res.get("ok"):
            return web.json_response({"ok": False, "error": res.get("error", "It didn't work")})
        return web.json_response({**self._deck_state(), "message": res["message"]})

    async def _deck_action(self, kind: str, body: Dict[str, Any]) -> Dict[str, Any]:
        if kind == "mute":
            on = body["on"] is True
            # Unmuting while deafened undeafens too, or nobody would hear you
            await self.set_voice_state(on, on and self._active_voice["self_deaf"])
            return {"ok": True, "message": "Muted" if on else "Unmuted"}
        if kind == "deafen":
            on = body["on"] is True
            await self.set_voice_state(on or self._active_voice["self_mute"], on)
            return {"ok": True, "message": "Deafened" if on else "Undeafened"}
        if kind == "leave":
            if not self._active_voice["channel_id"]:
                return {"ok": False, "error": "Not in a voice channel"}
            await self.leave_voice_channel()
            return {"ok": True, "message": "Left the voice channel"}
        if kind == "join":
            wanted = str(body["channel"]).strip().lower()
            for name, (gid, cid) in self._voice_channel_names().items():
                if wanted in (name.lower(), cid):
                    res = await self.join_voice_channel(gid, cid)
                    return {**res, "message": f"Joined {name}"}
            return {"ok": False, "error": f"No voice channel called {body['channel']}"}
        return {"ok": False, "error": f"Unknown action {kind}"}

    def _get_real_uid_and_user(self) -> tuple:
        try:
            import pwd

            for pw in pwd.getpwall():
                if pw.pw_uid >= 1000 and pw.pw_dir.startswith("/home/"):
                    return pw.pw_uid, pw.pw_name, pw.pw_dir
        except Exception:
            pass
        return 1000, "deck", os.path.expanduser("~")

    def _pipewire_env(self) -> Dict[str, str]:
        env = _system_env()
        uid, uname, uhome = self._get_real_uid_and_user()
        runtime_dir = f"/run/user/{uid}"
        if not env.get("XDG_RUNTIME_DIR") or env.get("XDG_RUNTIME_DIR") == "/run/user/0":
            if os.path.exists(runtime_dir):
                env["XDG_RUNTIME_DIR"] = runtime_dir
        env.setdefault("HOME", uhome)
        env.setdefault("USER", uname)
        if os.path.exists(os.path.join(runtime_dir, "bus")):
            env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime_dir}/bus")
        pulse_sock = os.path.join(runtime_dir, "pulse", "native")
        if os.path.exists(pulse_sock):
            env.setdefault("PULSE_SERVER", f"unix:{pulse_sock}")
        if not env.get("DISPLAY"):
            for disp in (":0", ":1"):
                if os.path.exists(f"/tmp/.X11-unix/X{disp[1:]}"):
                    env["DISPLAY"] = disp
                    break
            env.setdefault("DISPLAY", ":0")
        if not env.get("WAYLAND_DISPLAY"):
            for wl in ("gamescope-0", "wayland-0"):
                if os.path.exists(os.path.join(runtime_dir, wl)):
                    env["WAYLAND_DISPLAY"] = wl
                    break
        return env

    async def get_audio_devices(self) -> Dict[str, Any]:
        if not shutil.which("pactl"):
            return {"sinks": [], "sources": []}
        env = self._pipewire_env()
        default_sink = ""
        default_source = ""
        try:
            info = subprocess.run(
                ["pactl", "info"], env=env, capture_output=True, text=True, check=False
            )
            for line in info.stdout.splitlines():
                if line.startswith("Default Sink:"):
                    default_sink = line.split(":", 1)[1].strip()
                elif line.startswith("Default Source:"):
                    default_source = line.split(":", 1)[1].strip()
        except Exception:
            pass

        sinks: List[Dict[str, Any]] = []
        sources: List[Dict[str, Any]] = []
        try:
            s_out = subprocess.run(
                ["pactl", "-f", "json", "list", "sinks"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if s_out.stdout.strip():
                for item in json.loads(s_out.stdout):
                    name = item.get("name", "")
                    sinks.append(
                        {
                            "name": name,
                            "description": item.get("description") or name,
                            "is_default": name == default_sink,
                        }
                    )
        except Exception:
            pass

        try:
            src_out = subprocess.run(
                ["pactl", "-f", "json", "list", "sources"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if src_out.stdout.strip():
                for item in json.loads(src_out.stdout):
                    name = item.get("name", "")
                    if name.endswith(".monitor"):
                        continue
                    sources.append(
                        {
                            "name": name,
                            "description": item.get("description") or name,
                            "is_default": name == default_source,
                        }
                    )
        except Exception:
            pass

        return {"sinks": sinks, "sources": sources}

    async def set_default_audio_device(
        self, kind: str, device_name: str
    ) -> Dict[str, Any]:
        if not shutil.which("pactl"):
            return {"ok": False, "error": "pactl not available."}
        subcmd = "set-default-sink" if kind == "sink" else "set-default-source"
        res = subprocess.run(
            ["pactl", subcmd, device_name],
            env=self._pipewire_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return {"ok": False, "error": res.stderr.strip() or "Failed to switch device."}
        return {"ok": True}

    def _set_system_mic_mute(self, muted: bool) -> None:
        val = "1" if muted else "0"
        env = self._pipewire_env()
        if shutil.which("wpctl"):
            subprocess.run(
                ["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", val],
                env=env,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif shutil.which("pactl"):
            subprocess.run(
                ["pactl", "set-source-mute", "@DEFAULT_SOURCE@", val],
                env=env,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    async def set_voice_volume(self, volume: int) -> Dict[str, Any]:
        clamped = max(0, min(150, int(volume)))
        self.settings["voice_volume"] = clamped
        self._save_settings()
        env = self._pipewire_env()
        if shutil.which("wpctl"):
            subprocess.run(
                ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{clamped / 100.0:.2f}"],
                env=env,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif shutil.which("pactl"):
            subprocess.run(
                ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{clamped}%"],
                env=env,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        return {"ok": True, "volume": clamped}

    # ------------------------------------------------------------------
    # Companion Client Bridge (Native / Flatpak Discord / Vesktop)
    # ------------------------------------------------------------------

    @staticmethod
    def _find_native_discord_binary() -> Optional[str]:
        for name in ("discord", "discord-ptb", "discord-canary", "vesktop"):
            found = shutil.which(name)
            if found:
                return found
        for path in ("/usr/bin/discord", "/opt/discord/Discord"):
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    def _is_companion_running(self) -> bool:
        if self._companion_proc and self._companion_proc.poll() is None:
            return True
        for proc_name in ("vesktop", "Discord", "discord"):
            res = subprocess.run(
                ["pgrep", "-x", proc_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if res.returncode == 0:
                return True
        return False

    def _stop_companion_process(self) -> None:
        if self._companion_proc and self._companion_proc.poll() is None:
            self._companion_proc.terminate()
            self._companion_proc = None

    def _build_companion_cmd(self, extra_args: List[str]) -> Optional[List[str]]:
        companion = self.settings.get("companion_app", "native")
        if companion == "none":
            return None
        if companion == "native":
            binary = self._find_native_discord_binary()
            if not binary:
                return None
            base_cmd = [binary, *extra_args]
        else:
            if not shutil.which("flatpak"):
                return None
            app_id = (
                "dev.vencord.Vesktop"
                if companion == "vesktop"
                else "com.discordapp.Discord"
            )
            base_cmd = ["flatpak", "run", app_id, *extra_args]

        if os.geteuid() == 0 and shutil.which("runuser"):
            _, uname, _ = self._get_real_uid_and_user()
            return ["runuser", "-u", uname, "--", *base_cmd]
        return base_cmd

    def _open_channel_in_companion(self, guild_id: str, channel_id: str) -> None:
        deep_link = f"discord://-/channels/{guild_id}/{channel_id}"
        cmd = self._build_companion_cmd([deep_link])
        if not cmd:
            return
        try:
            subprocess.Popen(
                cmd,
                env=self._pipewire_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception as exc:
            decky.logger.warning(f"Failed to forward channel to companion: {exc}")

    async def launch_companion_client(self) -> Dict[str, Any]:
        companion = self.settings.get("companion_app", "native")
        if companion == "none":
            return {"ok": False, "error": "Voice companion is set to None."}

        if self._is_companion_running():
            return {"ok": True, "already_running": True}

        cmd = self._build_companion_cmd(["--start-minimized"])
        if not cmd:
            return {
                "ok": False,
                "error": (
                    "No native Discord binary found in PATH or /usr/bin/discord."
                    if companion == "native"
                    else "Flatpak is not available on this system."
                ),
            }

        try:
            self._companion_proc = subprocess.Popen(
                cmd,
                env=self._pipewire_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            await self._emit_status()
            return {"ok": True, "command": cmd[0]}
        except Exception as exc:
            decky.logger.error(f"Failed to launch companion {cmd}: {exc}")
            return {"ok": False, "error": str(exc)}

    async def stop_companion_client(self) -> Dict[str, Any]:
        self._stop_companion_process()
        companion = self.settings.get("companion_app", "native")
        if companion == "native":
            for proc_name in ("Discord", "discord", "vesktop"):
                subprocess.run(
                    ["pkill", "-x", proc_name],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        elif shutil.which("flatpak"):
            for app_id in ("dev.vencord.Vesktop", "com.discordapp.Discord"):
                subprocess.run(
                    ["flatpak", "kill", app_id],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        await self._emit_status()
        return {"ok": True}

    # ------------------------------------------------------------------
    # Standalone Native Voice Sidecar (bin/deckycord-voice)
    # ------------------------------------------------------------------

    @staticmethod
    def _find_voice_sidecar_binary() -> Optional[str]:
        plugin_dir = os.path.dirname(os.path.abspath(__file__))
        candidates = [
            os.path.join(plugin_dir, "bin", "deckycord-voice"),
            os.path.join(plugin_dir, "voice-sidecar", "target", "release", "deckycord-voice"),
        ]
        for path in candidates:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    def _ensure_voice_sidecar_started(self) -> bool:
        if self._voice_proc and self._voice_proc.poll() is None:
            return True
        binary = self._find_voice_sidecar_binary()
        if not binary:
            self._voice_engine_state = "missing"
            self._voice_engine_error = (
                "Standalone voice binary (bin/deckycord-voice) not built yet. "
                "Run ./package-zip.sh with Rust installed (or download from GitHub Actions)."
            )
            return False

        cmd = [binary]
        if os.geteuid() == 0 and shutil.which("runuser"):
            _, uname, _ = self._get_real_uid_and_user()
            cmd = ["runuser", "-u", uname, "--", binary]
        try:
            self._voice_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self._pipewire_env(),
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            self._voice_engine_state = "ready"
            self._voice_engine_error = None
            import threading

            proc = self._voice_proc

            def _drain_stdout() -> None:
                if not proc or not proc.stdout:
                    return
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                        if isinstance(ev, dict):
                            st = ev.get("state")
                            msg = ev.get("message")
                            if ev.get("event") == "error":
                                self._voice_engine_state = "error"
                                self._voice_engine_error = msg or "Voice engine error"
                                decky.logger.error(f"[deckycord-voice] {msg}")
                            else:
                                if st:
                                    self._voice_engine_state = st
                                decky.logger.info(
                                    f"[deckycord-voice] state={st} mode={ev.get('mode')} dave={ev.get('dave_version')} msg={msg}"
                                )
                            continue
                    except Exception:
                        pass
                    decky.logger.info(f"[deckycord-voice] {line}")

            threading.Thread(target=_drain_stdout, daemon=True).start()
            return True
        except Exception as exc:
            self._voice_engine_state = "error"
            self._voice_engine_error = f"Failed to start voice sidecar: {exc}"
            decky.logger.error(self._voice_engine_error)
            return False

    def _send_voice_sidecar_cmd(self, payload: Dict[str, Any]) -> None:
        if not self._voice_proc or self._voice_proc.poll() is not None:
            return
        try:
            if self._voice_proc.stdin:
                self._voice_proc.stdin.write(json.dumps(payload) + "\n")
                self._voice_proc.stdin.flush()
        except Exception as exc:
            decky.logger.warning(f"Failed sending command to voice sidecar: {exc}")

    def _stop_voice_sidecar(self) -> None:
        if self._voice_proc and self._voice_proc.poll() is None:
            self._send_voice_sidecar_cmd({"cmd": "quit"})
            try:
                self._voice_proc.wait(timeout=1.5)
            except Exception:
                self._voice_proc.terminate()
        self._voice_proc = None

    async def _maybe_connect_voice_sidecar(self) -> None:
        gid = self._active_voice.get("guild_id")
        cid = self._active_voice.get("channel_id")
        uid = (self._current_user or {}).get("id")
        sess_id = self._voice_session_id
        server = self._voice_server
        if not (gid and cid and uid and sess_id and server.get("endpoint") and server.get("token")):
            return
        if server.get("guild_id") != gid:
            return
        if not self._ensure_voice_sidecar_started():
            await self._emit_status()
            return
        self._voice_engine_state = "connecting"
        self._voice_engine_error = None
        self._send_voice_sidecar_cmd(
            {
                "cmd": "connect",
                "guild_id": str(gid),
                "channel_id": str(cid),
                "user_id": str(uid),
                "session_id": str(sess_id),
                "endpoint": str(server["endpoint"]),
                "token": str(server["token"]),
                "self_mute": bool(self._active_voice.get("self_mute", False)),
                "self_deaf": bool(self._active_voice.get("self_deaf", False)),
            }
        )
        await self._emit_status()
