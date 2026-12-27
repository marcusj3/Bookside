import hashlib
import asyncio
import io
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import main
import us_admin as admin
import us_setup as setup
import us_worker as w

EMAIL="person@example.invalid"
ASIN="B000000001"


def profile():
    fields={key:{"IsEncrypted":True} for key in ("PrivateKey","ExistingAccessToken","AdpToken","RefreshToken","StoreAuthenticationCookie")}
    fields.update(LocaleName="us",Cookies=[{"Value":{"IsEncrypted":True}}])
    return {"Accounts":[dict(LibraryScan=True,AccountId=EMAIL,IdentityTokens=fields)]}


def rawrow(**kwargs):
    row=dict(Account=EMAIL,Locale="us",AbsentFromLastScan=False,AudibleProductId=ASIN,
             Title="A Test",AuthorNames="A Reader",LengthInMinutes=61,Notes="private")
    row.update(kwargs)
    return row


class Worker(unittest.TestCase):
    def test_integrity(self):
        self.assertEqual(hashlib.sha256(Path(w.__file__).read_bytes()).hexdigest(),admin.WORKER_HASH)
        self.assertEqual(admin.WORKER_HASH,setup.WORKER)
        self.assertEqual(hashlib.sha256(Path(admin.__file__).read_bytes()).hexdigest(),setup.ADMIN)
        self.assertIn("stdin.buffer.read("+str(Path(w.__file__).stat().st_size)+")",Path(admin.__file__).read_text())
        with self.assertRaises(ValueError):
            admin.install(1000,b"invalid",b"")
        sock,unit=[data.decode() for _,data in admin.units(1000)]
        self.assertIn("SocketUser=1000",sock)
        self.assertIn("MaxConnections=2",sock)
        for flag in ["DynamicUser=yes","LoadCredentialEncrypted=","StandardError=null","ProtectHome=tmpfs","LimitCORE=0","RuntimeMaxSec=3600s","MemoryMax=8192M","size=7680M"]:
            self.assertIn(flag,unit)
        self.assertNotIn(" login",unit)
        # The panel reads the header until a newline; a reply without one is
        # indistinguishable from a closed connection.
        source=Path(w.__file__).read_text()
        self.assertIn('json.dumps({"error":"busy"}).encode()+b"\\n"',source)
        self.assertIn('json.dumps(result,ensure_ascii=False).encode()+b"\\n"',source)

    def test_setup_diagnose_feeds_bytes_without_text_mode(self):
        # text=True makes subprocess try to str-encode a bytes input; the
        # diagnose branch feeds the signed admin script as bytes.
        plan=Path(setup.__file__).read_text()
        block=plan[plan.index('action=="diagnose"'):plan.index('if action=="install"')]
        self.assertIn("input=source",block)
        self.assertNotIn("text=True",block)
        self.assertIn("timeout=300",block)

    def test_staging_residue_is_cleared_and_symlinks_refused(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            key=base/w.NAME
            key.write_bytes(os.urandom(32))
            state=base/"state"
            state.mkdir()
            (state/"session").write_bytes(json.dumps(profile()).encode())
            self.enterContext(patch.object(w,"STATE",state))
            self.enterContext(patch.dict(os.environ,CREDENTIALS_DIRECTORY=d))
            self.enterContext(patch.object(w,"unpack",return_value="fixture"))
            residue=state/"staging"
            residue.mkdir()
            (residue/"leftover.m4b").write_bytes(b"old")
            def run(args,**kwargs):
                if args[1]=="list-accounts":
                    return subprocess.CompletedProcess(args,0,(EMAIL+"\t\tus\tyes\tyes\t\n").encode())
                if args[1]=="scan":
                    return subprocess.CompletedProcess(args,0,b"Scan complete.\nTotal processed: 1\n")
                if args[1]=="liberate":
                    return subprocess.CompletedProcess(args,4,b"")
                self.fail(args[1])
            self.enterContext(patch.object(subprocess,"run",side_effect=run))
            root=base/"run"
            root.mkdir()
            # The previous run's residue is cleared, then the run fails on the
            # missing liberate step without leaving anything behind.
            self.assertIn("error",w.operate(root,False,download=ASIN))
            self.assertFalse(residue.exists())
            link=base/"escape"
            link.mkdir()
            (link/"victim").write_bytes(b"data")
            residue.symlink_to(link)
            second=base/"run2"
            second.mkdir()
            with self.assertRaises(ValueError):
                w.operate(second,False,download=ASIN)

    def test_note_leaves_breadcrumbs(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(w,"STATE",Path(d)):
                w.note("first")
                self.assertIn("first",(Path(d)/"last-run").read_text())
                with self.assertRaises(ValueError):
                    w.check(False)
                self.assertIn("check failed at line",(Path(d)/"last-run").read_text())

    def test_validation(self):
        p=profile()
        self.assertEqual(w.validate(json.dumps(p).encode()),EMAIL)
        for key in ("PrivateKey","RefreshToken","ExistingAccessToken","AdpToken","StoreAuthenticationCookie"):
            p=profile()
            p["Accounts"][0]["IdentityTokens"][key]["IsEncrypted"]=False
            with self.assertRaises(ValueError):
                w.validate(json.dumps(p).encode())
        for key,value in [("LibraryScan",False),("AdditionalLocaleNames",["ca"])]:
            p=profile()
            p["Accounts"][0][key]=value
            with self.assertRaises(ValueError):
                w.validate(json.dumps(p).encode())

    def test_projection(self):
        def run(rows):
            return w.project(json.dumps(rows).encode(),EMAIL)
        self.assertEqual(run([rawrow()]),{ASIN:["A Test","A Reader",3660]})
        self.assertEqual(run([rawrow(SeriesOrder="2.5 : The Tower, 12 : The Universe")])[ASIN][3:],["The Tower","2.5"])
        self.assertEqual(run([rawrow(SeriesNames="Clockwork")])[ASIN][3:],["Clockwork",""])
        self.assertEqual(run([rawrow(SeriesOrder="5 : https://private.invalid")])[ASIN],["A Test","A Reader",3660])
        self.assertEqual(run([rawrow(PictureId="51x+z-AB",SeriesOrder="2 : Tower")])[ASIN][3:],["Tower","2","51x+z-AB"])
        self.assertEqual(run([rawrow(PictureLarge="12345")])[ASIN][3:],["","","12345"])
        self.assertEqual(len(run([rawrow(PictureId="https://invalid/secret")])[ASIN]),3)
        for row in [rawrow(Account="not-this-user"),rawrow(Locale="uk"),rawrow(Title="https://example.com"),
                    rawrow(AbsentFromLastScan=True),rawrow(AudibleProductId="../other")]:
            with self.assertRaises(ValueError):
                run([row])

    def test_interactive_signin_and_refresh(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            key=base/w.NAME
            key.write_bytes(os.urandom(32))
            state=base/"state"
            state.mkdir()
            self.enterContext(patch.object(w,"STATE",state))
            self.enterContext(patch.dict(os.environ,CREDENTIALS_DIRECTORY=d))
            self.enterContext(patch.object(w,"unpack",return_value="fixture"))
            self.enterContext(patch.object(w.getpass,"getpass",return_value=EMAIL))
            self.enterContext(patch.object(sys.stdin,"isatty",return_value=True))
            self.enterContext(patch.object(sys.stdout,"isatty",return_value=True))
            self.enterContext(patch("builtins.print"))
            f=self.enterContext(tempfile.TemporaryFile())
            self.enterContext(patch.object(os,"memfd_create",create=True,side_effect=lambda _:os.dup(f.fileno())))
            def run(args,**kw):
                self.assertEqual(kw["env"]["LIBATION_MASTER_KEY_FILE"],str(key))
                self.assertNotIn("LIBATION_MASTER_KEY",kw["env"])
                self.assertNotIn("--response-url",args)
                path=Path(kw["env"]["LIBATION_FILES_DIR"])/"AccountsSettings.json"
                if args[1]=="login-external":
                    self.assertIsNone(kw["stdin"])
                    self.assertIsNone(kw["stdout"])
                    path.write_text(json.dumps(profile()))
                elif args[1]=="list-accounts":
                    if json.loads(path.read_text())["Accounts"]:
                        return subprocess.CompletedProcess(args,0,(EMAIL+"\t\tus\tyes\tyes\t\n").encode())
                    return subprocess.CompletedProcess(args,0,b"No accounts configured.")
                elif args[1]=="scan":
                    self.assertEqual(args,["fixture","scan"])
                    return subprocess.CompletedProcess(args,0,b"Scan complete.\nTotal processed: 1\n")
                elif args[1]=="export":
                    os.write(kw["pass_fds"][0],json.dumps([rawrow()]).encode())
                else:
                    self.fail(args[1])
                return subprocess.CompletedProcess(args,0,b"")
            self.enterContext(patch.object(subprocess,"run",side_effect=run))
            for action in ["login","refresh"]:
                folder=base/action
                folder.mkdir()
                result=w.operate(folder,action=="login")
            self.assertEqual(result,{"books":{ASIN:["A Test","A Reader",3660]}})
            self.assertEqual([p.name for p in state.iterdir()],["session"])

    def test_download_request(self):
        class Client:
            def __init__(self,chunks):
                self.chunks=list(chunks)
            def recv(self,size,flags=None):
                return self.chunks.pop(0)
        self.assertEqual(w.read_request(Client([b"REFRESH"])),(None,None))
        self.assertEqual(w.read_request(Client([b"GETD001",ASIN.encode()])),(None,ASIN))
        self.assertEqual(w.read_request(Client([b"STATUS0"])),(b"status",None))
        with self.assertRaises(ValueError):
            w.read_request(Client([b"GETD001",b"../escape!!"]))
        with self.assertRaises(ValueError):
            w.read_request(Client([b"PUSH001"]))

    def test_one_task_at_a_time(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            first=w.acquire_lock(state)
            self.assertIsNotNone(first)
            self.assertIsNone(w.acquire_lock(state))
            first.close()
            second=w.acquire_lock(state)
            self.assertIsNotNone(second)
            second.close()

    def test_progress_sampler(self):
        import threading, time
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            self.enterContext(patch.object(w,"STATE",state))
            staging=state/"incoming"
            staging.mkdir()
            (staging/"a.m4b").write_bytes(b"12345")
            stop=threading.Event()
            thread=threading.Thread(target=w.report_progress,args=(staging,stop))
            thread.start()
            for _ in range(100):
                if (state/"progress").is_file():
                    break
                time.sleep(0.05)
            stop.set()
            thread.join(5)
            self.assertEqual((state/"progress").read_text(),"5")
            # The download path deletes the record when its run ends.
            (state/"progress").unlink()
            self.assertFalse((state/"progress").exists())

    def test_download_delivery(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            key=base/w.NAME
            key.write_bytes(os.urandom(32))
            state=base/"state"
            state.mkdir()
            (state/"session").write_bytes(json.dumps(profile()).encode())
            self.enterContext(patch.object(w,"STATE",state))
            self.enterContext(patch.dict(os.environ,CREDENTIALS_DIRECTORY=d))
            self.enterContext(patch.object(w,"unpack",return_value="fixture"))
            capture=io.BytesIO()
            self.enterContext(patch.object(sys,"stdout",MagicMock(buffer=capture,spec=io.TextIOBase)))
            payload=b"book audio bytes"
            def make(code=0,content=payload,name="A Test.m4b",hang=None):
                def run(args,**kw):
                    self.assertNotIn(EMAIL,args)
                    if args[1]=="list-accounts":
                        return subprocess.CompletedProcess(args,0,(EMAIL+"\t\tus\tyes\tyes\t\n").encode())
                    if args[1]=="scan":
                        if hang=="scan":
                            raise subprocess.TimeoutExpired(args,1)
                        return subprocess.CompletedProcess(args,0,b"Scan complete.\nTotal processed: 1\n")
                    if args[1]=="liberate":
                        self.assertEqual(args[1:],["liberate","--id",ASIN])
                        if hang=="liberate":
                            raise subprocess.TimeoutExpired(args,1)
                        folder=Path(json.loads((Path(kw["env"]["LIBATION_FILES_DIR"])/"Settings.json").read_text())["Books"])
                        folder.mkdir(parents=True,exist_ok=True)
                        (folder/name).write_bytes(content)
                        return subprocess.CompletedProcess(args,code,b"")
                    self.fail(args[1])
                return run
            def deliver(code=0,content=payload,name="A Test.m4b",hang=None):
                nonlocal count
                count+=1
                capture.seek(0);capture.truncate()
                folder=base/("run"+str(count))
                folder.mkdir()
                with patch.object(subprocess,"run",side_effect=make(code,content,name,hang)):
                    return w.operate(folder,False,download=ASIN)
            count=0
            self.assertIsNone(deliver())
            header,_,audio=capture.getvalue().partition(b"\n")
            self.assertEqual(json.loads(header),{"files":[[".m4b",len(payload)]]})
            self.assertEqual(audio,payload)
            self.assertTrue((state/"session").is_file())
            self.assertEqual(deliver(code=3),{"error":"denied"})
            self.assertEqual(deliver(code=1),{"error":"download"})
            self.assertEqual(deliver(content=b""),{"error":"download"})
            self.assertEqual(deliver(name="A Test.aaxc"),{"error":"protected"})
            self.assertEqual(deliver(name="A Test.m4b"),None)
            self.assertEqual(deliver(hang="liberate"),{"error":"timeout"})
            self.assertEqual(deliver(hang="scan"),{"error":"scan"})
            # Every run clears its progress record with its staging.
            self.assertFalse((state/"progress").exists())


class Panel(unittest.IsolatedAsyncioTestCase):
    async def test_manual_only(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(main,"HOME",Path(temp.name)))
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=temp.name))
        endpoint=self.enterContext(patch.object(main,"us_endpoint",return_value=(1,2,3)))
        sync=self.enterContext(patch.object(main,"us_refresh",return_value={ASIN:dict(status="Active",title="Real title",author="A Reader",duration=13)}))
        plugin=main.Plugin()
        await plugin._main()
        async def page(offline=False):
            return await plugin.library_page("","title",offline,0,True)
        self.assertTrue((await page())["audible"])
        sync.assert_not_called()
        self.assertIn("1 title",await plugin.refresh_audible())
        self.assertEqual((await page())["total"],1)
        self.assertEqual((await page(True))["total"],0)
        sync.return_value=None
        self.assertIn("previous",await plugin.refresh_audible())
        self.assertEqual((await page())["total"],1)
        endpoint.return_value=None
        self.assertEqual((await page())["total"],0)

    def test_socket(self):
        with patch.object(socket,"SO_PEERCRED",17,create=True),patch.object(main,"us_endpoint",return_value=1),patch.object(socket,"socket") as sock:
            peer=sock.return_value.__enter__.return_value
            peer.getsockopt.return_value=struct.pack("3i",1,0,0)
            peer.makefile.return_value=io.BytesIO(json.dumps({"books":{ASIN:["A title","Author",60]}}).encode())
            self.assertEqual(main.us_refresh(1)[ASIN]["duration"],60)
            peer.sendall.assert_called_once_with(b"REFRESH")
            for pic in ("ABC+xyz","../test",None):
                peer.makefile.return_value=io.BytesIO(json.dumps({"books":{ASIN:["Title","Writer",60,"","",pic]}}).encode())
                if pic=="ABC+xyz":
                    self.assertEqual(main.us_refresh(1)[ASIN]["picture"],pic)
                else:
                    with self.assertRaises(ValueError):
                        main.us_refresh(1)
            for number in ("2.5","", "x", None):
                peer.makefile.return_value=io.BytesIO(json.dumps({"books":{ASIN:["Title","Writer",60,"Tower",number]}}).encode())
                if number in ("2.5",""):
                    row=main.us_refresh(1)[ASIN]
                    self.assertEqual((row["series"],row["number"]),("Tower",number))
                else:
                    with self.assertRaises(ValueError):
                        main.us_refresh(1)
            peer.getsockopt.return_value=struct.pack("3i",1,1000,1000)
            with self.assertRaises(ValueError):
                main.us_refresh(1)

    def test_status_client(self):
        with patch.object(main,"us_endpoint",return_value=1),patch.object(socket,"SO_PEERCRED",17,create=True),patch.object(socket,"socket") as sock:
            peer=sock.return_value.__enter__.return_value
            peer.getsockopt.return_value=struct.pack("3i",1,0,0)
            peer.makefile.return_value=io.BytesIO(b'{"bytes":123}\n')
            self.assertEqual(main.us_status(1),123)
            peer.sendall.assert_called_once_with(b"STATUS0")
            # A service reply from the wrong user or with the wrong shape is ignored.
            peer.getsockopt.return_value=struct.pack("3i",1,1000,1000)
            self.assertIsNone(main.us_status(1))
            peer.getsockopt.return_value=struct.pack("3i",1,0,0)
            peer.makefile.return_value=io.BytesIO(b'{"bytes":"large"}\n')
            self.assertIsNone(main.us_status(1))
            peer.makefile.return_value=io.BytesIO(b'')
            self.assertIsNone(main.us_status(1))
            peer.connect.side_effect=OSError
            self.assertIsNone(main.us_status(1))
        self.assertIsNone(main.us_status(2))
        with patch.object(main,"us_endpoint",return_value=None):
            self.assertIsNone(main.us_status(1))

    def test_download_client(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder=Path(temp.name)/"books"
        def stream(reply,files=b"book audio bytes"):
            with patch.object(main,"us_endpoint",return_value=1),patch.object(socket,"SO_PEERCRED",17,create=True),patch.object(socket,"socket") as sock:
                peer=sock.return_value.__enter__.return_value
                peer.getsockopt.return_value=struct.pack("3i",1,0,0)
                data=bytearray(reply.encode()+files)
                def take(size):
                    chunk=bytes(data[:size])
                    del data[:size]
                    return chunk
                peer.recv=take
                return main.us_download(1,ASIN,"A Test",folder),peer
        result,peer=stream('{"files": [[".m4b", 16]]}\n')
        peer.sendall.assert_called_once_with(b"GETD001"+ASIN.encode())
        self.assertEqual([p.name for p in folder.iterdir()],[f"[{ASIN}] A Test.m4b"])
        self.assertEqual(result[0].read_bytes(),b"book audio bytes")
        with self.assertRaisesRegex(main.DownloadError,"exists"):
            stream('{"files": [[".m4b", 16]]}\n',b"x"*16)
        self.assertEqual(result[0].read_bytes(),b"book audio bytes")
        with self.assertRaisesRegex(main.DownloadError,"invalid"):
            stream('[]\n')
        stale=folder/(".bookside-"+ASIN.lower()+"-0")
        stale.write_bytes(b"preserve")
        with self.assertRaises(main.DownloadError):
            stream('{"files": [[".m4b", 16]]}\n',b"short")
        self.assertEqual(stale.read_bytes(),b"preserve")
        stale.unlink()
        result,peer=stream('{"error": "denied"}\n')
        self.assertEqual(result,"denied")
        with self.assertRaises(ValueError):
            stream('{"files": [[".m4b", 16]]}\n',b"short")
        self.assertEqual(list(p.name for p in folder.iterdir()),[f"[{ASIN}] A Test.m4b"])
        with patch.object(main,"us_endpoint",return_value=1),patch.object(socket,"SO_PEERCRED",17,create=True),patch.object(socket,"socket") as sock:
            peer=sock.return_value.__enter__.return_value
            peer.getsockopt.return_value=struct.pack("3i",1,1000,1000)
            with self.assertRaises(ValueError):
                main.us_download(1,ASIN,"A Test",folder)

    def test_download_failure_probes(self):
        with tempfile.TemporaryDirectory() as d:
            service=Path(d)
            unit=service/"unit@.service"
            self.enterContext(patch.object(main,"SERVICE_DIR",service))
            self.enterContext(patch.object(main,"SERVICE_UNIT",unit))
            self.assertIsNone(main.service_download_capable())
            self.assertIsNone(main.service_runtime_cap())
            (service/"worker.py").write_bytes(Path(w.__file__).read_bytes())
            unit.write_text("[Service]\nRuntimeMaxSec=7200s\n")
            self.assertIs(main.service_download_capable(),True)
            self.assertEqual(main.service_runtime_cap(),7200)
            (service/"worker.py").write_bytes(b"an older worker without download support")
            self.assertIs(main.service_download_capable(),False)
            unit.write_text("[Service]\nRuntimeMaxSec=270s\n")
            self.assertEqual(main.service_runtime_cap(),270)

    async def test_download_failure_messages(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home=Path(temp.name)
        self.enterContext(patch.object(main,"HOME",home))
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=temp.name))
        self.enterContext(patch.object(main,"us_endpoint",return_value=(1,2,3)))
        self.enterContext(patch.object(main,"us_refresh",return_value={ASIN:dict(status="Active",title="Real title",author="A Reader",duration=13)}))
        plugin=main.Plugin()
        await plugin._main()
        self.assertIn("1 title",await plugin.refresh_audible())
        page=await plugin.library_page("","title",False,0,True)
        handle=page["items"][0]["id"]
        delivered=self.enterContext(patch.object(main,"us_download"))
        for code,expected in (("timeout","ran out of time"),("interrupted","interrupted"),
                              ("exists","already exists"),("changed","service changed"),
                              ("busy","already running")):
            delivered.side_effect=main.DownloadError(code)
            self.assertIn(expected,await plugin.download_book(handle))
            self.assertIsNotNone(plugin.catalog)
        delivered.side_effect=main.DownloadError("closed")
        with patch.object(main,"service_download_capable",return_value=False):
            self.assertIn("older than this plugin",await plugin.download_book(handle))
        running=self.enterContext(patch.object(main,"service_instance_running",return_value=False))
        delivered.side_effect=main.DownloadError("closed")
        with patch.object(main,"service_download_capable",return_value=False):
            self.assertIn("older than this plugin",await plugin.download_book(handle))
        running.side_effect=[False,True]
        self.assertIn("still working on an earlier request",await plugin.download_book(handle))
        running.side_effect=[False]*6
        self.assertIn("closed the request",await plugin.download_book(handle))
        self.assertIn("Diagnose last service runs",await plugin.download_book(handle))
        with patch.object(main,"service_last_exit",return_value="exit-code"):
            self.assertIn("ended with: exit-code",await plugin.download_book(handle))
        running.side_effect=[False,None]
        delivered.side_effect=main.DownloadError("interrupted")
        self.assertIn("interrupted",await plugin.download_book(handle))
        running.side_effect=None
        delivered.side_effect=main.DownloadError("storage")
        self.assertIn("GB free",await plugin.download_book(handle))

    async def test_compatibility_skips_download_probes(self):
        for name in ("us_endpoint","service_runtime_cap","service_download_capable",
                     "service_instance_running","service_last_exit","download_storage_check"):
            self.enterContext(patch.object(main,name,side_effect=AssertionError(name)))
        with patch.object(main,"optional",return_value="ok"), patch.object(main,"import_available",return_value=False), \
             patch.object(main.shutil,"which",return_value="/usr/bin/pactl"):
            self.assertEqual(await main.compatibility(),"")

    def test_download_survives_a_slow_client(self):
        # Regression: the request timeout used to linger on the socket for the
        # whole run, so a client that paused mid-stream killed the download.
        import threading
        import time
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            key=base/w.NAME
            key.write_bytes(os.urandom(32))
            state=base/"state"
            state.mkdir()
            (state/"session").write_bytes(json.dumps(profile()).encode())
            self.enterContext(patch.object(w,"STATE",state))
            self.enterContext(patch.dict(os.environ,CREDENTIALS_DIRECTORY=d))
            self.enterContext(patch.object(w,"unpack",return_value="fixture"))
            payload=b"T"*(2*1024*1024)
            def make(**kw):
                def run(args,**kwargs):
                    if args[1]=="list-accounts":
                        # Real Libation creates the configured Books directory
                        # whenever its settings load, including for list-accounts.
                        settings=Path(kwargs["env"]["LIBATION_FILES_DIR"])/"Settings.json"
                        if settings.is_file():
                            books=json.loads(settings.read_text()).get("Books")
                            if books:
                                Path(books).mkdir(parents=True,exist_ok=True)
                        return subprocess.CompletedProcess(args,0,(EMAIL+"\t\tus\tyes\tyes\t\n").encode())
                    if args[1]=="scan":
                        return subprocess.CompletedProcess(args,0,b"Scan complete.\nTotal processed: 1\n")
                    if args[1]=="liberate":
                        settings=json.loads((Path(kwargs["env"]["LIBATION_FILES_DIR"])/"Settings.json").read_text())
                        # High quality needs about 3.5 GB per copy for the
                        # longest books; the mount holds both copies at once.
                        self.assertEqual(settings["FileDownloadQuality"],"High")
                        self.assertTrue(settings["UseWidevine"])
                        self.assertFalse(settings["Request_xHE_AAC"])
                        folder=Path(settings["Books"])
                        folder.mkdir(parents=True,exist_ok=True)
                        (folder/"A Test.m4b").write_bytes(payload)
                        logdir=Path(kwargs["env"]["LIBATION_FILES_DIR"])/"Log"
                        logdir.mkdir(exist_ok=True)
                        (logdir/"test.log").write_text("[INF] fine\n[ERR] decrypt refused: test reason\n")
                        return subprocess.CompletedProcess(args,0,b"")
                    self.fail(args[1])
                return run
            self.enterContext(patch.object(subprocess,"run",side_effect=make()))
            left,right=socket.socketpair()
            self.addCleanup(right.close)
            received=[]
            def client():
                right.sendall(b"GETD001"+ASIN.encode())
                time.sleep(6)  # Longer than the old lingering send timeout.
                while True:
                    chunk=right.recv(262144)
                    if not chunk:
                        break
                    received.append(chunk)
            reader=threading.Thread(target=client)
            reader.start()
            wrapped=socket.socket(fileno=os.dup(left.fileno()))
            wrapped.settimeout(4)
            self.assertEqual(w.read_request(wrapped),(None,ASIN))
            wrapped.settimeout(None)  # The fix under main() in us_worker.
            writer=left.makefile("wb")
            self.enterContext(patch.object(sys,"stdout",MagicMock(buffer=writer)))
            root=base/"run"
            root.mkdir()
            self.assertIsNone(w.operate(root,False,download=ASIN))
            # The RAM-backed staging folder is wiped after every run, and any
            # legacy staging in the state directory is cleared too.
            self.assertFalse((root/"incoming").exists())
            self.assertFalse((state/"staging").exists())
            # Third-party errors may contain private account data.
            self.assertNotIn("test reason",(state/"last-run").read_text())
            writer.flush()
            writer.close()
            wrapped.close()
            left.close()
            reader.join(30)
            self.assertFalse(reader.is_alive())
            stream=b"".join(received)
            header,_,audio=stream.partition(b"\n")
            self.assertEqual(json.loads(header),{"files":[[".m4b",len(payload)]]})
            self.assertEqual(audio,payload)

    def test_download_reads_a_reply_without_trailing_newline(self):
        # Regression: spoken error replies carried no newline, so the panel
        # waited for one, hit EOF and called every answered error "closed".
        import threading
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            folder=home/"Music/Libation/Books"
            folder.mkdir(parents=True)
            endpoint=home/"us.sock"
            listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            listener.bind(str(endpoint))
            listener.listen(1)
            def server():
                try:
                    conn,_=listener.accept()
                    conn.recv(17)
                    conn.sendall(b'{"error":"protected"}')
                    conn.close()
                except OSError:
                    pass
            thread=threading.Thread(target=server)
            thread.start()
            with patch.object(main,"US_SOCKET",endpoint),patch.object(main,"HOME",home),\
                 patch.object(main,"us_endpoint",return_value="acct"),\
                 patch.object(socket,"SO_PEERCRED",17,create=True),\
                 patch.object(socket.socket,"getsockopt",
                              return_value=struct.pack("3i",0,0,0)):
                self.assertEqual(main.us_download("acct","B000ABCDEF","T",folder),"protected")
            thread.join(5)
            listener.close()

    def test_service_last_exit(self):
        def journal(lines):
            return subprocess.CompletedProcess([],0,"\n".join(lines).encode())
        with patch.object(subprocess,"run",return_value=journal(
                ["Started Bookside US metadata refresh.",
                 "bookside-us-v1@7.service: Deactivated successfully."])):
            self.assertEqual(main.service_last_exit(),"clean exit")
        with patch.object(subprocess,"run",return_value=journal(
                ["bookside-us-v1@7.service: Failed with result 'oom-kill'."])):
            self.assertEqual(main.service_last_exit(),"oom-kill")
        with patch.object(subprocess,"run",return_value=journal(
                ["Failed with result 'exit-code'.",
                 "bookside-us-v1@8.service: Deactivated successfully."])):
            self.assertEqual(main.service_last_exit(),"clean exit")
        with patch.object(subprocess,"run",return_value=journal([])):
            self.assertIsNone(main.service_last_exit())
        with patch.object(subprocess,"run",side_effect=OSError):
            self.assertIsNone(main.service_last_exit())

    async def test_download_book(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(main,"HOME",Path(temp.name)))
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=temp.name))
        endpoint=self.enterContext(patch.object(main,"us_endpoint",return_value=(1,2,3)))
        self.enterContext(patch.object(main,"us_refresh",return_value={ASIN:dict(status="Active",title="Real title",author="A Reader",duration=13)}))
        plugin=main.Plugin()
        await plugin._main()
        self.assertIn("1 title",await plugin.refresh_audible())
        page=await plugin.library_page("","title",False,0,True)
        handle=page["items"][0]["id"]
        delivered=self.enterContext(patch.object(main,"us_download"))
        delivered.return_value=[main.HOME/"Music/Libation/Books"/f"[{ASIN}] Real title.m4b"]
        message=await plugin.download_book(handle)
        self.assertTrue(message.startswith("Downloaded Real title"))
        delivered.assert_called_once()
        self.assertEqual(delivered.call_args.args[1:3],(ASIN,"Real title"))
        self.assertIsNone(plugin.catalog)
        page=await plugin.library_page("","title",False,0,True)
        handle=page["items"][0]["id"]
        self.assertEqual(await plugin.download_book("missing"),
                         "Library changed. Refresh My Library and select the book again.")
        delivered.return_value="denied"
        self.assertIn("Audible declined",await plugin.download_book(handle))
        self.assertIsNotNone(plugin.catalog)
        endpoint.return_value=None
        self.assertEqual(await plugin.download_book(handle),"Set up Audible US in Desktop Mode first.")

    async def test_download_progress_polling(self):
        import time
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(main,"HOME",Path(temp.name)))
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=temp.name))
        self.enterContext(patch.object(main,"us_endpoint",return_value=(1,2,3)))
        self.enterContext(patch.object(main,"us_refresh",return_value={ASIN:dict(status="Active",title="Real title",author="A Reader",duration=13)}))
        status=self.enterContext(patch.object(main,"us_status",return_value=456))
        plugin=main.Plugin()
        await plugin._main()
        self.assertIn("1 title",await plugin.refresh_audible())
        page=await plugin.library_page("","title",False,0,True)
        handle=page["items"][0]["id"]
        target=main.HOME/"Music/Libation/Books"/f"[{ASIN}] Real title.m4b"
        def hold(*args):
            time.sleep(0.3)
            return [target]
        delivered=self.enterContext(patch.object(main,"us_download",side_effect=hold))
        # While the download runs the callable reports the staged bytes the
        # service published; afterwards it is cleared again.
        task=asyncio.ensure_future(plugin.download_book(handle))
        seen=None
        while not task.done() and seen is None:
            seen=await plugin.download_progress()
            await asyncio.sleep(0.02)
        self.assertEqual(seen,456)
        self.assertTrue(status.called)
        self.assertTrue((await task).startswith("Downloaded Real title"))
        self.assertIsNone(await plugin.download_progress())
        delivered.assert_called_once()

    async def test_download_cached_and_local_rows(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home=Path(temp.name)
        self.enterContext(patch.object(main,"HOME",home))
        self.enterContext(patch.dict(os.environ,XDG_DATA_HOME=temp.name))
        endpoint=self.enterContext(patch.object(main,"us_endpoint",return_value=(1,2,3)))
        self.enterContext(patch.object(main,"us_refresh",return_value={ASIN:dict(status="Active",title="Real title",author="A Reader",duration=13)}))
        def cache(metadata=None):
            # A cached Unabridged listing whose ID is absent from the live scan.
            metadata["B000ABCDEF"]=dict(title="Cached book",author="A Reader",status="Active",duration=99)
            return {}
        self.enterContext(patch.object(main,"cached_downloads",cache))
        delivered=self.enterContext(patch.object(main,"us_download"))
        delivered.return_value=[home/"Music/Libation/Books"/"[B000ABCDEF] Cached book.m4b"]
        plugin=main.Plugin()
        await plugin._main()
        self.assertIn("1 title",await plugin.refresh_audible())
        (home/"Audiobooks").mkdir()
        (home/"Audiobooks/Some Book.m4b").write_bytes(b"audio")
        page=await plugin.library_page("","title",False,0,True)
        rows={row["title"]:row["id"] for row in page["items"]}
        message=await plugin.download_book(rows["Cached book"])
        self.assertTrue(message.startswith("Downloaded Cached book"))
        self.assertEqual(delivered.call_args.args[1:3],("B000ABCDEF","Cached book"))
        page=await plugin.library_page("","title",False,0,True)
        rows={row["title"]:row["id"] for row in page["items"]}
        self.assertEqual(await plugin.download_book(rows["Some Book"]),
                         "This title has no confirmed Audible ID to download.")
        delivered.assert_called_once()


class Install(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        units=root/"units"
        units.mkdir()
        self.enterContext(patch.multiple(admin,BASE=root/"etc",DATA=root/"home",UNITS=units,
            SOCKET=units/"test.socket",SERVICE=units/"test@.service",
            NAME="bookside-simulated-us-test",HASH=hashlib.sha256(b"fake").hexdigest()))
        self.enterContext(patch.object(admin.pwd,"getpwnam",side_effect=KeyError))
        # The simulated install is confined to our own temp directory, not root.
        self.enterContext(patch.object(admin,"trusted",side_effect=lambda folder:self.assertEqual(folder.parent,root)))
        self.ctl=self.enterContext(patch.object(admin,"ctl"))
        self.command=self.enterContext(patch.object(admin,"call"))
        self.worker=Path(w.__file__).read_bytes()
        self.enterContext(patch.object(admin.secrets,"token_bytes",return_value=b"x"*32))
        self.command.side_effect=[b"sealed",b"x"*32]

    def test_remove_accepts_the_breadcrumb_file(self):
        # Regression: alpha.47 added last-run to the service state, and the
        # removal whitelist rejected it, trapping the install on device.
        admin.install(1000,self.worker,b"fake")
        with tempfile.TemporaryDirectory() as d:
            private=Path(d)/"private"/admin.NAME
            private.mkdir(parents=True)
            link=Path(d)/"var-lib"/admin.NAME
            (Path(d)/"var-lib").mkdir()
            link.symlink_to(private)
            (private/"session").write_bytes(b"{}")
            (private/"last-run").write_text("1 request refresh\n")
            real=Path
            def fake(pathlike=None,*args,**kwargs):
                if str(pathlike)=="/var/lib/private": return real(Path(d)/"private")
                if str(pathlike)=="/var/lib": return real(Path(d)/"var-lib")
                return real(pathlike,*args,**kwargs)
            with patch.object(admin,"Path",fake):
                admin.remove(1000)
            self.assertFalse(private.exists())
            self.assertFalse(link.exists())
        self.assertFalse(any(p.exists() for p in [admin.BASE,admin.SERVICE,admin.DATA,admin.SOCKET]))

    def test_round_trip(self):
        admin.install(1000,self.worker,b"fake")
        admin.verify(1000)
        self.assertIn("--with-key=host+tpm2",self.command.call_args_list[0].args[0])
        self.assertEqual((admin.BASE/"key.cred").stat().st_mode&0o777,0o600)
        with self.assertRaises(ValueError):
            admin.remove(1001)
        admin.remove(1000)
        self.assertFalse(any(p.exists() for p in [admin.BASE,admin.SERVICE,admin.DATA,admin.SOCKET]))

    def test_rollback(self):
        self.ctl.side_effect=OSError()
        with self.assertRaises(OSError):
            admin.install(1000,self.worker,b"fake")
        self.assertFalse(any(p.exists() for p in [admin.BASE,admin.SERVICE,admin.DATA,admin.SOCKET]))

    def test_unit_update_still_removable(self):
        admin.install(1000,self.worker,b"fake")
        (admin.SERVICE).write_text("RuntimeMaxSec=270s\n")
        with self.assertRaises(ValueError):
            admin.verify(1000)
        admin.remove(1000)
        self.assertFalse(any(p.exists() for p in [admin.BASE,admin.SERVICE,admin.DATA,admin.SOCKET]))

    def test_diagnose_reports_service_records(self):
        admin.install(1000,self.worker,b"fake")
        record=subprocess.CompletedProcess([],0,
            b"bookside-us-v1@9.service: Failed with result 'oom-kill'.\n"
            b"bookside-us-v1.socket: Deactivated successfully.\n")
        with patch.object(admin.subprocess,"run",return_value=record),patch("builtins.print") as show,\
             patch.object(admin,"worker_record",return_value=["42 download: liberate rc=1"]):
            self.assertEqual(admin.diagnose(1000),0)
        text=" ".join(str(call.args[0]) for call in show.call_args_list if call.args)
        self.assertIn("oom-kill",text)
        self.assertIn("liberate rc=1",text)
        empty=subprocess.CompletedProcess([],1,b"")
        with patch.object(admin.subprocess,"run",return_value=empty),patch("builtins.print") as show,\
             patch.object(admin,"worker_record",return_value=None):
            self.assertEqual(admin.diagnose(1000),0)
        text=" ".join(str(call.args[0]) for call in show.call_args_list if call.args)
        self.assertIn("No service records",text)
        self.assertNotIn("Worker's own record",text)

    def test_worker_record_prefers_the_private_state_path(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            private=root/"private"/admin.NAME
            private.mkdir(parents=True)
            (private/"last-run").write_text("7 download: stream complete\n")
            staging=private/"staging"
            staging.mkdir()
            (staging/"nested").mkdir()
            (staging/"nested"/"residue.m4b").write_bytes(b"x")
            real=Path
            def fake(pathlike=None,*args,**kwargs):
                return real(root/"private") if str(pathlike)=="/var/lib/private" else real(pathlike,*args,**kwargs)
            with patch.object(admin,"Path",fake):
                self.assertEqual(admin.worker_record(),["7 download: stream complete"])

    def test_update_replaces_worker_and_units_in_place(self):
        admin.install(1000,self.worker,b"fake")
        old=b"earlier worker"
        (admin.BASE/"worker.py").write_bytes(old)
        (admin.SERVICE).write_text("stale unit\n")
        helper=Path("progress.dll").read_bytes()
        key=(admin.BASE/"key.cred").read_bytes()
        with patch.object(admin,"V42_WORKER",hashlib.sha256(old).hexdigest()),patch.object(sys,"stdin") as stdin:
            stdin.buffer=io.BytesIO(self.worker+b"tampered")
            with self.assertRaises(ValueError):
                admin.update(1000)
            self.assertEqual((admin.BASE/"worker.py").read_bytes(),old)
            self.assertEqual(admin.SERVICE.read_text(),"stale unit\n")
            self.command.side_effect=None
            self.command.return_value=b""
            stdin.buffer=io.BytesIO(self.worker+helper)
            admin.update(1000)
        self.assertEqual((admin.BASE/"worker.py").read_bytes(),self.worker)
        self.assertEqual(admin.SERVICE.read_bytes(),admin.units(1000)[1][1])
        self.assertEqual(admin.SOCKET.read_bytes(),admin.units(1000)[0][1])
        self.assertEqual((admin.BASE/"key.cred").read_bytes(),key)
        self.assertFalse((admin.BASE/"progress.dll").exists())
        admin.verify(1000)
        commands=[call.args for call in admin.ctl.call_args_list]
        self.assertIn(("daemon-reload",),commands)
        self.assertIn(("restart",admin.SOCKET.name),commands)

    def test_update_refuses_while_a_service_task_runs(self):
        admin.install(1000,self.worker,b"fake")
        self.command.side_effect=None
        self.command.return_value=b"bookside-us-v1@1.service loaded active running\n"
        with patch.object(sys,"stdin") as stdin:
            stdin.buffer=io.BytesIO(self.worker+Path("progress.dll").read_bytes())
            with self.assertRaises(ValueError):
                admin.update(1000)
        self.assertEqual((admin.BASE/"worker.py").read_bytes(),self.worker)

    def test_progress_upgrade_preserves_key_and_supports_disabling(self):
        admin.install(1000,self.worker,b"fake")
        old = b"earlier worker"
        (admin.BASE/"worker.py").write_bytes(old)
        helper = Path("progress.dll").read_bytes()
        key = (admin.BASE/"key.cred").read_bytes()
        with patch.object(admin,"LEGACY_HASH",hashlib.sha256(old).hexdigest()), patch.object(sys,"stdin") as stdin:
            stdin.buffer = io.BytesIO(self.worker+b"invalid")
            with self.assertRaises(ValueError):
                admin.progress(1000,True)
            self.assertEqual((admin.BASE/"worker.py").read_bytes(),old)
            stdin.buffer = io.BytesIO(self.worker+helper)
            admin.progress(1000,True)
        self.assertEqual((admin.BASE/"progress.dll").read_bytes(),helper)
        self.assertEqual(w.HELPER_HASH,hashlib.sha256(helper).hexdigest())
        self.assertEqual((admin.BASE/"worker.py").read_bytes(),self.worker)
        admin.progress(1000,False)
        self.assertFalse((admin.BASE/"progress.dll").exists())
        self.assertEqual((admin.BASE/"key.cred").read_bytes(),key)
        admin.verify(1000)
        admin.remove(1000)

    def test_in_place_update(self):
        admin.install(1000,self.worker,b"fake")
        old_worker = b"old signed worker"
        old_helper = b"old signed helper"
        helper = Path("progress.dll").read_bytes()
        target = admin.BASE/"progress.dll"
        target.write_bytes(old_helper)
        (admin.BASE/"worker.py").write_bytes(old_worker)
        key = (admin.BASE/"key.cred").read_bytes()
        with patch.multiple(admin,V30_WORKER=hashlib.sha256(old_worker).hexdigest(),
                            V30_HELPER=hashlib.sha256(old_helper).hexdigest()), patch.object(sys,"stdin") as stdin:
            stdin.buffer = io.BytesIO(self.worker+b"tampered")
            with self.assertRaises(ValueError):
                admin.progress(1000,True)
            self.assertEqual(target.read_bytes(),old_helper)
            self.assertEqual((admin.BASE/"worker.py").read_bytes(),old_worker)
            stdin.buffer = io.BytesIO(self.worker+helper)
            admin.progress(1000,True)
        self.assertEqual(target.read_bytes(),helper)
        self.assertEqual((admin.BASE/"worker.py").read_bytes(),self.worker)
        self.assertEqual((admin.BASE/"key.cred").read_bytes(),key)
        admin.verify(1000)
