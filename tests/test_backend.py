"""Backend tests that run main.py against a fake local Discord gateway.

Run: python -m unittest discover -s tests -v   (needs aiohttp)
"""
import asyncio
import json
import os
import stat
import sys
import tempfile
import types
import unittest

from aiohttp import web

# Fake the `decky` module that Decky Loader injects at runtime.
_events = []
_decky = types.ModuleType("decky")


async def _emit(name, *args):
    _events.append((name, args[0] if args else None))


class _Log:
    def __getattr__(self, _name):
        return lambda *a, **k: None


_decky.emit = _emit
_decky.logger = _Log()
_decky.DECKY_PLUGIN_SETTINGS_DIR = tempfile.mkdtemp()
sys.modules["decky"] = _decky
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main  # noqa: E402


def _new_plugin():
    p = main.Plugin()
    # Class-level containers are shared; give each test its own.
    p.settings = dict(main.Plugin.settings, token="test.token.value")
    p._guilds, p._channels_by_guild, p._voice_states = {}, {}, {}
    p._dm_channels, p._user_names = [], {}
    p._companion_cache = (0.0, False)
    return p


class FakeGateway:
    """Minimal gateway: sends HELLO, then runs a per-test behaviour."""

    def __init__(self, behaviour, hb_ms=41250):
        self.behaviour, self.hb_ms = behaviour, hb_ms
        self.connections = 0
        self.received = []

    async def handler(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.connections += 1
        await ws.send_json({"op": 10, "d": {"heartbeat_interval": self.hb_ms}})
        await self.behaviour(self, ws)
        return ws

    async def __aenter__(self):
        app = web.Application()
        app.router.add_get("/", self.handler)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.url = f"ws://127.0.0.1:{port}/?v=10&encoding=json"
        return self

    async def __aexit__(self, *exc):
        await self.runner.cleanup()


async def _recv_identify(gw, ws):
    msg = await ws.receive()
    gw.received.append(json.loads(msg.data))


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _events.clear()
        self.plugin = _new_plugin()
        self.orig_url = main.DISCORD_GATEWAY_URL

    async def asyncTearDown(self):
        main.DISCORD_GATEWAY_URL = self.orig_url
        await self.plugin._stop_gateway()
        if self.plugin._http_session:
            await self.plugin._http_session.close()

    async def test_fatal_close_stops_reconnecting(self):
        async def behaviour(gw, ws):
            await _recv_identify(gw, ws)
            await ws.close(code=4004, message=b"Authentication failed")

        async with FakeGateway(behaviour) as gw:
            main.DISCORD_GATEWAY_URL = gw.url
            await asyncio.wait_for(self.plugin._gateway_loop(), timeout=5)
            self.assertEqual(gw.connections, 1)
            self.assertIn("4004", self.plugin._last_error or "")
            self.assertEqual(gw.received[0]["op"], 2)  # IDENTIFY was sent

    async def test_unacked_heartbeat_triggers_reconnect(self):
        async def behaviour(gw, ws):
            async for _ in ws:  # never ACK heartbeats
                pass

        async with FakeGateway(behaviour, hb_ms=200) as gw:
            main.DISCORD_GATEWAY_URL = gw.url
            self.plugin._start_gateway()
            for _ in range(80):
                if gw.connections >= 2:
                    break
                await asyncio.sleep(0.1)
            self.assertGreaterEqual(gw.connections, 2)

    async def test_acked_heartbeat_keeps_connection(self):
        async def behaviour(gw, ws):
            async for msg in ws:
                if json.loads(msg.data).get("op") == 1:
                    await ws.send_json({"op": 11})

        async with FakeGateway(behaviour, hb_ms=200) as gw:
            main.DISCORD_GATEWAY_URL = gw.url
            self.plugin._start_gateway()
            await asyncio.sleep(1.5)
            self.assertEqual(gw.connections, 1)


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _events.clear()
        self.p = _new_plugin()
        self.p._channels_by_guild["g1"] = self.p._normalize_channels(
            [{"id": "c1", "type": 0, "name": "general"}, {"id": "c2", "type": 2, "name": "voice"}], "g1"
        )
        self.p._guilds["g1"] = {"id": "g1", "name": "Guild", "icon": None}

    async def test_message_update_and_delete(self):
        await self.p._handle_dispatch("MESSAGE_UPDATE", {
            "id": "m1", "channel_id": "c1", "content": "edited", "author": {"id": "u", "username": "u"}})
        await self.p._handle_dispatch("MESSAGE_UPDATE", {"id": "m1", "channel_id": "c1", "embeds": []})
        await self.p._handle_dispatch("MESSAGE_DELETE", {"id": "m1", "channel_id": "c1"})
        names = [e[0] for e in _events]
        self.assertEqual(names, ["discord_message_update", "discord_message_delete"])
        self.assertEqual(_events[0][1]["content"], "edited")

    async def test_channel_events_update_cache(self):
        await self.p._handle_dispatch("CHANNEL_CREATE", {"id": "c3", "guild_id": "g1", "type": 0, "name": "new"})
        await self.p._handle_dispatch("CHANNEL_UPDATE", {"id": "c1", "guild_id": "g1", "type": 0, "name": "renamed"})
        await self.p._handle_dispatch("CHANNEL_DELETE", {"id": "c2", "guild_id": "g1", "type": 2})
        chans = {c["id"]: c["name"] for c in self.p._channels_by_guild["g1"]}
        self.assertEqual(chans, {"c1": "renamed", "c3": "new"})

    async def test_guild_delete_ignores_outages(self):
        await self.p._handle_dispatch("GUILD_DELETE", {"id": "g1", "unavailable": True})
        self.assertIn("g1", self.p._guilds)
        await self.p._handle_dispatch("GUILD_DELETE", {"id": "g1"})
        self.assertNotIn("g1", self.p._guilds)


class SettingsTests(unittest.TestCase):
    def test_settings_file_is_private(self):
        p = _new_plugin()
        p.settings_path = os.path.join(tempfile.mkdtemp(), "settings.json")
        p._save_settings()
        mode = stat.S_IMODE(os.stat(p.settings_path).st_mode)
        self.assertEqual(mode, 0o600)
        with open(p.settings_path) as f:
            self.assertEqual(json.load(f)["token"], "test.token.value")


if __name__ == "__main__":
    unittest.main()
