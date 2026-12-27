import io
import json
import os
import unittest
from collections import deque
from unittest.mock import Mock, patch

import media_keys as keys
import offline_player as player


class HeadphoneTests(unittest.TestCase):
    def test_transport_and_bookmarks(self):
        audio = Mock(length=65)
        audio.set_state.side_effect = lambda playing: setattr(audio, "playing", playing)
        audio.seconds.return_value = 12.3
        audio.terminal.return_value = None
        media = Mock(active=True)
        media.wait.side_effect = ["pause", "pause", "play", "play", "toggle", "pipe", "pipe"]
        out = io.StringIO()
        with patch.object(player, "Audio", return_value=audio), \
                patch.object(player, "media_controls", return_value=media), \
                patch.object(player, "checkpoint", return_value=True) as save, \
                patch("sys.stdin", io.StringIO("status\nstop\n")), patch("sys.stdout", out):
            player.worker("file", 0, "bookmark")
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r["status"] for r in replies], ["Playing", "Paused"])
        self.assertEqual([(r["mediaCount"], r["lastMedia"]) for r in replies], [(0, ""), (5, "toggle")])
        self.assertTrue(all(r["mediaKeys"] for r in replies))
        self.assertEqual([c.args[0] for c in audio.set_state.call_args_list], [True, False, True, False])
        # Duplicate media commands and stopping an already paused player must not retimestamp it.
        self.assertEqual(save.call_count, 3)
        save.assert_called_with("bookmark", 12.3)
        audio.close.assert_called_once()
        media.close.assert_called_once()

    def test_commands_are_scoped_to_active_player(self):
        endpoint = object.__new__(keys.MediaKeys)
        endpoint.active = True
        endpoint.commands = deque()
        endpoint.reply, endpoint.error = Mock(), Mock()
        def send(method):
            endpoint._call(None, None, keys.PATH, keys.PLAYER, method, None, None, None)
        for method in (b"PlayPause", b"Pause", b"Play", b"Next", b"Previous", b"OpenUri"):
            send(method)
        self.assertEqual(list(endpoint.commands), ["toggle", "pause", "play", "forward", "back"])
        endpoint._lost(None)
        send(b"Play")
        self.assertFalse(endpoint.commands)
        self.assertEqual(endpoint.error.call_count, 2)

    def test_headset_skips_preserve_pause_and_bookmark(self):
        audio = Mock(length=300, seconds=Mock(side_effect=[60, 60, 60.25, 90.25, 90.25,
                                                           90.25, 60.25, 60.25, 60.25]))
        audio.set_state.side_effect = lambda playing: setattr(audio, "playing", playing)
        audio.terminal.return_value = None
        media = Mock(active=True)
        media.wait.side_effect = ["pause", "forward", "pipe", "back", "pipe", "pipe"]
        out = io.StringIO()
        with patch.object(player, "Audio", return_value=audio), \
                patch.object(player, "media_controls", return_value=media), \
                patch.object(player, "checkpoint", return_value=True) as save, \
                patch("sys.stdin", io.StringIO("status\nstatus\nstop\n")), patch("sys.stdout", out):
            player.worker("file", 0, "bookmark")
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([c.args[0] for c in audio.seek.call_args_list], [90.25, 60.25])
        self.assertEqual([(r["status"], r["lastMedia"], r["mediaCount"]) for r in rows[1:]],
                         [("Paused", "forward", 2), ("Paused", "back", 3)])
        save.assert_any_call("bookmark", 90.25)
        save.assert_called_with("bookmark", 60.25)

    def test_signed_seek_commands(self):
        endpoint = object.__new__(keys.MediaKeys)
        endpoint.active = True
        endpoint.commands = deque()
        endpoint.child = Mock(return_value=42)
        endpoint.int64 = Mock(return_value=-2500000)
        endpoint.unref, endpoint.reply = Mock(), Mock()
        endpoint._call(None, None, keys.PATH, keys.PLAYER, b"Seek", 123, None, None)
        self.assertEqual(list(endpoint.commands), [("seek", -2500000)])
        endpoint.unref.assert_called_once_with(42)
        self.assertIn(b'name="Offset" type="x"', keys.XML)
        self.assertEqual(keys.CONTROLS[b"CanSeek"], ("b", "true"))

    def test_repeated_relative_seeks_stop_with_requests(self):
        audio = Mock(length=300, position=80)
        audio.set_state.side_effect = lambda playing: setattr(audio, "playing", playing)
        audio.seconds.side_effect = lambda _: audio.position
        audio.seek.side_effect = lambda target: setattr(audio, "position", target)
        audio.terminal.return_value = None
        media = Mock(active=True)
        media.wait.side_effect = ["pause", ("seek", 2**63-1), ("seek", 1250000), "pipe",
                                  ("seek", -2**63), "", "", "pipe", ("seek", 0), "pipe", "pipe"]
        out = io.StringIO()
        with patch.object(player, "Audio", return_value=audio), \
                patch.object(player, "media_controls", return_value=media), \
                patch.object(player, "checkpoint", return_value=True) as save, \
                patch("sys.stdin", io.StringIO("status\nstatus\nstatus\nstop\n")), patch("sys.stdout", out):
            player.worker("file", 0, "bookmark")
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([c.args[0] for c in audio.seek.call_args_list], [85, 86.25, 81.25])
        self.assertEqual([r["position_ms"] for r in rows], [80000, 86250, 81250, 81250])
        self.assertEqual([r["lastMedia"] for r in rows], ["", "seekForward", "seekBack", "seek"])
        self.assertTrue(all(r["status"]=="Paused" for r in rows[1:]))
        self.assertEqual((rows[-1]["seekForward"], rows[-1]["seekBack"]), (2, 1))
        save.assert_called_with("bookmark", 81.25)

    def test_fallback(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(player.media_controls())
        with patch.dict(os.environ, DBUS_SESSION_BUS_ADDRESS="test"), \
                patch("runpy.run_path", side_effect=OSError):
            self.assertIsNone(player.media_controls())

    def test_publish_changes_only(self):
        endpoint = object.__new__(keys.MediaKeys)
        endpoint.active = True
        endpoint.connection = None
        endpoint.status = "'Playing'"
        endpoint.parse, endpoint.emit = Mock(), Mock()
        for state in (True, False, False, True):
            endpoint.update(state)
        self.assertEqual(endpoint.emit.call_count, 2)
        self.assertIn(b"Paused", endpoint.parse.call_args_list[0].args[1])
        self.assertIn(b"Playing", endpoint.parse.call_args_list[1].args[1])


class DiagnosticTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_media_bus_or_counters(self):
        import main
        with patch.object(main, "optional", side_effect=AssertionError), \
             patch.object(main, "proxy_status", return_value="running"):
            self.assertEqual(await main.media_diagnostics(dict(mediaKeys=True, mediaCount=12)), "")

    async def test_idle_bridge(self):
        import main
        with patch.object(main, "proxy_status", return_value="installed, idle"):
            self.assertEqual(await main.media_diagnostics(dict(mediaKeys=True)), "Bluetooth bridge available")

    async def test_no_unusable_bridge_action(self):
        import main
        for status in ("unknown", "not found"):
            with patch.object(main, "proxy_status", return_value=status):
                self.assertEqual(await main.media_diagnostics(dict(mediaKeys=True)), "")

    async def test_unavailable(self):
        import main
        with patch.object(main, "proxy_status", side_effect=AssertionError):
            self.assertIn("Headphone controls unavailable", await main.media_diagnostics({}))


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_duplicate_or_unregistered_proxy(self):
        import main
        from unittest.mock import AsyncMock
        offline = main.Offline()
        offline.proc = Mock(pid=1, returncode=None)
        offline.request = AsyncMock(return_value={"mediaKeys": True})
        with patch.object(main, "proxy_status", side_effect=["running", "unknown", "not found"]), \
                patch("asyncio.create_subprocess_exec") as spawn:
            for _ in range(3):
                self.assertIn("skipped", await offline.test_bridge())
            offline.request.return_value = {}
            self.assertIn("registration", await offline.test_bridge())
            spawn.assert_not_called()

    async def test_temporary_process_ends_on_player_exit(self):
        import asyncio
        import main
        import tempfile
        from pathlib import Path
        from unittest.mock import AsyncMock
        offline = main.Offline()
        offline.request = AsyncMock(return_value={"mediaKeys": True})
        with tempfile.TemporaryDirectory() as tmp:
            proxy = Path(tmp) / "proxy"
            proxy.write_text("#!/bin/sh\nexec /bin/sleep 15\n")
            proxy.chmod(0o700)
            worker = await asyncio.create_subprocess_exec("/bin/cat", stdin=asyncio.subprocess.PIPE)
            offline.proc = worker
            with patch.object(main, "MPRIS_PROXY", str(proxy)), \
                    patch.object(main, "proxy_status", return_value="installed, idle"), \
                    patch("asyncio.create_subprocess_exec", wraps=asyncio.create_subprocess_exec) as spawn:
                try:
                    self.assertIn("started", await offline.test_bridge())
                    self.assertIn("already", await offline.test_bridge())
                    spawn.assert_called_once()
                    self.assertNotIn("HOME", spawn.call_args.kwargs["env"])
                    task = offline.bridge_task
                    self.assertFalse(task.done())
                    worker.stdin.close()
                    await asyncio.wait_for(asyncio.shield(task), 4)
                    self.assertTrue(task.done())
                finally:
                    await offline.stop()
                self.assertIsNone(offline.bridge_task)


class PlayToggleTests(unittest.TestCase):
    def test_play_toggle_round_trip(self):
        import tempfile
        from pathlib import Path
        def session(book, events, commands):
            audio = Mock(length=65)
            audio.set_state.side_effect = lambda playing: setattr(audio, "playing", playing)
            audio.seconds.return_value = 10
            audio.terminal.return_value = None
            media = Mock(active=True)
            media.wait.side_effect = events + ["pipe"]
            out = io.StringIO()
            with patch.object(player, "Audio", return_value=audio), \
                    patch.object(player, "media_controls", return_value=media), \
                    patch("sys.stdin", io.StringIO(commands+"stop\n")), patch("sys.stdout", out):
                player.worker("file", 0, book)
            return [json.loads(line) for line in out.getvalue().splitlines()]
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp)/"first.json"
            second = Path(tmp)/"second.json"
            rows = session(first, ["play","pipe","play","pipe","play","pipe"],
                           "enablePlayToggle\nstatus\nstatus\n")
            self.assertFalse(rows[0]["playAsToggle"])
            self.assertEqual([r["status"] for r in rows], ["Playing","Playing","Paused","Playing"])
            self.assertEqual(rows[2]["lastMedia"], "play")
            self.assertEqual(rows[-1]["mediaCount"], 3)
            rows = session(second, ["play","pipe","pause","pipe","toggle","pipe","play","pipe"],
                           "status\nstatus\ndisablePlayToggle\nstatus\n")
            self.assertTrue(rows[0]["playAsToggle"])
            self.assertEqual([r["status"] for r in rows], ["Playing","Paused","Paused","Playing","Playing"])
            self.assertFalse(session(first, [], "")[0]["playAsToggle"])


class AutoBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import main
        from pathlib import Path
        import tempfile
        from unittest.mock import AsyncMock
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(main, "data_home", return_value=self.root))
        self.player = main.Offline()
        self.player.bridge_preference().parent.mkdir(parents=True)
        self.player.proc = Mock(pid=123, returncode=None)
        self.player.request = AsyncMock(return_value={"mediaKeys": True})

    async def test_opt_in_and_registration(self):
        from unittest.mock import AsyncMock
        player = self.player
        player.test_bridge = AsyncMock(return_value="started")
        await player.restore_bridge({"mediaKeys":True})
        player.test_bridge.assert_not_called()
        await player.set_auto_bridge(True)
        player.test_bridge.assert_awaited_once()
        player.auto_bridge = False
        await player.restore_bridge({"mediaKeys":False})
        self.assertTrue(player.auto_bridge)
        player.request.assert_awaited_once_with("status")
        self.assertEqual(player.test_bridge.await_count, 2)
        await player.set_auto_bridge(False)
        await player.restore_bridge({"mediaKeys":True})
        self.assertFalse(player.auto_bridge)
        self.assertEqual(player.test_bridge.await_count, 2)

    async def test_skip_external_bridge_and_registration_failure(self):
        import main
        with patch.object(main, "proxy_status", return_value="running"), \
                patch("asyncio.create_subprocess_exec") as spawn, patch("asyncio.sleep"):
            await self.player.set_auto_bridge(True)
            await self.player.restore_bridge({"mediaKeys":True})
            self.player.request.return_value = {"mediaKeys":False}
            await self.player.restore_bridge({"mediaKeys":False})
            await self.player.set_auto_bridge(False)
            spawn.assert_not_called()

    async def test_actual_child_across_two_sessions(self):
        import asyncio
        import main
        from unittest.mock import AsyncMock
        proxy = self.root / "proxy"
        proxy.write_text("#!/bin/sh\nexec /bin/sleep 15\n")
        proxy.chmod(0o700)
        for first in (True, False):
            player = main.Offline()
            player.request = AsyncMock(return_value={"mediaKeys": True})
            player.proc = await asyncio.create_subprocess_exec("/bin/cat",stdin=asyncio.subprocess.PIPE)
            children = []
            spawn = asyncio.create_subprocess_exec
            async def launch(*args, **kwargs):
                children.append(await spawn(*args, **kwargs))
                return children[-1]
            try:
                with patch.object(main, "MPRIS_PROXY", str(proxy)), \
                        patch.object(main, "proxy_status", return_value="installed, idle"), \
                        patch("asyncio.create_subprocess_exec", side_effect=launch):
                    if first:
                        await player.test_bridge()
                        await player.set_auto_bridge(True)
                    else:
                        await player.restore_bridge({"mediaKeys":False})
                    self.assertEqual(len(children), 1)
                    self.assertIsNone(children[0].returncode)
                    if not first:
                        await player.set_auto_bridge(False)
                        self.assertIsNotNone(children[0].returncode)
                        self.assertTrue(player.pid())
            finally:
                await player.stop()
            self.assertIsNotNone(children[0].returncode)
