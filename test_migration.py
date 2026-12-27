import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

import helper
import main


class Migration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name).resolve()
        self.data=self.home/"share"
        self.cache=self.home/"cache"
        self.covers=self.cache/"Better Audible/Covers"
        self.covers.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=str(self.data),XDG_CACHE_HOME=str(self.cache)))
        self.enterContext(patch.object(helper,"HOME",self.home))
        self.enterContext(patch.object(main,"HOME",self.home))
        self.enterContext(patch.object(main,"COVERS",self.covers))
        self.key="3"*64
        self.asin="B123456789"
        self.account=self.data/"Better Audible/Accounts"/self.key
        for sub in ["Books","Positions","Chapters"]:
            (self.account/sub).mkdir(parents=True)
        (self.account.parent/"last-account").write_text(self.key)
        (self.account/"library.json").write_text(json.dumps({
            "account_key":self.key,"token":"never-copy","items":[
                {"asin":self.asin,"title":"Example","authors":[{"name":"Reader","email":"never-copy"}]}]}))
        (self.account/"credentials.json").write_text("never-copy")
        self.file=self.account/"Books"/(self.asin+".m4b")
        self.file.write_bytes(b"test audio"*150000)
        (self.covers/(self.asin+".image")).write_bytes(b"\xff\xd8\xffcover")
        (self.account/"Positions"/(self.asin+".json")).write_text('{"millis":18000}')
        (self.account/"Chapters"/(self.asin+".json")).write_text(
            '{"chapters":[{"start_offset_ms":0,"title":"Start"},{"start_offset_ms":12000,"title":"Next"}]}')
        self.app=self.home/".local/unabridged.app"
        (self.app/"bin").mkdir(parents=True)
        self.exe=self.app/"bin/unabridged"
        self.exe.write_bytes(b"test")
        self.exe.chmod(0o700)
        self.ask=self.enterContext(patch.object(helper,"ask",return_value=False))
        self.process=self.enterContext(patch.object(helper.subprocess,"run",return_value=Mock(returncode=1)))
        self.trash=self.enterContext(patch.object(helper,"call"))
        self.target=main.imported_library()

    def test_verified_copy_independent_of_original(self):
        self.ask.side_effect=[True,False]
        bookmark=main.bookmark_path(self.file)
        helper.migrate()
        self.trash.assert_not_called()
        self.assertTrue(self.file.exists())
        self.assertTrue(self.exe.exists())
        self.account.parent.rename(self.data/"backup")
        self.covers.rename(self.cache/"backup")
        new=main.downloads()[self.asin][1]
        self.assertTrue(new.is_relative_to(self.target))
        self.assertEqual(new.read_bytes(),b"test audio"*150000)
        self.assertEqual(bookmark,main.bookmark_path(new))
        self.assertEqual(main.resume_info(new)[0],18)
        self.assertEqual(main.cached_markers(new),[(0,"Start"),(12000,"Next")])
        self.assertTrue(main.library_cover(self.asin).startswith("data:image/jpeg"))
        self.assertFalse(list(self.target.rglob("credentials.json")))
        for f in self.target.rglob("*"):
            if f.is_file():
                self.assertEqual(f.stat().st_mode & 0o077,0)
                self.assertNotIn(b"never-copy",f.read_bytes())

    def test_existing_bookside_resume_and_retry(self):
        _,mark=main.resume_info(self.file)
        mark.write_text('{"seconds":53}')
        self.ask.side_effect=[True,False,True]
        helper.migrate()
        helper.migrate()
        self.trash.assert_called_once_with("/usr/bin/gio","trash","--",str(self.app))
        self.assertEqual(main.resume_info(main.downloads()[self.asin][1])[0],53)

    def test_cancel(self):
        helper.migrate()
        self.assertFalse(self.target.exists())
        self.trash.assert_not_called()

    def test_failed_verification_does_not_publish(self):
        self.ask.return_value=True
        with patch.object(helper,"digest_file",return_value=b"wrong"),self.assertRaises(RuntimeError):
            helper.migrate()
        self.assertFalse(self.target.exists())
        self.assertTrue(self.file.exists())
        self.trash.assert_not_called()

    def test_links_rejected(self):
        self.ask.return_value=True
        self.file.unlink()
        self.file.symlink_to(self.account/"credentials.json")
        with self.assertRaises(RuntimeError):
            helper.migrate()
        self.trash.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_active_player_blocks(self):
        self.process.return_value.returncode=0
        with self.assertRaises(RuntimeError):
            helper.migrate()
        self.ask.assert_not_called()
        self.trash.assert_not_called()

    def test_insufficient_space(self):
        self.ask.return_value=True
        with patch.object(helper.shutil,"disk_usage",return_value=Mock(free=1)),self.assertRaises(RuntimeError):
            helper.migrate()
        self.trash.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_changed_file_blocks_retry_cleanup(self):
        self.ask.side_effect=[True,False]
        helper.migrate()
        self.file.write_bytes(b"changed")
        with self.assertRaises(RuntimeError):
            helper.migrate()
        self.trash.assert_not_called()
