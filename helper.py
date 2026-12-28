"""Desktop-only setup and removal. Runs as the regular SteamOS user."""
import hashlib
import json
import stat
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile

HOME = Path.home()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def ask(text):
    print("\n"+text,flush=True)
    if shutil.which("kdialog"):
        return subprocess.run(["kdialog","--title","Bookside 1.2.2-beta.3","--yesno",text]).returncode==0
    return input("Continue? [y/N] ").strip().lower()=="y"


def call(*argv,**kw):
    subprocess.run(argv,check=True,**kw)


def output(*argv):
    return subprocess.check_output(argv,text=True).strip()


def has(*argv):
    return bool(shutil.which(argv[0])) and subprocess.run(argv,stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL).returncode==0


def packages(mode, names):
    allowed={"-S":{"gst-libav","gst-plugins-good","gstreamer"}}
    require(names and mode in allowed and set(names)<=allowed[mode],"Invalid package plan")
    state=output("steamos-readonly","status")
    require(state in ("enabled","disabled"),"Could not check system protection")
    print("Review the package list in Konsole. Decline unexpected changes. Keep this window open.",flush=True)
    call("sudo","-v")
    try:
        if state=="enabled":
            call("sudo","steamos-readonly","disable")
        call("sudo","pacman",mode,"--needed",*names)
    finally:
        if state=="enabled":
            print("Restoring system protection. If this fails, run sudo steamos-readonly enable.",flush=True)
            call("sudo","steamos-readonly","enable")
            require(output("steamos-readonly","status")=="enabled","Read-only protection unconfirmed")
            print("Protection restored.")


def safe_directory(folder):
    require(folder.is_absolute() and ".." not in folder.parts and
            not any(p.is_symlink() for p in (folder,*folder.parents)),
            "Unexpected directory link. Nothing removed.")


def read_metadata(path, limit):
    require(not path.is_symlink() and path.is_file() and path.stat().st_size<=limit,
            "Missing or unsafe library metadata.")
    return path.read_bytes()


def migration_plan(data, covers):
    """Import only the active account's media and public library fields."""
    accounts=data/"Better Audible/Accounts"
    safe_directory(accounts)
    safe_directory(covers)
    pointer=accounts/"last-account"
    files={}
    if not pointer.exists() and not pointer.is_symlink():
        require(not accounts.exists() or not any(accounts.iterdir()),
                "No active account. Select one in the old player first.")
        return files
    key=read_metadata(pointer,128).decode().strip()
    require(re.fullmatch("[a-fA-F0-9]{64}",key),"Invalid library selection.")
    source=accounts/key
    safe_directory(source)
    index=json.loads(read_metadata(source/"library.json",64*1024*1024))
    require(index.get("account_key")==key and isinstance(index.get("items"),list),
            "Library index does not match the selected account.")
    dest=Path("Accounts")/key
    items=[]
    ids=set()
    for row in index["items"]:
        if not isinstance(row,dict) or not re.fullmatch("[a-zA-Z0-9]{10}",str(row.get("asin",""))):
            continue
        asin=row["asin"]
        if not isinstance(asin,str):
            continue
        ids.add(asin)
        item={k:row[k] for k in ("asin","title","status","runtime_length_min")
              if type(row.get(k)) in (str,int)}
        authors=row.get("authors")
        if isinstance(authors,list):
            item["authors"]=[{"name":a["name"]} for a in authors if isinstance(a,dict) and isinstance(a.get("name"),str)]
        items.append(item)
    listened=index.get("listened")
    history={k:v for k,v in listened.items() if k in ids and type(v) is int} if isinstance(listened,dict) else {}
    files[Path("Accounts/last-account")]=key.encode()
    files[dest/"library.json"]=json.dumps(dict(account_key=key,items=items,listened=history)).encode()
    for name in ("Books","Positions","Chapters"):
        safe_directory(source/name)
    for asin in ids:
        for folder,ext in (("Books",".m4b"),("Books",".m4a"),("Chapters",".json"),("Positions",".json"),("Covers",".image")):
            rel=Path(folder)/(asin+ext)
            path=(covers.parent if folder=="Covers" else source)/rel
            require(not path.is_symlink(),"Linked file found. Migration stopped.")
            if not path.exists():
                continue
            require(path.is_file() and path.stat().st_size>0,"Invalid file. Migration stopped.")
            files[rel if folder=="Covers" else dest/rel]=path
    return files


def digest_file(path):
    digest=hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""):
            digest.update(block)
    return digest.digest()


def copy_library(files, target):
    """Publish a complete verified snapshot or leave the current library alone."""
    safe_directory(target)
    require(not target.exists(),"An imported library already exists.")
    target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(target.parent.stat().st_uid==os.getuid() and not target.parent.stat().st_mode & 0o022,
            "Unsafe Bookside directory.")
    size=sum(len(v) if isinstance(v,bytes) else v.stat().st_size for v in files.values())
    require(shutil.disk_usage(target.parent).free>size+16*1024*1024,"Not enough space to keep both copies.")
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".import-") as folder:
        stage=Path(folder)
        for rel,src in files.items():
            path=stage/rel
            path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            digest=hashlib.sha256()
            with path.open("xb") as output:
                os.fchmod(output.fileno(),0o600)
                if isinstance(src,bytes):
                    digest.update(src)
                    output.write(src)
                else:
                    with os.fdopen(os.open(src,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
                        before=os.fstat(stream.fileno())
                        require(stat.S_ISREG(before.st_mode),"Source is not a regular file.")
                        for block in iter(lambda:stream.read(1024*1024),b""):
                            digest.update(block)
                            output.write(block)
                        after=src.lstat()
                        require(os.path.samestat(before,after) and before.st_mtime_ns==after.st_mtime_ns
                                and before.st_size==after.st_size,"The source changed. Close the old player and retry.")
                output.flush()
                os.fsync(output.fileno())
            require(digest_file(path)==digest.digest(),"Copy verification failed.")
            if not isinstance(src,bytes):
                os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))
        require(not os.path.lexists(target),"Library already migrated.")
        stage.rename(target)


def migrate():
    data=Path(os.environ.get("XDG_DATA_HOME") or HOME/".local/share")
    cache=Path(os.environ.get("XDG_CACHE_HOME") or HOME/".cache")
    target=data/"bookside/imported"
    safe_directory(target)
    def idle():
        for name in ("unabridged","offline_player.py"):
            args=["pgrep","-u",str(os.getuid())]
            args+=["-x",name] if name=="unabridged" else ["-f","/offline_player[.]py"]
            require(subprocess.run(args,stdout=subprocess.DEVNULL).returncode==1,
                    "Close Unabridged and stop Bookside playback before migrating.")
    idle()
    files=migration_plan(data,cache/"Better Audible/Covers")
    if files and not target.exists():
        books=sum(p.parent.name=="Books" for p in files)
        total=sum(v.stat().st_size for v in files.values() if isinstance(v,Path))
        if not ask(f"Copy the active Unabridged library into Bookside? {books} audio files, about {total/2**30:.2f} GiB. Includes covers, chapters and positions. Originals stay in place."):
            return
        copy_library(files,target)
        print("Verified library copied. Refresh My Library and check a book before removing the old player.")
    elif files:
        for rel,src in files.items():
            dest=target/rel
            safe_directory(dest.parent)
            require(dest.is_file() and not dest.is_symlink() and digest_file(dest)==
                    (hashlib.sha256(src).digest() if isinstance(src,bytes) else digest_file(src)),
                    "The two libraries differ. No files overwritten or removed.")
    app=HOME/".local/unabridged.app"
    if not app.exists():
        print("No managed app found. The old account data is untouched.")
        return
    safe_directory(app/"bin")
    exe=app/"bin/unabridged"
    require(exe.is_file() and not exe.is_symlink() and os.access(exe,os.X_OK)
            and app.stat().st_uid==os.getuid(),"Unrecognized app. Nothing removed.")
    if not ask("Move ~/.local/unabridged.app and its matching menu entry to Trash? Your old account data, books, saved progress and Steam shortcuts stay in place. Choose No to test the import first."):
        return
    idle()
    menu=HOME/".local/share/applications/unabridged.desktop"
    safe_directory(menu.parent)
    paths=[str(app)]
    if menu.is_file() and not menu.is_symlink() and menu.stat().st_size<4096 and (
            "Exec="+str(exe)) in menu.read_text().splitlines():
        paths.append(str(menu))
    call("/usr/bin/gio","trash","--",*paths)
    print("Old app moved to Trash. You can remove the old non-Steam shortcut in Steam.")


def setup_codecs():
    def codecs():
        return all(has("gst-inspect-1.0",name) for name in ("avdec_aac","qtdemux"))
    if not codecs() and ask("AAC or MP4 support is missing or unconfirmed. Install GStreamer, gst-libav and gst-plugins-good from SteamOS repositories? Requires sudo and may temporarily unlock SteamOS."):
        packages("-S",["gstreamer","gst-libav","gst-plugins-good"])
    print("GStreamer playback checks:", "passed" if codecs() else "incomplete. Check codecs before testing.")


if __name__=="__main__":
    for name in ("LD_PRELOAD","LD_LIBRARY_PATH"):
        os.environ.pop(name,None)
    os.environ.update(PATH="/usr/bin:/bin",LC_ALL="C.UTF-8")
    def interrupted(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGHUP,interrupted)
    signal.signal(signal.SIGTERM,interrupted)
    try:
        require(os.getuid()!=0 and re.search(r'^ID="?steamos"?$',Path("/etc/os-release").read_text(),re.M),
                "Run as a regular user on SteamOS.")
        {"codecs":setup_codecs,"import":migrate}[sys.argv[1]]()
    except (Exception,KeyboardInterrupt) as e:
        sys.exit(f"Stopped. {e} Review the lines above before retrying.")
