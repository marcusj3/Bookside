import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock,AsyncMock
import main
import offline_player as player


class Speed(unittest.TestCase):
    def test_remaining(self):
        markers=[(0,"One"),(1800000,"Two")]
        for rate,chapter,book in [(5,3600,7200),(10,1800,3600),(15,1200,2400),(20,900,1800)]:
            state=dict(position=0,length=3600,speed=rate)
            self.assertEqual(main.remaining_time(markers,state),dict(chapterLeft=chapter,bookLeft=book))
            self.assertEqual(main.chapter_view(markers,state)["length"],1800)
        state=dict(position=1799,position_ms=1799999,length=3600,speed=20)
        self.assertEqual(main.remaining_time(markers,state)["chapterLeft"],1)
        state.update(position=1800,position_ms=1800000)
        self.assertEqual(main.remaining_time(markers,state)["chapterLeft"],900)
        self.assertEqual(main.remaining_time([],state)["bookLeft"],900)

    def test_worker_remembers_rate_without_advancing_paused_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"book.json"
            def session(commands):
                audio=Mock(speed_available=True,length=400)
                audio.set_state.side_effect=lambda value:setattr(audio,"playing",value)
                audio.seconds.return_value=42
                audio.terminal.return_value=None
                out=io.StringIO()
                with patch.object(player,"Audio",return_value=audio),patch.object(player,"media_controls",return_value=None),patch("sys.stdin",io.StringIO(commands+"stop\n")),patch("sys.stdout",out),patch("select.select",return_value=([True],[],[])):
                    player.worker("file",0,path)
                return [json.loads(s) for s in out.getvalue().splitlines()]
            rows=session("pause\nspeed 15\nspeed 23\nforward\n")
            self.assertEqual([r["speed"] for r in rows],[10,10,15,15,15])
            self.assertEqual(rows[1]["syncUpdated"],rows[2]["syncUpdated"])
            self.assertEqual(rows[2]["status"],"Paused")
            self.assertEqual(session("")[0]["speed"],15)
            self.assertEqual(json.loads(path.read_text())["seconds"],42)

    def test_verified_match_survives_cold_open_only_for_same_file(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(main,"HOME",Path(tmp)),patch.dict(os.environ,XDG_DATA_HOME=tmp),patch.object(main,"progress_endpoint",return_value=1),patch.object(main,"PROGRESS_HELPER",Path("progress.dll")):
            path=main.audio_roots()[1]/"[B000000001] Book.m4b"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"sample")
            key="local:Music/Libation/Books/"+path.name
            self.assertEqual(main.verified_play_key(key,path,True),key)
            self.assertEqual(main.verified_play_key("B000000001",path,False),"B000000001")
            self.assertEqual(main.verified_play_key(key,path,True),"B000000001")
            self.assertEqual(main.verified_play_key(key,path,False),key)
            path.write_bytes(b"replacement")
            self.assertEqual(main.verified_play_key(key,path,True),key)


class Controls(unittest.IsolatedAsyncioTestCase):
    async def test_controls(self):
        plugin=main.Plugin()
        await plugin._main()
        plugin.offline.pid=lambda:42
        plugin.offline.request=AsyncMock(return_value={"speed":15,"speedSaved":True})
        self.assertEqual(await plugin.control("speed 15"),"")
        await plugin.control("speed 21")
        await plugin.control("speed 10\nstop")
        plugin.offline.request.assert_awaited_once_with("speed 15")
        with patch.object(main,"progress_endpoint",return_value=1):
            self.assertIn("Refresh Audible",await plugin.control("syncNow"))
        with patch.object(main,"progress_endpoint",return_value=None):
            self.assertIn("Enable automatic",await plugin.control("syncNow"))
