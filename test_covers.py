import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import main
from py_modules import bookside_covers as art

# JPEG envelope with 500 x 500 SOF and a scan for the bounded header reader.
JPEG = bytes.fromhex("ffd8 ffc0 000b 08 01f4 01f4 01 01 11 00 ffda 0008 01 01 00 003f00 00 ffd9")
KEY = "B000000001"


class Covers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"bookside"
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=tmp.name))

    def test_request(self):
        with patch.object(art.http.client,"HTTPSConnection") as connect:
            client=connect.return_value
            response=client.getresponse.return_value.__enter__.return_value
            response.length=None
            response.status=200
            response.headers.get_content_type.return_value="image/jpeg"
            response.read.return_value=JPEG
            self.assertEqual(art.fetch("AbC+123",None),JPEG)
            client.request.assert_called_once_with("GET","/images/I/AbC+123._SL500_.jpg",headers={"Accept":"image/jpeg"})
            response.status=302
            with self.assertRaises(ValueError):
                art.fetch("AbC+123",None)
            with self.assertRaises(ValueError):
                art.fetch("../abc",None)
            self.assertEqual(connect.call_count,2)

    def test_reject_invalid(self):
        for data in (b"",JPEG[:-1],JPEG.replace(b"\x01\xf4",b"\xff\xff"),b"x"*art.LIMIT+JPEG):
            with self.assertRaises(ValueError):
                art.store(self.root,KEY,data)
        self.root.mkdir()
        (self.root/"covers-500").symlink_to(self.root)
        with self.assertRaises(ValueError):
            art.store(self.root,KEY,JPEG)

    async def test_library_refresh_and_offline(self):
        plugin=main.Plugin()
        await plugin._main()
        self.addAsyncCleanup(plugin._unload)
        books={KEY:dict(title="Title",picture="ABC+123",status="Active")}
        self.enterContext(patch.object(main,"us_endpoint",return_value=1))
        self.enterContext(patch.object(main,"us_refresh",return_value=books))
        self.enterContext(patch.object(main,"beta_context",return_value=None))
        with patch.object(art,"fetch",return_value=JPEG) as fetch:
            await plugin.refresh_audible()
            await plugin.covers.task
            self.assertEqual(fetch.call_count,1)
            self.assertNotIn("ABC+123",str(await plugin.library_page("","title",False,0,True)))
            self.assertEqual((await plugin.cover_status())["bytes"],len(JPEG))
            self.assertTrue(main.library_cover("local:Music/[B000000001] Title.m4b").startswith("data:image/jpeg"))
            self.assertEqual(main.library_cover(KEY),main.library_cover("local:[B000000001] Title.m4b"))

    async def test_150_covers(self):
        books={f"B{i:09d}":{"picture":f"Art{i:04d}"} for i in range(150)}
        def download(image,context):
            if image=="Art0001":
                raise ValueError()
            return JPEG
        cache=art.Cache()
        async def run():
            await cache.start(self.root,books,lambda:None,lambda:True)
            await cache.task
        with patch.object(art,"fetch",side_effect=download) as fetch:
            await run()
            self.assertEqual(fetch.call_count,150)
            self.assertEqual(cache.status["failed"],1)
            self.assertEqual(cache.status["done"],150)
        with patch.object(art,"fetch",return_value=JPEG) as fetch:
            await run()
            fetch.assert_called_once_with("Art0001",None)
            self.assertEqual(cache.status["bytes"],150*len(JPEG))
            await run()
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(len(list((self.root/"covers-500").iterdir())),150)
