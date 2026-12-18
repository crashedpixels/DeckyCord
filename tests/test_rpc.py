"""Tests for the RPC controller against a fake Discord client socket.

Run: python -m unittest discover -s tests -v   (needs aiohttp)
"""
import asyncio
import json
import os
import stat
import struct
import sys
import tempfile
import types
import unittest

from aiohttp import web

_events = []
_decky = types.ModuleType("decky")


async def _emit(name, *args):
    _events.append((name, args[0] if args else None))


class _Log:
    def __getattr__(self, _n):
        return lambda *a, **k: None


_decky.emit = _emit
_decky.logger = _Log()
_decky.DECKY_PLUGIN_SETTINGS_DIR = tempfile.mkdtemp()
sys.modules["decky"] = _decky
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main  # noqa: E402

VOICE_STATE = {
    "voice_state": {"self_mute": True, "self_deaf": False, "mute": False, "deaf": False},
    "user": {"id": "u2", "username": "friend"},
    "nick": "Friend",
    "volume": 100,
    "mute": False,
}


class FakeDiscord:
    """Implements the parts of Discord's RPC protocol DummyCord uses."""

    def __init__(self, path):
        self.path = path
        self.commands = []
        self.subs = []
        self.writer = None
        self.voice_channel = None
        self.authorize_calls = 0
        self.needs_select = False  # simulate: messages only after the client views the channel
        self.selected_text = None
        self.valid_tokens = set()
        self.voice = {"mute": False, "deaf": False,
                      "input": {"device_id": "mic1", "volume": 80, "available_devices": [{"id": "mic1", "name": "Mic"}]},
                      "output": {"device_id": "spk1", "volume": 100, "available_devices": [{"id": "spk1", "name": "Speakers"}]}}

    async def start(self):
        self.server = await asyncio.start_unix_server(self.handle, self.path)

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    def send(self, op, payload):
        raw = json.dumps(payload).encode()
        self.writer.write(struct.pack("<II", op, len(raw)) + raw)

    def dispatch(self, evt, data):
        self.send(1, {"cmd": "DISPATCH", "evt": evt, "data": data})

    async def handle(self, reader, writer):
        self.writer = writer
        try:
            while True:
                op, length = struct.unpack("<II", await reader.readexactly(8))
                msg = json.loads(await reader.readexactly(length))
                if op == 0:
                    self.send(1, {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1}})
                    continue
                if op == 2:
                    break
                self.commands.append(msg["cmd"])
                data, err = self.reply(msg)
                out = {"cmd": msg["cmd"], "nonce": msg["nonce"], "data": data}
                if err:
                    out.update(evt="ERROR", data={"code": err[0], "message": err[1]})
                self.send(1, out)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    def reply(self, msg):
        cmd, args = msg["cmd"], msg.get("args") or {}
        if cmd == "AUTHORIZE":
            self.authorize_calls += 1
            return {"code": "the-code"}, None
        if cmd == "AUTHENTICATE":
            if args.get("access_token") in self.valid_tokens:
                return {"user": {"id": "u1", "username": "me", "global_name": "Me"}}, None
            return None, (4009, "Invalid access token")
        if cmd in ("SUBSCRIBE", "UNSUBSCRIBE"):
            self.subs.append((cmd, msg.get("evt"), args.get("channel_id")))
            return {"evt": msg.get("evt")}, None
        if cmd == "GET_VOICE_SETTINGS":
            return self.voice, None
        if cmd == "SET_VOICE_SETTINGS":
            self.voice.update({k: v for k, v in args.items() if k in ("mute", "deaf")})
            return self.voice, None
        if cmd == "GET_SELECTED_VOICE_CHANNEL":
            if not self.voice_channel:
                return None, None
            return {"id": self.voice_channel, "name": "Lounge", "guild_id": "g1", "voice_states": [VOICE_STATE]}, None
        if cmd == "SELECT_VOICE_CHANNEL":
            self.voice_channel = args.get("channel_id")
            return {}, None
        if cmd == "GET_GUILDS":
            return {"guilds": [{"id": "g2", "name": "zeta"}, {"id": "g1", "name": "Alpha"}]}, None
        if cmd == "GET_CHANNELS":
            return {"channels": [{"id": "c1", "name": "general", "type": 0},
                                 {"id": "c2", "name": "Lounge", "type": 2},
                                 {"id": "c3", "name": "Stuff", "type": 4}]}, None
        if cmd == "GET_CHANNEL" and self.needs_select and self.selected_text != args["channel_id"]:
            return {"id": args["channel_id"], "name": "general", "messages": []}, None
        if cmd == "GET_CHANNEL":
            return {"id": args["channel_id"], "name": "general", "messages": [
                {"id": "m2", "content": "second", "timestamp": "2026-01-01T10:01:00", "author": {"id": "u2", "username": "friend"}},
                {"id": "m1", "content": "first", "timestamp": "2026-01-01T10:00:00", "author": {"id": "u2", "username": "friend"}, "nick": "Fr", "author_color": "#e91e63"},
            ]}, None
        if cmd == "SELECT_TEXT_CHANNEL":
            self.selected_text = args.get("channel_id")
            return {}, None
        return None, (4000, f"unknown command {cmd}")


class ControllerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _events.clear()
        self.tmp = tempfile.mkdtemp()
        os.environ["XDG_RUNTIME_DIR"] = self.tmp
        self.discord = FakeDiscord(os.path.join(self.tmp, "discord-ipc-0"))
        await self.discord.start()

        # Fake OAuth token endpoint
        self.token_requests = []
        self.token_error = None

        async def token(request):
            form = dict(await request.post())
            self.token_requests.append(form)
            if self.token_error:
                return web.json_response(self.token_error, status=400)
            tok = f"access-{len(self.token_requests)}"
            self.discord.valid_tokens.add(tok)
            return web.json_response({"access_token": tok, "refresh_token": "refresh-1", "expires_in": 604800})

        app = web.Application()
        app.router.add_post("/token", token)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        main.DISCORD_TOKEN_URL = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/token"

        self.p = main.Plugin()
        self.p._init_state()
        self.p.settings_path = os.path.join(self.tmp, "settings.json")
        self.p.settings.update(client_id="123456", client_secret="shh", auto_launch=False)

    async def asyncTearDown(self):
        await self.p._unload()
        await self.discord.stop()
        await self.runner.cleanup()

    async def _connect(self):
        self.p._conn_task = asyncio.create_task(self.p._connection_loop())
        for _ in range(100):
            if self.p._state == "connected":
                return
            await asyncio.sleep(0.05)
        self.fail(f"never connected: {self.p._state} {self.p._message}")

    async def test_first_run_authorizes_and_stores_tokens(self):
        await self._connect()
        self.assertEqual(self.discord.authorize_calls, 1)
        self.assertEqual(self.token_requests[0]["grant_type"], "authorization_code")
        self.assertEqual(self.token_requests[0]["code"], "the-code")
        self.assertEqual(self.p._user["global_name"], "Me")
        self.assertEqual(stat.S_IMODE(os.stat(self.p.settings_path).st_mode), 0o600)
        with open(self.p.settings_path) as f:
            self.assertEqual(json.load(f)["refresh_token"], "refresh-1")
        self.assertIn(("SUBSCRIBE", "NOTIFICATION_CREATE", None), self.discord.subs)
        self.assertFalse(self.p._voice_settings["mute"])

    async def _wait_state(self, state):
        for _ in range(100):
            if self.p._state == state:
                return
            await asyncio.sleep(0.05)
        self.fail(f"state is {self.p._state}: {self.p._message}")

    async def test_token_error_is_shown_and_not_retried(self):
        self.token_error = {"error": "invalid_client", "error_description": "Invalid client secret"}
        self.p._conn_task = asyncio.create_task(self.p._connection_loop())
        await self._wait_state("error")
        await asyncio.sleep(0.5)
        self.assertIn("Invalid client secret", self.p._message)
        self.assertEqual(self.discord.authorize_calls, 1)  # no prompt loop

    async def test_redirect_error_retries_without_redirect_uri(self):
        calls = {"n": 0}
        orig = self.p._token_request

        async def flaky(form):
            calls["n"] += 1
            if "redirect_uri" in form:
                raise main.AuthError('Discord sign-in failed: Invalid "redirect_uri" in request.')
            return await orig(form)

        self.p._token_request = flaky
        await self._connect()
        self.assertEqual(calls["n"], 2)
        self.assertNotIn("redirect_uri", self.token_requests[0])

    async def test_unreachable_discord_is_reported(self):
        main.DISCORD_TOKEN_URL = "http://127.0.0.1:9/token"
        self.p._conn_task = asyncio.create_task(self.p._connection_loop())
        await self._wait_state("error")
        self.assertIn("Could not reach discord.com", self.p._message)

    async def test_saved_token_skips_prompt(self):
        self.discord.valid_tokens.add("saved")
        self.p.settings.update(access_token="saved", refresh_token="r", token_expires_at=2**31)
        await self._connect()
        self.assertEqual(self.discord.authorize_calls, 0)
        self.assertEqual(self.token_requests, [])

    async def test_expired_token_uses_refresh(self):
        self.p.settings.update(access_token="old", refresh_token="refresh-0", token_expires_at=0)
        await self._connect()
        self.assertEqual(self.discord.authorize_calls, 0)
        self.assertEqual(self.token_requests[0]["grant_type"], "refresh_token")

    async def test_not_configured_waits_for_setup(self):
        self.p.settings.update(client_id="", client_secret="")
        self.p._conn_task = asyncio.create_task(self.p._connection_loop())
        await asyncio.sleep(0.2)
        self.assertEqual(self.p._state, "setup")
        self.assertEqual(self.discord.commands, [])

    async def test_guilds_channels_and_messages(self):
        await self._connect()
        g = await self.p.get_guilds()
        self.assertEqual([x["name"] for x in g["guilds"]], ["Alpha", "zeta"])
        self.p.settings["favorite_guilds"] = ["g2"]
        g = await self.p.get_guilds()
        self.assertEqual(g["guilds"][0]["id"], "g2")
        c = await self.p.get_channels("g1")
        self.assertEqual([(x["name"], x["is_voice"]) for x in c["channels"]], [("general", False), ("Lounge", True)])
        o = await self.p.open_channel("c1")
        self.assertEqual([m["content"] for m in o["messages"]], ["first", "second"])
        self.assertEqual(o["messages"][0]["author_name"], "Fr")
        self.assertEqual(o["messages"][0]["author_color"], "#e91e63")
        self.assertIsNone(o["messages"][1]["author_color"])
        self.assertIn(("SUBSCRIBE", "MESSAGE_CREATE", "c1"), self.discord.subs)
        _events.clear()
        self.discord.dispatch("MESSAGE_CREATE", {"channel_id": "c1", "message": {"id": "m3", "content": "hi", "author": {"id": "u2", "username": "friend"}}})
        self.discord.dispatch("MESSAGE_DELETE", {"channel_id": "c1", "message": {"id": "m3"}})
        await asyncio.sleep(0.2)
        self.assertEqual([e[0] for e in _events], ["dummycord_message", "dummycord_message_delete"])
        await self.p.close_channel()
        self.assertIn(("UNSUBSCRIBE", "MESSAGE_CREATE", "c1"), self.discord.subs)

    async def test_uncached_channel_is_loaded_via_select(self):
        self.discord.needs_select = True
        self.p.MESSAGE_LOAD_DELAY = 0.01
        await self._connect()
        o = await self.p.open_channel("c1")
        self.assertEqual([m["content"] for m in o["messages"]], ["first", "second"])
        self.assertEqual(self.discord.selected_text, "c1")

    async def test_voice_join_participants_speaking_and_leave(self):
        await self._connect()
        r = await self.p.join_voice("c2")
        self.assertTrue(r["ok"])
        st = self.p._status_payload()["voice_channel"]
        self.assertEqual(st["name"], "Lounge")
        self.assertEqual(st["participants"][0]["username"], "Friend")
        self.assertTrue(st["participants"][0]["self_mute"])
        self.assertIn(("SUBSCRIBE", "SPEAKING_START", "c2"), self.discord.subs)
        self.discord.dispatch("SPEAKING_START", {"user_id": "u2", "channel_id": "c2"})
        await asyncio.sleep(0.1)
        self.assertTrue(self.p._status_payload()["voice_channel"]["participants"][0]["speaking"])
        await self.p.leave_voice()
        self.assertIsNone(self.p._status_payload()["voice_channel"])
        self.assertIn(("UNSUBSCRIBE", "SPEAKING_START", "c2"), self.discord.subs)

    async def test_mute_and_notifications(self):
        await self._connect()
        r = await self.p.set_voice_settings({"mute": True})
        self.assertTrue(r["ok"])
        self.assertTrue(self.p._voice_settings["mute"])
        _events.clear()
        self.discord.dispatch("NOTIFICATION_CREATE", {"title": "friend", "body": "yo", "channel_id": "c1"})
        await asyncio.sleep(0.1)
        self.assertIn(("dummycord_notification", {"title": "friend", "body": "yo", "channel_id": "c1"}), _events)

    async def test_reconnects_when_discord_restarts(self):
        await self._connect()
        self.discord.writer.close()
        await self.discord.stop()
        await asyncio.sleep(0.3)
        self.assertNotEqual(self.p._state, "connected")
        await self.discord.start()
        self.p._wake.set()
        for _ in range(100):
            if self.p._state == "connected":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(self.p._state, "connected")


class ArchFixTests(unittest.IsolatedAsyncioTestCase):
    async def test_skip_host_update_keeps_existing_settings(self):
        home = tempfile.mkdtemp()
        os.environ["HOME"] = home
        cfg = os.path.join(home, ".config", "discord", "settings.json")
        os.makedirs(os.path.dirname(cfg))
        with open(cfg, "w") as f:
            json.dump({"BACKGROUND_COLOR": "#202225"}, f)
        p = main.Plugin()
        p._get_real_uid_and_user = lambda: (os.getuid(), "deck", home)
        r = await p.skip_discord_host_update()
        self.assertTrue(r["ok"] and r["changed"])
        with open(cfg) as f:
            self.assertEqual(json.load(f), {"BACKGROUND_COLOR": "#202225", "SKIP_HOST_UPDATE": True})
        r = await p.skip_discord_host_update()
        self.assertFalse(r["changed"])

    def test_defaults_to_native_discord(self):
        self.assertEqual(main.DEFAULT_SETTINGS["discord_app"], "native")


class SslTests(unittest.TestCase):
    def test_ssl_context_uses_system_store(self):
        import ssl
        ctx = main.build_ssl_context()
        self.assertIsInstance(ctx, ssl.SSLContext)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertGreater(len(ctx.get_ca_certs()) + ctx.cert_store_stats()["x509_ca"], 0)


class SocketDiscoveryTests(unittest.TestCase):
    def test_finds_flatpak_socket(self):
        import socket
        tmp = tempfile.mkdtemp()
        os.environ["XDG_RUNTIME_DIR"] = tmp
        d = os.path.join(tmp, "app", "com.discordapp.Discord")
        os.makedirs(d)
        path = os.path.join(d, "discord-ipc-0")
        s = socket.socket(socket.AF_UNIX)
        s.bind(path)
        try:
            self.assertEqual(main.find_ipc_socket(os.getuid()), path)
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
