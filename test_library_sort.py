"""The Decky page must order the entire filtered catalog before slicing it."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import main
from py_modules import bookside_library as library


class SortTests(unittest.TestCase):
    def check_order(self, sql):
        # Title, author and last listen deliberately have different orders.
        rows=[
            ("A","Zoe",100,70), ("B","",400,0), ("C","Ben",200,10),
            ("D","Ada",300,100), ("E","Cora",0,0), ("F","Éva",300.5,0),
            ("G","Ana",0,0),
        ]
        metadata={t:dict(title=t,author=a,status="Active",duration=100) for t,a,_,_ in rows}
        metadata["B"]["listened"]=400
        files={t:(t,t) for t,_,_,_ in rows if t!="B"}
        marks={t:dict(updated=when,seconds=pos) for t,_,when,pos in rows if t!="B"}
        catalog=library.Catalog(files,metadata=metadata,progress=marks)
        self.addCleanup(catalog.close)
        self.assertEqual(catalog._db is not None,sql)
        for key,expected in [("continue","BFDCAEG"),("title","ABCDEFG"),("author","DGCEFAB")]:
            first=catalog.page(sort=key,limit=5)
            second=catalog.page(sort=key,limit=5,offset=first["nextOffset"])
            self.assertEqual("".join(r["title"] for r in first["items"]+second["items"]),expected)
            local=catalog.page(sort=key,offline_only=True)
            self.assertEqual("".join(r["title"] for r in local["items"]),expected.replace("B",""))
        self.assertEqual(catalog.page(query="eva",sort="author")["items"][0]["title"],"F")

    def test_finished_and_rewound_are_distinct(self):
        from offline_player import checkpoint
        with tempfile.TemporaryDirectory() as tmp, patch.object(main,"HOME",Path(tmp)):
            book=Path(tmp)/"Audiobooks"/"Rewind.m4b"
            book.parent.mkdir()
            book.write_bytes(b"sample")
            _,path=main.resume_info(book)
            for finished in (True,False):
                self.assertTrue(checkpoint(path,0,finished=finished))
                mark=main.progress_for(book)
                self.assertEqual(mark.get("finished",False),finished)
                self.assertEqual(mark["seconds"],0)

    def test_series_and_surnames(self):
        data = [
            ("C","James Islington","The Vault","10"),
            ("B","Zoe Archer","The Vault","2.5"),
            ("A","Brandon Sanderson","The Vault","2"),
            ("D","Brandon Sanderson","The Vault",""),
            ("E","Ana Young","Zenith","1"),
            ("F","","",""),
        ]
        metadata={t:dict(title=t,author=a,series=s,number=n,status="Active") for t,a,s,n in data}
        for db in (library.sqlite3,None):
            with patch.object(library,"sqlite3",db):
                catalog=library.Catalog({},metadata=metadata)
                self.addCleanup(catalog.close)
                def titles(sort,query=""):
                    return "".join(b["title"] for b in catalog.page(sort=sort,query=query)["items"])
                self.assertEqual(titles("author"),"BCADEF")
                self.assertEqual(titles("series"),"ABCDEF")
                self.assertEqual(titles("series","vault"),"ABCD")

    @unittest.skipIf(library.sqlite3 is None,"SQLite unavailable")
    def test_sqlite(self):
        self.check_order(True)

    def test_minimal_runtime(self):
        with patch.object(library,"sqlite3",None):
            self.check_order(False)


class PageTests(unittest.IsolatedAsyncioTestCase):
    async def test_refresh_survives_rewind_and_missing_author(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home=Path(temp.name)
        self.enterContext(patch.object(main,"HOME",home))
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=temp.name))
        self.enterContext(patch.object(main,"us_endpoint",return_value=1))
        plugin=main.Plugin()
        await plugin._main()
        self.addAsyncCleanup(plugin._unload)
        plugin.us_source=1
        plugin.us_books={}
        folder=home/"Audiobooks"
        folder.mkdir()
        for i,(title,author) in enumerate([("Able","Zoë"),("Blue","Amy"),("Crow","Dan")]):
            code=f"B{i:09d}"
            plugin.us_books[code]=dict(title=title,author=author,status="Active",duration=100)
            path=folder/f"[{code}] {title}.m4b"
            path.write_bytes(b"sample")
            _,mark=main.resume_info(path)
            mark.write_text('{"seconds":0}' if i==2 else '{"seconds":30}')
            os.utime(mark,(100+i,100+i))
        async def titles(key,refresh=False):
            page=await plugin.library_page("",key,True,0,refresh)
            return [r["title"] for r in page["items"]]
        self.assertEqual(await titles("title",True),["Able","Blue","Crow"])
        self.assertEqual(await titles("author"),["Blue","Crow","Able"])
        self.assertEqual(await titles("continue"),["Crow","Blue","Able"])
        plugin.us_books["B000000001"]["author"]=""
        self.assertEqual(await titles("author",True),["Crow","Able","Blue"])

    async def test_refreshed_metadata_keeps_cached_history(self):
        def cache(metadata):
            metadata["B000000001"]=dict(title="Book",author="Writer",listened=480,status="Active")
            return {}
        metadata={}
        with patch.object(main,"cached_downloads",side_effect=cache),patch.object(main,"local_files",return_value=[]):
            main.downloads(metadata,{"B000000001":dict(title="Book",author="",status="Active")})
        self.assertEqual(metadata["B000000001"]["author"],"Writer")
        self.assertEqual(metadata["B000000001"]["listened"],480)
