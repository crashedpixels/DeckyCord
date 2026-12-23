"""The local API for DummyDeck, over real HTTP. Needs aiohttp. Run: python3 -m unittest discover -s tests"""

import logging
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def emit(*_args):
    pass


sys.modules["decky"] = types.SimpleNamespace(logger=logging.getLogger("decky"), emit=emit)
import main  # noqa: E402


class DeckApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plugin = p = main.Plugin()
        p.settings_path = str(Path(tmp.name) / "settings.json")
        p.settings = dict(main.Plugin.settings)
        p._active_voice = dict(main.Plugin._active_voice)
        p._guilds = {"1": {"id": "1", "name": "Crash Lab"}}
        p._channels_by_guild = {"1": [{"id": "10", "name": "text", "type": 0}, {"id": "11", "name": "General", "type": 2}]}
        p._connected = True
        p._ws = mock.Mock(closed=False)
        self.sent = []

        async def send(data):
            self.sent.append(data)

        p._send_ws = send
        p._set_system_mic_mute = mock.Mock()
        p.settings["companion_app"] = "none"
        with mock.patch.object(main, "DECK_API_PORT", 0):
            self.settings = (await p.update_settings({"deck_api": True}))["settings"]
        self.port = p._deck_api.addresses[0][1]
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(p._stop_deck_api)
        self.addAsyncCleanup(self.http.close)

    async def call(self, body=None, code=None):
        headers = {"X-DeckyCord-Code": self.settings["deck_api_code"] if code is None else code}
        url = f"http://127.0.0.1:{self.port}/api/" + ("action" if body else "state")
        async with self.http.request("POST" if body else "GET", url, json=body, headers=headers) as r:
            return r.status, await r.json()

    async def test_needs_the_code(self):
        self.assertEqual(len(self.settings["deck_api_code"]), 12)
        for code in ("", "wrong", "ü"):
            self.assertEqual((await self.call(code=code))[0], 401)
            self.assertEqual((await self.call({"type": "mute", "on": True}, code=code))[0], 401)
        self.assertEqual(self.sent, [])

    async def test_voice_controls(self):
        self.assertEqual((await self.call())[1]["channels"], ["Crash Lab / General"])
        self.assertFalse((await self.call({"type": "leave"}))[1]["ok"])
        _, r = await self.call({"type": "join", "channel": "crash lab / general"})
        self.assertEqual((r["message"], r["channel"]), ("Joined Crash Lab / General", "Crash Lab / General"))
        _, r = await self.call({"type": "deafen", "on": True})
        self.assertEqual((r["mute"], r["deaf"]), (True, True))
        _, r = await self.call({"type": "mute", "on": False})
        self.assertEqual((r["mute"], r["deaf"]), (False, False))
        self.assertEqual(self.sent[-1]["d"], {"guild_id": "1", "channel_id": "11", "self_mute": False, "self_deaf": False})
        self.assertIsNone((await self.call({"type": "leave"}))[1]["channel"])
        self.assertFalse((await self.call({"type": "join", "channel": "text"}))[1]["ok"])
        for bad in ({"type": "mute"}, {"type": "nope"}, {"on": True}):
            self.assertFalse((await self.call(bad))[1]["ok"])

    async def test_off_by_default_and_when_switched_off(self):
        self.assertFalse(main.Plugin.settings["deck_api"])
        settings = (await self.plugin.update_settings({"deck_api": False}))["settings"]
        self.assertEqual(settings["deck_api_code"], "")
        with self.assertRaises(aiohttp.ClientConnectionError):
            await self.call()


if __name__ == "__main__":
    unittest.main()
