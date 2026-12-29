"""DeckyCord backend: a controller for the official Discord desktop client.

DeckyCord never logs in to Discord itself. It starts the official Discord app
(Flatpak or native) in the background and drives it through Discord's local
RPC socket (the same interface used by the Stream Deck Discord plugin and
Discord StreamKit). The user authorizes DeckyCord once inside Discord; after
that the plugin authenticates with a refresh token from their own Discord
application.
"""

import asyncio
import glob
import json
import os
import shutil
import ssl
import stat
import struct
import subprocess
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

import aiohttp
import decky

DISCORD_TOKEN_URL = "https://discord.com/api/oauth2/token"
RPC_SCOPES = [
    "rpc",
    "rpc.voice.read",
    "rpc.voice.write",
    "rpc.notifications.read",
    "messages.read",
    "identify",
    "guilds",
]
FLATPAK_ID = "com.discordapp.Discord"

OP_HANDSHAKE, OP_FRAME, OP_CLOSE, OP_PING, OP_PONG = 0, 1, 2, 3, 4

# Channel types we show (text, voice, announcement, stage).
SHOWN_CHANNEL_TYPES = (0, 2, 5, 13)
VOICE_CHANNEL_TYPES = (2, 13)


class RpcError(Exception):
    def __init__(self, message: str, code: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code


class AuthError(RpcError):
    """Sign-in failed in a way retrying won't fix; wait for the user."""


def build_ssl_context() -> ssl.SSLContext:
    """Decky's bundled Python often can't find the system CA store."""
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


# ----------------------------------------------------------------------
# Discord local RPC (IPC) client
# ----------------------------------------------------------------------


def ipc_socket_candidates(uid: int) -> List[str]:
    """Where the Discord client may create discord-ipc-N."""
    bases: List[str] = []
    for base in (
        os.environ.get("XDG_RUNTIME_DIR"),
        f"/run/user/{uid}",
        os.environ.get("TMPDIR"),
        "/tmp",
    ):
        if base and base not in bases:
            bases.append(base)
    subdirs = ("", f"app/{FLATPAK_ID}", "snap.discord", f".flatpak/{FLATPAK_ID}/xdg-run")
    return [
        os.path.join(base, sub, f"discord-ipc-{i}")
        for base in bases
        for sub in subdirs
        for i in range(10)
    ]


def find_ipc_sockets(uid: int) -> List[str]:
    """The sockets that exist. One may be a leftover from a Discord that crashed, so try each."""
    found = []
    for path in ipc_socket_candidates(uid):
        try:
            if stat.S_ISSOCK(os.stat(path).st_mode):
                found.append(path)
        except OSError:
            continue
    return found


class DiscordIPC:
    """Speaks Discord's RPC protocol over its local Unix socket."""

    def __init__(self, on_event: Callable[[str, Any], None]) -> None:
        self._on_event = on_event
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._pending: Dict[str, asyncio.Future] = {}
        self._read_task: Optional[asyncio.Task] = None
        self.closed = asyncio.Event()

    async def connect(self, path: str, client_id: str) -> Dict[str, Any]:
        self._reader, self._writer = await asyncio.open_unix_connection(path)
        self._send(OP_HANDSHAKE, {"v": 1, "client_id": client_id})
        op, data = await asyncio.wait_for(self._read_frame(), timeout=10)
        if op == OP_CLOSE:
            raise RpcError(data.get("message", "Discord closed the connection"), data.get("code"))
        if data.get("evt") != "READY":
            raise RpcError(f"Unexpected handshake reply: {data}")
        self._read_task = asyncio.create_task(self._read_loop())
        return data.get("data") or {}

    def _send(self, op: int, payload: Dict[str, Any]) -> None:
        if not self._writer:
            raise ConnectionError("Not connected to Discord")
        raw = json.dumps(payload).encode("utf-8")
        self._writer.write(struct.pack("<II", op, len(raw)) + raw)

    async def _read_frame(self) -> tuple:
        assert self._reader is not None
        header = await self._reader.readexactly(8)
        op, length = struct.unpack("<II", header)
        body = await self._reader.readexactly(length)
        return op, json.loads(body.decode("utf-8")) if body else {}

    async def _read_loop(self) -> None:
        try:
            while True:
                op, data = await self._read_frame()
                if op == OP_PING:
                    self._send(OP_PONG, data)
                elif op == OP_CLOSE:
                    break
                elif op == OP_FRAME:
                    nonce = data.get("nonce")
                    fut = self._pending.pop(nonce, None) if nonce else None
                    if fut is not None:
                        if fut.done():
                            continue
                        if data.get("evt") == "ERROR":
                            err = data.get("data") or {}
                            fut.set_exception(RpcError(err.get("message", "RPC error"), err.get("code")))
                        else:
                            fut.set_result(data.get("data"))
                    elif data.get("cmd") == "DISPATCH" and data.get("evt"):
                        try:
                            self._on_event(data["evt"], data.get("data"))
                        except Exception as exc:  # never let a handler kill the socket
                            decky.logger.error(f"RPC event handler failed ({data['evt']}): {exc}")
        except (asyncio.IncompleteReadError, ConnectionError, OSError, json.JSONDecodeError):
            pass
        finally:
            self._fail_pending(ConnectionError("Discord RPC connection closed"))
            self.closed.set()

    def _fail_pending(self, exc: Exception) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def command(
        self,
        cmd: str,
        args: Optional[Dict[str, Any]] = None,
        evt: Optional[str] = None,
        timeout: float = 10.0,
    ) -> Any:
        if self.closed.is_set():
            raise ConnectionError("Discord RPC connection closed")
        nonce = str(uuid.uuid4())
        payload: Dict[str, Any] = {"cmd": cmd, "args": args or {}, "nonce": nonce}
        if evt:
            payload["evt"] = evt
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[nonce] = fut
        self._send(OP_FRAME, payload)
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(nonce, None)

    async def subscribe(self, evt: str, args: Optional[Dict[str, Any]] = None) -> None:
        await self.command("SUBSCRIBE", args or {}, evt=evt)

    async def unsubscribe(self, evt: str, args: Optional[Dict[str, Any]] = None) -> None:
        await self.command("UNSUBSCRIBE", args or {}, evt=evt)

    async def close(self) -> None:
        if self._writer:
            try:
                self._send(OP_CLOSE, {})
                self._writer.close()
            except Exception:
                pass
        if self._read_task:
            self._read_task.cancel()
            try:
                await self._read_task
            except (asyncio.CancelledError, Exception):
                pass
        self.closed.set()


# ----------------------------------------------------------------------
# Normalisation helpers (RPC payloads -> frontend shapes)
# ----------------------------------------------------------------------


def _display_name(user: Dict[str, Any], nick: Optional[str] = None) -> str:
    return nick or user.get("global_name") or user.get("username") or "Unknown"


def _valid_color(value: Any) -> Optional[str]:
    if isinstance(value, str) and len(value) == 7 and value.startswith("#"):
        try:
            int(value[1:], 16)
            return value
        except ValueError:
            return None
    if isinstance(value, int) and value > 0:
        return f"#{value:06x}"
    return None


def normalize_message(channel_id: str, msg: Dict[str, Any]) -> Dict[str, Any]:
    author = msg.get("author") or {}
    return {
        "id": msg.get("id"),
        "channel_id": channel_id,
        "author_id": author.get("id"),
        "author_name": _display_name(author, msg.get("nick")),
        # Role colour as the client renders it (e.g. "#e91e63"); None = default.
        "author_color": _valid_color(msg.get("author_color")),
        "content": msg.get("content") or "",
        "timestamp": msg.get("timestamp") or "",
        "attachments": [
            {"filename": a.get("filename", "file"), "url": a.get("url", "")}
            for a in (msg.get("attachments") or [])
        ],
    }


def normalize_participant(vs: Dict[str, Any]) -> Dict[str, Any]:
    user = vs.get("user") or {}
    state = vs.get("voice_state") or {}
    uid, avatar = user.get("id"), user.get("avatar")
    return {
        "user_id": uid,
        "username": _display_name(user, vs.get("nick")),
        "avatar": f"https://cdn.discordapp.com/avatars/{uid}/{avatar}.png?size=64" if uid and avatar else None,
        "self_mute": bool(state.get("self_mute")),
        "self_deaf": bool(state.get("self_deaf")),
        "mute": bool(state.get("mute")) or bool(state.get("suppress")),
        "deaf": bool(state.get("deaf")),
        "volume": vs.get("volume", 100),
        "local_mute": bool(vs.get("mute")),
    }


def normalize_voice_settings(vs: Dict[str, Any]) -> Dict[str, Any]:
    def _io(d: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "device_id": d.get("device_id"),
            "volume": d.get("volume", 100),
            "devices": [
                {"id": dev.get("id"), "name": dev.get("name") or dev.get("id")}
                for dev in (d.get("available_devices") or [])
            ],
        }

    return {
        "mute": bool(vs.get("mute")),
        "deaf": bool(vs.get("deaf")),
        "input": _io(vs.get("input") or {}),
        "output": _io(vs.get("output") or {}),
    }


# ----------------------------------------------------------------------
# Plugin
# ----------------------------------------------------------------------

DEFAULT_SETTINGS: Dict[str, Any] = {
    "client_id": "",
    "client_secret": "",
    "redirect_uri": "http://localhost",
    "access_token": "",
    "refresh_token": "",
    "token_expires_at": 0,
    "discord_app": "auto",  # native | flatpak | auto: the native one if there is one
    "auto_launch": True,
    "discord_start": "normal",  # one of START_MODES
    "notify_messages": True,
    "notify_current_server_only": False,
    "notify_always_dms": False,
    "notify_calls": True,
    "current_guild": "",  # the server open in the menu
    "favorite_guilds": [],
    "overlay_enabled": True,
    "overlay_position": "top-left",
    "overlay_size": 100,
    "overlay_opacity": 90,
    "overlay_names": True,
    "overlay_speaking_only": False,
}
# What the menu may read and change. The rest is sign-in, which has its own calls
MENU_SETTINGS = [key for key in DEFAULT_SETTINGS if key not in (
    "client_id", "client_secret", "redirect_uri", "access_token", "refresh_token", "token_expires_at")]
# Ways to start Discord. In Game Mode it can leave commands that switch channels unanswered, depending on how it draws its
# window there. test_start finds the first that works.
_AWAKE = ["--disable-background-timer-throttling", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows"]
START_MODES: Dict[str, List[str]] = {
    "normal": ["--start-minimized"],
    "x11": ["--start-minimized", "--ozone-platform=x11"],
    "software": ["--start-minimized", "--ozone-platform=x11", "--disable-gpu", *_AWAKE],
    "window": ["--ozone-platform=x11"],
    "window-software": ["--ozone-platform=x11", "--disable-gpu", *_AWAKE],
}
OVERLAY_POSITIONS = ("top-left", "top-right", "bottom-left", "bottom-right")
OVERLAY_PEOPLE = 8
RECENT_CHANNELS = 6
CALL_MESSAGE = 3  # Discord's message type for "... started a call"
VOICE_EVENTS = ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE", "SPEAKING_START", "SPEAKING_STOP")


INPUT_EVENT = struct.Struct("llHHi")  # Linux's input_event: time (two numbers), type, code, value
KEY_EVENT = 1
BTN_A, BTN_B, BTN_SELECT = 0x130, 0x131, 0x13A  # by position: the bottom and the right button


def find_gamepads(sys_dir: str = "/sys/class/input", dev_dir: str = "/dev/input") -> List[str]:
    """The input devices with those three buttons. Steam's own virtual controller is one of them."""
    found = []
    for path in sorted(glob.glob(os.path.join(sys_dir, "event*"))):
        try:
            with open(os.path.join(path, "device", "capabilities", "key"), encoding="ascii") as f:
                words = [int(word, 16) for word in f.read().split()][::-1]  # 64 bits each, the lowest last
        except (OSError, ValueError):
            continue
        if all(key // 64 < len(words) and words[key // 64] >> (key % 64) & 1 for key in (BTN_A, BTN_B, BTN_SELECT)):
            found.append(os.path.join(dev_dir, os.path.basename(path)))
    return found


class HoldWatcher:
    """Tells when Select + A (True) or Select + B (False) has been held, for a Steam that doesn't tell plugins about buttons.
    Only listens: the game gets the buttons as usual."""

    HOLD_SECONDS = 0.7

    def __init__(self, paths: List[str], on_hold: Callable[[bool], None]) -> None:
        self._on_hold = on_hold
        self._loop = asyncio.get_running_loop()
        self._pads: Dict[int, Dict[str, Any]] = {}
        for path in paths:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as exc:
                decky.logger.info(f"Can't read {path}: {exc.strerror}")
                continue
            self._pads[fd] = {"down": set(), "combo": None, "timer": None}
            self._loop.add_reader(fd, self._read, fd)

    def __len__(self) -> int:
        return len(self._pads)

    def _read(self, fd: int) -> None:
        pad = self._pads[fd]
        try:
            data = os.read(fd, INPUT_EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:  # unplugged
            self._close(fd)
            return
        for *_, kind, code, value in INPUT_EVENT.iter_unpack(data[:len(data) // INPUT_EVENT.size * INPUT_EVENT.size]):
            if kind != KEY_EVENT or code not in (BTN_A, BTN_B, BTN_SELECT):
                continue
            (pad["down"].add if value else pad["down"].discard)(code)
            combo = {frozenset((BTN_SELECT, BTN_A)): True, frozenset((BTN_SELECT, BTN_B)): False}.get(frozenset(pad["down"]))
            if combo is not pad["combo"]:
                if pad["timer"]:
                    pad["timer"].cancel()
                pad["combo"] = combo
                pad["timer"] = None if combo is None else self._loop.call_later(self.HOLD_SECONDS, self._on_hold, combo)

    def _close(self, fd: int) -> None:
        pad = self._pads.pop(fd)
        if pad["timer"]:
            pad["timer"].cancel()
        self._loop.remove_reader(fd)
        os.close(fd)

    def close(self) -> None:
        for fd in list(self._pads):
            self._close(fd)


class Plugin:
    MESSAGE_LOAD_DELAY = 0.5
    CALL_SECONDS = 45.0  # how long a call is offered
    CALL_CHECK = 3.0
    ANSWER_SECONDS = 30.0  # Discord only replies once it has joined. Asking again meanwhile makes it start over
    JOIN_CHECK = 1.0
    PROBE_SECONDS = 8.0
    PROBE_PAUSE = 3.0
    START_SECONDS = 60.0
    CALL_TEST_DELAY = 10.0

    def _init_state(self) -> None:
        if getattr(self, "_initialised", False):
            return
        self._initialised = True
        self.settings: Dict[str, Any] = dict(DEFAULT_SETTINGS)
        settings_dir = getattr(decky, "DECKY_PLUGIN_SETTINGS_DIR", None) or os.path.join(
            os.path.expanduser("~"), "homebrew", "settings", "DeckyCord"
        )
        self.settings_path = os.path.join(settings_dir, "settings.json")
        self._ipc: Optional[DiscordIPC] = None
        self._conn_task: Optional[asyncio.Task] = None
        self._wake = asyncio.Event()
        self._http: Optional[aiohttp.ClientSession] = None
        self._state = "setup"
        self._message = ""
        self._user: Optional[Dict[str, Any]] = None
        self._voice_settings: Optional[Dict[str, Any]] = None
        self._voice_channel: Optional[Dict[str, Any]] = None
        self._participants: Dict[str, Dict[str, Any]] = {}
        self._speaking: set = set()
        self._voice_connection: Optional[str] = None
        self._voice_sub: Optional[str] = None
        self._message_sub: Optional[str] = None
        self._voice_lock = asyncio.Lock()
        self._call: Optional[Dict[str, Any]] = None  # the call waiting for an answer
        self._call_task: Optional[asyncio.Task] = None
        self._last_notice = ""
        self._answer_log: List[str] = []
        self._answer_start = 0.0
        self._start_log: List[str] = []
        self._start_testing = False
        self._last_buttons = ""
        self._overlay_shown: Optional[Dict[str, Any]] = None
        self._recent: List[Dict[str, Any]] = []  # channels that notified, newest first. Discord has no list of DMs for us
        self._channel_guilds: Dict[str, Optional[str]] = {}
        self._discord_proc: Optional[subprocess.Popen] = None
        self._last_launch = 0.0
        self._user_stopped = False
        self._tasks: set = set()

    # -- lifecycle -----------------------------------------------------

    async def _main(self) -> None:
        self._init_state()
        self._load_settings()
        decky.logger.info("DeckyCord (RPC controller) starting")
        self._conn_task = asyncio.create_task(self._connection_loop())

    async def _unload(self) -> None:
        self._init_state()
        if self._conn_task:
            self._conn_task.cancel()
            try:
                await self._conn_task
            except (asyncio.CancelledError, Exception):
                pass
        if self._call_task:
            self._call_task.cancel()
        if self._ipc:
            await self._ipc.close()
        if self._http and not self._http.closed:
            await self._http.close()

    async def _uninstall(self) -> None:
        await self._unload()

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -- settings ------------------------------------------------------

    def _load_settings(self) -> None:
        try:
            if os.path.exists(self.settings_path):
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for key in DEFAULT_SETTINGS:
                        if key in data:
                            self.settings[key] = data[key]
                    if set(data) - set(DEFAULT_SETTINGS):  # up to 1.1.1 this held the account's own token
                        self._save_settings()
                        decky.logger.info("Removed the old version's Discord sign-in from the settings")
        except Exception as exc:
            decky.logger.error(f"Failed to load settings: {exc}")
        if not self._is_configured():
            self._import_test_build()

    def _import_test_build(self) -> None:
        """Take over the Discord application set up in DummyCord, this version's test build."""
        path = os.path.join(os.path.dirname(os.path.dirname(self.settings_path)), "DummyCord", "settings.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            setup = {k: str(data.get(k) or "") for k in ("client_id", "client_secret", "redirect_uri")}
        except (OSError, ValueError, AttributeError):
            return
        if setup["client_id"] and setup["client_secret"]:
            self.settings.update({k: v for k, v in setup.items() if v})
            self._save_settings()
            decky.logger.info("Using the Discord application from DummyCord")

    def _save_settings(self) -> None:
        os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
        fd = os.open(self.settings_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.settings, f, indent=2)
        os.chmod(self.settings_path, 0o600)

    def _is_configured(self) -> bool:
        return bool(self.settings.get("client_id") and self.settings.get("client_secret"))

    async def get_settings(self) -> Dict[str, Any]:
        self._init_state()
        s = self.settings
        return {
            "client_id": s.get("client_id", ""),
            "has_client_secret": bool(s.get("client_secret")),
            "redirect_uri": s.get("redirect_uri", "http://localhost"),
            "authorized": bool(s.get("refresh_token")),
            **{key: s[key] for key in MENU_SETTINGS},
        }

    async def save_setup(self, client_id: str, client_secret: str, redirect_uri: str = "") -> Dict[str, Any]:
        self._init_state()
        client_id = str(client_id).strip()
        client_secret = str(client_secret).strip()
        if not client_id.isdigit():
            return {"ok": False, "error": "The Application ID should be a long number."}
        if client_id != self.settings.get("client_id"):
            self._clear_tokens()
        self.settings["client_id"] = client_id
        if client_secret:
            self.settings["client_secret"] = client_secret
        if redirect_uri.strip():
            self.settings["redirect_uri"] = redirect_uri.strip()
        if not self.settings.get("client_secret"):
            return {"ok": False, "error": "Please enter the Client Secret."}
        self._save_settings()
        await self._restart_connection()
        return {"ok": True, "settings": await self.get_settings()}

    async def update_settings(self, new_settings: Dict[str, Any]) -> Dict[str, Any]:
        self._init_state()
        changed = {k: v for k, v in new_settings.items() if k in MENU_SETTINGS and v != self.settings[k]}
        self.settings.update(changed)
        self._save_settings()
        if changed.keys() & {"discord_app", "auto_launch"}:
            self._wake.set()
        if not self.settings["notify_calls"]:
            self._call = None
        await self._emit_status()
        return {"ok": True, "settings": await self.get_settings()}

    # Settings as a file. It leaves out the sign-in, so it can be shared and never holds a secret.

    async def export_settings(self) -> Dict[str, Any]:
        self._init_state()
        folder = os.path.join(self._user_home(), "Documents")
        path = os.path.join(folder, f"DeckyCord-settings-{time.strftime('%Y-%m-%d')}.json")
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"app": "DeckyCord", "settings": {k: self.settings[k] for k in MENU_SETTINGS}}, f, indent=2)
        except OSError as exc:
            return {"ok": False, "error": f"The file couldn't be saved: {exc.strerror}"}
        return {"ok": True, "path": path}

    async def import_settings(self, path: str) -> Dict[str, Any]:
        try:
            with open(str(path), "r", encoding="utf-8") as f:
                data = json.loads(f.read(1_000_000))
        except (OSError, ValueError):
            return {"ok": False, "error": "That file couldn't be read."}
        saved = data.get("settings") if isinstance(data, dict) and data.get("app") == "DeckyCord" else None
        if not isinstance(saved, dict):
            return {"ok": False, "error": "That isn't a DeckyCord settings file."}
        return await self.update_settings({k: v for k, v in saved.items() if self._usable(k, v)})

    @staticmethod
    def _usable(key: str, value: Any) -> bool:
        if key not in MENU_SETTINGS or type(value) is not type(DEFAULT_SETTINGS[key]):
            return False
        limits = {"overlay_size": (60, 200), "overlay_opacity": (20, 100)}
        if key in limits:
            return limits[key][0] <= value <= limits[key][1]
        choices = {"overlay_position": OVERLAY_POSITIONS, "discord_app": ("auto", "native", "flatpak"), "discord_start": tuple(START_MODES)}
        if key in choices:
            return value in choices[key]
        return key != "favorite_guilds" or all(isinstance(g, str) for g in value)

    def _user_home(self) -> str:
        return getattr(decky, "DECKY_USER_HOME", None) or self._get_real_uid_and_user()[2]

    async def get_user_home(self) -> str:
        return self._user_home()

    def _clear_tokens(self) -> None:
        self.settings.update({"access_token": "", "refresh_token": "", "token_expires_at": 0})

    async def reset_authorization(self) -> Dict[str, Any]:
        """Forget tokens; Discord will ask to authorize DeckyCord again."""
        self._init_state()
        self._clear_tokens()
        self._save_settings()
        await self._restart_connection()
        return {"ok": True}

    async def reconnect(self) -> Dict[str, Any]:
        self._init_state()
        await self._restart_connection()
        return {"ok": True}

    async def _restart_connection(self) -> None:
        if self._ipc:
            await self._ipc.close()
        self._wake.set()

    # -- status --------------------------------------------------------

    def _status_payload(self) -> Dict[str, Any]:
        return {
            "state": self._state,
            "message": self._message,
            "user": self._user,
            "voice_settings": self._voice_settings,
            "voice_channel": self._voice_channel_payload(),
            "voice_connection": self._voice_connection,
            "recent": self._recent,
            "call": self._call and dict(self._call),  # a copy: it changes while it is answered
        }

    def _voice_channel_payload(self) -> Optional[Dict[str, Any]]:
        if not self._voice_channel:
            return None
        return {
            **self._voice_channel,
            "participants": [
                {**p, "speaking": p["user_id"] in self._speaking}
                for p in self._participants.values()
            ],
        }

    async def _set_state(self, state: str, message: str = "") -> None:
        self._state, self._message = state, message
        await self._emit_status()

    async def _emit_status(self) -> None:
        await decky.emit("deckycord_status", self._status_payload())
        await self._emit_overlay()

    async def get_overlay(self) -> Dict[str, Any]:
        """Who is in the call, for the overlay. Nobody while it has nothing to show."""
        self._init_state()
        s, people = self.settings, []
        if s["overlay_enabled"] and self._voice_channel:
            people = list(self._participants.values())
        speaking = [p["user_id"] for p in people if p["user_id"] in self._speaking]
        if s["overlay_speaking_only"]:
            people = [p for p in people if p["user_id"] in speaking]
        people.sort(key=lambda p: p["username"].casefold())
        if len(people) > OVERLAY_PEOPLE:  # a crowd: whoever is talking first
            people.sort(key=lambda p: p["user_id"] not in speaking)
        return {
            "people": people[:OVERLAY_PEOPLE],
            "more": max(0, len(people) - OVERLAY_PEOPLE),
            "speaking": speaking,
            "call": self._call and dict(self._call),  # a copy: it changes while it is answered
            "look": {k: s[f"overlay_{k}"] for k in ("position", "size", "opacity", "names")},
        }

    async def _emit_overlay(self) -> None:
        state = await self.get_overlay()
        if state != self._overlay_shown:
            self._overlay_shown = state
            await decky.emit("deckycord_overlay", state)

    async def get_status(self) -> Dict[str, Any]:
        self._init_state()
        return self._status_payload()

    # -- connection loop -----------------------------------------------

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass
        self._wake.clear()

    def _uid(self) -> int:
        if os.geteuid() != 0:
            return os.geteuid()
        return self._get_real_uid_and_user()[0]

    async def _connection_loop(self) -> None:
        while True:
            try:
                if not self._is_configured():
                    await self._set_state("setup", "Open Settings to connect DeckyCord to Discord.")
                    await self._wait(3600)
                    continue

                ipc = await self._open_ipc()
                if not ipc:
                    if self.settings.get("auto_launch", True):
                        launched = await self._maybe_launch_discord()
                        msg = "Starting Discord in the background..." if launched else "Waiting for Discord to start..."
                    else:
                        msg = "Discord is not running. Start it from Settings."
                    await self._set_state("no_discord", msg)
                    await self._wait(4)
                    continue

                await self._authenticate(ipc)
                await self._on_connected(ipc)
                await ipc.closed.wait()
                await self._set_state("connecting", "Discord connection lost. Reconnecting...")
            except asyncio.CancelledError:
                raise
            except AuthError as exc:
                decky.logger.error(f"Sign-in failed: {exc}")
                await self._set_state("error", f"{exc} - fix it in Settings, then press Reconnect.")
                await self._close_ipc()
                await self._wait(3600)
                continue
            except RpcError as exc:
                decky.logger.error(f"Discord RPC error: {exc} (code {exc.code})")
                await self._set_state("error", self._explain_rpc_error(exc))
                await self._close_ipc()
                await self._wait(15)
                continue
            except Exception as exc:
                decky.logger.warning(f"Discord connection failed: {exc}")
                await self._set_state("connecting", f"Retrying connection to Discord ({str(exc) or 'no answer yet'})")
            await self._close_ipc()
            await self._wait(3)

    async def _open_ipc(self) -> Optional[DiscordIPC]:
        """Connects to the Discord app, or returns None when it isn't running."""
        for path in await asyncio.to_thread(find_ipc_sockets, self._uid()):
            self._ipc = DiscordIPC(self._on_rpc_event)  # kept from the start, so that a failure closes it
            try:
                await self._ipc.connect(path, str(self.settings["client_id"]))
                return self._ipc
            except (ConnectionRefusedError, FileNotFoundError):
                await self._close_ipc()
        return None

    async def _close_ipc(self) -> None:
        if self._ipc:
            self._note_answer("lost the connection to Discord")
            await self._ipc.close()
        self._ipc = None
        self._call = None
        self._voice_channel = None
        self._participants.clear()
        self._speaking.clear()
        self._voice_sub = None
        self._message_sub = None

    @staticmethod
    def _explain_rpc_error(exc: RpcError) -> str:
        text = str(exc)
        if exc.code == 4000 or "client_id" in text.lower():
            return "Discord rejected the Application ID. Check it in Settings."
        return f"Discord: {text}"

    async def _on_connected(self, ipc: DiscordIPC) -> None:
        self._note_answer("connected to Discord again")
        await self._set_state("connected", "Connected to Discord")
        for evt in ("VOICE_CHANNEL_SELECT", "VOICE_SETTINGS_UPDATE", "VOICE_CONNECTION_STATUS", "NOTIFICATION_CREATE"):
            try:
                await ipc.subscribe(evt)
            except Exception as exc:
                decky.logger.warning(f"Could not subscribe to {evt}: {exc}")
        try:
            self._voice_settings = normalize_voice_settings(await ipc.command("GET_VOICE_SETTINGS") or {})
        except Exception as exc:
            decky.logger.warning(f"GET_VOICE_SETTINGS failed: {exc}")
        await self._refresh_voice_channel()

    # -- OAuth (user's own Discord application) ------------------------

    def _session(self) -> aiohttp.ClientSession:
        if not self._http or self._http.closed:
            self._http = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(ssl=build_ssl_context()),
                timeout=aiohttp.ClientTimeout(total=15),
            )
        return self._http

    async def _token_request(self, form: Dict[str, str]) -> Dict[str, Any]:
        base = {
            "client_id": str(self.settings["client_id"]),
            "client_secret": str(self.settings["client_secret"]),
        }
        decky.logger.info(f"Requesting token ({form.get('grant_type')})")
        try:
            async with self._session().post(DISCORD_TOKEN_URL, data={**base, **form}) as resp:
                text = await resp.text()
                try:
                    data = json.loads(text) if text else {}
                except json.JSONDecodeError:
                    data = {}
                if resp.status != 200 or not isinstance(data, dict) or "access_token" not in data:
                    detail = (
                        (data.get("error_description") or data.get("error"))
                        if isinstance(data, dict) and data
                        else None
                    ) or f"HTTP {resp.status} {text[:120]}"
                    decky.logger.error(f"Token request failed: HTTP {resp.status} {text[:300]}")
                    raise AuthError(f"Discord sign-in failed: {detail}")
                return data
        except (aiohttp.ClientError, asyncio.TimeoutError, ssl.SSLError, OSError) as exc:
            decky.logger.error(f"Token request could not reach Discord: {exc!r}")
            raise AuthError(f"Could not reach discord.com to finish sign-in: {exc}")

    def _store_tokens(self, data: Dict[str, Any]) -> None:
        self.settings["access_token"] = data["access_token"]
        if data.get("refresh_token"):
            self.settings["refresh_token"] = data["refresh_token"]
        self.settings["token_expires_at"] = int(time.time()) + int(data.get("expires_in", 604800))
        self._save_settings()

    async def _authenticate(self, ipc: DiscordIPC) -> None:
        # 1. Saved access token
        if self.settings.get("access_token") and self.settings.get("token_expires_at", 0) > time.time() + 60:
            try:
                await self._send_authenticate(ipc)
                return
            except RpcError as exc:
                decky.logger.info(f"Saved access token rejected: {exc}")
        # 2. Refresh token
        if self.settings.get("refresh_token"):
            try:
                self._store_tokens(
                    await self._token_request(
                        {"grant_type": "refresh_token", "refresh_token": self.settings["refresh_token"]}
                    )
                )
                await self._send_authenticate(ipc)
                return
            except AuthError as exc:
                if "reach discord.com" in str(exc):
                    raise  # network problem: keep the refresh token and show the error
                decky.logger.info(f"Refresh failed, asking for authorization again: {exc}")
                self._clear_tokens()
        # 3. One-time authorization prompt inside the Discord client
        await self._set_state(
            "authorizing",
            "Approve DeckyCord in the Discord window (switch to Discord from the Steam menu).",
        )
        # Ask once: trying again by itself would bring the prompt back every few seconds
        try:
            result = await ipc.command(
                "AUTHORIZE",
                {"client_id": str(self.settings["client_id"]), "scopes": RPC_SCOPES},
                timeout=300,
            )
        except asyncio.TimeoutError:
            raise AuthError("Nobody approved DeckyCord in Discord") from None
        except RpcError as exc:
            raise AuthError(f"Discord didn't authorize DeckyCord ({exc})") from exc
        code = (result or {}).get("code")
        decky.logger.info("Discord authorization approved; exchanging code")
        if not code:
            raise RpcError("Discord did not return an authorization code.")
        form = {"grant_type": "authorization_code", "code": code}
        try:
            tokens = await self._token_request({**form, "redirect_uri": self.settings.get("redirect_uri") or "http://localhost"})
        except AuthError as exc:
            low = str(exc).lower()
            if "redirect" not in low and "invalid_grant" not in low:
                raise
            decky.logger.info("Retrying token exchange without redirect_uri")
            tokens = await self._token_request(form)
        self._store_tokens(tokens)
        await self._send_authenticate(ipc)

    async def _send_authenticate(self, ipc: DiscordIPC) -> None:
        try:
            data = await ipc.command("AUTHENTICATE", {"access_token": self.settings["access_token"]})
        except RpcError as exc:
            decky.logger.error(f"AUTHENTICATE failed: {exc} (code {exc.code})")
            raise
        user = (data or {}).get("user") or {}
        self._user = {
            "id": user.get("id"),
            "username": user.get("username"),
            "global_name": _display_name(user),
            "avatar": user.get("avatar"),
        }

    # -- RPC events ----------------------------------------------------

    def _on_rpc_event(self, evt: str, data: Any) -> None:
        data = data or {}
        if evt == "VOICE_CHANNEL_SELECT":
            self._spawn(self._refresh_voice_channel())
        elif evt == "VOICE_SETTINGS_UPDATE":
            self._voice_settings = normalize_voice_settings(data)
            self._spawn(self._emit_status())
        elif evt == "VOICE_CONNECTION_STATUS":
            self._voice_connection = data.get("state")
            self._note_answer(str(self._voice_connection).replace("_", " ").lower())
            self._spawn(self._emit_status())
        elif evt in ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE"):
            p = normalize_participant(data)
            if p["user_id"]:
                self._participants[p["user_id"]] = p
                self._spawn(self._emit_status())
        elif evt == "VOICE_STATE_DELETE":
            uid = (data.get("user") or {}).get("id")
            self._participants.pop(uid, None)
            self._speaking.discard(uid)
            self._spawn(self._emit_status())
        elif evt in ("SPEAKING_START", "SPEAKING_STOP"):
            uid = data.get("user_id")
            if uid:
                (self._speaking.add if evt == "SPEAKING_START" else self._speaking.discard)(uid)
                self._spawn(self._emit_status())
        elif evt in ("MESSAGE_CREATE", "MESSAGE_UPDATE", "MESSAGE_DELETE"):
            cid = data.get("channel_id")
            msg = data.get("message") or {}
            if cid and msg.get("id"):
                name = {
                    "MESSAGE_CREATE": "deckycord_message",
                    "MESSAGE_UPDATE": "deckycord_message_update",
                    "MESSAGE_DELETE": "deckycord_message_delete",
                }[evt]
                self._spawn(decky.emit(name, normalize_message(cid, msg)))
        elif evt == "NOTIFICATION_CREATE":
            self._spawn(self._notify(data))

    async def _notify(self, data: Dict[str, Any]) -> None:
        cid, title = data.get("channel_id"), data.get("title") or "Discord"
        message = data.get("message") or {}
        self._last_notice = f"{time.strftime('%H:%M')}, message type {message.get('type', 'missing')}"
        decky.logger.info(f"Discord notification at {self._last_notice}")
        if cid:
            self._recent = [{"id": cid, "name": title}, *(r for r in self._recent if r["id"] != cid)][:RECENT_CHANNELS]
            await self._emit_status()
        if cid and message.get("type") == CALL_MESSAGE and self.settings["notify_calls"]:
            author = message.get("author") or {}
            uid, avatar = author.get("id"), author.get("avatar")
            if self._voice_channel and self._voice_channel["id"] == cid:
                return  # already in it
            self._ring({
                "channel_id": cid,
                "name": data.get("title") or _display_name(author, message.get("nick")),
                "avatar": f"https://cdn.discordapp.com/avatars/{uid}/{avatar}.png?size=64" if uid and avatar else None,
            })
            return
        if self.settings["notify_messages"] and await self._wanted(cid):
            await decky.emit("deckycord_notification", {"title": title, "body": data.get("body") or "", "channel_id": cid})

    # Calls. Discord's RPC has no event for a call that rings, but a call posts a message, which notifies. It can join the
    # call, but not decline it: "ignore" only closes the popup.

    def _ring(self, call: Dict[str, Any], delay: float = 0) -> None:
        if self._call_task:
            self._call_task.cancel()
        self._call_task = asyncio.create_task(self._offer_call(call, delay))

    async def _offer_call(self, call: Dict[str, Any], delay: float) -> None:
        await asyncio.sleep(delay)
        paths = find_gamepads()
        watcher = HoldWatcher(paths, lambda answer: self._on_hold(call, answer))
        self._last_buttons = f"{len(watcher)} of {len(paths)} controllers readable, nothing held yet"
        decky.logger.info(f"Call popup: {self._last_buttons}")
        try:
            await self._wait_for_answer(call, len(watcher) > 0)
        finally:
            watcher.close()

    def _on_hold(self, call: Dict[str, Any], answer: bool) -> None:
        self._last_buttons = f"{self._last_buttons.split(',')[0]}, {'answer' if answer else 'ignore'} held"
        if self._call is call:
            self._spawn(self.answer_call("held buttons") if answer else self.ignore_call())

    async def _wait_for_answer(self, call: Dict[str, Any], buttons: bool) -> None:
        call["buttons"] = buttons  # whether we can tell what is held
        self._call = call
        await self._emit_status()
        end, someone = time.monotonic() + self.CALL_SECONDS, False
        while self._call is call and (time.monotonic() < end or call.get("answering")):
            await asyncio.sleep(self.CALL_CHECK)
            if self._call is not call or not call["channel_id"] or call.get("answering"):
                continue
            res = await self._cmd("GET_CHANNEL", {"channel_id": call["channel_id"]}, timeout=5.0)
            people = bool(res["ok"] and (res["data"] or {}).get("voice_states"))
            if res["ok"] and someone and not people:
                break  # the caller gave up. Only believed if Discord had listed them before
            someone = someone or people
        await self._end_call(call)

    async def _end_call(self, call: Optional[Dict[str, Any]]) -> None:
        if call and self._call is call:
            self._call = None
            await self._emit_status()

    async def answer_call(self, how: str = "menu") -> Dict[str, Any]:
        call = self._call
        if not call:
            return {"ok": False, "error": "The call is already over."}
        if call.get("answering"):
            return {"ok": True}
        cid, ours = call["channel_id"], self._discord_proc and self._discord_proc.poll() is None
        self._answer_start = time.monotonic()
        self._answer_log = [f"{time.strftime('%H:%M')} from {how}, Discord started by {'DeckyCord' if ours else 'something else'}"]
        call.update(answering=True, error=None)
        await self._emit_status()
        if cid and not await self._join_call(cid):
            self._note_answer("not in the call")
            call.update(answering=False, error="Discord didn't join the call")
            await self._emit_status()
            return {"ok": False, "error": "Discord didn't join the call. The Calls settings say what happened."}
        self._note_answer("in the call" if cid else "test call")
        await self._end_call(call)
        return {"ok": True}

    async def _join_call(self, channel_id: str) -> bool:
        for navigate in (False, True):
            args = {"channel_id": channel_id, "force": True, "navigate": navigate}
            asked = asyncio.create_task(self._cmd("SELECT_VOICE_CHANNEL", args, timeout=self.ANSWER_SECONDS))
            try:
                while True:
                    done, _ = await asyncio.wait({asked}, timeout=self.JOIN_CHECK)
                    if await self._in_channel(channel_id):
                        return True  # it may be a while until Discord replies, but it is in
                    if done:
                        break
            finally:
                asked.cancel()
            res = asked.result()
            self._note_answer(res.get("error") or "Discord said ok")
            if not res["ok"]:
                return False
            await asyncio.sleep(self.JOIN_CHECK)
            if await self._in_channel(channel_id):
                return True
        return False  # it agreed twice, the second time opening the conversation, and did not join

    async def _in_channel(self, channel_id: str) -> bool:
        await self._refresh_voice_channel()
        return bool(self._voice_channel and self._voice_channel["id"] == channel_id)

    def _note_answer(self, what: str) -> None:
        """What happens from answering until a minute later, for the settings. No names."""
        seconds = time.monotonic() - self._answer_start
        if self._answer_log and seconds < 60 and len(self._answer_log) < 20:
            self._answer_log.append(f"{seconds:.0f}s {what}")
            decky.logger.info(f"Answering a call: {self._answer_log[-1]}")

    async def ignore_call(self) -> Dict[str, Any]:
        await self._end_call(self._call)
        return {"ok": True}

    async def test_call(self) -> Dict[str, Any]:
        """A pretend call after a moment, so there is time to go back to a game."""
        self._init_state()
        self._ring({"channel_id": "", "name": "Test call", "avatar": None}, self.CALL_TEST_DELAY)
        return {"ok": True}

    async def call_report(self) -> Dict[str, Any]:
        """The last notification and the last answer, to tell why a call did not work. No names or messages."""
        self._init_state()
        return {"notice": self._last_notice, "answer": "; ".join(self._answer_log), "buttons": self._last_buttons,
                "start": "; ".join(self._start_log), "testing": self._start_testing}

    async def _wanted(self, channel_id: Optional[str]) -> bool:
        """Whether "only this server" lets a notification through."""
        if not self.settings["notify_current_server_only"] or not channel_id:
            return True
        if channel_id not in self._channel_guilds:
            res = await self._cmd("GET_CHANNEL", {"channel_id": channel_id})
            if not res["ok"]:
                return True  # better one too many than a missed one
            self._channel_guilds[channel_id] = (res["data"] or {}).get("guild_id")
        guild = self._channel_guilds[channel_id]
        return bool(self.settings["notify_always_dms"]) if not guild else guild == self.settings["current_guild"]

    async def _refresh_voice_channel(self) -> None:
        async with self._voice_lock:  # joining a call asks for this twice: we do, and so does Discord's event
            await self._read_voice_channel()

    async def _read_voice_channel(self) -> None:
        ipc = self._ipc
        if not ipc:
            return
        try:
            channel = await ipc.command("GET_SELECTED_VOICE_CHANNEL")
        except Exception as exc:
            decky.logger.warning(f"GET_SELECTED_VOICE_CHANNEL failed: {exc}")
            return
        new_id = (channel or {}).get("id")
        if self._voice_sub and self._voice_sub != new_id:
            for evt in VOICE_EVENTS:
                try:
                    await ipc.unsubscribe(evt, {"channel_id": self._voice_sub})
                except Exception:
                    pass
            self._voice_sub = None
            self._speaking.clear()
        if channel and self._voice_sub != new_id:
            for evt in VOICE_EVENTS:
                try:
                    await ipc.subscribe(evt, {"channel_id": new_id})
                except Exception as exc:
                    decky.logger.warning(f"Could not subscribe to {evt}: {exc}")
            self._voice_sub = new_id
            try:  # again, for whoever came or left before we were subscribed
                latest = await ipc.command("GET_SELECTED_VOICE_CHANNEL")
                channel = latest if latest and latest.get("id") == new_id else channel
            except Exception as exc:
                decky.logger.warning(f"GET_SELECTED_VOICE_CHANNEL failed: {exc}")
        self._participants.clear()
        if not channel:
            self._voice_channel = None
        else:
            self._voice_channel = {
                "id": new_id,
                "name": channel.get("name") or "Voice",
                "guild_id": channel.get("guild_id"),
            }
            if self._call and self._call["channel_id"] == new_id:
                self._call = None  # answered, here or in Discord
            for vs in channel.get("voice_states") or []:
                p = normalize_participant(vs)
                if p["user_id"]:
                    self._participants[p["user_id"]] = p
        await self._emit_status()

    # -- frontend commands ---------------------------------------------

    async def _cmd(
        self, cmd: str, args: Optional[Dict[str, Any]] = None, timeout: float = 20.0
    ) -> Dict[str, Any]:
        self._init_state()
        if not self._ipc or self._state != "connected":
            return {"ok": False, "error": "Not connected to Discord."}
        try:
            return {"ok": True, "data": await self._ipc.command(cmd, args, timeout=timeout)}
        except asyncio.TimeoutError:
            decky.logger.error(f"RPC {cmd} {args} timed out")
            return {"ok": False, "timeout": True, "error": f"Discord did not answer {cmd} in time."}
        except Exception as exc:
            code = getattr(exc, "code", None)
            decky.logger.error(f"RPC {cmd} {args} failed: {exc!r} (code {code})")
            return {"ok": False, "error": f"{cmd}: {exc}" + (f" (code {code})" if code else "")}

    async def get_guilds(self) -> Dict[str, Any]:
        res = await self._cmd("GET_GUILDS")
        if not res["ok"]:
            return res
        guilds = [
            {"id": g.get("id"), "name": g.get("name") or "Server", "icon_url": g.get("icon_url")}
            for g in (res["data"] or {}).get("guilds", [])
        ]
        decky.logger.info(f"GET_GUILDS returned {len(guilds)} servers")
        favs = set(self.settings.get("favorite_guilds") or [])
        guilds.sort(key=lambda g: (g["id"] not in favs, g["name"].lower()))
        return {"ok": True, "guilds": guilds}

    async def get_channels(self, guild_id: str) -> Dict[str, Any]:
        res = await self._cmd("GET_CHANNELS", {"guild_id": str(guild_id)})
        if not res["ok"]:
            return res
        channels = [
            {"id": c.get("id"), "name": c.get("name") or "channel", "type": c.get("type", 0),
             "is_voice": c.get("type", 0) in VOICE_CHANNEL_TYPES}
            for c in (res["data"] or {}).get("channels", [])
            if c.get("type", 0) in SHOWN_CHANNEL_TYPES
        ]
        raw = (res["data"] or {}).get("channels", [])
        decky.logger.info(f"GET_CHANNELS {guild_id}: {len(raw)} channels, {len(channels)} shown")
        return {"ok": True, "channels": channels}

    async def open_channel(self, channel_id: str) -> Dict[str, Any]:
        """Load recent messages and follow new ones (read-only)."""
        channel_id = str(channel_id)
        res = await self._cmd("GET_CHANNEL", {"channel_id": channel_id})
        if not res["ok"]:
            return res
        await self.close_channel()
        for evt in ("MESSAGE_CREATE", "MESSAGE_UPDATE", "MESSAGE_DELETE"):
            try:
                await self._ipc.subscribe(evt, {"channel_id": channel_id})  # type: ignore[union-attr]
            except Exception as exc:
                decky.logger.warning(f"Could not subscribe to {evt}: {exc}")
        self._message_sub = channel_id
        ch = res["data"] or {}
        if not ch.get("messages"):
            # The client only returns messages it has loaded. Switch the
            # (hidden) Discord window to the channel so it fetches them.
            decky.logger.info(f"GET_CHANNEL {channel_id}: no cached messages, selecting channel")
            if (await self._cmd("SELECT_TEXT_CHANNEL", {"channel_id": channel_id}))["ok"]:
                for _ in range(6):
                    await asyncio.sleep(self.MESSAGE_LOAD_DELAY)
                    again = await self._cmd("GET_CHANNEL", {"channel_id": channel_id})
                    if again["ok"] and (again["data"] or {}).get("messages"):
                        ch = again["data"]
                        break
        decky.logger.info(f"GET_CHANNEL {channel_id}: {len(ch.get('messages') or [])} messages")
        messages = [normalize_message(channel_id, m) for m in (ch.get("messages") or [])]
        messages.sort(key=lambda m: m["timestamp"])
        return {"ok": True, "channel": {"id": channel_id, "name": ch.get("name") or "channel"}, "messages": messages[-50:]}

    async def close_channel(self) -> Dict[str, Any]:
        self._init_state()
        cid, self._message_sub = self._message_sub, None
        if cid and self._ipc:
            for evt in ("MESSAGE_CREATE", "MESSAGE_UPDATE", "MESSAGE_DELETE"):
                try:
                    await self._ipc.unsubscribe(evt, {"channel_id": cid})
                except Exception:
                    pass
        return {"ok": True}

    async def show_in_discord(self, channel_id: str) -> Dict[str, Any]:
        """Switch the Discord client to this channel so the user can reply there."""
        return await self._cmd("SELECT_TEXT_CHANNEL", {"channel_id": str(channel_id)})

    async def join_voice(self, channel_id: str) -> Dict[str, Any]:
        res = await self._cmd("SELECT_VOICE_CHANNEL", {"channel_id": str(channel_id), "force": True})
        if res["ok"]:
            await self._refresh_voice_channel()
        return res

    async def leave_voice(self) -> Dict[str, Any]:
        res = await self._cmd("SELECT_VOICE_CHANNEL", {"channel_id": None})
        if res["ok"]:
            await self._refresh_voice_channel()
        return res

    async def set_voice_settings(self, changes: Dict[str, Any]) -> Dict[str, Any]:
        """changes: {mute?, deaf?, input?: {device_id?, volume?}, output?: {...}}"""
        args: Dict[str, Any] = {}
        for key in ("mute", "deaf"):
            if key in changes:
                args[key] = bool(changes[key])
        for key, max_vol in (("input", 100), ("output", 200)):
            sub = changes.get(key) or {}
            io: Dict[str, Any] = {}
            if sub.get("device_id"):
                io["device_id"] = str(sub["device_id"])
            if "volume" in sub:
                io["volume"] = max(0, min(max_vol, float(sub["volume"])))
            if io:
                args[key] = io
        res = await self._cmd("SET_VOICE_SETTINGS", args)
        if res["ok"] and res.get("data"):
            self._voice_settings = normalize_voice_settings(res["data"])
            await self._emit_status()
        return res

    async def set_user_voice(self, user_id: str, changes: Dict[str, Any]) -> Dict[str, Any]:
        """How loud one person is for you. This is Discord's own setting, the same as in its right-click menu."""
        args: Dict[str, Any] = {"user_id": str(user_id)}
        if "volume" in changes:
            args["volume"] = max(0, min(200, int(changes["volume"])))
        if "mute" in changes:
            args["mute"] = bool(changes["mute"])
        res = await self._cmd("SET_USER_VOICE_SETTINGS", args)
        person = self._participants.get(args["user_id"])
        if res["ok"] and person:
            if "volume" in args:
                person["volume"] = args["volume"]
            if "mute" in args:
                person["local_mute"] = args["mute"]
            await self._emit_status()
        return res

    # -- Discord process management ------------------------------------

    def _get_real_uid_and_user(self) -> tuple:
        try:
            import pwd

            for pw in pwd.getpwall():
                if pw.pw_uid >= 1000 and pw.pw_dir.startswith("/home/"):
                    return pw.pw_uid, pw.pw_name, pw.pw_dir
        except Exception:
            pass
        return 1000, "deck", os.path.expanduser("~")

    def _discord_env(self) -> Dict[str, str]:
        env = os.environ.copy()
        for var in ("LD_LIBRARY_PATH", "LD_PRELOAD", "OPENSSL_CONF"):
            env.pop(var, None)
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
        if self.settings["discord_start"] != "normal":
            env.pop("WAYLAND_DISPLAY", None)  # only X11 then
        elif not env.get("WAYLAND_DISPLAY"):
            for wl in ("gamescope-0", "wayland-0"):
                if os.path.exists(os.path.join(runtime_dir, wl)):
                    env["WAYLAND_DISPLAY"] = wl
                    break
        return env

    @staticmethod
    def _flatpak_installed() -> bool:
        if not shutil.which("flatpak"):
            return False
        try:
            return subprocess.run(
                ["flatpak", "info", FLATPAK_ID], capture_output=True, timeout=10
            ).returncode == 0
        except Exception:
            return False

    @staticmethod
    def _native_binary() -> Optional[str]:
        for name in ("discord", "Discord"):
            found = shutil.which(name)
            if found:
                return found
        for path in ("/usr/bin/discord", "/opt/discord/Discord", "/usr/share/discord/Discord"):
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    def _discord_command(self) -> Optional[List[str]]:
        choice = self.settings["discord_app"]
        base: Optional[List[str]] = None
        binary = self._native_binary() if choice != "flatpak" else None
        if binary:
            base = [binary, *START_MODES[self.settings["discord_start"]]]
        elif choice != "native" and self._flatpak_installed():
            base = ["flatpak", "run", FLATPAK_ID, *START_MODES[self.settings["discord_start"]]]
        if base and os.geteuid() == 0 and shutil.which("runuser"):
            _, uname, _ = self._get_real_uid_and_user()
            base = ["runuser", "-u", uname, "--", *base]
        return base

    @staticmethod
    def _discord_process_running() -> bool:
        try:
            return subprocess.run(["pgrep", "-x", "Discord"], capture_output=True, timeout=5).returncode == 0
        except Exception:
            return False

    async def _maybe_launch_discord(self) -> bool:
        if self._user_stopped:
            return False
        if time.monotonic() - self._last_launch < 45:
            return False
        if self._discord_proc and self._discord_proc.poll() is None:
            return False
        if await asyncio.to_thread(self._discord_process_running):
            return False
        res = await self.launch_discord()
        return bool(res.get("ok"))

    async def launch_discord(self) -> Dict[str, Any]:
        self._init_state()
        self._user_stopped = False
        cmd = await asyncio.to_thread(self._discord_command)
        if not cmd:
            return {
                "ok": False,
                "error": "Discord is not installed. Install it in Desktop Mode (Arch/CachyOS: sudo pacman -S discord; SteamOS: Discover store).",
            }
        try:
            self._discord_proc = subprocess.Popen(
                cmd,
                env=self._discord_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self._last_launch = time.monotonic()
            self._wake.set()
            return {"ok": True}
        except Exception as exc:
            decky.logger.error(f"Failed to launch Discord {cmd}: {exc}")
            return {"ok": False, "error": str(exc)}

    async def skip_discord_host_update(self) -> Dict[str, Any]:
        """Set SKIP_HOST_UPDATE in the native Discord config.

        Arch-based distros package Discord separately; when Discord ships an
        update before the package does, the client shows a blocking
        "update available" window instead of starting. That window is
        invisible in Game Mode. SKIP_HOST_UPDATE is Discord's own setting
        that lets the packaged version start anyway.
        """
        self._init_state()
        uid, uname, uhome = self._get_real_uid_and_user()
        home = uhome if os.geteuid() == 0 else os.path.expanduser("~")
        path = os.path.join(home, ".config", "discord", "settings.json")
        try:
            data: Dict[str, Any] = {}
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f) or {}
            if data.get("SKIP_HOST_UPDATE") is True:
                return {"ok": True, "changed": False, "path": path}
            data["SKIP_HOST_UPDATE"] = True
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            if os.geteuid() == 0:
                os.chown(path, uid, -1)
            return {"ok": True, "changed": True, "path": path}
        except Exception as exc:
            return {"ok": False, "error": f"Could not update {path}: {exc}"}

    # Finding a way to start Discord in which it reacts to commands that switch channels

    async def test_start(self) -> Dict[str, Any]:
        self._init_state()
        if self._start_testing:
            return {"ok": True}
        if self._state != "connected":
            return {"ok": False, "error": "Not connected to Discord."}
        if self._voice_channel or self._call:
            return {"ok": False, "error": "Leave the call first. This restarts Discord."}
        self._start_testing = True
        self._spawn(self._test_start())
        return {"ok": True}

    async def _test_start(self) -> None:
        before = self.settings["discord_start"]
        found = ""
        try:
            game_mode = await asyncio.to_thread(self._in_game_mode)
            self._start_log = [f"{time.strftime('%H:%M')} in {'Game' if game_mode else 'Desktop'} Mode"]
            channel = await self._probe_channel()
            # First as it runs now: that is the Discord that did not react
            works, what = await self._probe(channel)
            self._start_log.append(f"now ({before}): {what}")
            if works:
                self._start_log.append("nothing to fix")
                found = before
                return
            for mode in START_MODES:
                self.settings["discord_start"] = mode
                started = await self._restart_discord()
                works, what = await self._probe(channel) if started else (False, "Discord didn't come back")
                self._start_log.append(f"{mode}: {what}")
                decky.logger.info(f"Start test: {self._start_log[-1]}")
                if works:
                    found = mode
                    self._start_log.append(f"keeping {mode}")
                    return
            self._start_log.append("none worked")
        except Exception as exc:
            decky.logger.error(f"Start test failed: {exc!r}")
            self._start_log.append(f"stopped: {exc}")
        finally:
            self.settings["discord_start"] = found or before
            self._save_settings()
            if not found:
                await self._restart_discord()
            self._start_testing = False

    @staticmethod
    def _in_game_mode() -> bool:
        try:
            return subprocess.run(["pgrep", "gamescope"], capture_output=True, timeout=5).returncode == 0
        except Exception:
            return False

    async def _probe_channel(self) -> Optional[str]:
        """A conversation to open in Discord: the last one that notified, else any text channel."""
        if self._recent:
            return self._recent[0]["id"]
        for guild in (await self.get_guilds()).get("guilds", [])[:3]:
            for channel in (await self.get_channels(guild["id"])).get("channels", []):
                if not channel["is_voice"]:
                    return channel["id"]
        return None

    async def _probe(self, channel: Optional[str]) -> tuple:
        """Whether Discord reacts, without joining anything: it opens a conversation and leaves a call it isn't in."""
        said = []
        for name, cmd, target in (("open", "SELECT_TEXT_CHANNEL", channel), ("leave", "SELECT_VOICE_CHANNEL", None)):
            if name == "open" and not channel:
                continue
            for _ in range(4):  # just after it started Discord may not know its channels yet
                began = time.monotonic()
                res = await self._cmd(cmd, {"channel_id": target}, timeout=self.PROBE_SECONDS)
                if res["ok"] or res.get("timeout"):
                    break
                await asyncio.sleep(self.PROBE_PAUSE)
            said.append(f"{name} " + (f"{time.monotonic() - began:.1f}s" if res["ok"] else "no reply" if res.get("timeout") else res["error"]))
            if not res["ok"]:
                return False, ", ".join(said)
        return True, ", ".join(said)

    async def _restart_discord(self) -> bool:
        await self.stop_discord()
        for _ in range(20):
            if not await asyncio.to_thread(self._discord_process_running) and self._state != "connected":
                break
            await asyncio.sleep(0.5)
        if not (await self.launch_discord())["ok"]:
            return False
        end = time.monotonic() + self.START_SECONDS
        while time.monotonic() < end:
            if self._state == "connected":
                await asyncio.sleep(self.PROBE_PAUSE)
                return self._state == "connected"
            await asyncio.sleep(0.5)
        return False

    async def stop_discord(self) -> Dict[str, Any]:
        self._init_state()

        def _stop() -> None:
            if shutil.which("flatpak"):
                subprocess.run(["flatpak", "kill", FLATPAK_ID], capture_output=True, timeout=10)
            subprocess.run(["pkill", "-x", "Discord"], capture_output=True, timeout=10)

        self._user_stopped = True
        await asyncio.to_thread(_stop)
        self._discord_proc = None
        return {"ok": True}
