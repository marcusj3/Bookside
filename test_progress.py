import asyncio
import io
import os
from pathlib import Path
import socket
import struct
import unittest
from unittest.mock import Mock, patch

import main
import offline_player
import us_worker

ASIN = "B000000001"
ENDPOINT = ((1,2,3),4,5)
BOOK = Path("/books")/(ASIN+".m4b")


class Protocol(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(us_worker, "HELPER", Path("progress.dll")))

    def test_only_explicit_id(self):
        self.assertEqual(main.progress_id(ASIN, BOOK), ASIN)
        self.assertEqual(main.progress_id(ASIN, Path("Book [B000000001]/Book.mp3")), ASIN)
        for path in ("Book.mp3", "Book [B000000002]/B000000001.m4b", "Book [B000000002].m4b"):
            self.assertIsNone(main.progress_id(ASIN, Path(path)))
        self.assertIsNone(main.progress_id("local:Book", BOOK))

    def test_fixed_request_and_response(self):
        with patch.object(main,"progress_endpoint",return_value=ENDPOINT), \
             patch.object(socket,"SO_PEERCRED",17,create=True), patch("socket.socket") as sock:
            peer=sock.return_value.__enter__.return_value
            peer.getsockopt.return_value=struct.pack("3i",1,0,0)
            peer.makefile.return_value=io.BytesIO(b'{"sync":"saved"}')
            self.assertEqual(main.send_progress(ENDPOINT,ASIN,12345,60000,123456),"saved")
            raw=peer.sendall.call_args.args[0]
            self.assertEqual(len(raw),41)
            conn=Mock()
            conn.recv.side_effect=[raw[:7],raw[7:]]
            self.assertEqual(us_worker.read_request(conn),(b"B000000001 12345 60000 123456\n",None))
            peer.getsockopt.return_value=struct.pack("3i",1,1000,1000)
            self.assertEqual(main.send_progress(ENDPOINT,ASIN,12345,60000,123456),"failed")
            self.assertEqual(peer.sendall.call_count,1)

    def test_only_fixed_diagnostics_reach_panel(self):
        with patch.object(main,"progress_endpoint",return_value=ENDPOINT), \
             patch.object(socket,"SO_PEERCRED",17,create=True), patch("socket.socket") as sock:
            peer=sock.return_value.__enter__.return_value
            peer.getsockopt.return_value=struct.pack("3i",1,0,0)
            for raw, expected in [(b'{"sync":"P25"}',"P25"),(b'{"sync":"secret"}',"P34"),
                                  (b'{"sync":"P25","other":"secret"}',"P34"),(b'',"P34")]:
                peer.makefile.return_value=io.BytesIO(raw)
                self.assertEqual(main.send_progress(ENDPOINT,ASIN,12345,60000,123456),expected)

    def test_refuse_malformed_or_completed(self):
        for asin,pos in [(b"../bad",50),(ASIN.encode(),0),(ASIN.encode(),100),(ASIN.encode(),120)]:
            conn=Mock()
            conn.recv.side_effect=[b"SYNC001",struct.pack("!10sQQQ",asin,pos,100,1)]
            with self.assertRaises(ValueError):
                us_worker.read_request(conn)


class Progress(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sync=main.ProgressSync(asyncio.Lock())
        self.enabled=self.enterContext(patch.object(main,"progress_endpoint",return_value=ENDPOINT))
        self.send=self.enterContext(patch.object(main,"send_progress",return_value="saved"))

    async def finish(self):
        await asyncio.gather(*self.sync.tasks.values())

    async def test_opt_in_only(self):
        self.enabled.return_value=None
        self.assertIsNone(self.sync.attach(ASIN,BOOK))
        self.send.assert_not_called()

    async def test_close_coalesces_and_no_replay_on_conflict(self):
        submit=self.sync.attach(ASIN,BOOK)
        self.send.return_value="conflict"
        submit(123,60000,100)
        submit(125,60000,100)
        await self.finish()
        self.sync.retry()
        await self.finish()
        self.send.assert_called_once_with(ENDPOINT,ASIN,125,60000,100)
        self.assertIn("kept",self.sync.message)

    async def test_retry_only_with_same_service(self):
        self.send.side_effect=["failed","saved","failed"]
        submit=self.sync.attach(ASIN,BOOK)
        submit(500,60000,100)
        await self.finish()
        self.sync.retry()
        await self.finish()
        self.assertIn("confirmed",self.sync.message)
        submit(550,60000,100)
        await self.finish()
        self.enabled.return_value=((1,2,3),7,8)
        self.sync.retry()
        await self.finish()
        self.assertEqual(self.send.call_count,3)
        self.assertFalse(self.sync.pending)

    async def test_pipe_without_panel(self):
        submit=self.sync.attach(ASIN,BOOK)
        pipe=main.PositionPipe(submit)
        offline_player.report_position(pipe.writer,132.125,640.0,100)
        os.close(pipe.writer)
        for _ in range(10):
            if pipe.reader is None:
                break
            await asyncio.sleep(.01)
        await self.finish()
        self.assertIsNone(pipe.reader)
        self.send.assert_called_once_with(ENDPOINT,ASIN,132125,640000,100)

    async def test_outdated_helper_needs_upgrade(self):
        with patch.object(main,"old_progress_helper",return_value=True):
            self.assertIsNone(self.sync.attach(ASIN,BOOK))
        self.assertIn("Update Audible progress sync",self.sync.message)
        self.send.assert_not_called()

    async def test_specific_failure_retries_without_leaking_details(self):
        self.send.side_effect=["P25",OSError("example private data"),"saved"]
        submit=self.sync.attach(ASIN,BOOK)
        submit(500,60000,100)
        await self.finish()
        self.assertIn("P25",self.sync.message)
        self.sync.retry()
        await self.finish()
        self.assertIn("P35",self.sync.message)
        self.assertNotIn("private",self.sync.message)
        self.sync.retry()
        await self.finish()
        self.assertIn("confirmed",self.sync.message)


class Handoff(unittest.IsolatedAsyncioTestCase):
    def test_latest_time_wins_even_on_rewind(self):
        choose = offline_player.choose_resume
        self.assertEqual(choose(20, 120, [51250,120000,201,200]), (51.25, "remote"))
        self.assertEqual(choose(50, 120, [1250,120000,201,200]), (1.25, "remote"))
        self.assertEqual(choose(50, 120, [0,120000,201,200]), (0, "remote"))
        self.assertEqual(choose(10, 120, [60000,120000,199,200]), (10, "local"))
        self.assertEqual(choose(55, 120, [10000,120000,200,200]), (55, "local"))
        self.assertEqual(choose(10, 120, [10000,120000,201,200]), (10, "same"))
        self.assertEqual(choose(10, 120, [0,120000,0,200]), (10, "empty"))
        self.assertEqual(choose(10, 120, [20000,240000,201,200]), (10, "mismatch"))
        self.assertEqual(choose(10, 120, None), (10, ""))

    def test_read_protocol(self):
        with patch.object(main,"progress_endpoint",return_value=ENDPOINT), \
             patch.object(socket,"SO_PEERCRED",17,create=True), patch("socket.socket") as sock, \
             patch.object(us_worker,"HELPER",Path("progress.dll")):
            peer=sock.return_value.__enter__.return_value
            peer.getsockopt.return_value=struct.pack("3i",1,0,0)
            peer.makefile.return_value=io.BytesIO(b'{"resume":[1250,120000,201]}')
            self.assertEqual(main.position_rpc(ENDPOINT,ASIN),[1250,120000,201])
            raw=peer.sendall.call_args.args[0]
            self.assertEqual(raw,b"READ001B000000001")
            conn=Mock()
            conn.recv.side_effect=[raw[:7],raw[7:]]
            self.assertEqual(us_worker.read_request(conn),(b"READ B000000001\n",None))
            peer.makefile.return_value=io.BytesIO(b'{"sync":"saved"}')
            self.assertEqual(main.send_progress(ENDPOINT,ASIN,1200,120000,500,True),"saved")
            raw=peer.sendall.call_args.args[0]
            conn.recv.side_effect=[raw[:7],raw[7:]]
            self.assertEqual(us_worker.read_request(conn),(b"SAVE B000000001 1200 120000 500\n",None))
            for row in (b'{"resume":[true,10,1]}', b'{"resume":[10,10,1]}',
                        b'{"resume":[10,20,0]}',b'{"resume":[1,2,3],"extra":"private"}'):
                peer.makefile.return_value=io.BytesIO(row)
                self.assertEqual(main.position_rpc(ENDPOINT,ASIN),"P34")

    def test_whitelist_helper_output(self):
        self.assertEqual(us_worker.resume_result(b"1250 120000 201\n"), [1250,120000,201])
        for raw in [b"private\n",b"1 2 0\n",b"3 2 1\n",b"1 2 3\nprivate",b"-1 2 3\n"]:
            self.assertEqual(us_worker.resume_result(raw),"P34")

    async def test_lookup_unavailable(self):
        sync = main.ProgressSync(asyncio.Lock())
        with patch.object(main,"progress_endpoint",return_value=ENDPOINT), \
             patch.object(main,"PROGRESS_HELPER",Path("progress.dll")), \
             patch.object(main,"position_rpc",side_effect=[OSError(), [1250,120000,201]]) as rpc:
            sync.attach(ASIN,BOOK)
            self.assertIsNone(await sync.pull())
            self.assertIn("Local resume",sync.message)
            self.assertEqual(await sync.pull(), [1250,120000,201])
            rpc.assert_called_with(ENDPOINT,ASIN)
            sync.attach(ASIN,Path("title.mp3"))
            self.assertIsNone(await sync.pull())
            self.assertEqual(rpc.call_count,2)


class SyncNow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from unittest.mock import AsyncMock
        self.plugin = main.Plugin()
        await self.plugin._main()
        self.player = self.plugin.offline
        self.player.proc = Mock(returncode=None, pid=9)
        self.state = dict(position_ms=12345, length_ms=90000, syncUpdated=400, syncRevision=2)
        self.player.request = AsyncMock(return_value=self.state)
        self.sync = self.plugin.progress
        self.sync.current = (ENDPOINT, ASIN)
        self.enterContext(patch.object(main,"progress_endpoint",return_value=ENDPOINT))
        self.read = self.enterContext(patch.object(main,"position_rpc",return_value=[1000,90000,500]))
        self.send = self.enterContext(patch.object(main,"send_progress",return_value="saved"))

    async def finish(self):
        await self.plugin.manual_sync
        await asyncio.gather(*self.sync.tasks.values())

    async def test_newer_phone_rewind_without_writeback(self):
        self.sync.pending[self.sync.current] = (8000,90000,202)
        self.player.request.side_effect = [self.state,self.state,dict(syncApplied=True,saved=True)]
        await self.plugin.control("syncNow")
        await self.plugin.control("syncNow")
        await self.finish()
        self.read.assert_called_once()
        self.player.request.assert_awaited_with("syncSeek 2 1000 500")
        self.assertIn("resumed from cloud",self.sync.message)
        self.assertFalse(self.sync.pending)
        self.send.assert_not_called()

    async def test_newer_legion_after_offline(self):
        self.read.return_value=[20000,90000,300]
        await self.plugin.control("syncNow")
        await self.finish()
        self.send.assert_called_once_with(ENDPOINT,ASIN,12345,90000,400,True)
        self.assertIn("confirmed",self.sync.message)

    async def test_never_overwrite_on_timeout_mismatch_or_tie(self):
        self.read.side_effect=[TimeoutError(), [500,200000,600], [42000,90000,400],
                               [12345,90000,500]]
        for expected in ["P30","mismatch","kept both","positions match"]:
            await self.plugin.control("syncNow")
            await self.finish()
            self.assertIn(expected,self.sync.message)
        self.send.assert_not_called()
        self.assertTrue(all(c.args[0]=="status" for c in self.player.request.await_args_list))

    async def test_avoid_seek_after_manual_skip_or_change_of_book(self):
        self.player.request.side_effect = [self.state,dict(self.state,syncRevision=3),self.state]
        await self.plugin.control("syncNow")
        await self.finish()
        self.assertIn("Playback changed",self.sync.message)
        await self.plugin.control("syncNow")
        self.player.proc = Mock(returncode=None,pid=8)
        await self.finish()
        self.send.assert_not_called()
        self.assertEqual(self.player.request.await_count,3)

    def test_shelving_saves_once_and_retries_storage_failure(self):
        from contextlib import redirect_stdout
        import json
        for commands,results in [("shelve",[True]),("pause shelve",[True]),("shelve shelve",[False,False,True])]:
            audio=Mock(length=90)
            audio.set_state.side_effect=lambda playing:setattr(audio,"playing",playing)
            audio.seconds.return_value=12.345
            audio.terminal.return_value=None
            media=Mock(active=True)
            media.wait.side_effect=["pipe"]*len(commands.split())
            out=io.StringIO()
            with patch.object(offline_player,"Audio",return_value=audio), patch.object(offline_player,"media_controls",return_value=media), patch.object(offline_player,"checkpoint",side_effect=results) as save, patch.object(offline_player,"report_position") as report, patch("sys.stdin",io.StringIO(commands.replace(" ","\n")+"\n")),redirect_stdout(out):
                offline_player.worker("path",0,Path("sample"),event_fd=77)
            states=list(map(json.loads,out.getvalue().splitlines()))
            self.assertEqual(states[-1]["status"],"Paused")
            self.assertTrue(states[-1]["saved"])
            self.assertEqual(save.call_count,len(results))
            if len(results)>1:
                self.assertFalse(states[-2]["saved"])
            self.assertEqual(report.call_count,2 if commands.startswith("pause") else 1)

    def test_sleep_preserves_position_age(self):
        import json
        from contextlib import redirect_stdout
        audio=Mock(length=90)
        audio.set_state.side_effect=lambda playing:setattr(audio,"playing",playing)
        audio.seconds.return_value=12.345
        audio.terminal.return_value=None
        media=Mock(active=True)
        media.wait.side_effect=["pipe","pipe"]
        out=io.StringIO()
        with patch.object(offline_player,"Audio",return_value=audio), \
             patch.object(offline_player,"suspend_seconds",side_effect=[0,0,604800]), \
             patch.object(offline_player,"media_controls",return_value=media), \
             patch.object(offline_player,"checkpoint",return_value=True) as save, \
             patch.object(offline_player,"report_position") as report, \
             patch("sys.stdin",io.StringIO("status\nstop\n")),redirect_stdout(out):
            offline_player.worker("path",0,Path("sample"),event_fd=77)
        initial,wake=map(json.loads,out.getvalue().splitlines())
        self.assertEqual(wake["status"],"Paused")
        self.assertEqual(initial["syncUpdated"],wake["syncUpdated"])
        save.assert_called_once_with(Path("sample"),12.345,initial["syncUpdated"])
        self.assertEqual(report.call_count,1)  # Only explicit Stop, never wake.
