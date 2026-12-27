import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
import main


class Chapters(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.account = Path(tmp.name)/"account"
        self.path = self.account/"Books/B123456789.m4b"
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"fixture")
        self.index = self.account/"Chapters/B123456789.json"
        self.index.parent.mkdir()
        self.enterContext(patch.object(main,"current_account",return_value=self.account))
        self.index.write_text(json.dumps({"chapters":[
            dict(title="Part One",start_offset_ms=0,chapters=[
                dict(title="Prologue",start_offset_ms=0),
                dict(title="A Long Road Home",start_offset_ms=30500)]),
            dict(title="",start_offset_ms=90000),
            dict(title="Bad",start_offset_ms=True),
            dict(title="Past end",start_offset_ms=500000)]}))

    def view(self,pos):
        return main.chapter_view(main.cached_markers(self.path),dict(
            position_ms=pos,position=pos//1000,length_ms=131500,length=131))

    def test_time_boundaries_and_seeking(self):
        for pos,title,at,length in [
            (30499,"Prologue",30,31),(30500,"A Long Road Home",0,60),
            (60500,"A Long Road Home",30,60),(90000,"Chapter 3",0,42),
            (130000,"Chapter 3",40,42),(3000,"Prologue",3,31)]:
            self.assertEqual(self.view(pos),dict(chapter=title,position=at,length=length))

    def test_unsupported(self):
        self.index.write_text("bad")
        self.assertEqual(self.view(54000),dict(chapter="",position=54,length=131))
        with self.path.open("rb") as f, patch.object(main,"embedded_chapters",return_value=[(0,"Intro")]):
            self.assertEqual(main.chapter_markers(self.path,f.fileno()),[(0,"Intro")])
        self.index.unlink()
        self.index.symlink_to(self.path)
        self.assertEqual(main.cached_markers(self.path),[])

    def test_late_first_marker(self):
        self.assertEqual(main.chapter_view([(15000,"One")],dict(position=3,length=120)),
                         dict(chapter="Opening",position=3,length=15))

    async def test_plugin_status_leaves_worker_absolute(self):
        plugin=main.Plugin()
        await plugin._main()
        plugin.offline.markers=main.cached_markers(self.path)
        plugin.offline.title="Sample"
        state=dict(position=46,length=131,position_ms=46999,length_ms=131500,
                   saved=False,status="Playing")
        plugin.offline.pid=lambda:123
        plugin.offline.request=AsyncMock(return_value=state)
        plugin.mixer.snapshot=AsyncMock(return_value={})
        with patch.object(main,"sample",return_value=(1,2,3,4)):
            result=await plugin.status("")
        self.assertEqual((result["chapter"],result["position"],result["length"]),
                         ("A Long Road Home",16,60))
        self.assertEqual((state["position"],state["length"]),(46,131))
        self.assertNotIn("position_ms",result)
        self.assertFalse(result["saved"])
