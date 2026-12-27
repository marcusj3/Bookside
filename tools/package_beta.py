"""Run from the repository root after building dist and running tests."""
import json
import os
import hashlib
from pathlib import Path
import subprocess
import sys
import zipfile

version = json.loads(Path("package.json").read_text())["version"]
dest = Path(sys.argv[1])
dest.mkdir(exist_ok=True)
archive = dest/"beta.zip"
for file,field in (("us_admin.py","ADMIN"),("us_worker.py","WORKER")):
    sha = hashlib.sha256(Path(file).read_bytes()).hexdigest()
    assert f'{field}="{sha}"' in Path("us_setup.py").read_text()
assert sha in Path("us_admin.py").read_text()
helper = hashlib.sha256(Path("progress.dll").read_bytes()).hexdigest()
assert all(helper in Path(p).read_text() for p in ("us_worker.py","us_admin.py"))
files = (
    "main.py", "helper.py", "dist/index.js", "package.json", "plugin.json", "LICENSE",
    "offline_player.py", "progress.dll", "media_keys.py", "us_setup.py", "us_admin.py",
    "us_worker.py", "update-public.pem", "THIRD_PARTY.md",
    "licenses/LGPL-2.1.txt", "licenses/React-Icons.txt", "licenses/GPL-3.0.txt",
    "licenses/React.txt", "licenses/tslib.txt",
    "py_modules/bookside_library.py",
    "py_modules/bookside_embedded.py", "py_modules/bookside_covers.py",
)
denied = [b"/users/", b"private key-----", b"github_pat_", b"ghp_", b"/private/var/folders/"]
if os.getenv("BOOKSIDE_DENYLIST"):
    denied.extend(line.strip().lower() for line in Path(os.environ["BOOKSIDE_DENYLIST"]).read_bytes().splitlines() if line.strip())
if sys.flags.optimize:
    raise RuntimeError("Verification requires Python assertions.")
with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED) as out:
    for file in files:
        name = "Bookside/"+file
        data = Path(file).read_bytes()
        if any(pattern in data.lower() for pattern in denied):
            raise ValueError(name)
        out.writestr(name,data)
with zipfile.ZipFile(archive) as out:
    assert len(out.namelist()) == len(set(files)) and not out.testzip()
    assert version.encode() in out.read("Bookside/dist/index.js")
    for name in out.namelist():
        assert out.read(name)==Path(name.removeprefix("Bookside/")).read_bytes()
record = subprocess.check_output(["swift","tools/sign.swift",str(archive),version])
(dest/"beta.json").write_bytes(record)
if "-" not in version:
    (dest/"stable.json").write_bytes(record)
    (dest/"stable.zip").write_bytes(archive.read_bytes())
