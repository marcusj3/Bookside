"""Bookside. Native player with optional access to local downloads."""
from bisect import bisect_left
from collections import Counter, defaultdict
import unicodedata
import asyncio
import base64
import hashlib
import secrets
import stat
import json
import os
from pathlib import Path
import re
import shutil
import time
from urllib.parse import unquote, urlsplit

try:
    import bookside_covers
    from bookside_embedded import embedded_chapters
    from bookside_library import Catalog, _display  # Decky adds the plugin's py_modules directory.
except ModuleNotFoundError:
    from py_modules import bookside_covers
    from py_modules.bookside_embedded import embedded_chapters
    from py_modules.bookside_library import Catalog, _display  # Local development.

HOME = Path.home()
COVERS = Path(os.environ.get("XDG_CACHE_HOME") or HOME / ".cache") / "Better Audible/Covers"
ERRORS = (OSError, RuntimeError, ValueError, asyncio.TimeoutError, KeyError, TypeError)


async def run(*args):
    env = dict(os.environ, LC_ALL="C.UTF-8", PATH="/usr/bin:/bin")
    env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + env["XDG_RUNTIME_DIR"] + "/bus"
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                               stderr=asyncio.subprocess.DEVNULL, env=env)
    try:
        data,_ = await asyncio.wait_for(proc.communicate(), 5)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    if proc.returncode:
        raise RuntimeError(args[0])
    return data.decode(errors="replace").strip()


async def optional(*args):
    try:
        return await run(*args)
    except ERRORS:
        return None


def cover_root():
    migrated = imported_library()
    return migrated/"Covers" if migrated.exists() else COVERS


def cover(url):
    # Only serve local images from the player's cover cache.
    try:
        u = urlsplit(url)
        if u.scheme!="file" or u.netloc:
            return ""
        path = Path(unquote(u.path))
        if path.parent != cover_root() or path.suffix != ".image" or path.is_symlink() or not path.is_file():
            return ""
        with path.open("rb") as stream:
            data = stream.read(512*1024+1)
        if len(data)>512*1024:
            return ""
        mime = "jpeg" if data.startswith(b"\xff\xd8\xff") else "png" if data.startswith(b"\x89PNG") else ""
        if mime:
            return "data:image/"+mime+";base64,"+base64.b64encode(data).decode()
    except ERRORS:
        pass
    return ""


def streams(raw, pid):
    """Keys change when PipeWire replaces a stream. Do not trust UI-provided IDs."""
    result = {}
    for item in json.loads(raw):
        props = item.get("properties", {})
        binary = str(props.get("application.process.binary", ""))
        process = str(props.get("application.process.id", ""))
        role = str(props.get("media.role", "")).lower()
        name = str(props.get("application.name") or binary or props.get("media.name") or "").strip()
        book = process == str(pid)
        if not book and (not name or role in ("event", "notification", "phone", "communication", "filter")
                         or binary.lower() in ("steam", "steamwebhelper", "discord", "gamescope")
                         or name.lower() in ("steam", "steam web helper", "discord")):
            continue
        channels = item.get("volume")
        if not isinstance(channels,dict) or any(not isinstance(v,dict) or "value" not in v for v in channels.values()):
            continue
        values = tuple(int(v["value"]) for v in channels.values())
        if not values or min(values)<0:
            continue
        index = str(int(item["index"]))
        serial = props.get("object.serial") or item.get("client", "")
        key = f"{index}:{serial}:{process}"
        app = str(props.get("steam.appid") or props.get("application.game.id") or "")
        result[key] = dict(index=index, levels=values, book=book, pid=process, name=name[:72],
                           game=role=="game", app=app, binary=binary[:72])
    return result


def levels(position):
    # Constant volume on the favored side. Center restores the original per-channel mix.
    return min(100, 200-2*position), min(100, 2*position)


def close_levels(a,b):
    # PipeWire's conversion to the PulseAudio scale can round a channel by a few units.
    return len(a)==len(b) and all(abs(x-y)<=8 for x,y in zip(a,b))


class Mixer:
    def __init__(self):
        self.position = 50
        self.selected = ""
        self.book = ""
        self.pid = None
        self.changed = {}
        self.shapes = {}
        self.lock = asyncio.Lock()
        self.watcher = None
        self.checked = 0
        self.worker_pid = lambda: None

    async def _read(self,pid):
        raw = await run("pactl","-f","json","list","sink-inputs")
        rows = streams(raw,pid)
        self.checked = time.monotonic()
        return rows

    async def _write(self,row,values):
        await run("pactl","set-sink-input-volume",row["index"],*map(str,values))
        row["levels"] = values

    async def _restore(self,rows):
        for key,(original,last) in list(self.changed.items()):
            row = rows.get(key)
            if row and close_levels(row["levels"],last):
                await self._write(row,original)
            del self.changed[key]
        self.position = 50
        self.book = ""

    async def _validate(self,rows):
        self.shapes = {k:v for k,v in self.shapes.items() if k in rows}
        book = rows.get(self.book)
        if self.changed and (not book or not book["book"] or self.selected not in rows or
                any(k not in rows or not close_levels(rows[k]["levels"],v[1])
                    for k,v in self.changed.items())):
            await self._restore(rows)
        if self.selected not in rows or rows[self.selected]["book"]:
            self.selected = ""

    def _base(self,key,row):
        return self.changed[key][0] if key in self.changed else row["levels"]

    def _percent(self,key,rows):
        return min(100, round(max(self._base(key,rows[key]))*100/65536))

    async def volume(self,pid,side,key,value):
        if side not in ("game","book") or type(value) is not int or not 0<=value<=100 or not isinstance(key,str):
            return "Invalid level."
        async with self.lock:
            rows = await self._read(pid)
            await self._validate(rows)
            if side=="book":
                books=[k for k,r in rows.items() if r["book"]]
                if len(books)!=1:
                    return "Resume a single book first."
                target=books[0]
            else:
                if key not in rows or rows[key]["book"] or (self.selected and self.selected!=key):
                    return "Game stream changed. Select the game again."
                self.selected=target=key
            return await self._set_level(rows,target,side,value)

    async def reset_levels(self,pid,key):
        async with self.lock:
            rows=await self._read(pid)
            await self._validate(rows)
            books=[k for k,r in rows.items() if r["book"]]
            if len(books)!=1:
                return "Resume a single book first."
            if not key or key not in rows or rows[key]["book"] or (self.selected and self.selected!=key):
                return "Game stream changed. Select the game again."
            await self._restore(rows)
            self.selected=key
            await self._set_level(rows,books[0],"book",100)
            await self._set_level(rows,key,"game",100)
            return ""

    async def _set_level(self,rows,target,side,value):
        row=rows[target]
        base=self._base(target,row)
        # Anchor channel proportions so dragging through 0% doesn't flatten stereo.
        prior=self.shapes.get(target)
        if prior and len(prior[0])==len(base) and close_levels(prior[1],base):
            shape=prior[0]
        else:
            shape=base if max(base) else (1,)*len(base)
        ceiling=round(value*65536/100)
        desired=tuple(round(v*ceiling/max(shape)) for v in shape)
        gain=levels(self.position)[0 if side=="book" else 1]
        output=tuple(round(v*gain/100) for v in desired)
        if output!=row["levels"]:
            await self._write(row,output)
        self.shapes[target]=(shape,desired)
        if target in self.changed:
            self.changed[target]=(desired,output)
        return ""

    async def snapshot(self,pid):
        async with self.lock:
            try:
                rows = await self._read(pid)
                await self._validate(rows)
                books = [k for k,r in rows.items() if r["book"]]
                options = [dict(key=k,name=r["name"],game=r["game"],app=r["app"],binary=r["binary"],volume=self._percent(k,rows))
                           for k,r in rows.items() if not r["book"]]
                error = "" if len(books)==1 else ("Resume the book to find its audio." if not books else "Multiple book streams. Play just one.")
                return dict(position=self.position,selected=self.selected,options=options,error=error,
                            bookVolume=self._percent(books[0],rows) if len(books)==1 else None)
            except ERRORS:
                return dict(position=self.position,selected=self.selected,options=[],error="Audio mixer unavailable. Check pactl.")

    async def set(self,pid,key,position):
        if type(position) is not int or not 0<=position<=100 or not isinstance(key,str):
            return "Invalid mix."
        async with self.lock:
            rows = await self._read(pid)
            await self._validate(rows)
            if position==50 or self.selected!=key:
                await self._restore(rows)
            if not key and position==50:
                self.selected=""
                return ""
            if key not in rows or rows[key]["book"]:
                return "Game stream changed. Pick it again."
            self.selected=key
            if position==50:
                return ""
            books = [k for k,r in rows.items() if r["book"]]
            if len(books)!=1:
                return "Play a single book before mixing."
            self.book=books[0]
            book_gain,game_gain=levels(position)
            # Only one side is ever attenuated. Restore the other before swapping.
            target, gain = (key,game_gain) if position<50 else (self.book,book_gain)
            if self.changed and target not in self.changed:
                await self._restore(rows)
                self.book=books[0]
            row = rows[target]
            original = self.changed[target][0] if target in self.changed else row["levels"]
            adjusted=tuple(round(c*gain/100) for c in original)
            if adjusted!=row["levels"]:
                await self._write(row,adjusted)
            self.pid=pid
            self.changed[target]=(original,adjusted)
            self.position=position
            if self.watcher is None or self.watcher.done():
                self.watcher=asyncio.create_task(self._watch())
            return ""

    async def _watch(self):
        # No extra polling while the panel is open. Restore a surviving stream on exit.
        while self.changed:
            await asyncio.sleep(4)
            try:
                async with self.lock:
                    if self.changed and time.monotonic()-self.checked>=3:
                        rows = await self._read(self.pid)
                        if self.pid != self.worker_pid():
                            await self._restore(rows)
                        else:
                            await self._validate(rows)
            except ERRORS:
                continue

    async def reset(self):
        async with self.lock:
            if self.changed:
                await self._restore(await self._read(self.pid))

    async def unload(self):
        if self.watcher:
            self.watcher.cancel()
            await asyncio.gather(self.watcher,return_exceptions=True)
        try:
            await self.reset()
        except ERRORS:
            pass


def sample(pid, child=None):
    if not (child and child.pid == pid and child.returncode is None):
        raise RuntimeError("closed")
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()
    # Fields 14+15, 22, 24. Use process birth time to detect restarts.
    usec = (int(fields[11])+int(fields[12]))*1000000/os.sysconf("SC_CLK_TCK")
    return ((pid,fields[19]),time.monotonic(),usec,int(fields[21])*os.sysconf("SC_PAGE_SIZE")/1048576)


def resident_mib(pid):
    """RSS includes resident shared pages. A closed player has no process."""
    if pid is None:
        return 0
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        match = re.search(r"^VmRSS:\s+(\d+)\s+kB$", status, re.M)
        return round(int(match[1])/1024,1) if match else None
    except ERRORS:
        return None


def service_mib(report):
    """Sum current cgroup charges across live instances, including tmpfs."""
    if report is None:
        return None
    total = 0
    for block in report.strip().split("\n\n"):
        if not block.strip():
            continue
        fields = dict(line.split("=",1) for line in block.splitlines() if "=" in line)
        if fields.get("ActiveState") in ("inactive","failed"):
            continue
        value = fields.get("MemoryCurrent","")
        if not fields.get("ActiveState") or not re.fullmatch(r"[0-9]{1,20}",value) or int(value)>=2**63:
            return None
        total += int(value)
    return round(total/1048576,1)


def usage(previous, current):
    if previous is None or previous[0] != current[0] or previous[2] > current[2]:
        return None
    elapsed = current[1] - previous[1]
    if elapsed <= 0 or elapsed > 6:
        return None
    # CPU percentage of one logical CPU. Busy multicore sessions can exceed 100%.
    return (current[2] - previous[2]) / (elapsed * 10000)


MPRIS_PROXY = "/usr/bin/mpris-proxy"


async def proxy_status():
    processes = await optional("ps", "-u", str(os.getuid()), "-o", "comm=")
    if not processes:
        return "unknown"
    if "mpris-proxy" in processes.split():
        return "running"
    if not os.access(MPRIS_PROXY, os.X_OK):
        return "not found"
    return "installed, idle"


async def media_diagnostics(state):
    """Only offer a bridge test when the open player can use it."""
    if not state or not state.get("mediaKeys"):
        return "Headphone controls unavailable. Reopen the book to retry."
    if await proxy_status() == "installed, idle":
        return "Bluetooth bridge available"
    return ""


async def compatibility():
    """Only report actionable local problems. Downloads diagnose their own failures."""
    aac, demux = await asyncio.gather(optional("gst-inspect-1.0", "avdec_aac"),
                                      optional("gst-inspect-1.0", "qtdemux"))
    issues = []
    if aac is None:
        issues.append("AAC decoder · missing")
    if demux is None:
        issues.append("MP4 reader · missing")
    if not shutil.which("pactl"):
        issues.append("Audio mixer unavailable · pactl missing")
    if import_available():
        issues.append("Library migration available")
    return "\n".join(issues)


def desktop_path(label):
    return HOME/"Desktop"/f"Bookside {label}.desktop"


def desktop(action):
    import decky
    label,filename = {"import":("Library Migration","helper.py"),
                      "codecs":("Audio Codecs","helper.py"),
                      "audible":("Audible US","us_setup.py")}[action]
    script = Path(decky.DECKY_PLUGIN_DIR)/filename
    if not script.is_file() or not re.fullmatch(r"/[a-zA-Z0-9_./-]+",str(script)):
        return "Missing helper. Reinstall the Bookside ZIP."
    path = desktop_path(label)
    content = ("[Desktop Entry]\nType=Application\nName=Bookside "+label+
        "\nIcon=audio-headphones\nTerminal=false\nExec=/usr/bin/konsole --separate --hold -e /usr/bin/python3 -I "+str(script)+" "+action+"\n")
    if action=="audible":
        content=content.replace("--hold -e","-p HistoryMode=0 -e")
    try:
        with path.open("x") as out:
            out.write(content)
            os.fchmod(out.fileno(),0o700)
    except FileExistsError:
        if path.is_symlink() or not path.is_file() or path.read_text()!=content:
            return "Desktop shortcut name in use. Nothing overwritten."
    return "In Desktop Mode, open Bookside "+label+". Review the prompts there."


def data_home():
    folder = Path(os.environ.get("XDG_DATA_HOME", ""))
    return folder if folder.is_absolute() else HOME/".local/share"


def local_json(path, limit=65536):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        return {}
    try:
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except ERRORS:
        return {}


def audio_roots():
    return (HOME/"Audiobooks", HOME/"Music/Libation/Books", HOME/"Libation/Books")


def local_identity(path):
    for index, root in enumerate(audio_roots()):
        if path.is_relative_to(root):
            relative = path.relative_to(root).as_posix()
            return "local:"+relative if index==0 else f"library:{index}:"+relative
    return None


def local_files():
    """Bounded scan of audio filenames only. Never follow a folder link."""
    remaining=30000
    for root in audio_roots():
        if any(p.is_symlink() for p in (root,*root.parents) if p.is_relative_to(HOME)):
            continue
        try:
            for current,folders,names,fd in os.fwalk(root,follow_symlinks=False):
                current=Path(current)
                remaining-=1
                if remaining<0:
                    return
                folders[:]=sorted(d for d in folders if not d.startswith(".") and
                                  d.casefold() not in ("incomplete","downloads in progress","tmp","temp"))
                if len(current.relative_to(root).parts)>=10:
                    folders.clear()
                for name in sorted(names):
                    path=current/name
                    if (name.startswith(".") or path.suffix.lower() not in (".m4b",".m4a",".mp3")
                            or re.search(r"(?:^|[. _-])(?:part|partial|tmp|crdownload|incomplete)$",path.stem,re.I)):
                        continue
                    try:
                        info=os.stat(name,dir_fd=fd,follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISREG(info.st_mode) or not info.st_size:
                        continue
                    remaining-=1
                    if remaining<0:
                        return
                    yield root,path
        except OSError:
            continue


def normalized_title(title):
    return " ".join(unicodedata.normalize("NFKC",title).casefold().split()) if isinstance(title,str) else ""


def product_ids(label,known):
    tags={x.upper() for x in re.findall(r"\[([a-zA-Z0-9]{10})\]",label)}
    code=label.upper()
    if code in known or (re.fullmatch(r"B[0-9A-Z]{9}|[0-9]{9}[0-9X]",code) and any(c.isdigit() for c in code)):
        tags.add(code)
    return tags


def match_files(found,metadata):
    by_title=defaultdict(set)
    ids={asin.upper():asin for asin in found}
    for asin,info in metadata.items():
        ids[asin.upper()]=asin
        title=normalized_title(info.get("title"))
        if title:
            by_title[title].add(asin)
    paths=list(local_files())
    siblings=Counter(path.parent for _,path in paths)
    candidates=[]
    for root,path in paths:
        stem=path.stem
        parent=path.parent.name if path.parent!=root else ""
        file_ids=product_ids(stem,ids)
        tags=file_ids | product_ids(parent,ids)
        match=None
        # Chapter exports may all carry the same ASIN. Never treat one as the full book.
        split=re.search(r"\[[a-zA-Z0-9]{10}\]\s*-\s*(?:\d+|chapter\b|part\b)",stem,re.I)
        if len(tags)==1 and not split and (file_ids or siblings[path.parent]==1):
            match=ids.get(next(iter(tags)))
        if not tags:
            choices=by_title.get(normalized_title(stem),set())
            if len(choices)==1:
                match=next(iter(choices))
        candidates.append((match,bool(tags),path))
    exact=Counter(k for k,tagged,_ in candidates if k and tagged)
    titles=Counter(k for k,tagged,_ in candidates if k and not tagged)
    for key,tagged,path in candidates:
        if key and ((tagged and exact[key]==1) or (not tagged and not exact[key] and titles[key]==1)):
            if key not in found:
                found[key]=(metadata[key]["title"],path)
        else:
            found["local:"+str(path.relative_to(HOME))]=(path.stem[:180],path)


def downloads(metadata=None,remote=None):
    metadata={} if metadata is None else metadata
    try:
        found=cached_downloads(metadata)
    except ERRORS:
        found={}
    for asin,details in (remote or {}).items():
        cached=metadata.get(asin,{})
        if asin not in found or not cached:
            # An Audible refresh supplies no listening date. Retain the local one.
            metadata[asin]={**cached,**details}
            if not details.get("author") and cached.get("author"):
                metadata[asin]["author"]=cached["author"]
        elif not cached.get("author") and details.get("author"):
            metadata[asin]={**cached,"author":details["author"]}
        if details.get("series"):
            metadata[asin].update(series=details["series"],number=details.get("number",""))
    match_files(found,metadata)
    return found


def imported_library():
    return data_home()/"bookside/imported"


def import_available():
    # Never suggest migration again for a library already copied to Bookside.
    return (not imported_library().exists() and
            (data_home()/"Better Audible/Accounts/last-account").is_file())


def current_account():
    try:
        migrated = imported_library()
        if migrated.is_symlink() or migrated.parent.is_symlink():
            return None
        root = (migrated if migrated.exists() else data_home()/"Better Audible")/"Accounts"
        pointer = root/"last-account"
        if root.parent.is_symlink() or root.is_symlink() or pointer.is_symlink() or not pointer.is_file() or pointer.stat().st_size>128:
            return None
        key = pointer.read_text().strip()
        if not re.fullmatch("[0-9a-fA-F]{64}",key):
            return None
        return root/key
    except ERRORS:
        return None


def cached_downloads(metadata=None):
    account = current_account()
    if not account:
        return {}
    key = account.name
    books = account/"Books"
    if account.is_symlink():
        return {}
    library = local_json(account/"library.json",64*1024*1024)
    if library.get("account_key") != key or not isinstance(library.get("items"),list):
        return {}
    files = {}
    if not books.is_symlink() and books.is_dir():
        for path in books.iterdir():
            if (path.suffix in (".m4b",".m4a") and re.fullmatch("[A-Za-z0-9]{10}",path.stem)
                    and not path.is_symlink() and path.is_file() and path.stat().st_size>0):
                if path.stem not in files or path.suffix==".m4b":
                    files[path.stem]=path
    found = {}
    listened = library.get("listened")
    for item in library["items"]:
        if not isinstance(item,dict) or item.get("status") not in (None,"Active"):
            continue
        asin = item.get("asin")
        if not isinstance(asin,str) or not re.fullmatch("[A-Za-z0-9]{10}",asin):
            continue
        title = item.get("title")
        title = title[:180] if isinstance(title,str) and title.strip() else "Downloaded book"
        if asin in files:
            found[asin]=(title,files[asin])
        if metadata is not None:
            authors = item.get("authors")
            names = [a["name"] for a in authors[:6] if isinstance(a,dict)
                     and isinstance(a.get("name"),str)] if isinstance(authors,list) else []
            minutes = item.get("runtime_length_min")
            metadata[asin] = dict(title=title,author=", ".join(names),status="Active",
                duration=minutes*60 if type(minutes) is int and 0<minutes<1000000 else None,
                listened=listened.get(asin) if isinstance(listened,dict) else None)
    return found


def bookmark_path(path):
    identity = local_identity(path) or path.parent.parent.name+":"+path.stem
    return data_home()/"bookside/offline"/(hashlib.sha256(os.fsencode(identity)).hexdigest()+".json")


def progress_for(path):
    # Browsing must not create directories, write progress or open audio files.
    bookmark = bookmark_path(path)
    if bookmark.parent.parent.is_symlink() or bookmark.parent.is_symlink() or bookmark.is_symlink():
        return {}
    source = bookmark
    saved = local_json(bookmark)
    resume = saved.get("seconds")
    if resume is None and local_identity(path) is None:
        folder = path.parent.parent/"Positions"
        source = folder/(path.stem+".json")
        if folder.is_symlink() or source.is_symlink():
            return {}
        millis = local_json(source).get("millis")
        resume = millis/1000 if type(millis) in (int,float) and 0<=millis<1e11 else None
    if type(resume) not in (float,int) or not 0<=resume<1e8:
        return {}
    mark = {"seconds":resume,"updated":source.stat().st_mtime}
    if source == bookmark and saved.get("finished") is True and resume == 0:
        mark["finished"] = True
    return mark


# Alpha.18 stored browser imports separately from all audio and player state.
_SAMPLE_PAIRS = {("Midnight on the Ferry","Ana Sol"),("Signal Hill","François Bell")}


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate fields")
    return result


def sample_cleanup(remove=False):
    """Inspect a single legacy file. Modify it only on explicit request."""
    import tempfile
    folder = data_home()/"bookside"
    path = folder/"imported-titles-v1.json"
    try:
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o022:
            return 0
        before = path.lstat()
    except FileNotFoundError:
        return 0
    if (not stat.S_ISREG(before.st_mode) or before.st_uid!=os.getuid() or before.st_nlink!=1
            or before.st_mode&0o077 or not 0<before.st_size<=2*1024*1024):
        return 0
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        if not os.path.samestat(before,os.fstat(fd)):
            return 0
        raw=f.read(before.st_size+1)
    if len(raw)!=before.st_size:
        return 0
    doc=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_fields)
    if (type(doc)!=dict or set(doc)!={"format","version","books"} or doc["format"]!="bookside-titles"
            or type(doc["version"])!=int or doc["version"]!=1 or type(doc["books"])!=list
            or not 1<=len(doc["books"])<=1000):
        return 0
    keep=[]
    for book in doc["books"]:
        if type(book)!=dict or set(book)!={"title","author"} or not all(type(v)==str for v in book.values()):
            return 0
        if (book["title"],book["author"]) not in _SAMPLE_PAIRS:
            keep.append(book)
    count=len(doc["books"])-len(keep)
    if not remove or not count:
        return count
    temp=None
    try:
        if keep:
            doc["books"]=keep
            with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
                temp=Path(f.name)
                f.write(json.dumps(doc,ensure_ascii=False).encode())
                f.flush()
                os.fsync(f.fileno())
        current=path.lstat()
        if not os.path.samestat(before,current) or before.st_ctime_ns!=current.st_ctime_ns:
            raise ValueError("List changed")
        if keep:
            temp.replace(path)
        else:
            path.unlink()
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return count


US_SOCKET = Path("/run/bookside-us-v1.sock")


def us_endpoint():
    try:
        info = US_SOCKET.lstat()
        if (os.getuid()!=0 and stat.S_ISSOCK(info.st_mode) and info.st_uid==os.getuid()
                and stat.S_IMODE(info.st_mode)==0o600):
            return (info.st_dev,info.st_ino,info.st_ctime_ns)
    except OSError:
        pass
    return None


def us_refresh(endpoint):
    import socket
    import struct
    if not endpoint or endpoint != us_endpoint():
        raise ValueError()
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(275)
        client.connect(str(US_SOCKET))
        _,uid,_ = struct.unpack("3i",client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if uid!=0:
            raise ValueError()
        client.sendall(b"REFRESH")
        with client.makefile("rb") as stream:
            raw=stream.read(16*1024*1024+1)
    if len(raw)>16*1024*1024 or endpoint!=us_endpoint():
        raise ValueError()
    result=json.loads(raw,object_pairs_hook=_unique_fields)
    if result=={"error":"scan"}:
        return None
    if type(result)!=dict or set(result)!={"books"}:
        raise ValueError()
    books=result["books"]
    if type(books)!=dict or not 0<len(books)<=20000:
        raise ValueError()
    metadata={}
    for asin,row in books.items():
        if (not re.fullmatch("[A-Za-z0-9]{10}",asin) or type(row)!=list or len(row) not in (3,5,6)
                or not _display(row[0]) or type(row[1])!=str or type(row[2])!=int or not 0<=row[2]<60000000):
            raise ValueError()
        metadata[asin]=dict(status="Active",title=_display(row[0]),author=_display(row[1]),duration=row[2])
        if len(row)==6:
            if type(row[5]) is not str or not bookside_covers.IMAGE_ID.fullmatch(row[5]):
                raise ValueError()
            metadata[asin]["picture"] = row[5]
        if len(row)==5 or (len(row)==6 and row[3:5]!=["",""]):
            if (not _display(row[3]) or type(row[4]) is not str
                    or (row[4] and not re.fullmatch(r"\d{1,6}(?:\.\d{1,4})?",row[4]))):
                raise ValueError()
            metadata[asin].update(series=_display(row[3]),number=row[4])
    return metadata


class DownloadError(ValueError):
    """A classified download failure, carried as a short code."""


DOWNLOAD_ERRORS = {
    "scan": "The Audible service could not scan your library. Refresh Audible and try again.",
    "denied": "Audible declined this title or it is not in your US library. Wait a day or check it on another device first.",
    "protected": "This title uses protection Bookside cannot remove.",
    "download": "The download failed. Check storage and connection, then try again.",
    "timeout": "The download ran out of time and was stopped. Try again on Wi-Fi.",
    "offline": "The Audible service is not running. Reopen Bookside Audible US in Desktop Mode and retry.",
    "closed": "The Audible service closed the request. Retry, or update it in place in Desktop Mode.",
    "busy": "A Libation service task is already running. Wait a few minutes for it to finish, then Refresh My Library.",
    "interrupted": "The download was interrupted. Check Wi-Fi, then try again.",
    "storage": "Not enough free storage for this book. Free up space and try again.",
    "exists": "A file for this title already exists. Refresh My Library and remove it first.",
    "folder": "The Music/Libation/Books folder is missing or not writable.",
    "changed": "The Audible service changed during the download. Refresh Audible and try again.",
    "invalid": "The Audible service sent an unexpected reply. Reinstall it in Desktop Mode.",
}

SERVICE_DIR = Path("/etc/bookside-us-v1")
SERVICE_UNIT = Path("/etc/systemd/system/bookside-us-v1@.service")


def service_download_capable():
    """True when the installed Libation worker understands download requests."""
    try:
        worker = (SERVICE_DIR/"worker.py").read_bytes()
    except OSError:
        return None
    return b"GETD001" in worker


def service_runtime_cap():
    """Per-request unit cap in seconds. Downloads need the raised alpha.37 value."""
    try:
        unit = SERVICE_UNIT.read_text()
    except OSError:
        return None
    match = re.search(r"(?m)^RuntimeMaxSec=(\d+)s$", unit)
    return int(match.group(1)) if match else None


def download_storage_check():
    """Writable book folder and free space on the partition that holds it."""
    try:
        folder = audio_roots()[1]
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder/".bookside-check"
        probe.unlink(missing_ok=True)
        with probe.open("xb") as stream:
            stream.write(b"")
        probe.unlink()
        return folder, shutil.disk_usage(folder).free
    except OSError:
        return None, None


def service_last_exit():
    """systemd's verdict for the most recent Libation service run, or None."""
    import subprocess
    try:
        log = subprocess.run(["/usr/bin/journalctl","--no-pager","-o","cat","-n","8",
                              "-u","bookside-us-v1@*.service"],
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=6).stdout.decode(errors="replace")
    except (OSError,subprocess.SubprocessError):
        return None
    for line in reversed(log.splitlines()):
        match = re.search(r"Failed with result '([^']+)'",line)
        if match and match.group(1):
            return match.group(1)
        if "Deactivated successfully" in line:
            return "clean exit"
    return None


def service_instance_running():
    """True while a Libation service task (refresh or download) is still active."""
    import subprocess
    try:
        listing = subprocess.run(["/usr/bin/systemctl","list-units","bookside-us-v1@*.service",
                                  "--all","--no-legend","--plain","--no-pager"],
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=6).stdout.decode(errors="replace")
    except (OSError,subprocess.SubprocessError):
        return None
    return bool(re.search(r"(?m)^\S+\s+\S+\s+(?:activating|active)\s",listing))


def us_status(endpoint):
    """The current download's staged byte count, or None when the service is idle."""
    import socket
    import struct
    if not endpoint or endpoint != us_endpoint():
        return None
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(30)
        try:
            client.connect(str(US_SOCKET))
        except OSError:
            return None
        _,uid,_ = struct.unpack("3i",client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if uid!=0 or endpoint!=us_endpoint():
            return None
        client.sendall(b"STATUS0")
        with client.makefile("rb") as stream:
            raw=stream.read(512)
    try:
        reply=json.loads(raw,object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        return None
    if type(reply)!=dict or set(reply)!={"bytes"} or type(reply["bytes"]) is not int or not 0<=reply["bytes"]<2**40:
        return None
    return reply["bytes"]


def us_download(endpoint, asin, title, folder):
    """Stream one requested Audible download into the library folder."""
    import socket
    import struct
    if not endpoint or endpoint != us_endpoint() or not re.fullmatch("[A-Z0-9]{10}", asin):
        raise DownloadError("changed")
    label = " ".join((_display(title) or asin).split())[:120]
    if folder.is_symlink() or any(parent.is_symlink() for parent in folder.parents
                                 if parent != HOME and parent.is_relative_to(HOME)):
        raise DownloadError("folder")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o022:
            raise DownloadError("folder")
    except OSError:
        raise DownloadError("folder") from None
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(3540)
        try:
            client.connect(str(US_SOCKET))
        except OSError:
            raise DownloadError("offline") from None
        _,uid,_ = struct.unpack("3i",client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if uid!=0 or endpoint!=us_endpoint():
            raise DownloadError("changed")
        client.sendall(b"GETD001"+asin.encode())
        header=bytearray()
        while not header.endswith(b"\n"):
            try:
                chunk=client.recv(1)
            except OSError:
                raise DownloadError("interrupted") from None
            if not chunk:
                if not header:
                    raise DownloadError("closed")
                # The reply is complete but lacks the newline older service
                # versions never sent. Accept it instead of calling it closed.
                break
            header.extend(chunk)
            if len(header)>512:
                raise DownloadError("invalid")
        if endpoint!=us_endpoint():
            raise DownloadError("changed")
        try:
            reply=json.loads(bytes(header),object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            raise DownloadError("invalid") from None
        if type(reply)!=dict:
            raise DownloadError("invalid")
        if set(reply)=={"error"}:
            if type(reply.get("error"))==str and reply["error"] in DOWNLOAD_ERRORS:
                return reply["error"]
            raise DownloadError("invalid")
        rows=reply.get("files")
        if (set(reply)!={"files"} or type(rows)!=list or not 1<=len(rows)<=4
                or any(type(row)!=list or len(row)!=2 or row[0] not in (".m4b",".m4a",".mp3")
                       or type(row[1])!=int or not 0<row[1]<=4096*1024*1024 for row in rows)
                or sum(row[1] for row in rows)>5120*1024*1024):
            raise DownloadError("invalid")
        import tempfile
        parts=[]
        saved=[]
        owned={}
        def rollback():
            for path,identity in owned.items():
                try:
                    if os.path.samestat(identity,path.lstat()):
                        path.unlink()
                except OSError:
                    pass
        try:
            for index,(ext,size) in enumerate(rows):
                try:
                    with tempfile.NamedTemporaryFile(dir=folder,prefix=".bookside-",delete=False) as stream:
                        part=Path(stream.name)
                        owned[part]=os.fstat(stream.fileno())
                        parts.append(part)
                        left=size
                        while left:
                            try:
                                block=client.recv(min(1024*1024,left))
                            except OSError:
                                raise DownloadError("interrupted") from None
                            if not block:
                                raise DownloadError("interrupted")
                            stream.write(block)
                            left-=len(block)
                except OSError:
                    raise DownloadError("storage") from None
            for index,(ext,size) in enumerate(rows):
                final=folder/(f"[{asin}] {label}{ext}" if not index
                              else f"[{asin}] {label} ({index+1}){ext}")
                # Publish without overwriting a file created during the transfer.
                try:
                    part=parts[index]
                    os.link(part,final,follow_symlinks=False)
                    owned[final]=owned[part]
                    part.unlink()
                    del owned[part]
                except FileExistsError:
                    raise DownloadError("exists") from None
                except OSError:
                    raise DownloadError("storage") from None
                saved.append(final)
        except BaseException:
            rollback()
            raise
    if endpoint!=us_endpoint():
        rollback()
        raise DownloadError("changed")
    return saved


def audio_identity(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def removable_audio(snapshot, handle, remote, account):
    key = snapshot.key_for(handle)
    if not key or current_account() != account:
        return None
    entry = snapshot.resolve(handle, downloads(None, remote))
    if not entry:
        return None
    path = entry[1]
    roots = audio_roots() + ((account/"Books",) if account else ())
    if (not path.is_absolute() or ".." in path.parts
            or not any(path.is_relative_to(root) for root in roots)
            or path.suffix.lower() not in (".m4b", ".m4a", ".mp3")
            or any(parent.is_symlink() for parent in path.parents if parent != HOME and parent.is_relative_to(HOME))):
        return None
    identity = audio_identity(path)
    if identity and identity == snapshot.audio_ids.get(key):
        return path
    return None


def library_snapshot(remote=None):
    metadata = {}
    found = downloads(metadata,remote)
    progress = {}
    audio_ids = {}
    for key,(_,path) in found.items():
        try:
            audio_ids[key] = audio_identity(path)
            mark = progress_for(path)
            listened = metadata.get(key,{}).get("listened")
            if not bookmark_path(path).exists() and type(listened) is int and 0 < listened < 10**11:
                mark["updated"] = max(mark.get("updated",0),listened)
            progress[key] = mark
        except ERRORS:
            continue
    catalog=Catalog(found,metadata=metadata,progress=progress)
    catalog.audio_ids = audio_ids
    try:
        catalog.samples=sample_cleanup()
    except (OSError,ValueError,RecursionError):
        catalog.samples=0
    return catalog


def library_cover(key):
    # After a cold offline start a downloaded book can have only its filename.
    # Use its bracketed identifier for cached art only, never for account actions.
    if key and key.startswith("local:"):
        match = re.match(r"^\[([A-Z0-9]{10})\] ",Path(key[6:]).name)
        return bookside_covers.display(data_home()/"bookside",match[1]) if match else ""
    if key and bookside_covers.KEY.fullmatch(key):
        image = bookside_covers.display(data_home()/"bookside",key)
        if image:
            return image
    folder = cover_root()
    if not folder.is_absolute() or not key or key.startswith("local:") or folder.is_symlink() or folder.parent.is_symlink() or folder.parent.parent.is_symlink():
        return ""
    return cover((folder/(key+".image")).as_uri()) if re.fullmatch("[A-Za-z0-9]{10}",key) else ""


def resume_info(path):
    base = data_home()/"bookside"
    base.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    for folder in (base, base/"offline"):
        if folder.is_symlink():
            raise ValueError("invalid bookmark directory")
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o022:
            raise ValueError("unsafe bookmark directory")
    bookmark = bookmark_path(path)
    if bookmark.is_symlink():
        raise ValueError("invalid bookmark")
    return progress_for(path).get("seconds",0),bookmark


def cached_markers(path):
    """Read only the selected download's local chapter index."""
    if path.parent.name != "Books" or not re.fullmatch("[A-Za-z0-9]{10}", path.stem):
        return []
    account = path.parent.parent
    folder = account/"Chapters"
    if account != current_account() or account.is_symlink() or folder.is_symlink():
        return []
    entries = local_json(folder/(path.stem+".json"), 4*1024*1024).get("chapters")
    markers = {}

    def visit(nodes, depth=0):
        if depth > 16 or not isinstance(nodes,list):
            return
        for node in nodes:
            if not isinstance(node,dict):
                continue
            start = node.get("start_offset_ms")
            if type(start) is int and 0 <= start < 10**11:
                title = node.get("title")
                # More specific children win over a part heading at the same time.
                if start not in markers or (isinstance(title,str) and title.strip()):
                    markers[start] = title
            visit(node.get("chapters"),depth+1)

    visit(entries)
    return sorted(markers.items()) if len(markers) <= 8192 else []


def chapter_markers(path, fd):
    try:
        cached = cached_markers(path)
    except (OSError, ValueError, RecursionError, OverflowError):
        cached = []
    if len(cached) > 1:
        return cached
    embedded = embedded_chapters(fd)
    return embedded if len(embedded) > len(cached) else cached


def remaining_time(markers, state):
    """Round up once, using exact media timestamps and speed in tenths."""
    pos = state.get("position_ms",state["position"]*1000)
    duration = state.get("length_ms",state["length"]*1000)
    index = bisect_left(markers,(pos+1,))
    end = min(duration,markers[index][0]) if index<len(markers) else duration
    unit = 100*state.get("speed",10)
    def left(boundary):
        return (max(0,boundary-pos)+unit-1)//unit
    return dict(bookLeft=left(duration),chapterLeft=left(end))


def chapter_view(markers, state):
    """Project absolute time for Decky only. Never adjust worker seeks or bookmarks."""
    pos = state.get("position_ms",state["position"]*1000)
    duration = state.get("length_ms",state["length"]*1000)
    count = bisect_left(markers,(duration,))
    index = bisect_left(markers,(pos+1,),0,count)-1
    if index < 0:
        return dict(chapter="Opening" if count else "",
                    length=max(1,(markers[0][0]+999)//1000) if count else state["length"],
                    position=state["position"])
    start,title = markers[index]
    end = markers[index+1][0] if index+1 < count else duration
    title = _display(title)
    return dict(chapter=title or f"Chapter {index+1}",
                position=max(0,(pos-start)//1000),length=max(1,(end-start+999)//1000))


PROGRESS_HELPER = Path("/etc/bookside-us-v1/progress.dll")


def progress_endpoint():
    try:
        info = PROGRESS_HELPER.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022:
            endpoint = us_endpoint()
            if endpoint:
                return endpoint, info.st_ino, info.st_ctime_ns
    except OSError:
        pass
    return None


def old_progress_helper():
    try:
        return (PROGRESS_HELPER.stat().st_size <= 65536 and
                hashlib.sha256(PROGRESS_HELPER.read_bytes()).hexdigest() ==
                "03cc14a51263fcd0af39d6a6c14311ce0c11d97541e959edf8347acb4755ae84")
    except OSError:
        return False


def progress_id(key, path):
    # Even a unique title match is insufficient for writing another device's position.
    if not isinstance(key, str) or not re.fullmatch("[A-Z0-9]{10}", key):
        return None
    tags = product_ids(path.stem, {key}) | product_ids(path.parent.name, {key})
    return key if tags == {key} else None


def verified_play_key(key, path, allow_saved):
    """Remember only explicit catalog matches, bound to the file and service install."""
    if local_identity(path) is None or not progress_endpoint():
        return key
    try:
        identity = audio_identity(path)
        if not identity:
            return key
        helper = PROGRESS_HELPER.lstat()
        _, bookmark = resume_info(path)
        record = bookmark.with_suffix(".match")
        if record.is_symlink():
            return key
        # Keep the verified ID out of the marker. A filename alone never authorizes sync.
        def marker(asin):
            return hashlib.sha256(repr((asin,identity,helper.st_ino,helper.st_ctime_ns)).encode()).digest()
        if progress_id(key,path):
            import tempfile
            with tempfile.NamedTemporaryFile(dir=record.parent,delete=False) as f:
                temp = Path(f.name)
                f.write(marker(key))
            temp.replace(record)
        elif allow_saved and key.startswith("local:") and record.is_file() and record.stat().st_size==32:
            ids = product_ids(path.stem,{}) | product_ids(path.parent.name,{})
            if len(ids)==1:
                asin = ids.pop()
                if progress_id(asin,path) and record.read_bytes()==marker(asin):
                    return asin
    except ERRORS:
        pass
    return key


SYNC_ERRORS = {
    "P20":"Cannot open the encrypted profile",
    "P21":"Could not initialize the Audible session",
    "P22":"Library book lookup failed",
    "P23":"Audio metadata request failed",
    "P24":"Cloud position lookup failed",
    "P25":"Cannot verify cloud position or timestamp",
    "P26":"Book metadata incomplete",
    "P27":"Audible denied access to a sync request",
    "P28":"Request limit reached. Try again later",
    "P29":"Cannot connect to Audible",
    "P30":"Progress request timed out",
    "P31":"Progress helper could not run",
    "P32":"Could not save the updated session",
    "P33":"Isolated service setup failed",
    "P34":"No valid reply from the progress service",
    "P35":"Progress service connection failed",
}


def send_progress(endpoint, asin, ms, length, since, allow_rewind=False):
    import struct
    if not 0 < ms < length < 10**11 or not 0 < since <= int(time.time()*1000):
        return "failed"
    return position_rpc(endpoint, asin, b"SYNC002" if allow_rewind else b"SYNC001",
                        struct.pack("!QQQ", ms, length, since))


def position_rpc(endpoint, asin, operation=b"READ001", payload=b""):
    import socket
    import struct
    if not endpoint or progress_endpoint() != endpoint or not re.fullmatch("[A-Z0-9]{10}", asin):
        return "failed"
    reading = operation == b"READ001"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(12 if reading else 85)
        client.connect(str(US_SOCKET))
        _, uid, _ = struct.unpack("3i",client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if uid != 0 or progress_endpoint() != endpoint:
            return "failed"
        client.sendall(operation + asin.encode() + payload)
        with client.makefile("rb") as stream:
            try:
                result = json.loads(stream.read(129), object_pairs_hook=_unique_fields)
            except (ValueError, RecursionError):
                return "P34"
    if reading and type(result) == dict and set(result) == {"resume"}:
        row = result["resume"]
        if type(row) == list and len(row) == 3 and all(type(v) == int for v in row):
            ms, duration, updated = row
            if (0 <= ms < duration < 10**11 and 0 <= updated <= time.time_ns()//1_000_000 + 60000
                    and (updated or not ms) and endpoint == progress_endpoint()):
                return row
        return "P34"
    if type(result) == dict and set(result) == {"sync"} and type(result["sync"]) is str:
        code = result["sync"]
        if code in SYNC_ERRORS or code in ("mismatch", "failed") or (
                not reading and code in ("saved", "conflict", "unconfirmed")):
            return code
    return "P34"


class ProgressSync:
    """Serialize position writes with refresh. Only keep pending events in memory."""
    messages = {
        **{k: f"Audible · {v} [{k}]" for k,v in SYNC_ERRORS.items()},
        "saved": "Audible · position confirmed",
        "failed": "Audible unavailable · retry on pause, stop or Refresh Audible",
        "unconfirmed": "Audible · position unconfirmed",
        "conflict": "Audible · newer or further position kept",
        "mismatch": "Audible · edition or duration mismatch",
    }

    def __init__(self, lock):
        self.lock = lock
        self.pending = {}
        self.tasks = {}
        self.current = None
        self.message = ""

    def attach(self, key, path):
        endpoint = progress_endpoint()
        if endpoint and old_progress_helper():
            self.current = None
            self.message = "Desktop Mode → Bookside Audible US → Update Audible progress sync"
            return None
        asin = progress_id(key, path)
        self.current = (endpoint, asin) if endpoint and asin else None
        self.message = ("Audible · sync on pause or stop" if self.current else
                        "Local only · no verified book ID" if endpoint else "")
        if self.current:
            target = self.current
            return lambda *event: self.queue(target, event)
        return None

    async def pull(self):
        target = self.current
        if not target:
            return None
        async def fetch():
            async with self.lock:
                return await asyncio.to_thread(position_rpc, *target)
        try:
            if hashlib.sha256(PROGRESS_HELPER.read_bytes()).hexdigest() == (
                    "087366514dd0c34d3df3097c474a72ac8524fd64e63b1c57a026669b0f246eca"):
                self.message = "One-way only · update progress sync in Bookside Audible US"
                return None
            result = await asyncio.wait_for(fetch(), 12)
        except asyncio.TimeoutError:
            result = "P30"
        except ERRORS:
            result = "P35"
        if type(result) == list:
            return result
        self.message = "Local resume · " + self.messages.get(result, self.messages["P34"])
        return None

    def queue(self, target, event):
        if not 0 < event[0] < event[1] < 10**11 or target[0] != progress_endpoint():
            return
        self.pending[target] = event
        if target == self.current:
            self.message = "Audible · checking position…"
        if target not in self.tasks:
            self.tasks[target] = asyncio.create_task(self.flush(target))

    async def flush(self, target):
        try:
            while target in self.pending:
                async with self.lock:
                    event = self.pending[target]
                    try:
                        result = await asyncio.to_thread(send_progress, *target, *event)
                    except ERRORS:
                        result = "P35"
                if event != self.pending.get(target):
                    continue
                if result not in SYNC_ERRORS and result != "failed":
                    self.pending.pop(target)
                if target == self.current:
                    self.message = self.messages[result]
                break
        finally:
            self.tasks.pop(target, None)

    def retry(self):
        for target, event in list(self.pending.items()):
            if target[0] != progress_endpoint():
                self.pending.pop(target, None)
            else:
                self.queue(target, event)


class PositionPipe:
    """An event-only pipe keeps headset pauses independent of the Decky panel."""
    def __init__(self, submit):
        self.loop = asyncio.get_running_loop()
        self.submit = submit
        self.reader, self.writer = os.pipe()
        os.set_blocking(self.reader, False)
        os.set_blocking(self.writer, False)
        self.loop.add_reader(self.reader, self.drain)

    def drain(self):
        if self.reader is None:
            return
        import struct
        while True:
            try:
                data = os.read(self.reader, 24)
            except BlockingIOError:
                return
            if len(data) != 24:
                self.loop.remove_reader(self.reader)
                os.close(self.reader)
                self.reader = None
                return
            self.submit(*struct.unpack("!QQQ", data))


class Offline:
    def __init__(self):
        self.proc = None
        self.bridge_task = None
        self.events = None
        self.auto_bridge = False
        self.markers = []
        self.title = ""
        self.library_key = None
        self.author = self.cover_id = self.image = ""
        self.error = ""
        self.lock = asyncio.Lock()

    def pid(self):
        if self.proc and self.proc.returncode is None:
            return self.proc.pid
        return None

    @staticmethod
    async def _watch_bridge(worker, bridge):
        try:
            await worker.wait()
        finally:
            if bridge.returncode is None:
                try:
                    bridge.terminate()
                    await asyncio.wait_for(bridge.wait(), 2)
                except asyncio.TimeoutError:
                    if bridge.returncode is None:
                        try:
                            bridge.kill()
                        except ProcessLookupError:
                            pass
                    await bridge.wait()
                except ProcessLookupError:
                    pass

    @staticmethod
    def bridge_preference():
        return data_home() / "bookside" / "offline" / "auto-bluetooth-bridge"

    async def set_auto_bridge(self, enabled):
        if not self.pid():
            return "Open a local book first."
        marker = self.bridge_preference()
        try:
            if enabled and not self.auto_bridge:
                marker.touch(mode=0o600, exist_ok=False)
            elif not enabled:
                marker.unlink(missing_ok=True)
        except OSError:
            return "Could not save Bluetooth preferences."
        self.auto_bridge = enabled
        if enabled:
            if self.bridge_task and not self.bridge_task.done():
                return "Auto-start on. Bookside’s bridge is already active."
            return "Auto-start on. " + await self.test_bridge()
        # Only our own child is ever stopped. Leave system-managed proxies alone.
        if self.bridge_task:
            self.bridge_task.cancel()
            await asyncio.gather(self.bridge_task, return_exceptions=True)
            self.bridge_task = None
        return "Auto-start off."

    async def restore_bridge(self, state):
        marker = self.bridge_preference()
        self.auto_bridge = marker.is_file() and not marker.is_symlink()
        if not self.auto_bridge:
            return
        # Worker startup can precede asynchronous session-bus registration.
        for delay in (0.1, 0.2, 0.4, 0.8, 1.5):
            if state.get("mediaKeys"):
                break
            if not self.pid():
                return
            await asyncio.sleep(delay)
            state = await self.request("status")
        if state.get("mediaKeys"):
            await self.test_bridge()

    async def test_bridge(self):
        worker = self.proc
        if not self.pid() or not (await self.request("status")).get("mediaKeys"):
            return "Start a local book and check headphone registration first."
        async with self.lock:
            if self.bridge_task and not self.bridge_task.done():
                return "Bridge test already attempted. Stop the book to reset."
            status = await proxy_status()
            if status != "installed, idle":
                return "Bridge test skipped. BlueZ mpris-proxy · " + status
            if worker is not self.proc or not self.pid():
                return "Start a local book first."
            runtime = f"/run/user/{os.getuid()}"
            env = dict(PATH="/usr/bin:/bin", XDG_RUNTIME_DIR=runtime,
                       DBUS_SESSION_BUS_ADDRESS="unix:path="+runtime+"/bus", LC_ALL="C.UTF-8")
            try:
                bridge = await asyncio.create_subprocess_exec(
                    MPRIS_PROXY, env=env, stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            except OSError:
                return "SteamOS could not start the Bluetooth bridge."
            self.bridge_task = asyncio.create_task(self._watch_bridge(worker, bridge))
            await asyncio.sleep(0.35)
            if bridge.returncode is not None:
                return "Bluetooth bridge exited. Reopen Performance & settings."
            return ("Bridge started for this book. Try play/pause, then reopen Performance & settings. "
                    "Stop offline playback to end the test.")

    async def stop(self):
        async with self.lock:
            proc = self.proc
            if not proc:
                return
            if proc.returncode is None:
                proc.stdin.close()
                try:
                    await asyncio.wait_for(proc.wait(),3)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
            if self.bridge_task:
                await self.bridge_task
                self.bridge_task = None
            if self.events:
                self.events.drain()
                self.events = None
            self.proc = None

    async def request(self, command):
        async with self.lock:
            proc = self.proc
            if not proc:
                return {}
            try:
                if command:
                    proc.stdin.write((command+"\n").encode())
                    await proc.stdin.drain()
                raw = await asyncio.wait_for(proc.stdout.readline(),16 if not command else 8)
                if not raw:
                    return {}
                state = json.loads(raw)
                if "error" in state:
                    self.error = state["error"]
                    return {}
                return state
            except ERRORS:
                self.error = "Offline player unavailable. Check local audio support."
                proc.stdin.close()
                return {}

    async def start(self, title, path, submit=None, cloud=None):
        import decky
        resume,bookmark = resume_info(path)
        self.handoff = ""
        if cloud is not None:
            local = progress_for(path)
            cloud = [*cloud, int(local.get("updated",0)*1000)]
        self.error = ""
        self.title = title
        runtime = f"/run/user/{os.getuid()}"
        env = dict(HOME=str(HOME), PATH="/usr/bin:/bin", XDG_RUNTIME_DIR=runtime,
                   DBUS_SESSION_BUS_ADDRESS="unix:path="+runtime+"/bus",
                   PULSE_SERVER=f"unix:{runtime}/pulse/native", LC_ALL="C.UTF-8")
        # Pass an open read-only file, never a user-supplied URI or account path.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        events = None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("invalid audio")
            mp3 = path.suffix.lower()==".mp3"
            self.markers = [] if mp3 else await asyncio.to_thread(chapter_markers,path,fd)
            if submit:
                events = PositionPipe(submit)
                self.events = events
                env["BOOKSIDE_POSITION_FD"] = str(events.writer)
            self.proc = await asyncio.create_subprocess_exec(
                "/usr/bin/python3","-I",str(Path(decky.DECKY_PLUGIN_DIR)/"offline_player.py"),
                pass_fds=(fd, events.writer) if events else (fd,),env=env,stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
            config = [fd,resume,str(bookmark),mp3]
            if cloud is not None:
                config.append(cloud)
            self.proc.stdin.write((json.dumps(config)+"\n").encode())
        finally:
            os.close(fd)
            if events:
                os.close(events.writer)
        initial = await self.request("")
        if not initial:
            await self.stop()
            return self.error or "Offline player did not start. Check the download and GStreamer."
        self.handoff = initial.get("handoff","")
        await self.restore_bridge(initial)
        return ""


BETA = "https://raw.githubusercontent.com/marcusj3/Bookside/main/beta"


def version_order(value):
    match = re.fullmatch(r"(\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:-(alpha|beta|rc)\.(\d{1,5}))?",value,re.ASCII)
    if not match:
        raise ValueError("version")
    return (*map(int,match.group(1,2,3)), ("alpha","beta","rc",None).index(match[4]), int(match[5] or 0))


class UpdateError(ValueError):
    """A safe, actionable update failure for the panel."""


def beta_context():
    import ssl
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(cafile=certifi.where())
    except (ImportError, OSError):
        # Standalone Linux Python may only provide the system CA store.
        if not context.get_ca_certs():
            raise UpdateError("No HTTPS trust store available. Check SteamOS and Decky.")
    return context


def beta_file(extension, limit, query="", *, stable=False):
    import urllib.request
    import urllib.error
    import ssl
    import http.client
    label = "Update metadata" if extension == ".json" else "Update ZIP"
    feed = BETA.rsplit("/",1)[0]+"/stable" if stable else BETA

    class Direct(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args):
            return None

    try:
        https = urllib.request.HTTPSHandler(context=beta_context())
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}), Direct(), https)
        with client.open(feed+extension+query, timeout=20) as response:
            data = response.read(limit+1)
            if response.status != 200 or not 0 < len(data) <= limit:
                raise UpdateError(label+" was empty or oversized.")
            return data
    except urllib.error.HTTPError as exc:
        exc.close()
        raise UpdateError(f"{label} · GitHub HTTP {exc.code}. Retry later.") from None
    except (OSError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, ssl.SSLError):
            raise UpdateError(label+" · HTTPS verification failed. Check date and time.") from None
        if isinstance(reason, TimeoutError):
            raise UpdateError(label+" · Download timed out. Retry on Wi-Fi.") from None
        raise UpdateError(label+" · Cannot reach GitHub. Check Wi-Fi or network filtering.") from None


def verified_beta(root, runtime, verifier="/usr/bin/openssl", *, preview=False, expected=None):
    import subprocess
    import tempfile
    try:
        current = json.loads((root/"package.json").read_bytes())["version"]
        installed_order = version_order(current)
        stable = "-" not in current
        if not (root/"update-public.pem").is_file():
            raise ValueError()
    except (ValueError, KeyError, TypeError, OSError):
        raise UpdateError("Local version or public key missing. Reinstall Bookside from URL.") from None
    if runtime.is_symlink() or runtime.stat().st_uid != os.getuid() or runtime.stat().st_mode & 0o077:
        raise UpdateError("Unsafe runtime folder. Restart SteamOS before updating.")
    with tempfile.TemporaryDirectory(dir=runtime) as folder:
        sig = Path(folder)/"signature"
        for attempt in range(2):
            # Bound stale metadata to a short window. Retry a cache race once.
            query = "?check="+str(int(time.time())//60) if not attempt else "?retry="+secrets.token_hex(8)
            raw = beta_file(".json",4096,query,stable=stable)
            try:
                record = json.loads(raw)
                version, digest = record["version"], record["sha256"]
                order = version_order(version)
                if not re.fullmatch("[a-f0-9]{64}",digest):
                    raise ValueError()
                signature = base64.b64decode(record["signature"],validate=True)
            except (ValueError, TypeError, KeyError):
                raise UpdateError("Invalid update metadata. Retry later.") from None
            sig.write_bytes(signature)
            try:
                verify = subprocess.run([verifier,"dgst","-sha256","-verify",str(root/"update-public.pem"),
                                        "-signature",str(sig)],input=f"Bookside/beta/{version}/{digest}".encode(),
                                        env={"PATH":"/usr/bin:/bin"},stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL,timeout=5)
            except (OSError,subprocess.TimeoutExpired):
                raise UpdateError("Cannot run OpenSSL. Check the SteamOS installation.") from None
            if verify.returncode:
                raise UpdateError("Update signature verification failed. Update blocked.")
            if order <= installed_order or (stable and "-" in version):
                return {"message":f"Up to date. Installed {current}."}
            if preview:
                return {"message":f"Bookside {version} available.", "version":version, "hash":digest}
            if expected is not None and (version,digest) != expected:
                raise UpdateError("Update changed. Check for updates again before installing.")
            data = beta_file(".zip",16*1024*1024,"?sha256="+digest if not attempt else query,stable=stable)
            if hashlib.sha256(data).hexdigest() == digest:
                break
        else:
            raise UpdateError("ZIP checksum mismatch twice. Update blocked. Retry in five minutes.")
        temp = Path(folder)/"update.zip"
        temp.write_bytes(data)
        temp.chmod(0o600)
        target = runtime/("Bookside-"+digest+".zip")
        temp.replace(target)
        return {"message":f"Verified Bookside {version}. Confirm the update in Decky.",
                "version":version,"hash":digest,"file":target.as_uri()}


class Plugin:
    async def check_update(self):
        return await self._beta_request()

    async def prepare_update(self, version: str, digest: str):
        return await self._beta_request((version,digest))

    async def _beta_request(self, expected=None):
        import decky
        # Never hold the playback lock during a network call.
        async with self.update_lock:
            try:
                blocked = {"message":"Stop playback and close the player before installing."}
                service_busy = "Wait for the Audible task to finish before installing."
                if expected is not None and self.us_lock.locked():
                    return {"message":service_busy}
                if expected is not None and self.offline.pid():
                    return blocked
                result = await asyncio.to_thread(
                    verified_beta, Path(decky.DECKY_PLUGIN_DIR), Path(f"/run/user/{os.getuid()}"),
                    preview=expected is None, expected=expected)
                if "file" in result:
                    async with self.lock:
                        if self.us_lock.locked():
                            return {"message":service_busy}
                        if self.offline.pid():
                            return blocked
                return result
            except UpdateError as exc:
                return {"message":str(exc)}
            except OSError as exc:
                return {"message":f"Update unavailable (OS error {exc.errno}). Check free space and restart SteamOS."}
            except (ImportError, RuntimeError, ValueError, TypeError, KeyError):
                return {"message":"Updater unavailable. Check your Decky Loader version."}

    async def _main(self):
        self.previous = None
        self.lock = asyncio.Lock()
        self.mixer = Mixer()
        self.offline = Offline()
        self.mixer.worker_pid = self.offline.pid
        self.catalog = None
        self.catalog_account = None
        self.library_lock = asyncio.Lock()
        self.us_books = {}
        self.us_source = None
        self.covers = bookside_covers.Cache()
        self.us_lock = asyncio.Lock()
        self.us_bytes = None
        self.progress = ProgressSync(self.us_lock)
        self.manual_sync = None
        self.update_lock = asyncio.Lock()

    async def _unload(self):
        await self.covers.stop()
        if self.manual_sync and not self.manual_sync.done():
            self.manual_sync.cancel()
            await asyncio.gather(self.manual_sync, return_exceptions=True)
        async with self.library_lock:
            if self.catalog is not None:
                self.catalog.close()
                self.catalog = None
        try:
            await self.mixer.unload()
        finally:
            await self.offline.stop()
        if self.progress.tasks:
            await asyncio.wait(tuple(self.progress.tasks.values()), timeout=4)

    async def volume(self, side: str, game: str, value: int):
        try:
            pid=self.offline.pid()
            if not pid:
                return "Start a book in My Library first."
            return await self.mixer.volume(pid,side,game,value)
        except ERRORS:
            return "Could not change the level. Check the audio source."

    async def reset_mix(self, game: str):
        try:
            pid=self.offline.pid()
            if not pid:
                return "Start a book in My Library first."
            return await self.mixer.reset_levels(pid,game)
        except ERRORS:
            return "Could not reset both levels. Check the audio sources."

    async def balance(self, game: str, position: int):
        try:
            if position==50 and not game:
                await self.mixer.reset()
                return ""
            pid=self.offline.pid()
            if not pid:
                await self.mixer.reset()
                return "Start a book in My Library first."
            return await self.mixer.set(pid,game,position)
        except ERRORS:
            return "Could not apply the mix. Check audio sources."

    async def refresh_audible(self):
        if self.us_lock.locked():
            return "Refresh already running."
        async with self.us_lock:
            source=us_endpoint()
            if not source:
                return "Set up Audible US in Desktop Mode first."
            try:
                books=await asyncio.to_thread(us_refresh,source)
            except (OSError,ValueError,RecursionError,TypeError):
                return "Refresh failed. Check your connection or reopen Bookside Audible US. Showing previous listings."
            if not books:
                return "No confirmed refresh. Showing previous listings."
            async with self.library_lock:
                if source!=us_endpoint():
                    return "Service changed. Retry refresh."
                self.us_books,self.us_source=books,source
                if self.catalog is not None:
                    self.catalog.close()
                    self.catalog=None
            await self.covers.start(data_home()/"bookside",books,beta_context,
                                    lambda: source==us_endpoint() and self.us_books is books)
            self.progress.retry()
            return f"Audible returned {len(books)} title{'s' if len(books)!=1 else ''}. Local audio is unchanged."

    async def cover_status(self):
        if self.covers.status and self.us_source==us_endpoint():
            return self.covers.status.copy()
        return None

    async def library_page(self, query: str, sort: str, offline: bool, offset: int, refresh: bool):
        async with self.library_lock:
            account = await asyncio.to_thread(current_account)
            endpoint=us_endpoint()
            if self.us_source!=endpoint:
                self.us_books,self.us_source={},endpoint
                refresh=True
            if refresh or self.catalog is None or self.catalog_account != account:
                snapshot = await asyncio.to_thread(library_snapshot,self.us_books) if self.us_books else await asyncio.to_thread(library_snapshot)
                if account != await asyncio.to_thread(current_account):
                    raise ValueError("Account changed during refresh")
                if self.catalog is not None:
                    self.catalog.close()
                self.catalog, self.catalog_account = snapshot, account
            page=self.catalog.page(query=query,sort=sort,offline_only=offline,offset=offset,limit=40)
            if endpoint:
                page["audible"]=True
                page["audibleCount"]=len(self.us_books)
                if self.covers.status:
                    page["covers"]=self.covers.status.copy()
            # Only offer the launcher when its Desktop entry is missing.
            if not os.path.lexists(desktop_path("Audible US")):
                page["needsAudibleShortcut"]=True
            # Row handles are regenerated on refresh. Only expose the opaque player handle.
            if self.offline.library_key and self.offline.pid():
                for row in page["items"]:
                    if row["offline"] and self.catalog.key_for(row["id"]) == self.offline.library_key:
                        row["session"] = self.offline.cover_id
            if self.catalog.samples:
                page["samples"]=self.catalog.samples
            return page

    async def remove_samples(self):
        async with self.library_lock:
            try:
                count=await asyncio.to_thread(sample_cleanup,True)
            except (OSError,ValueError,RecursionError):
                return "Could not clean up the saved list. Refresh and try again."
            if self.catalog is not None:
                self.catalog.samples=0
            if not count:
                return "No matching sample books found."
            return "Removed one sample book." if count==1 else f"Removed {count} sample books."

    async def library_cover(self, book: str):
        snapshot = self.catalog
        if snapshot is None or self.catalog_account != await asyncio.to_thread(current_account):
            return ""
        return await asyncio.to_thread(library_cover, snapshot.key_for(book))

    async def remove_local(self, book: str):
        """Accept only a current library handle. Never fall back to permanent deletion."""
        changed = "Library changed. Refresh and select the book again."
        async with self.lock, self.library_lock:
            try:
                if self.offline.pid():
                    return "Stop playback and close the player before removing a download."
                if self.catalog is None or self.us_source != us_endpoint():
                    return changed
                path = await asyncio.to_thread(removable_audio, self.catalog, book,
                                               self.us_books, self.catalog_account)
                if not path:
                    return changed
                await run("/usr/bin/gio", "trash", "--", str(path))
                self.catalog.close()
                self.catalog = None
                return ""
            except ERRORS:
                return "Could not confirm the move to Trash. Refresh My Library to check."

    async def service_memory(self):
        # Only requested by the open diagnostics or download view. Listing
        # existing units never connects to the socket or starts Libation.
        report = await optional("/usr/bin/systemctl","show","--no-pager",
                                "--property=ActiveState,MemoryCurrent","bookside-us-v1@*.service")
        return service_mib(report)

    async def memory_usage(self):
        service = await self.service_memory()
        pid = self.offline.pid()
        current = None
        cpu = None
        if pid:
            try:
                current = sample(pid,self.offline.proc)
                cpu = usage(self.previous,current)
            except (*ERRORS,IndexError):
                pass  # A player can exit between the PID and /proc reads.
        self.previous = current
        return dict(cpu=round(cpu,1) if cpu is not None else None,
                    player=resident_mib(pid),backend=resident_mib(os.getpid()),service=service)

    async def download_progress(self):
        """Staged bytes of the live download, or None when no download runs."""
        return self.us_bytes

    async def download_book(self, book: str):
        """Stream one Audible download through the isolated service. One at a time."""
        if self.us_lock.locked():
            return "A refresh or download is already running."
        async with self.us_lock:
            endpoint=us_endpoint()
            if not endpoint:
                return "Set up Audible US in Desktop Mode first."
            try:
                if self.offline.pid():
                    return "Stop playback and close the player before downloading."
                async with self.library_lock:
                    snapshot=self.catalog
                    if (snapshot is None or self.us_source!=endpoint
                            or self.catalog_account!=await asyncio.to_thread(current_account)):
                        return "Library changed. Refresh My Library and select the book again."
                    key=snapshot.key_for(book)
                # A listed ASIN is enough: the isolated service scans the account
                # itself and only liberates a title the signed-in account owns.
                if key is None:
                    return "Library changed. Refresh My Library and select the book again."
                if key.startswith("local:") or not re.fullmatch("[A-Z0-9]{10}",key):
                    return "This title has no confirmed Audible ID to download."
                title=snapshot.display_for(book)[0]
                if await asyncio.to_thread(service_instance_running):
                    return ("A Libation service task is still running from a previous request. "
                            "Wait a few minutes for it to finish, then try again.")
                folder=audio_roots()[1]
                started=time.monotonic()
                self.us_bytes=None
                # The download itself blocks a worker thread; this side task
                # samples the service's staged byte count for the panel bar.
                fetching=asyncio.ensure_future(asyncio.to_thread(us_download,endpoint,key,title,folder))
                async def poll():
                    while not fetching.done():
                        try:
                            self.us_bytes=await asyncio.to_thread(us_status,endpoint)
                        except Exception:
                            pass
                        await asyncio.sleep(3)
                watching=asyncio.ensure_future(poll())
                try:
                    result=await fetching
                except DownloadError as failure:
                    code=str(failure)
                    if code in ("closed","invalid") and service_download_capable() is False:
                        return ("The Audible US service is older than this plugin. Open Bookside Audible US "
                                "in Desktop Mode, choose Update service in place, then Refresh Audible.")
                    if code in ("interrupted","closed"):
                        if await asyncio.to_thread(service_instance_running):
                            return ("The service is still working on an earlier request. Wait a few minutes for it "
                                    "to finish, then Refresh My Library and check whether the book appeared.")
                        if code=="interrupted":
                            cap=service_runtime_cap()
                            if cap and time.monotonic()-started >= cap-90:
                                return (f"The download reached the service's {cap//60}-minute limit and was stopped. "
                                        "Try again on faster Wi-Fi or a shorter title.")
                        verdict = await asyncio.to_thread(service_last_exit)
                        elapsed = round(time.monotonic()-started)
                        note = (f" The service's last run ended with: {verdict}." if verdict
                                else f" It ran for {elapsed} seconds.")
                        if code=="closed":
                            return ("The Audible service closed the request."+note+" Retry, or update it in place in "
                                    "Desktop Mode. If it keeps failing, choose Diagnose last service runs in the "
                                    "Bookside Audible US desktop shortcut.")
                        return (DOWNLOAD_ERRORS["interrupted"]+note+" If it keeps failing, choose Diagnose last "
                                "service runs in the Bookside Audible US desktop shortcut.")
                    if code=="storage" or code=="folder":
                        _,free=await asyncio.to_thread(download_storage_check)
                        if free is not None:
                            return DOWNLOAD_ERRORS[code]+f" ({free//2**30} GB free on this partition.)"
                    return DOWNLOAD_ERRORS.get(code,DOWNLOAD_ERRORS["download"])
                finally:
                    watching.cancel()
                    self.us_bytes=None
                if isinstance(result,str):
                    return DOWNLOAD_ERRORS.get(result,DOWNLOAD_ERRORS["download"])
                async with self.library_lock:
                    if self.catalog is not None:
                        self.catalog.close()
                        self.catalog=None
                return f"Downloaded {title} to Music/Libation/Books."
            except ERRORS:
                return "Could not complete the download. Check storage, connection and the Audible US service."

    async def library_transport(self, session: str, command: str):
        async with self.lock:
            if not session or session != self.offline.cover_id or not self.offline.pid():
                return "Player changed. Refresh My Library."
            if command not in ("play","pause") or not await self.offline.request(command):
                return "Playback unavailable. Try again."
            return ""

    async def shelve_for_switch(self, session: str, book: str):
        async with self.lock:
            if not session or session != self.offline.cover_id or not self.offline.pid():
                return "Player changed. Refresh My Library."
            if self.manual_sync and not self.manual_sync.done():
                return "Sync in progress. Try again when it finishes."
            try:
                # Revalidate the destination before interrupting the current book.
                async with self.library_lock:
                    snapshot = self.catalog
                    if not snapshot or not snapshot.key_for(book) or snapshot.key_for(book) == self.offline.library_key:
                        return "Library changed. Refresh My Library."
                    files = await asyncio.to_thread(downloads,None,self.us_books if self.us_source==us_endpoint() else None)
                    if not snapshot.resolve(book,files):
                        return "Download unavailable. Refresh My Library."
                    state = await self.offline.request("shelve")
                    if state.get("status") != "Paused" or not state.get("saved"):
                        return "Could not confirm your bookmark. Check storage and try again."
                try:
                    await self.mixer.reset()
                finally:
                    await self.offline.stop()
                # Stop drains the final event. A slow cloud write may finish in
                # the background, still keyed to the book that just closed.
                task = self.progress.tasks.get(self.progress.current)
                if task:
                    await asyncio.wait({task},timeout=4)
                return ""
            except ERRORS:
                return "Could not switch books. Refresh My Library and try again."

    async def play_local(self, book: str):
        async with self.lock:
            try:
                if self.offline.pid():
                    return "Close the running player before starting offline playback."
                snapshot = self.catalog
                if not snapshot or not snapshot.key_for(book):
                    return "Choose a downloaded book first."
                current = await asyncio.to_thread(downloads,None,self.us_books if self.us_source==us_endpoint() else None)
                entry = snapshot.resolve(book,current)
                if entry is None:
                    return "Library changed or book unavailable. Refresh My Library."
                await self.mixer.reset()
                title,author = snapshot.display_for(book)
                self.offline.author = author
                self.offline.library_key = snapshot.key_for(book)
                self.offline.cover_id = book
                self.offline.image = await asyncio.to_thread(library_cover,snapshot.key_for(book))
                play_key = await asyncio.to_thread(verified_play_key,snapshot.key_for(book),entry[1],not self.us_books)
                submit = self.progress.attach(play_key,entry[1])
                if submit is None:
                    return await self.offline.start(title,entry[1])
                cloud = await self.progress.pull()
                if cloud is None:
                    return await self.offline.start(title,entry[1],submit)
                # Permit backward updates only for a verified read of this edition.
                def synced_event(ms, length, since):
                    if abs(length-cloud[1]) <= min(5000,length//100):
                        submit(ms, length, since, True)
                error = await self.offline.start(title,entry[1],synced_event,cloud)
                if not error:
                    self.progress.message = {
                        "remote": "Audible · resumed from cloud",
                        "local": "Audible · using newer local position",
                        "mismatch": "Local only · edition or duration mismatch",
                        "same": "Audible · positions match",
                        "empty": "Audible · no cloud bookmark",
                    }.get(self.offline.handoff, "Local resume")
                return error
            except ERRORS:
                return "Cannot start offline playback. Check the download and audio setup."

    async def status(self, known_art: str):
        item = dict(status="Closed",syncNote=self.progress.message,
                    art="",active=False)
        try:
            async with self.lock:
                worker = self.offline.pid()
                if worker:
                    state = await self.offline.request("status")
                    if state:
                        item.update(state,active=True,offline=True,book=self.offline.title,autoBridge=self.offline.auto_bridge)
                        item.update(session=self.offline.cover_id,bookPosition=state["position"],bookLength=state["length"])
                        item.update(chapter_view(self.offline.markers,state))
                        item.update(remaining_time(self.offline.markers,state))
                        item["canSync"] = bool(self.progress.current)
                        item["syncBusy"] = (self.progress.current in self.progress.tasks or
                                            bool(self.manual_sync and not self.manual_sync.done()))
                        for key in ("syncUpdated", "syncApplied", "syncRevision"):
                            item.pop(key, None)
                        item.pop("position_ms",None)
                        item.pop("length_ms",None)
                        item["author"] = self.offline.author
                        if self.offline.image:
                            item["art"] = self.offline.cover_id
                            if known_art != self.offline.cover_id:
                                item["image"] = self.offline.image
                        item["mix"]=await self.mixer.snapshot(worker)
                        return item
                    await self.offline.stop()
                if self.offline.proc:
                    if self.offline.proc.returncode:
                        self.offline.error = "Offline playback ended unexpectedly. Check the file and audio output."
                    await self.offline.stop()
                if self.offline.error:
                    item["status"]=self.offline.error
                await self.mixer.reset()
                self.previous = None
        except ERRORS:
            item["status"] = "Unavailable"
        return item

    async def _sync_open_book(self, proc, target, before):
        """Compare against the position at button press, never the end of the network wait."""
        progress = self.progress
        try:
            async with asyncio.timeout(12):
                async with self.us_lock:
                    remote = await asyncio.to_thread(position_rpc, *target)
        except asyncio.TimeoutError:
            remote = "P30"
        except ERRORS:
            remote = "P35"

        async with self.lock:
            if self.offline.proc is not proc or not self.offline.pid() or target != progress.current:
                return
            if target in progress.tasks:
                return  # A pause or stop already queued a newer position.
            if target[0] != progress_endpoint():
                progress.message = "Audible service changed · reopen this book"
                return
            if type(remote) is not list:
                progress.message = progress.messages.get(remote, progress.messages["P34"])
                return
            current = await self.offline.request("status")
            revision = before["syncRevision"]
            if current.get("syncRevision") != revision:
                progress.message = "Playback changed · sync again"
                return
            cloud_ms, runtime, changed = remote
            length = before["length_ms"]
            if abs(length-runtime) > min(5000,length//100) or cloud_ms >= length:
                progress.message = progress.messages["mismatch"]
                return
            local_ms = before["position_ms"]
            updated = before["syncUpdated"]
            if cloud_ms == local_ms:
                progress.pending.pop(target, None)
                progress.message = "Audible · positions match"
            elif changed > updated:
                reply = await self.offline.request(f"syncSeek {revision} {cloud_ms} {changed}")
                if not reply.get("syncApplied"):
                    progress.message = "Position not applied · sync again"
                    return
                progress.pending.pop(target, None)
                progress.message = ("Audible · resumed from cloud" if reply.get("saved")
                                    else "Cloud position applied · local save failed")
            elif changed == updated:
                progress.message = "Same update time · kept both positions"
            elif 0 < local_ms < length:
                # The isolated service checks the cloud timestamp again before writing.
                progress.queue(target, (local_ms, length, updated, True))
            else:
                progress.message = "Play a few seconds before syncing"

    async def control(self, action: str):
        if action=="check":
            result = await compatibility()
            if self.offline.pid():
                state = await self.offline.request("status")
                result = "\n".join(filter(None, (result, await media_diagnostics(state))))
            return result
        async with self.lock:
            try:
                if action == "syncNow":
                    target = self.progress.current
                    if not self.offline.pid():
                        return "Open a book first."
                    if not progress_endpoint():
                        return "Desktop Mode → Bookside Audible US → Enable automatic Audible progress sync. Then reopen the book."
                    if old_progress_helper():
                        return "Update Audible progress sync in Bookside Audible US, then reopen the book."
                    if not target:
                        return "No verified Audible match. Stop playback, select Refresh Audible in My Library, then reopen this edition."
                    if target[0] != progress_endpoint():
                        return "Audible service changed. Reopen this book."
                    if target in self.progress.tasks or (self.manual_sync and not self.manual_sync.done()):
                        return ""
                    state = await self.offline.request("status")
                    if not state or "syncRevision" not in state:
                        return "Reopen the book to sync."
                    self.progress.message = "Audible · comparing positions…"
                    self.manual_sync = asyncio.create_task(
                        self._sync_open_book(self.offline.proc, target, state))
                    return ""
                if action in ("enableAutoBridge", "disableAutoBridge"):
                    return await self.offline.set_auto_bridge(action == "enableAutoBridge")
                if action=="testBridge":
                    return await self.offline.test_bridge()
                if action in ("import","codecs","audible"):
                    if action=="import" and self.offline.pid():
                        return "Stop playback before migrating the library."
                    return desktop(action)
                if action=="closeOffline":
                    if self.offline.pid():
                        try:
                            await self.mixer.reset()
                        finally:
                            await self.offline.stop()
                    return "Offline player stopped."
                if self.offline.pid():
                    if action in ("enablePlayToggle", "disablePlayToggle"):
                        enabled = action == "enablePlayToggle"
                        state = await self.offline.request(action)
                        if state.get("playAsToggle") is not enabled:
                            return "Could not save Play as toggle. Check local storage and playback."
                        return "Play as toggle · " + ("on" if enabled else "off")
                    if isinstance(action,str) and re.fullmatch(r"speed (?:[5-9]|1[0-9]|20)",action):
                        state = await self.offline.request(action)
                        if state.get("speed") != int(action[6:]):
                            return "Speed unavailable. Check GStreamer scaletempo support."
                        return "" if state.get("speedSaved") else "Speed changed for this session only."
                    if action in ("toggle","back","forward"):
                        if await self.offline.request(action):
                            return ""
                        return self.offline.error or "Playback ended."
                    return "Stop offline playback first."
                return "Open a book in My Library first."
            except ERRORS:
                return "Action unavailable. Open Performance & settings or reopen Bookside."
