import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import main
from offline_player import checkpoint


class OfflineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.enterContext(patch.object(main, "HOME", self.home))
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=temp.name, PRIVATE_TEST="not-for-child"))
        self.covers = self.home/"cache/Better Audible/Covers"
        self.enterContext(patch.object(main,"COVERS",self.covers))
        self.key = "a"*64
        self.account = self.home/"Better Audible/Accounts"/self.key
        self.book = self.account/"Books/B123456789.m4b"
        self.book.parent.mkdir(parents=True)
        self.book.write_bytes(b"sample")
        self.pointer = self.account.parent/"last-account"
        self.pointer.write_text(self.key)
        self.index = self.account/"library.json"
        self.index.write_text(json.dumps(dict(account_key=self.key,items=[
            dict(asin=self.book.stem,title="Sample",status="Active"),
            dict(asin="B000000000",title="Hidden",status="Revoked")])))
        self.plugin = main.Plugin()
        await self.plugin._main()

    async def test_two_way_handoff(self):
        import asyncio
        endpoint = ((1,2,3),4,5)
        offline = self.plugin.offline
        cloud = [4567, 60000, 100]
        with patch.object(main,"progress_endpoint",return_value=endpoint), \
             patch.object(main,"PROGRESS_HELPER",Path("progress.dll")), \
             patch.object(main,"position_rpc",return_value=cloud) as read, \
             patch.object(main,"send_progress",return_value="saved") as write, \
             patch.object(offline,"start",return_value="") as start:
            page = await self.plugin.library_page("","title",True,0,True)
            read.assert_not_called()
            offline.handoff = "remote"
            self.assertEqual(await self.plugin.play_local(page["items"][0]["id"]), "")
            read.assert_called_once_with(endpoint,self.book.stem)
            self.assertEqual(start.await_args.args[3],cloud)
            self.assertIn("resumed from cloud",self.plugin.progress.message)
            write.assert_not_called()
            event = start.await_args.args[2]
            event(1500,72000,120)
            self.assertFalse(self.plugin.progress.tasks)
            event(1500,60000,120)
            await asyncio.gather(*self.plugin.progress.tasks.values())
            write.assert_called_once_with(endpoint,self.book.stem,1500,60000,120,True)
            self.assertIn("confirmed",self.plugin.progress.message)

    async def test_library_transport_after_refresh(self):
        offline = self.plugin.offline
        page = await self.plugin.library_page("","title",True,0,True)
        handle = page["items"][0]["id"]
        with patch.object(offline,"start",return_value=""):
            self.assertEqual(await self.plugin.play_local(handle),"")
        with patch.object(offline,"pid",return_value=123), patch.object(offline,"request",return_value={"status":"Paused"}) as request:
            row = (await self.plugin.library_page("","title",True,0,True))["items"][0]
            self.assertNotEqual(handle,row["id"])
            self.assertEqual(row["session"],handle)
            self.assertTrue(await self.plugin.library_transport("stale","pause"))
            self.assertTrue(await self.plugin.library_transport(handle,"stop"))
            request.assert_not_awaited()
            for command in ("pause","play"):
                self.assertEqual(await self.plugin.library_transport(handle,command),"")
                request.assert_awaited_with(command)

    async def test_switch_checks_target_and_bookmark_before_stop(self):
        player = self.plugin.offline
        player.cover_id = "current"
        player.library_key = "previous"
        page = await self.plugin.library_page("","title",True,0,True)
        book = page["items"][0]["id"]
        switch = self.plugin.shelve_for_switch
        with patch.object(player,"pid",return_value=42), patch.object(player,"request") as request, patch.object(player,"stop") as stop:
            self.assertTrue(await switch("stale",book))
            self.assertTrue(await switch("current","missing"))
            player.library_key = self.plugin.catalog.key_for(book)
            self.assertTrue(await switch("current",book))
            player.library_key = "previous"
            request.assert_not_awaited()
            request.return_value = dict(saved=False,status="Paused")
            self.assertIn("bookmark",await switch("current",book))
            stop.assert_not_awaited()
            request.return_value = dict(saved=True,status="Paused")
            self.assertEqual(await switch("current",book),"")
            request.assert_awaited_with("shelve")
            stop.assert_awaited_once()
            self.book.unlink()
            self.assertIn("unavailable",await switch("current",book))
            stop.assert_awaited_once()

    async def test_switch_between_two_downloads_offline(self):
        other = self.home/"Audiobooks"/"Another Book.m4b"
        other.parent.mkdir()
        other.write_bytes(b"sample")
        player = self.plugin.offline
        page = await self.plugin.library_page("","title",True,0,True)
        a,b = page["items"]
        running = []
        async def start(title,path,*args):
            self.assertFalse(running)
            running.append(title)
            return ""
        with patch.object(player,"start",side_effect=start), patch.object(player,"stop",side_effect=running.clear), patch.object(player,"pid",side_effect=lambda:bool(running)), patch.object(player,"request",return_value=dict(saved=True,status="Paused")):
            self.assertEqual(await self.plugin.play_local(a["id"]),"")
            self.assertEqual(await self.plugin.shelve_for_switch(a["id"],b["id"]),"")
            self.assertEqual(await self.plugin.play_local(b["id"]),"")
            self.assertEqual(running,[b["title"]])

    async def test_catalog(self):
        (self.book.parent/"B000000000.m4a").write_bytes(b"revoked")
        choices = (await self.plugin.library_page("","continue",True,0,True))["items"]
        self.assertEqual([b["title"] for b in choices], ["Sample"])
        self.assertRegex(choices[0]["id"],r"^[a-f0-9]{32}$")
        for private in (self.key,self.book.stem,str(self.home),"Hidden"):
            self.assertNotIn(private,json.dumps(choices))
        self.book.rename(self.book.with_suffix(".aaxc"))
        self.assertFalse(main.downloads())
        self.book.symlink_to(self.index)
        self.assertFalse(main.downloads())

    async def test_account_switch_invalidates_snapshot(self):
        row = (await self.plugin.library_page("", "title", False, 0, True))["items"][0]
        self.pointer.unlink()
        with patch.object(main, "library_cover", return_value="unexpected"):
            self.assertEqual(await self.plugin.library_cover(row["id"]), "")
        self.assertEqual((await self.plugin.library_page("", "title", False, 0, False))["items"], [])

    async def test_revalidate(self):
        token = ((await self.plugin.library_page("","continue",True,0,True))["items"])[0]["id"]
        with patch.object(self.plugin.offline,"pid",return_value=12) as player:
            self.assertIn("Close",await self.plugin.play_local(token))
            player.return_value = None
            self.assertIn("Choose",await self.plugin.play_local(str(self.book)))
            self.pointer.write_text("../invalid")
            self.assertIn("changed",await self.plugin.play_local(token))
            await self.plugin.control("closeOffline")
            self.assertEqual(player.call_count,4)

    async def test_bookmark(self):
        position = self.account/"Positions"/(self.book.stem+".json")
        position.parent.mkdir()
        position.write_text('{"millis":42000}')
        resume,bookmark = main.resume_info(self.book)
        self.assertEqual(resume,42)
        self.assertNotIn(self.key,str(bookmark))
        self.assertTrue(checkpoint(bookmark,63))
        self.assertEqual(bookmark.stat().st_mode & 0o777,0o600)
        self.assertEqual(main.resume_info(self.book)[0],63)
        self.assertEqual(position.read_text(),'{"millis":42000}')

    async def test_no_symlink_writes(self):
        (self.home/"bookside").symlink_to(self.account)
        with self.assertRaises(ValueError):
            main.resume_info(self.book)
        self.assertFalse((self.account/"offline").exists())

    async def test_worker_boundary(self):
        proc = MagicMock(returncode=None,pid=111)
        proc.stdout.readline = AsyncMock(return_value=b'{"status":"Playing"}')
        with patch.dict("sys.modules",decky=MagicMock(DECKY_PLUGIN_DIR="/plugin")), \
             patch.object(main.asyncio,"create_subprocess_exec",AsyncMock(return_value=proc)) as start:
            self.assertEqual(await self.plugin.offline.start("Sample",self.book),"")
            args,kwargs = start.call_args
            self.assertEqual(args,("/usr/bin/python3","-I","/plugin/offline_player.py"))
            self.assertNotIn("PRIVATE_TEST",kwargs["env"])
            config = proc.stdin.write.call_args.args[0]
            self.assertNotIn(self.key.encode(),config)
            self.assertNotIn(self.book.stem.encode(),config)
            self.assertEqual(kwargs["pass_fds"],(json.loads(config)[0],))

    async def test_scan_and_resume_read_only_expected_metadata(self):
        credentials = self.account.parents[1]/"Credentials"
        credentials.mkdir()
        (credentials/"dummy.json").write_text('{"test":"private"}')
        with patch.object(Path,"open",autospec=True,side_effect=Path.open) as opened:
            self.assertEqual(len((await self.plugin.library_page("","continue",True,0,True))["items"]),1)
            main.resume_info(self.book)
        self.assertEqual([c.args[0] for c in opened.call_args_list],[self.pointer,self.pointer,self.index,self.pointer])

    async def test_standalone(self):
        folder = self.home/"Audiobooks"
        folder.mkdir()
        book = folder/"My Book.M4B"
        book.write_bytes(b"sample")
        (folder/"link.m4a").symlink_to(book)
        (folder/"private.aax").write_bytes(b"ignore")
        self.pointer.unlink()
        choices = (await self.plugin.library_page("","continue",True,0,True))["items"]
        self.assertEqual([b["title"] for b in choices], ["My Book"])
        start,bookmark = main.resume_info(book)
        self.assertEqual(start,0)
        self.assertTrue(checkpoint(bookmark,17))
        self.assertEqual(main.resume_info(book)[0],17)
        with patch.object(self.plugin.offline,"start",AsyncMock(return_value="")) as play:
            token = choices[0]["id"]
            self.assertEqual(await self.plugin.play_local(token),"")
            play.assert_awaited_once_with("My Book",book)
            book.unlink()
            self.assertIn("changed",await self.plugin.play_local(token))

    async def test_library_metadata_pages_and_refresh(self):
        items = [dict(asin=self.book.stem, title="Étoile", runtime_length_min=71,
                      authors=[dict(name="Ana"), None, dict(name="Béa")],
                      product_images={"500":"https://private.invalid"}, status="Active")]
        items.extend(dict(asin=f"C{i:09d}", title=f"Archive {i}", status="Active") for i in range(41))
        self.index.write_text(json.dumps(dict(account_key=self.key,items=items)))
        first = await self.plugin.library_page("", "title", False, 0, True)
        second = await self.plugin.library_page("", "title", False, first["nextOffset"], False)
        self.assertEqual((first["total"],first["nextOffset"],len(second["items"])),(42,40,2))
        self.assertIsNone(second["nextOffset"])
        self.assertEqual(len({i["id"] for i in first["items"]+second["items"]}),42)
        match = await self.plugin.library_page("bea etoile","author",True,0,False)
        self.assertEqual(match["items"],[second["items"][-1]])
        row = match["items"][0]
        self.assertEqual((row["duration"],row["author"]),(4260,"Ana, Béa"))
        self.assertNotIn("private.invalid",json.dumps(row))
        self.assertFalse(first["items"][0]["offline"])
        with patch.object(self.plugin.offline,"start",return_value="") as start:
            self.assertTrue(await self.plugin.play_local(first["items"][0]["id"]))
            start.assert_not_awaited()
            self.assertEqual(await self.plugin.play_local(row["id"]),"")
            start.assert_awaited_once_with("Étoile",self.book)
            self.assertEqual(self.plugin.offline.author,"Ana, Béa")
            await self.plugin.library_page("", "title", False, 0, True)
            self.assertTrue(await self.plugin.play_local(row["id"]))
            self.assertEqual(start.await_count,1)

    async def test_library_reads_progress_without_writes(self):
        position = self.account/"Positions"/(self.book.stem+".json")
        position.parent.mkdir()
        position.write_text('{"millis":42500,"pending":true}')
        async def resume():
            result = await self.plugin.library_page("","continue",True,0,True)
            return result["items"][0]["resume"]
        self.assertEqual(await resume(),42)
        self.assertFalse((self.home/"bookside").exists())
        _,bookmark = main.resume_info(self.book)
        self.assertTrue(checkpoint(bookmark,17))
        self.assertEqual(await resume(),17)
        self.assertEqual(json.loads(position.read_text())["millis"],42500)

    async def test_cached_art_only_for_valid_selection(self):
        self.covers.mkdir(parents=True)
        image = self.covers/(self.book.stem+".image")
        image.write_bytes(b"\xff\xd8\xffsample")
        self.assertEqual(await self.plugin.library_cover(self.book.stem),"")
        page = await self.plugin.library_page("","continue",True,0,True)
        handle = page["items"][0]["id"]
        self.assertTrue((await self.plugin.library_cover(handle)).startswith("data:image/jpeg;base64,"))
        self.assertEqual(await self.plugin.library_cover(image.as_uri()),"")
        image.write_bytes(b"\x89PNG"+bytes(512*1024))
        self.assertEqual(await self.plugin.library_cover(handle),"")
        image.unlink()
        image.symlink_to(self.index)
        self.assertEqual(await self.plugin.library_cover(handle),"")
        image.unlink()
        image.write_bytes(b"\xff\xd8\xffsample")
        await self.plugin.library_page("","continue",True,0,True)
        self.assertEqual(await self.plugin.library_cover(handle),"")

    async def test_index_visible_without_download_directory(self):
        self.book.unlink()
        self.book.parent.rmdir()
        result = await self.plugin.library_page("","title",False,0,True)
        self.assertEqual(result["total"],1)
        self.assertFalse(result["items"][0]["offline"])
        self.assertEqual((await self.plugin.library_page("","title",True,0,False))["items"],[])
