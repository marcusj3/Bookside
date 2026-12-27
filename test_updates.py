import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import main


class Updates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.root.chmod(0o700)
        self.openssl = shutil.which("openssl")
        self.key = self.root/"key"
        subprocess.run([self.openssl,"ecparam","-name","prime256v1","-genkey","-noout","-out",self.key],check=True)
        subprocess.run([self.openssl,"pkey","-in",self.key,"-pubout","-out",self.root/"update-public.pem"],check=True)
        (self.root/"package.json").write_text('{"version":"0.8.0-alpha.9"}')
        self.payload = b"sample"
        self.record = {"version":"0.8.0-alpha.10","sha256":hashlib.sha256(self.payload).hexdigest()}
        msg = f"Bookside/beta/{self.record['version']}/{self.record['sha256']}"
        sig = subprocess.check_output([self.openssl,"dgst","-sha256","-sign",self.key],input=msg.encode())
        self.record["signature"] = main.base64.b64encode(sig).decode()

    def check(self):
        with patch.object(main,"beta_file",side_effect=[json.dumps(self.record),self.payload]*2):
            return main.verified_beta(self.root,self.root,self.openssl)

    def test_public_feed(self):
        self.assertEqual(main.BETA,"https://raw.githubusercontent.com/marcusj3/Bookside/main/beta")

    def test_stable_channel_isolated(self):
        (self.root/"package.json").write_text('{"version":"0.7.8"}')
        with patch.object(main,"beta_file",return_value=json.dumps(self.record)) as fetch:
            self.assertNotIn("version",main.verified_beta(self.root,self.root,self.openssl,preview=True))
            self.assertTrue(fetch.call_args.kwargs["stable"])
        with patch("urllib.request.build_opener") as build:
            response=build.return_value.open.return_value.__enter__.return_value
            response.status=200
            response.read.return_value=b"ok"
            for ext in [".json",".zip"]:
                main.beta_file(ext,4096,stable=True)
                self.assertTrue(build.return_value.open.call_args.args[0].endswith("/stable"+ext))

    def test_stage(self):
        result = self.check()
        path = self.root/("Bookside-"+result["hash"]+".zip")
        self.assertEqual(result["file"],path.as_uri())
        self.assertEqual(path.read_bytes(),self.payload)
        self.assertEqual(path.stat().st_mode & 0o777,0o600)

    def test_modified_version(self):
        self.record["version"] = "1.0.0"
        with self.assertRaisesRegex(ValueError,"signature"):
            self.check()

    def test_modified_download(self):
        self.payload += b"other"
        with self.assertRaisesRegex(ValueError,"checksum"):
            self.check()
        self.assertFalse(list(self.root.glob("*.zip")))

    def test_no_downgrade_or_reinstall(self):
        for version in ["0.8.0-alpha.10","0.8.0-beta.1","0.8.0","0.9.0"]:
            (self.root/"package.json").write_text(json.dumps(dict(version=version)))
            self.assertNotIn("file",self.check())

    def test_unsafe_runtime(self):
        self.root.chmod(0o755)
        with self.assertRaisesRegex(ValueError,"runtime"):
            self.check()

    def test_cache_race(self):
        record = json.dumps(self.record)
        with patch.object(main,"beta_file",side_effect=[record,b"stale",record,self.payload]) as fetch:
            result = main.verified_beta(self.root,self.root,self.openssl)
        self.assertEqual(result["hash"],self.record["sha256"])
        self.assertEqual(fetch.call_count,4)
        self.assertNotEqual(fetch.call_args_list[1].args[2],fetch.call_args_list[3].args[2])

    def test_network_messages(self):
        import ssl
        from urllib.error import URLError, HTTPError
        for error,msg in [(URLError(ssl.SSLCertVerificationError()),"HTTPS"),
                          (HTTPError("private",403,"blocked",{},None),"HTTP 403"),
                          (URLError(TimeoutError()),"timed out"),(URLError("private"),"reach GitHub")]:
            with patch("urllib.request.build_opener") as build:
                build.return_value.open.side_effect=error
                with self.assertRaisesRegex(main.UpdateError,msg) as caught:
                    main.beta_file(".json",4096)
                self.assertNotIn("private",str(caught.exception))

    def test_missing_openssl(self):
        with patch.object(main,"beta_file",return_value=json.dumps(self.record)):
            with self.assertRaisesRegex(main.UpdateError,"OpenSSL"):
                main.verified_beta(self.root,self.root,"/missing/openssl")

    def test_signed_preview_never_fetches_zip(self):
        with patch.object(main,"beta_file",return_value=json.dumps(self.record)) as fetch:
            result=main.verified_beta(self.root,self.root,self.openssl,preview=True)
            self.assertEqual(result["hash"],self.record["sha256"])
            self.assertEqual(result["version"],self.record["version"])
            self.assertNotIn("file",result)
            self.assertEqual([c.args[0] for c in fetch.call_args_list],[".json"])
            self.assertFalse(list(self.root.glob("*.zip")))
            self.record["version"]="0.8.0-alpha.12"
            fetch.return_value=json.dumps(self.record)
            with self.assertRaisesRegex(main.UpdateError,"signature"):
                main.verified_beta(self.root,self.root,self.openssl,preview=True)

    def test_offer_changed(self):
        with patch.object(main,"beta_file",return_value=json.dumps(self.record)) as fetch:
            with self.assertRaisesRegex(main.UpdateError,"changed"):
                main.verified_beta(self.root,self.root,self.openssl,expected=(self.record["version"],"a"*64))
            self.assertEqual(fetch.call_count,1)


class PlaybackUpdates(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from unittest.mock import AsyncMock, MagicMock
        self.enterContext(patch.dict("sys.modules",decky=MagicMock(DECKY_PLUGIN_DIR="/plugin")))
        self.verify=self.enterContext(patch.object(main,"verified_beta",return_value={"message":"OK"}))
        self.plugin=main.Plugin()
        await self.plugin._main()
        self.pid=self.enterContext(patch.object(self.plugin.offline,"pid",return_value=None))

    async def test_check_is_independent_of_player_lock(self):
        import asyncio
        self.pid.return_value=123
        async with self.plugin.lock:
            result=await asyncio.wait_for(self.plugin.check_update(),2)
        self.assertEqual(result["message"],"OK")
        self.pid.assert_not_called()
        self.assertTrue(self.verify.call_args.kwargs["preview"])

    async def test_install_blocked_while_active_or_paused(self):
        self.pid.return_value=123
        self.assertIn("Stop",(await self.plugin.prepare_update("a","b"))["message"])
        self.verify.assert_not_called()

    async def test_player_started_during_download(self):
        self.pid.side_effect=[None,123]
        self.verify.return_value={"file":"staged"}
        result=await self.plugin.prepare_update("a","b")
        self.assertNotIn("file",result)
        self.assertEqual(self.verify.call_args.kwargs,dict(preview=False,expected=("a","b")))

    async def test_service_busy_blocks_install_but_allows_check(self):
        async with self.plugin.us_lock:
            self.assertIn("Wait", (await self.plugin.prepare_update("a","b"))["message"])
            self.verify.assert_not_called()
            self.assertEqual(await self.plugin.check_update(),{"message":"OK"})

    async def test_idle_install(self):
        self.verify.return_value={"file":"staged"}
        self.assertEqual(await self.plugin.prepare_update("a","b"),{"file":"staged"})
        self.assertEqual(self.pid.call_count,2)
