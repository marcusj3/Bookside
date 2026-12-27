"""Fixed-purpose Libation worker. Runs only under the dedicated systemd identity."""
import fcntl
import getpass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import unicodedata

NAME = "bookside-us-v1"
ARCHIVE = Path("/home/.bookside-us-v1/data.tar.xz")
DIGEST = "0aca3a754fa151640aa2d2908cb72c5d15a0033e91cafd5f5a2ac1cb4df76a79"
STATE = Path("/var/lib") / NAME
MAX = 16*1024*1024


def note(text):
    """Leave a breadcrumb in the state directory for the root diagnosis."""
    try:
        log = STATE/"last-run"
        if log.exists() and log.stat().st_size > 20000:
            log.unlink()
        with log.open("a") as stream:
            stream.write((f"{os.getpid()} {text}\n")[:500])
    except OSError:
        pass


def check(condition):
    if not condition:
        note(f"check failed at line {sys._getframe(1).f_lineno}")
        raise ValueError()


def report_progress(staging, stop):
    """Publish the staged byte count for the status channel while a run lasts."""
    while not stop.wait(2):
        try:
            total = sum(path.stat().st_size for path in staging.rglob("*")
                        if path.is_file() and not path.is_symlink())
            (STATE/"progress").write_text(str(total))
        except OSError:
            pass


def unpack(dest):
    raw = ARCHIVE.read_bytes()
    check(hashlib.sha256(raw).hexdigest() == DIGEST)
    prefix = "./usr/lib/libation/"
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:xz") as tar:
        for entry in tar:
            if not entry.isfile() or not entry.name.startswith(prefix):
                continue
            name = Path(entry.name[len(prefix):])
            check(not name.is_absolute() and ".." not in name.parts)
            path = dest/name
            path.parent.mkdir(parents=True,exist_ok=True)
            with path.open("xb") as stream:
                shutil.copyfileobj(tar.extractfile(entry),stream)
    exe = dest/"LibationCli"
    exe.chmod(0o700)
    return exe


def encrypted(item):
    return isinstance(item,dict) and item.get("IsEncrypted") is True


def validate(data):
    check(0 < len(data) <= 1048576)
    account, = json.loads(data.decode("utf-8-sig"))["Accounts"]
    check(account["LibraryScan"] is True and not account.get("AdditionalLocaleNames"))
    tokens = account["IdentityTokens"]
    check(tokens["LocaleName"].lower()=="us")
    for field in ("ExistingAccessToken","RefreshToken","PrivateKey","AdpToken"):
        check(encrypted(tokens[field]))
    if tokens.get("StoreAuthenticationCookie") is not None:
        check(encrypted(tokens["StoreAuthenticationCookie"]))
    for cookie in tokens.get("Cookies") or ():
        check(encrypted(cookie["Value"]))
    return account["AccountId"]


def save(profile, source):
    data = (profile/"AccountsSettings.json").read_bytes()
    check(validate(data)==source)
    check(not os.path.lexists(profile/"libation-master.key"))
    staged = STATE/"session.new"
    staged.unlink(missing_ok=True)
    with staged.open("xb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    staged.replace(STATE/"session")
    fd = os.open(STATE,os.O_DIRECTORY|os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def text(value):
    if not isinstance(value,str) or len(value)>1024:
        return ""
    value = " ".join(unicodedata.normalize("NFKC",value).split())
    if re.search(r"[@<>\\]|://|www\.|(?<![0-9])/|/(?![0-9])",value,re.I):
        return ""
    return value[:180] if not any(unicodedata.category(c).startswith("C") for c in value) else ""


def series_fields(row):
    # ExportDto joins multiple "order : name" pairs. Use the first listing
    # so an anthology or shared universe never duplicates a book.
    raw = row.get("SeriesOrder")
    if isinstance(raw, str) and len(raw) <= 2048:
        first = re.split(r",\s+(?=(?:\d+(?:\.\d+)?)?\s*: )", raw, maxsplit=1)[0]
        order, sep, name = first.partition(" : ")
        if sep and text(name):
            number = order.strip()
            return [text(name), number if re.fullmatch(r"\d{1,6}(?:\.\d{1,4})?", number) else ""]
    name = text(row.get("SeriesNames"))
    return [name, ""] if name else []


def project(raw, source):
    items = json.loads(raw.decode("utf-8-sig"))
    check(type(items) is list and 0<len(items)<=20000)
    rows = {}
    for row in items:
        check(row["Account"]==source and row["Locale"].lower()=="us")
        check(type(row["AbsentFromLastScan"]) is bool)
        if row["AbsentFromLastScan"]:
            continue
        asin = row["AudibleProductId"]
        check(re.fullmatch("[A-Za-z0-9]{10}",asin) and asin not in rows)
        title = text(row["Title"])
        if not title:
            continue
        minutes = row.get("LengthInMinutes")
        duration = minutes*60 if type(minutes) is int and 0<minutes<1000000 else 0
        fields = series_fields(row)
        for field in ("PictureId", "PictureLarge"):
            image = row.get(field)
            if type(image) is str and re.fullmatch(r"[A-Za-z0-9+_-]{5,64}", image):
                fields = (fields or ["",""]) + [image]
                break
        rows[asin] = [title,text(row.get("AuthorNames")),duration] + fields
    check(rows)
    return rows


HELPER = Path("/etc/bookside-us-v1/progress.dll")
HELPER_HASH="35a09971cd8e50e077b095fc365ec4f159267ecbf0b9178e859bce0e3c3be4da"


def read_request(client):
    """One validated request per connection: refresh, position, status or one download."""
    command = client.recv(7, socket.MSG_WAITALL)
    if command == b"REFRESH":
        return None, None
    if command == b"STATUS0":
        return b"status", None
    if command == b"GETD001":
        asin = client.recv(10, socket.MSG_WAITALL)
        check(re.fullmatch(rb"[A-Z0-9]{10}", asin))
        return None, asin.decode()
    check(HELPER.is_file() and not HELPER.is_symlink())
    if command == b"READ001":
        asin = client.recv(10, socket.MSG_WAITALL)
        check(re.fullmatch(rb"[A-Z0-9]{10}", asin))
        return b"READ " + asin + b"\n", None
    check(command in (b"SYNC001", b"SYNC002"))
    raw = client.recv(34, socket.MSG_WAITALL)
    asin, ms, duration, since = struct.unpack("!10sQQQ", raw)
    check(re.fullmatch(rb"[A-Z0-9]{10}", asin) and 0 < ms < duration < 100_000_000_000
          and 0 < since < 10**14)
    return (b"SAVE " if command == b"SYNC002" else b"") + asin + f" {ms} {duration} {since}\n".encode(), None


def resume_result(raw):
    # Do not forward helper logs, errors, titles, account data or raw server replies.
    if not re.fullmatch(rb"[0-9]{1,11} [0-9]{1,11} [0-9]{1,14}\n", raw):
        return "P34"
    ms, duration, updated = map(int, raw.split())
    if not (ms < duration and (updated or ms == 0)):
        return "P34"
    return [ms, duration, updated]


def send_position(exe, profile, env, request):
    # Use the verified runtime's apphost only in this per-request disposable tree.
    # The installed archive and the original CLI on disk remain untouched.
    check(not HELPER.is_symlink() and HELPER.stat().st_uid == 0)
    program = HELPER.read_bytes()
    check(hashlib.sha256(program).hexdigest() == HELPER_HASH)
    (exe.parent/"LibationCli.dll").write_bytes(program)
    reading = request.startswith(b"READ ")
    try:
        result = subprocess.run([exe], env=env, cwd=profile, input=request, timeout=9 if reading else 48,
                                stdout=subprocess.PIPE if reading else subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "P30"
    except OSError:
        return "P31"
    if reading and result.returncode == 0:
        return resume_result(result.stdout)
    if 20 <= result.returncode <= 30:
        return f"P{result.returncode}"
    return {0:"saved",10:"conflict",12:"mismatch",13:"unconfirmed"}.get(result.returncode,"P31")


def clear_staging(path):
    """Remove a previous run's book staging. Never follow a symlink out."""
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise ValueError()
    if path.exists():
        check(path.stat().st_uid==os.getuid())
        shutil.rmtree(path)


def operate(root, login, position=None, download=None):
    key = Path(os.environ["CREDENTIALS_DIRECTORY"])/NAME
    check(not key.is_symlink() and key.is_file() and key.stat().st_size==32)
    profile = root/"profile"
    profile.mkdir(mode=0o700)
    staging = root/"incoming"
    # Downloads stage on the service's private RAM-backed session mount, which
    # the unit caps at 7.5 GB: the system's small /var partition ran out of
    # space when staging used the state directory, and the mount holds both
    # copies of a book plus the runtime. A 60-hour book at High quality is
    # about 3.5 GB per copy, so 7.5 GB covers every title in existence.
    settings = "{}" if download is None else json.dumps(
        {"Books":str(staging),"InProgress":str(staging),
         "FileDownloadQuality":"High","UseWidevine":True,"Request_xHE_AAC":False})
    (profile/"Settings.json").write_text(settings)
    session = STATE/"session"
    if login:
        check(not os.path.lexists(session))
        data = b'{"Accounts":[]}'
    else:
        check(not session.is_symlink() and session.is_file())
        data = session.read_bytes()
        source = validate(data)
    (profile/"AccountsSettings.json").write_bytes(data)
    exe = unpack(root/"bin")
    env = dict(HOME=str(root),LIBATION_FILES_DIR=str(profile),LIBATION_MASTER_KEY_FILE=str(key),
               PATH="/usr/bin:/bin",TMPDIR=str(root),LANG="C.UTF-8",DOTNET_EnableDiagnostics="0")
    def run(*args, fd=None, terminal=False, seconds=None):
        result = subprocess.run([exe,*args],env=env,cwd=root,
            timeout=seconds if seconds else (600 if terminal else 180),
            stdin=None if terminal else subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            stdout=None if terminal else subprocess.PIPE,pass_fds=() if fd is None else (fd,))
        check(not os.path.lexists(profile/"libation-master.key"))
        return result
    def account():
        status = run("list-accounts","--bare")
        check(status.returncode==0)
        line, = status.stdout.decode("utf-8-sig").splitlines()
        fields=line.split("\t")
        check(len(fields)==6 and fields[2].lower()=="us" and fields[3:]==["yes","yes",""])
        check(fields[0]==source)
    if login:
        check(sys.stdin.isatty() and sys.stdout.isatty())
        check(run("list-accounts","--bare").stdout.strip()==b"No accounts configured.")
        source = getpass.getpass("Audible US email (hidden while typing): ").strip()
        check(re.fullmatch(r"[A-Za-z0-9_+.][A-Za-z0-9_.+-]{0,126}@[A-Za-z0-9.-]{1,160}",source))
        print("Open the link from Libation in a private browser window. Verify Amazon's domain before signing in.\n"
              "Paste the final address only at Libation's Paste URL prompt. Never paste a password here.",flush=True)
        result = run("login-external","--account",source,"--locale","us",terminal=True)
        check(result.returncode==0)
        account()
        save(profile,source)
        return
    if position is not None:
        outcome = send_position(exe, profile, env, position)
        try:
            save(profile, source)
        except Exception:
            return {"sync":"P32"}
        return {"resume":outcome} if type(outcome) is list else {"sync":outcome}
    if download is not None:
        # One confirmed library title at a time, requested by ASIN only.
        account()
        note("download: account verified")
        # Libation creates the configured Books directory as soon as any
        # command loads its settings, so it can already exist here.
        staging.mkdir(mode=0o700,exist_ok=True)
        # Wipe any staging left in the state directory by alpha.54-55, whose
        # downloads failed on the small /var partition's space limit.
        clear_staging(STATE/"staging")
        stop = threading.Event()
        watcher = threading.Thread(target=report_progress,args=(staging,stop),daemon=True)
        watcher.start()
        try:
            try:
                scan = run("scan")
            except subprocess.TimeoutExpired:
                note("download: scan timed out")
                return {"error":"scan"}
            finally:
                account()
                save(profile, source)
            if scan.returncode or not re.search(
                    rb"(?m)^Scan complete\.\r?\nTotal processed: [1-9][0-9]*\r?$",scan.stdout):
                note(f"download: scan rc={scan.returncode}")
                return {"error":"scan"}
            note("download: scan complete, starting liberate")
            try:
                result = run("liberate","--id",download,seconds=3300)
            except subprocess.TimeoutExpired:
                note("download: liberate timed out")
                return {"error":"timeout"}
            account()
            save(profile, source)
            note(f"download: liberate rc={result.returncode}")
            if result.returncode == 3:
                return {"error":"denied"}
            if result.returncode:
                return {"error":"download"}
            books = sorted(path for path in staging.rglob("*") if not path.is_symlink()
                           and path.is_file() and path.suffix.lower() in (".m4b",".m4a",".mp3"))
            sizes = [path.stat().st_size for path in books]
            note(f"download: {len(books)} files {sum(sizes)} bytes")
            if (not books or any(not 0 < size <= 4096*1024*1024 for size in sizes)
                    or sum(sizes) > 5120*1024*1024):
                if any(path.suffix.lower()==".aaxc" for path in staging.rglob("*")):
                    note("download: protected output only")
                    return {"error":"protected"}
                note("download: no usable files")
                return {"error":"download"}
            # Stream only after the run finished. No playable path leaves the service.
            out = sys.stdout.buffer
            out.write(json.dumps({"files":[[path.suffix.lower(),size]
                        for path,size in zip(books,sizes)]}).encode()+b"\n")
            out.flush()
            note("download: header sent, streaming")
            for path in books:
                with path.open("rb") as stream:
                    shutil.copyfileobj(stream, out, 1024*1024)
            out.flush()
            note("download: stream complete")
            return None
        finally:
            stop.set()
            watcher.join(3)
            (STATE/"progress").unlink(missing_ok=True)
            shutil.rmtree(staging,ignore_errors=True)
    # One account in an exclusive, newly reconstructed profile. Never pass the email to scan.
    account()
    try:
        result = run("scan")
    finally:
        account()
        save(profile,source)
    if result.returncode or not re.search(rb"(?m)^Scan complete\.\r?\nTotal processed: [1-9][0-9]*\r?$",result.stdout):
        return {"error":"scan"}
    with os.fdopen(os.memfd_create("bookside-library"),"w+b") as stream:
        fd=stream.fileno()
        check(run("export","--json","--path","/proc/self/fd/"+str(fd),fd=fd).returncode==0)
        check(0<os.fstat(fd).st_size<=MAX)
        stream.seek(0)
        raw=stream.read(MAX+1)
    account()
    save(profile,source)
    return {"books":project(raw,source)}


def acquire_lock(state):
    """Take the exclusive run lock, or None when another task holds it."""
    stream = (state/"busy").open("a")
    try:
        fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        stream.close()
        return None
    return stream


def main():
    owner = int(sys.argv[1])
    login = sys.argv[2:] == ["login"]
    check(os.getuid()==os.geteuid() and os.getuid() not in (0,owner))
    check(STATE.stat().st_uid==os.getuid() and not STATE.stat().st_mode & 0o077)
    position = None
    download = None
    if not login:
        with socket.socket(fileno=os.dup(0)) as client:
            _,uid,_=struct.unpack("3i",client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            client.settimeout(4)
            check(uid == owner)
            position, download = read_request(client)
            if position == b"status":
                # A progress peek never takes the run lock; it only reads the
                # byte count the running download publishes. Not noted: the
                # panel polls every few seconds and would flood the record.
                try:
                    staged = int((STATE/"progress").read_text())
                except (OSError, ValueError):
                    staged = 0
                client.sendall(json.dumps({"bytes":staged}).encode()+b"\n")
                return
            note("request "+("download" if download else
                "position" if position is not None else "refresh"))
            # The request is read. Restore blocking mode: this socket is also
            # stdout, and a lingering send timeout would kill long streams.
            client.settimeout(None)
    lock = acquire_lock(STATE)
    if lock is None:
        # One task at a time. Answer with a code instead of a silent close.
        note("lock busy")
        if not login:
            sys.stdout.buffer.write(json.dumps({"error":"busy"}).encode()+b"\n")
        return
    note("lock acquired")
    with lock:
        with tempfile.TemporaryDirectory(dir="/run/bookside-session") as tmp:
            try:
                result=operate(Path(tmp),login,position,download)
                note("operation returned")
            except Exception as failure:
                note(f"operate raised {type(failure).__name__}")
                if position is None and download is None:
                    raise
                result = {"sync":"P33"} if position is not None else {"error":"download"}
    if not login and result is not None:
        sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False).encode()+b"\n")
        note("response written")


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        note("unhandled "+type(exc).__name__)
        sys.exit(1)
