import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import main

FIRST={"title":"Midnight on the Ferry","author":"Ana Sol"}
SECOND={"title":"Signal Hill","author":"François Bell"}


class Cleanup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        self.enterContext(patch.object(main,"HOME",self.home))
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=temp.name))
        self.file=self.home/"bookside/imported-titles-v1.json"
        self.file.parent.mkdir(mode=0o700)
        self.player=main.Plugin()
        await self.player._main()

    def save(self,*rows):
        self.file.write_text(json.dumps(dict(format="bookside-titles",version=1,books=rows),ensure_ascii=False))
        self.file.chmod(0o600)

    async def page(self):
        return await self.player.library_page("","title",False,0,True)

    async def test_removes_only_sample_list(self):
        self.assertNotIn("samples",await self.page())
        self.save(FIRST,SECOND)
        page=await self.page()
        self.assertEqual(page["samples"],2)
        self.assertEqual(page["total"],0)
        self.assertTrue(self.file.exists())
        self.assertIn("Removed 2",await self.player.remove_samples())
        self.assertFalse(self.file.exists())
        self.assertNotIn("samples",await self.page())
        self.assertIn("No matching",await self.player.remove_samples())

    async def test_mixed_list_preserves_other_entries_and_audio(self):
        different=dict(SECOND,author="Other author")
        another=dict(FIRST,title="Another title")
        self.save(different,SECOND,another)
        for path in ("Audiobooks/Signal Hill.m4b","Downloads/Bookside-titles-1700000000000.json","bookside/offline/position.json"):
            target=self.home/path
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(b"untouched")
        self.assertEqual((await self.page())["samples"],1)
        self.assertIn("one sample",await self.player.remove_samples())
        self.assertEqual(json.loads(self.file.read_bytes())["books"],[different,another])
        self.assertEqual(self.file.stat().st_mode&0o777,0o600)
        self.assertNotIn("samples",await self.page())
        self.assertEqual((await self.page())["total"],1)
        self.assertEqual(len([f for f in self.home.rglob("*") if f.is_file() and f.read_bytes()==b"untouched"]),3)

    async def test_invalid_and_linked_file(self):
        for data in [b"{",b"[]",b'{"format":"unknown"}',b'{"books":[],"books":[]}']:
            self.file.write_bytes(data)
            self.file.chmod(0o600)
            self.assertNotIn("samples",await self.page())
            await self.player.remove_samples()
            self.assertEqual(self.file.read_bytes(),data)
        self.save(FIRST)
        target=self.home/"unrelated"
        self.file.rename(target)
        self.file.symlink_to(target)
        self.assertNotIn("samples",await self.page())
        await self.player.remove_samples()
        self.assertTrue(target.exists())
        self.assertTrue(self.file.is_symlink())

    async def test_failure_keeps_original(self):
        self.save(FIRST,dict(SECOND,author="Other"))
        original=self.file.read_bytes()
        with patch.object(Path,"replace",side_effect=OSError()):
            self.assertIn("Could not",await self.player.remove_samples())
        self.assertEqual(self.file.read_bytes(),original)
        self.assertEqual(list(self.file.parent.iterdir()),[self.file])
