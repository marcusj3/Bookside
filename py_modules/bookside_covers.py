"""Fetch only small JPEGs from the fixed Amazon image host. No account session."""
import asyncio
import base64
import http.client
import os
import re
import stat
import tempfile
from pathlib import Path

LIMIT = 512 * 1024
HOST = "images-na.ssl-images-amazon.com"
IMAGE_ID = re.compile(r"[A-Za-z0-9+_-]{5,64}")
KEY = re.compile(r"[A-Za-z0-9]{10}")
ERRORS = (OSError, ValueError, http.client.HTTPException)


def valid(data):
    """Reject oversized, truncated and mislabelled responses before display."""
    if not 0 < len(data) <= LIMIT or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        return False
    pos = 2
    frame = False
    while pos + 4 < len(data) and data[pos] == 255:
        marker = data[pos+1]
        size = int.from_bytes(data[pos+2:pos+4], "big")
        if size < 2 or pos+2+size > len(data)-2:
            return False
        if marker in (192,193,194):
            if frame or size < 11 or data[pos+5:pos+9] != b"\x01\xf4\x01\xf4":
                return False
            frame = True
        if marker == 218:
            return frame and size >= 8
        pos += size+2
    return False


def fetch(image, context):
    if not IMAGE_ID.fullmatch(image):
        raise ValueError()
    conn = http.client.HTTPSConnection(HOST, timeout=8, context=context)
    try:
        conn.request("GET", "/images/I/"+image+"._SL500_.jpg", headers={"Accept":"image/jpeg"})
        with conn.getresponse() as response:
            if (response.status != 200 or response.headers.get_content_type() != "image/jpeg"
                    or (response.length is not None and response.length > LIMIT)):
                raise ValueError()
            data = response.read(LIMIT+1)
            if not valid(data):
                raise ValueError()
            return data
    finally:
        conn.close()


def location(root, key, create=False):
    if not root.is_absolute() or not KEY.fullmatch(key):
        raise ValueError()
    for folder in (root, root/"covers-500"):
        if create:
            folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError()
    return root/"covers-500"/(key+".jpg")


def read(root, key):
    try:
        path = location(root, key)
        if not stat.S_ISREG(path.lstat().st_mode):
            return b""
        with os.fdopen(os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK), "rb") as f:
            data = f.read(LIMIT+1)
        return data if valid(data) else b""
    except ERRORS:
        return b""


def display(root, key):
    data = read(root,key)
    return "data:image/jpeg;base64,"+base64.b64encode(data).decode() if data else ""


def store(root, key, data):
    if not valid(data):
        raise ValueError()
    path = location(root,key,True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


class Cache:
    def __init__(self):
        self.task = None
        self.status = None

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
        self.task = self.status = None

    async def start(self, root, books, context_factory, current):
        await self.stop()
        pairs = [(key,b["picture"]) for key,b in books.items() if b.get("picture")]
        if not pairs:
            return
        self.status = dict(total=len(pairs),done=0,failed=0,bytes=0,running=True)
        self.task = asyncio.create_task(self.fill(root,iter(pairs),context_factory,current))

    async def fill(self, root, pairs, context_factory, current):
        status = self.status
        try:
            context = await asyncio.to_thread(context_factory)
            connection_errors = 0
            async def worker():
                nonlocal connection_errors
                for key,image in pairs:
                    if not current():
                        return
                    try:
                        data = await asyncio.to_thread(read,root,key)
                        if not data:
                            if connection_errors >= 4:
                                raise ValueError()
                            try:
                                data = await asyncio.to_thread(fetch,image,context)
                                connection_errors = 0
                            except (OSError,http.client.HTTPException):
                                connection_errors += 1
                                raise
                            if not current():
                                return
                            await asyncio.to_thread(store,root,key,data)
                        status["bytes"] += len(data)
                    except ERRORS:
                        status["failed"] += 1
                    status["done"] += 1
            await asyncio.gather(worker(),worker())
        except (RuntimeError,*ERRORS):
            status["failed"] += status["total"] - status["done"]
            status["done"] = status["total"]
        finally:
            status["running"] = False
