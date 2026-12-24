"""How DeckyCord follows the user's voice state, which Discord pushes to every device they're signed in on."""

import logging
import sys
import types
import unittest
from pathlib import Path


async def emit(*_args):
    pass


sys.modules["decky"] = types.SimpleNamespace(logger=logging.getLogger("decky"), emit=emit, DECKY_PLUGIN_SETTINGS_DIR="/nonexistent")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402


class Socket:
    closed = False


class VoiceStateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.p = p = main.Plugin()
        p._ensure_init = lambda: None
        p.settings = {}
        p._connected, p._ws = True, Socket()
        p._current_user, p._session_id = {"id": "me"}, "deck"
        p._channels_by_guild = {"g": [{"id": "c", "name": "General", "type": 2}]}
        p._voice_states, p._voice_server = {}, {}
        p._active_voice = dict(main.Plugin._active_voice)
        self.sent, self.engine = [], []

        async def send(msg):
            self.sent.append(msg["d"])

        async def nothing(*_args):
            self.engine.append("connect")

        p._send_ws = send
        p._maybe_connect_voice_sidecar = nothing
        p._send_voice_sidecar_cmd = lambda cmd: self.engine.append(cmd["cmd"])
        p._set_system_mic_mute = lambda _mute: None
        p._is_companion_running = lambda: False

    async def state(self, session, channel="c", **changes):
        await self.p._handle_dispatch("VOICE_STATE_UPDATE", {
            "guild_id": "g", "user_id": "me", "channel_id": channel, "session_id": session, **changes})

    async def test_call_on_a_pc_shows_here_without_taking_it_over(self):
        await self.state("pc", self_mute=True)
        voice = self.p._active_voice
        self.assertEqual((voice["channel_name"], voice["self_mute"], voice["elsewhere"]), ("General", True, True))
        self.assertNotIn("connect", self.engine)
        res = await self.p.set_voice_state(False, False)
        self.assertFalse(res["ok"])
        self.assertEqual(self.sent, [])  # sending it would move the call to this device
        self.assertTrue(voice["self_mute"])
        await self.state("pc", self_deaf=True)
        self.assertTrue(voice["self_deaf"])
        await self.state("pc", None)
        self.assertIsNone(voice["channel_id"])

    async def test_moving_the_call_here(self):
        await self.state("pc")
        await self.p.join_voice_channel("g", "c")
        await self.state("pc", None)  # the PC dropping out must not end our call
        self.assertEqual(self.p._active_voice["channel_id"], "c")
        await self.state("deck")
        self.assertFalse(self.p._active_voice["elsewhere"])
        self.assertEqual(self.engine[-1], "connect")
        self.assertTrue((await self.p.set_voice_state(True, False))["ok"])
        self.assertTrue(self.sent[-1]["self_mute"])

    async def test_call_already_going_when_we_connect(self):
        await self.p._find_own_voice("g", [{"user_id": "x", "channel_id": "c"},
                                           {"user_id": "me", "channel_id": "c", "session_id": "pc", "self_mute": True}])
        self.assertTrue(self.p._active_voice["elsewhere"] and self.p._active_voice["self_mute"])

    async def test_overlay_shows_the_call(self):
        shown = []

        async def note(event, payload):
            if event == "discord_overlay":
                shown.append(payload)

        self.addCleanup(setattr, main.decky, "emit", main.decky.emit)
        main.decky.emit = note
        self.p._user_names, self.p._user_avatars, self.p._speaking = {}, {}, None
        await self.p._handle_dispatch("VOICE_STATE_UPDATE", {
            "guild_id": "g", "user_id": "ann", "channel_id": "c", "member": {"nick": "Ann", "user": {"id": "ann", "avatar": "abc"}}})
        self.assertEqual((await self.p.get_overlay())["people"], [])  # we aren't in that call
        await self.state("deck", self_mute=True)
        self.assertEqual([(p["username"], p["self_mute"], p["avatar"]) for p in shown[-1]["people"]],
                         [("Ann", False, "https://cdn.discordapp.com/avatars/ann/abc.png?size=64"), ("me", True, None)])
        count = len(shown)
        await self.p._emit_status()
        self.assertEqual(len(shown), count)  # nothing new to draw
        self.p.settings["overlay_speaking_only"] = True
        self.assertEqual(len((await self.p.get_overlay())["people"]), 2)  # not known who talks
        await self.p._set_speaking(["ann"])
        self.assertEqual(([p["user_id"] for p in shown[-1]["people"]], shown[-1]["speaking"]), (["ann"], ["ann"]))
        self.p.settings.clear()
        for n in range(20):
            await self.p._handle_dispatch("VOICE_STATE_UPDATE", {"guild_id": "g", "user_id": f"u{n:02}", "channel_id": "c"})
        await self.p._set_speaking(["u19"])
        self.assertEqual((shown[-1]["people"][0]["user_id"], len(shown[-1]["people"]), shown[-1]["more"]), ("u19", 8, 14))
        await self.state("deck", None)
        self.assertEqual(shown[-1]["people"], [])


if __name__ == "__main__":
    unittest.main()
