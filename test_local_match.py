import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import main
from offline_player import checkpoint

BOOK="B001234567"
OTHER="B001234568"


def info(title):
    return {"status":"Active", "title":title, "author":"Test Reader", "duration":1200}


class LocalMatch(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home=Path(folder.name)
        self.enterContext(patch.object(main,"HOME",self.home))
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=folder.name))
        self.enterContext(patch.object(main,"us_endpoint",return_value=(4,5,6)))
        self.root=self.home/"Music/Libation/Books"
        self.remote={BOOK:info("The Valley")}
        self.player=main.Plugin()
        await self.player._main()
        self.player.us_books=self.remote
        self.player.us_source=main.us_endpoint()

    def put(self,name,root=None):
        path=(root or self.root)/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b"sample")
        return path

    async def page(self,offline=False):
        return await self.player.library_page("","title",offline,0,True)

    async def test_identifier_and_launch(self):
        file=self.put(f"Series/Another title [{BOOK}]/Short [{BOOK}].M4B")
        page=await self.page()
        self.assertEqual(page["total"],1)
        self.assertNotIn(BOOK,json.dumps(page))
        self.assertNotIn(str(self.home),json.dumps(page))
        row=page["items"][0]
        self.assertEqual((row["title"],row["author"],row["offline"]),("The Valley","Test Reader",True))
        with patch.object(self.player.offline,"start",AsyncMock(return_value="")) as start:
            self.assertEqual(await self.player.play_local(row["id"]),"")
            start.assert_awaited_once_with("The Valley",file)
            file.unlink()
            self.assertIn("changed",await self.player.play_local(row["id"]))
        self.assertEqual((await self.page(True))["total"],0)
        self.assertFalse((await self.page())["items"][0]["offline"])

    async def test_nested_parent_and_bookmark(self):
        p=self.put(f"Title [{BOOK}]/narration.M4A")
        self.assertTrue(checkpoint(main.resume_info(p)[1],36))
        self.assertEqual((await self.page())["items"][0]["resume"],36)
        self.player.us_books={}
        self.assertEqual((await self.page(True))["items"][0]["resume"],36)
        other=self.put("Another/narration.M4A")
        self.assertNotEqual(main.bookmark_path(p),main.bookmark_path(other))
        self.assertEqual(main.resume_info(other)[0],0)
        old=self.put("flat.m4b",self.home/"Audiobooks")
        self.assertEqual(main.bookmark_path(old).stem,hashlib.sha256(b"local:flat.m4b").hexdigest())

    async def test_unique_title_only(self):
        f=self.put("Author/THE   valley.mp3",self.home/"Libation/Books")
        self.assertEqual(main.downloads(remote=self.remote)[BOOK][1],f)
        self.remote[OTHER]=info("The Valley")
        page=await self.page()
        self.assertEqual(page["total"],3)
        self.assertEqual((await self.page(True))["items"][0]["author"],"")
        self.assertNotIn(BOOK,main.downloads(remote=self.remote))

    async def test_partial_link_conflict(self):
        outside=self.put("file.m4b",self.home/"private")
        (self.home/"Audiobooks").symlink_to(outside.parent)
        self.root.mkdir(parents=True)
        (self.root/"linked").symlink_to(outside.parent)
        (self.root/"linked.mp3").symlink_to(outside)
        for name in ["a.aax","b.part.m4b","c.m4b.partial",".tmp/a.m4b","empty.m4a","tmp/a.mp3","session.json"]:
            p=self.put(name)
            if name=="empty.m4a":p.write_bytes(b"")
        self.assertEqual(main.downloads(),{})
        self.put(f"Other [{OTHER}]/Title [{BOOK}].m4b")
        self.assertNotIn(BOOK,main.downloads(remote=self.remote))

    async def test_multi_part(self):
        self.put(f"Title [{BOOK}]/Title [{BOOK}] - 01 - Intro.mp3")
        self.assertNotIn(BOOK,main.downloads(remote=self.remote))
        self.put(f"Title [{BOOK}]/Title [{BOOK}] - 02 - End.mp3")
        self.assertEqual((await self.page(True))["total"],2)
        self.assertNotIn(BOOK,main.downloads(remote=self.remote))

    async def test_existing_download_is_not_displaced(self):
        path=self.put("existing.m4b",self.home/"other")
        self.put(f"Book [{BOOK}].m4b")
        with patch.object(main,"cached_downloads",return_value={BOOK:("The Valley",path)}):
            self.assertEqual(main.downloads(remote=self.remote),{BOOK:("The Valley",path)})

    async def test_bulk(self):
        for i in range(131):
            key=f"B{i:09}"
            self.remote[key]=info("Book "+str(i))
            self.put(f"Author/Series/{i}/Book [{key}].m4b")
        self.assertEqual((await self.page(True))["total"],131)
        self.assertEqual((await self.page())["total"],132)

    async def test_trash_only_selected_audio_and_keep_resume(self):
        audio=self.put(f"Series/Book [{BOOK}].m4b")
        other=self.put("Series/Other.mp3")
        mark=main.bookmark_path(audio)
        mark.parent.mkdir(parents=True,exist_ok=True)
        mark.write_text('{"seconds":45}')
        handle=(await self.page(True))["items"]
        handle=next(row["id"] for row in handle if row["title"]=="The Valley")
        moved=self.home/"trash-test"
        async def trash(*args):
            self.assertEqual(args,("/usr/bin/gio","trash","--",str(audio)))
            audio.rename(moved)
        with patch.object(main,"run",side_effect=trash) as run:
            self.assertEqual(await self.player.remove_local(handle),"")
            self.assertTrue(await self.player.remove_local(handle))
            run.assert_awaited_once()
        self.assertTrue(other.exists())
        self.assertTrue(mark.exists())
        page=await self.player.library_page("The Valley","title",False,0,False)
        self.assertFalse(page["items"][0]["offline"])
        moved.rename(audio)
        self.assertEqual(main.progress_for(audio)["seconds"],45)

    async def test_trash_reject_stale_replaced_link_and_remote(self):
        audio=self.put("Title.mp3")
        rows=(await self.page())["items"]
        local=next(row["id"] for row in rows if row["offline"])
        remote=next(row["id"] for row in rows if not row["offline"])
        with patch.object(main,"run") as run:
            for invalid in [remote,str(audio),None]:
                self.assertTrue(await self.player.remove_local(invalid))
            fresh=(await self.page(True))["items"][0]["id"]
            self.assertTrue(await self.player.remove_local(local))
            audio.rename(self.home/"original")
            self.put("Title.mp3")
            self.assertTrue(await self.player.remove_local(fresh))
            fresh=(await self.page(True))["items"][0]["id"]
            audio.unlink()
            audio.symlink_to(self.home/"original")
            self.assertTrue(await self.player.remove_local(fresh))
            run.assert_not_called()

    async def test_trash_busy_and_unavailable(self):
        audio=self.put("Title.m4a")
        handle=(await self.page(True))["items"][0]["id"]
        with patch.object(main,"run",side_effect=FileNotFoundError) as run:
            with patch.object(self.player.offline,"pid",return_value=1):
                self.assertTrue(await self.player.remove_local(handle))
                run.assert_not_called()
            self.assertTrue(await self.player.remove_local(handle))
            run.assert_awaited_once()
        self.assertTrue(audio.exists())
