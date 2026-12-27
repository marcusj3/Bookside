import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
import main

class Native(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.p=main.Plugin()
        await self.p._main()

    async def test_live_memory(self):
        report="ActiveState=active\nMemoryCurrent=268435456\n\nMemoryCurrent=1048576\nActiveState=activating"
        with patch.object(main,"optional",return_value=report) as query, \
             patch.object(self.p.offline,"pid",return_value=123), \
             patch.object(Path,"read_text",side_effect=["VmRSS:\t524288 kB\n","VmRSS: 32768 kB\n"]):
            self.assertEqual(await self.p.memory_usage(),dict(cpu=None,player=512,backend=32,service=257))
            query.assert_awaited_once_with("/usr/bin/systemctl","show","--no-pager",
                                          "--property=ActiveState,MemoryCurrent","bookside-us-v1@*.service")

    async def test_missing_readings_and_idle(self):
        for bad in (None,"ActiveState=active","ActiveState=active\nMemoryCurrent=[not set]",
                    "MemoryCurrent=18446744073709551615\nActiveState=active"):
            self.assertIsNone(main.service_mib(bad))
        self.assertEqual(main.service_mib("ActiveState=failed\nMemoryCurrent=0"),0)
        with patch.object(main,"optional",return_value=""),patch.object(Path,"read_text",side_effect=PermissionError):
            self.assertEqual(await self.p.memory_usage(),dict(cpu=None,player=0,backend=None,service=0))

    async def test_no_external_controls(self):
        with patch.object(main,"run") as run:
            for action in ("launch","close","timer","layout","setup","up","down"):
                self.assertIn("My Library",await self.p.control(action))
            self.assertEqual((await self.p.status(""))["status"],"Closed")
            run.assert_not_called()

    async def test_cover(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(main,"COVERS",Path(tmp)):
            cover=Path(tmp)/"my cover.image"
            cover.write_bytes(b"\xff\xd8\xfftest")
            self.assertTrue(main.cover(cover.as_uri()).startswith("data:image/jpeg"))
            self.assertFalse(main.cover("https://example.com/file"))
            link=Path(tmp)/"link.image"
            link.symlink_to(cover)
            self.assertFalse(main.cover(link.as_uri()))
            self.assertFalse(main.cover("file:///etc/not.image"))

    async def test_live_performance(self):
        samples=[((132,10),0,0,170),((132,10),2,500000,175)]
        with patch.object(main,"sample",side_effect=samples),patch.object(self.p.offline,"pid",return_value=132), \
             patch.object(self.p.offline,"request",AsyncMock(return_value={"status":"Playing","length":100,"position":25})), \
             patch.object(self.p.mixer,"snapshot",AsyncMock(return_value={})):
            with patch.object(main,"sample",side_effect=AssertionError), patch.object(main,"resident_mib",side_effect=AssertionError):
                regular=await self.p.status("")
                self.assertNotIn("cpu",regular)
                self.assertNotIn("ram",regular)
            with patch.object(self.p,"service_memory",return_value=0), patch.object(main,"resident_mib",return_value=175):
                first=await self.p.memory_usage()
                second=await self.p.memory_usage()
        self.assertIsNone(first["cpu"])
        self.assertEqual((second["cpu"],second["player"]),(25.0,175))
        self.assertNotIn("recording",second)
        self.assertNotIn("summary",second)

    async def test_changed_pid(self):
        self.assertIsNone(main.usage(((2,1),0,0,10),((2,33),2,1,30)))

    async def test_desktop(self):
        with tempfile.TemporaryDirectory() as d,patch.dict("sys.modules",{"decky":type("Decky",(),{"DECKY_PLUGIN_DIR":d})}),patch.object(main,"HOME",Path(d)):
            (Path(d)/"Desktop").mkdir()
            (Path(d)/"helper.py").touch()
            for key in ("import","codecs"):
                self.assertIn("Desktop Mode",await self.p.control(key))
                self.assertIn("Desktop Mode",await self.p.control(key))
            commands=[p.read_text() for p in (Path(d)/"Desktop").iterdir()]
            self.assertTrue(any("helper.py codecs" in c for c in commands))
            self.assertTrue(any("helper.py import" in c for c in commands))

    async def test_optional_audible_launcher_only_if_missing(self):
        with tempfile.TemporaryDirectory() as d,patch.object(main,"HOME",Path(d)), \
             patch.dict("sys.modules",{"decky":type("Decky",(),{"DECKY_PLUGIN_DIR":d})}), \
             patch.object(main,"current_account",return_value=None),patch.object(main,"us_endpoint",return_value=None), \
             patch.object(main,"downloads",return_value={}),patch.object(main,"sample_cleanup",return_value=0):
            (Path(d)/"Desktop").mkdir()
            (Path(d)/"us_setup.py").touch()
            async def page():
                return await self.p.library_page("","title",False,0,False)
            self.assertTrue((await page())["needsAudibleShortcut"])
            self.assertIn("Desktop Mode",await self.p.control("audible"))
            self.assertNotIn("needsAudibleShortcut",await page())
            self.assertTrue(main.desktop_path("Audible US").exists())

    async def test_compatibility_skips_preview_services(self):
        self.assertFalse(hasattr(self.p,"vault"))
        with patch.object(main,"optional",return_value="ok") as probe, \
             patch.object(main,"import_available",return_value=False), \
             patch.object(main.shutil,"which",return_value="/usr/bin/pactl"):
            self.assertEqual(await self.p.control("check"),"")
            self.assertEqual([c.args for c in probe.await_args_list],
                             [("gst-inspect-1.0","avdec_aac"),("gst-inspect-1.0","qtdemux")])

    async def test_compatibility_repairs(self):
        with patch.object(main,"optional",return_value=None), patch.object(main,"import_available",return_value=False), \
             patch.object(main.shutil,"which",return_value=None):
            self.assertEqual((await main.compatibility()).splitlines(),
                ["AAC decoder · missing","MP4 reader · missing","Audio mixer unavailable · pactl missing"])

    def test_migration_only_before_copy(self):
        with tempfile.TemporaryDirectory() as d, patch.object(main,"data_home",return_value=Path(d)):
            self.assertFalse(main.import_available())
            pointer=Path(d)/"Better Audible/Accounts/last-account"
            pointer.parent.mkdir(parents=True)
            pointer.touch()
            self.assertTrue(main.import_available())
            main.imported_library().mkdir(parents=True)
            self.assertFalse(main.import_available())
