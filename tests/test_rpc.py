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
    "user": {"id": "u2", "username": "friend", "avatar": "abc"},
    "nick": "Friend",
    "volume": 100,
    "mute": False,
}


class FakeDiscord:
    """Implements the parts of Discord's RPC protocol DeckyCord uses."""

    def __init__(self, path):
        self.path = path
        self.commands = []
        self.subs = []
        self.writer = None
        self.voice_channel = None
        self.join = "ok"  # or "ignored", "refused", "only with navigate", "silent"
        self.dm_people = None  # who is in the direct call
        self.authorize_calls = 0
        self.deny = False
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
                if msg["cmd"].startswith("SELECT_") and self.join == "silent":
                    continue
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
            if self.deny:
                return None, (5000, "OAuth2 Error: access_denied")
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
        if cmd == "SET_USER_VOICE_SETTINGS":
            self.user_voice = args
            return args, None
        if cmd == "GET_SELECTED_VOICE_CHANNEL":
            if not self.voice_channel:
                return None, None
            return {"id": self.voice_channel, "name": "Lounge", "guild_id": "g1", "voice_states": [VOICE_STATE]}, None
        if cmd == "SELECT_VOICE_CHANNEL" and self.join == "refused":
            return None, (4005, "Invalid channel")
        if cmd == "SELECT_VOICE_CHANNEL" and (self.join == "ignored" or self.join == "only with navigate" and not args.get("navigate")):
            return {}, None
        if cmd == "SELECT_VOICE_CHANNEL":
            self.voice_channel = args.get("channel_id")
            return {}, None
        if cmd == "GET_GUILDS":
            return {"guilds": [{"id": "g2", "name": "zeta"}, {"id": "g1", "name": "Alpha"}]}, None
        if cmd == "GET_CHANNELS":
            return {"channels": [{"id": "c1", "name": "general", "type": 0},
                                 {"id": "c2", "name": "Lounge", "type": 2},
                                 {"id": "c3", "name": "Stuff", "type": 4}]}, None
        if cmd == "GET_CHANNEL" and args["channel_id"] == "dm" and self.dm_people is not None:
            return {"id": "dm", "name": "", "type": 1, "voice_states": self.dm_people}, None
        if cmd == "GET_CHANNEL" and self.needs_select and self.selected_text != args["channel_id"]:
            return {"id": args["channel_id"], "name": "general", "messages": []}, None
        if cmd == "GET_CHANNEL":
            return {"id": args["channel_id"], "name": "general", "guild_id": {"c1": "g1", "dm": None}.get(args["channel_id"], "g2"), "messages": [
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
        self.assertEqual([e[0] for e in _events], ["deckycord_message", "deckycord_message_delete"])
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

    async def test_volume_of_one_person(self):
        await self._connect()
        await self.p.join_voice("c2")
        person = lambda: self.p._status_payload()["voice_channel"]["participants"][0]  # noqa: E731
        self.assertEqual((person()["volume"], person()["local_mute"]), (100, False))
        self.assertTrue((await self.p.set_user_voice("u2", {"volume": 900}))["ok"])
        self.assertEqual(self.discord.user_voice, {"user_id": "u2", "volume": 200})
        await self.p.set_user_voice("u2", {"mute": True})
        self.assertEqual(self.discord.user_voice, {"user_id": "u2", "mute": True})
        self.assertEqual((person()["volume"], person()["local_mute"]), (200, True))
        self.discord.dispatch("VOICE_STATE_UPDATE", {**VOICE_STATE, "volume": 40})  # changed in Discord itself
        await asyncio.sleep(0.1)
        self.assertEqual((person()["volume"], person()["local_mute"]), (40, False))

    async def test_mute_and_notifications(self):
        await self._connect()
        r = await self.p.set_voice_settings({"mute": True})
        self.assertTrue(r["ok"])
        self.assertTrue(self.p._voice_settings["mute"])
        _events.clear()
        self.discord.dispatch("NOTIFICATION_CREATE", {"title": "friend", "body": "yo", "channel_id": "c1"})
        await asyncio.sleep(0.1)
        self.assertIn(("deckycord_notification", {"title": "friend", "body": "yo", "channel_id": "c1"}), _events)

    async def _called(self, **message):
        self.p.CALL_CHECK = 0.05
        _events.clear()
        self.discord.dispatch("NOTIFICATION_CREATE", {"title": "Friend", "body": "Friend started a call.", "channel_id": "dm", "message": {
            "type": 3, "author": {"id": "u2", "username": "friend", "avatar": "abc"}, **message}})
        await asyncio.sleep(0.1)
        return self.p._call

    def _overlay_call(self):
        return [e[1] for e in _events if e[0] == "deckycord_overlay"][-1]["call"]

    async def test_answering_a_call(self):
        await self._connect()
        call = await self._called()
        self.assertEqual((call["channel_id"], call["name"]), ("dm", "Friend"))
        self.assertIn("/u2/abc.png", call["avatar"])
        self.assertEqual(self._overlay_call(), call)
        self.assertFalse(any(e[0] == "deckycord_notification" for e in _events))  # the popup says it
        self.assertTrue((await self.p.answer_call())["ok"])
        self.assertEqual(self.discord.voice_channel, "dm")
        self.assertIsNone(self._overlay_call())
        self.assertFalse((await self.p.answer_call())["ok"])
        self.assertIsNone(await self._called())  # already in it

    async def test_answering_opens_the_conversation_if_needed(self):
        await self._connect()
        self.p.JOIN_CHECK = 0.02
        self.discord.join = "only with navigate"
        await self._called()
        self.assertTrue((await self.p.answer_call())["ok"])
        self.assertEqual(self.discord.voice_channel, "dm")
        self.assertIn("Discord said ok; 0s in the call", (await self.p.call_report())["answer"])

    async def test_a_failed_answer_says_so_and_can_be_repeated(self):
        await self._connect()
        self.p.JOIN_CHECK = 0.02
        for how in ("ignored", "refused"):
            self.discord.join = how
            await self._called()
            self.assertFalse((await self.p.answer_call())["ok"])
            shown = [e[1]["call"] for e in _events if e[0] == "deckycord_overlay" and e[1]["call"]]
            self.assertTrue(any(c.get("answering") for c in shown))
            self.assertIn("didn't join", self._overlay_call()["error"])
        self.assertIn("Invalid channel (code 4005)", (await self.p.call_report())["answer"])
        self.discord.join = "ok"
        self.assertTrue((await self.p.answer_call())["ok"])
        self.assertIsNone(self._overlay_call())

    async def test_a_slow_join_is_asked_for_once(self):
        await self._connect()
        self.p.JOIN_CHECK = 0.05
        self.discord.join = "silent"
        await self._called()
        answering = asyncio.create_task(self.p.answer_call("held buttons"))
        await asyncio.sleep(0.2)
        self.discord.dispatch("VOICE_CONNECTION_STATUS", {"state": "ICE_CHECKING", "hostname": "secret.example"})
        await asyncio.sleep(0.1)
        self.assertFalse(answering.done())
        self.discord.voice_channel = "dm"  # in it, though the command never gets its reply
        self.assertTrue((await answering)["ok"])
        self.assertEqual(self.discord.commands.count("SELECT_VOICE_CHANNEL"), 1)
        report = (await self.p.call_report())["answer"]
        self.assertRegex(report, r"from held buttons, .*; 0s ice checking; 0s in the call$")
        self.assertNotIn("secret", report)

    async def test_a_join_that_never_happens(self):
        await self._connect()
        self.p.JOIN_CHECK, self.p.ANSWER_SECONDS = 0.05, 0.2
        self.discord.join = "silent"
        await self._called()
        self.assertFalse((await self.p.answer_call())["ok"])
        self.assertEqual(self.discord.commands.count("SELECT_VOICE_CHANNEL"), 1)
        self.discord.writer.close()
        await asyncio.sleep(0.2)
        self.assertRegex((await self.p.call_report())["answer"], "in time.; 0s not in the call; .s lost the connection to Discord")

    async def _start_test(self, works_with):
        await self._connect()
        self.p.PROBE_SECONDS, self.p.PROBE_PAUSE, self.p.START_SECONDS = 0.1, 0.01, 5
        self.discord.join = "silent"
        self.p._discord_process_running = lambda: False
        self.p._in_game_mode = lambda: True
        started = []

        async def stop():
            self.p._user_stopped = True
            self.discord.writer.close()
            return {"ok": True}

        async def launch():
            mode = self.p.settings["discord_start"]
            started.append(mode)
            self.discord.join = "ok" if mode == works_with else "silent"
            self.p._wake.set()
            return {"ok": True}
        self.p.stop_discord, self.p.launch_discord = stop, launch
        self.assertTrue((await self.p.test_start())["ok"])
        for _ in range(600):
            if not self.p._start_testing:
                break
            await asyncio.sleep(0.05)
        self.assertFalse(self.p._start_testing)
        return started, (await self.p.call_report())["start"]

    async def test_finding_a_start_that_works(self):
        started, report = await self._start_test("x11")
        self.assertEqual(started, ["normal", "x11"])
        self.assertRegex(report, r"in Game Mode; now \(normal\): open no reply; normal: open no reply; x11: open 0.0s, leave 0.0s; keeping x11$")
        with open(self.p.settings_path) as f:
            self.assertEqual(json.load(f)["discord_start"], "x11")

    async def test_nothing_to_fix_does_not_restart(self):
        await self._connect()
        self.p.launch_discord = self.p.stop_discord = None
        await self.p._test_start()
        self.assertIn("nothing to fix", (await self.p.call_report())["start"])
        self.discord.voice_channel = "c2"
        await self.p._refresh_voice_channel()
        self.assertFalse((await self.p.test_start())["ok"])  # not during a call

    async def test_ignoring_a_call_does_not_join(self):
        await self._connect()
        await self._called()
        await self.p.ignore_call()
        self.assertIsNone(self._overlay_call())
        self.assertNotIn("SELECT_VOICE_CHANNEL", self.discord.commands)

    async def test_a_call_ends_by_itself(self):
        await self._connect()
        self.discord.dm_people = [VOICE_STATE]
        self.assertTrue(await self._called())
        self.discord.dm_people = []  # the caller hung up
        await asyncio.sleep(0.2)
        self.assertIsNone(self.p._call)
        self.assertTrue(await self._called())  # Discord never lists anyone: not taken for hanging up
        await asyncio.sleep(0.2)
        self.assertTrue(self.p._call)
        self.p.CALL_SECONDS = 0.1
        await self._called()
        await asyncio.sleep(0.2)
        self.assertIsNone(self.p._call)

    async def test_call_answered_in_discord(self):
        await self._connect()
        self.assertTrue(await self._called())
        self.discord.voice_channel = "dm"
        self.discord.dispatch("VOICE_CHANNEL_SELECT", {"channel_id": "dm"})
        await asyncio.sleep(0.2)
        self.assertIsNone(self.p._call)

    async def test_calls_off_and_ordinary_messages(self):
        await self._connect()
        self.assertIsNone(await self._called(type=0))
        self.assertTrue(await self._called())
        await self.p.update_settings({"notify_calls": False})
        self.assertIsNone(self.p._call)
        self.assertIsNone(await self._called())
        self.assertTrue(any(e[0] == "deckycord_notification" for e in _events))  # a toast, as before

    async def test_holding_buttons(self):
        await self._connect()
        pipe = os.path.join(self.tmp, "event5")
        os.mkfifo(pipe)
        pad = os.open(pipe, os.O_RDWR)
        self.addCleanup(os.close, pad)
        real = main.find_gamepads, main.HoldWatcher.HOLD_SECONDS
        main.find_gamepads, main.HoldWatcher.HOLD_SECONDS = lambda: [pipe, os.path.join(self.tmp, "gone")], 0.1

        def restore():
            main.find_gamepads, main.HoldWatcher.HOLD_SECONDS = real
        self.addCleanup(restore)

        async def press(*keys, seconds=0.25):
            for value in (1, 0):
                for key in keys:
                    os.write(pad, main.INPUT_EVENT.pack(0, 0, 1, key, value) + main.INPUT_EVENT.pack(0, 0, 0, 0, 0))
                await asyncio.sleep(seconds if value else 0.05)
        call = await self._called()
        self.assertTrue(call["buttons"])
        await press(main.BTN_A)
        await press(main.BTN_SELECT, main.BTN_A, seconds=0.03)  # too short
        await press(main.BTN_SELECT, main.BTN_A, main.BTN_B, seconds=0.25)
        self.assertTrue(self.p._call)
        self.assertNotIn("SELECT_VOICE_CHANNEL", self.discord.commands)
        await self._called()
        await press(main.BTN_SELECT, main.BTN_B)
        self.assertIsNone(self.p._call)
        self.assertNotIn("SELECT_VOICE_CHANNEL", self.discord.commands)
        await self._called()
        await press(main.BTN_SELECT, main.BTN_A)
        self.assertEqual(self.discord.voice_channel, "dm")
        self.assertEqual((await self.p.call_report())["buttons"], "1 of 2 controllers readable, answer held")

    def test_finds_gamepads(self):
        root = tempfile.mkdtemp()
        for name, keys in (("event0", range(1, 120)), ("event3", (0x130, 0x131, 0x133, 0x13A, 0x13B)), ("event4", (0x130, 0x131))):
            os.makedirs(os.path.join(root, name, "device", "capabilities"))
            bits = sum(1 << k for k in keys)
            words = [f"{bits >> (64 * i) & (2 ** 64 - 1):x}" for i in range(12)][::-1]
            with open(os.path.join(root, name, "device", "capabilities", "key"), "w") as f:
                f.write(" ".join(words) + "\n")
        self.assertEqual(main.find_gamepads(root, "/dev/input"), ["/dev/input/event3"])

    async def test_pretend_call(self):
        await self._connect()
        self.p.CALL_TEST_DELAY = 0
        await self.p.test_call()
        await asyncio.sleep(0.05)
        self.assertEqual(self.p._call["name"], "Test call")
        self.assertTrue((await self.p.answer_call())["ok"])
        self.assertNotIn("SELECT_VOICE_CHANNEL", self.discord.commands)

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

    async def test_cancelling_the_prompt_does_not_bring_it_back(self):
        self.discord.deny = True
        self.p._conn_task = asyncio.create_task(self.p._connection_loop())
        await self._wait_state("error")
        self.assertIn("access_denied", self.p._message)
        await self.p.update_settings({"notify_messages": False, "overlay_size": 120})
        await asyncio.sleep(0.4)
        self.assertEqual(self.discord.authorize_calls, 1)
        self.discord.deny = False
        await self.p.reconnect()
        await self._wait_state("connected")

    async def test_leftover_socket_of_a_crashed_discord_is_skipped(self):
        import socket

        await self.discord.stop()
        if os.path.exists(self.discord.path):
            os.unlink(self.discord.path)
        dead = socket.socket(socket.AF_UNIX)
        dead.bind(self.discord.path)  # exists, but nobody listens
        dead.close()
        self.p._conn_task = asyncio.create_task(self.p._connection_loop())
        await self._wait_state("no_discord")  # so it can start Discord again
        self.discord.path = os.path.join(self.tmp, "discord-ipc-1")
        await self.discord.start()
        self.p._wake.set()
        await self._wait_state("connected")

    async def test_joining_subscribes_once(self):
        await self._connect()
        await asyncio.gather(self.p.join_voice("c2"), self.p._refresh_voice_channel(), self.p._refresh_voice_channel())
        self.assertEqual(self.discord.subs.count(("SUBSCRIBE", "SPEAKING_START", "c2")), 1)
        self.assertEqual(len(self.p._participants), 1)

    async def test_overlay(self):
        await self._connect()
        self.assertEqual((await self.p.get_overlay())["people"], [])
        await self.p.join_voice("c2")
        shown = [e[1] for e in _events if e[0] == "deckycord_overlay"][-1]
        self.assertEqual(shown["people"][0]["avatar"], "https://cdn.discordapp.com/avatars/u2/abc.png?size=64")
        await self.p.update_settings({"overlay_speaking_only": True})
        self.assertEqual((await self.p.get_overlay())["people"], [])
        self.discord.dispatch("SPEAKING_START", {"user_id": "u2"})
        await asyncio.sleep(0.1)
        shown = [e[1] for e in _events if e[0] == "deckycord_overlay"][-1]
        self.assertEqual((shown["people"][0]["username"], shown["speaking"]), ("Friend", ["u2"]))
        await self.p.update_settings({"overlay_enabled": False})
        self.assertEqual((await self.p.get_overlay())["people"], [])
        await self.p.update_settings({"overlay_enabled": True})
        await self.p.leave_voice()
        self.assertEqual([e[1] for e in _events if e[0] == "deckycord_overlay"][-1]["people"], [])

    async def _notified(self, channel):
        _events.clear()
        self.discord.dispatch("NOTIFICATION_CREATE", {"title": f"from {channel}", "body": "yo", "channel_id": channel})
        await asyncio.sleep(0.1)
        return any(e[0] == "deckycord_notification" for e in _events)

    async def test_notifications_for_one_server(self):
        await self._connect()
        await self.p.update_settings({"notify_current_server_only": True, "current_guild": "g1"})
        self.assertTrue(await self._notified("c1"))
        self.assertFalse(await self._notified("other"))
        self.assertFalse(await self._notified("dm"))
        await self.p.update_settings({"notify_always_dms": True})
        self.assertTrue(await self._notified("dm"))
        await self.p.update_settings({"notify_messages": False})
        self.assertFalse(await self._notified("c1"))
        self.assertEqual([r["id"] for r in self.p._status_payload()["recent"]], ["c1", "dm", "other"])


class SettingsTests(unittest.IsolatedAsyncioTestCase):
    def plugin(self, name="DeckyCord", **saved):
        home = getattr(self, "home", None) or tempfile.mkdtemp()
        self.home = home
        path = os.path.join(home, name, "settings.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(saved, f)
        p = main.Plugin()
        p._init_state()
        p.settings_path = path
        return p

    async def test_old_account_token_is_removed(self):
        p = self.plugin(token="account-token", auth_mode="user", favorite_guilds=["g1"], overlay_size=150)
        p._load_settings()
        with open(p.settings_path) as f:
            text = f.read()
        self.assertNotIn("account-token", text)
        self.assertEqual((p.settings["favorite_guilds"], p.settings["overlay_size"]), (["g1"], 150))
        self.assertFalse(p._is_configured())

    async def test_setup_comes_over_from_the_test_build(self):
        self.plugin("DummyCord", client_id="42", client_secret="shh", refresh_token="theirs")
        p = self.plugin()
        p._load_settings()
        self.assertTrue(p._is_configured())
        self.assertEqual(p.settings["refresh_token"], "")  # each needs its own: using one up breaks the other

    async def test_the_menu_never_gets_the_secrets(self):
        p = self.plugin(client_id="42", client_secret="shh", access_token="aa", refresh_token="rr")
        p._load_settings()
        self.assertFalse({"client_secret", "access_token", "refresh_token"} & (await p.get_settings()).keys())
        await p.update_settings({"client_secret": "changed"})
        self.assertEqual(p.settings["client_secret"], "shh")


    async def test_settings_go_to_a_file_and_back_without_the_sign_in(self):
        p = self.plugin(client_id="42", client_secret="shh", access_token="aa", refresh_token="rr",
                        overlay_size=150, favorite_guilds=["g1"])
        p._load_settings()
        _decky.DECKY_USER_HOME = self.home
        self.addCleanup(delattr, _decky, "DECKY_USER_HOME")
        path = (await p.export_settings())["path"]
        with open(path) as f:
            text = f.read()
        for secret in ("shh", "aa\"", "rr\"", "42"):
            self.assertNotIn(secret, text)
        await p.update_settings({"overlay_size": 100, "favorite_guilds": []})
        self.assertTrue((await p.import_settings(path))["ok"])
        self.assertEqual((p.settings["overlay_size"], p.settings["favorite_guilds"]), (150, ["g1"]))
        self.assertEqual(p.settings["client_secret"], "shh")

    async def test_odd_settings_files(self):
        p = self.plugin()
        path = os.path.join(self.home, "in.json")
        for text in ("{broken", "[]", '{"app": "DummyMixer", "settings": {}}', '{"app": "DeckyCord"}'):
            with open(path, "w") as f:
                f.write(text)
            self.assertFalse((await p.import_settings(path))["ok"], text)
        self.assertFalse((await p.import_settings(path + ".missing"))["ok"])
        with open(path, "w") as f:
            json.dump({"app": "DeckyCord", "settings": {"overlay_size": 9999, "overlay_position": "middle", "overlay_names": "yes",
                                                        "favorite_guilds": [1], "client_secret": "x", "overlay_opacity": 50}}, f)
        self.assertTrue((await p.import_settings(path))["ok"])
        self.assertEqual({k: v for k, v in p.settings.items() if v != main.DEFAULT_SETTINGS[k]}, {"overlay_opacity": 50})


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

    async def test_finds_whichever_discord_is_there(self):
        p = main.Plugin()
        p._init_state()
        for native, flatpak, choice, expected in (
            ("/usr/bin/discord", True, "auto", "/usr/bin/discord"),
            (None, True, "auto", "flatpak"),
            ("/usr/bin/discord", True, "flatpak", "flatpak"),
            (None, True, "native", None),
            (None, False, "auto", None),
        ):
            p._native_binary, p._flatpak_installed = lambda n=native: n, lambda f=flatpak: f
            p.settings["discord_app"] = choice
            command = p._discord_command()
            p.settings["discord_start"] = "x11"
            self.assertNotIn("WAYLAND_DISPLAY", p._discord_env())
            self.assertEqual("--ozone-platform=x11" in (p._discord_command() or []), expected is not None)
            p.settings["discord_start"] = "normal"
            self.assertEqual(expected in command if expected else command is None, True, (choice, command))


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
            self.assertEqual(main.find_ipc_sockets(os.getuid()), [path])
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
