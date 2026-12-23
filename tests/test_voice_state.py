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


if __name__ == "__main__":
    unittest.main()
