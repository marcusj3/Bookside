"""Verified installer. Never run Libation as root or unpack the package here."""
import hashlib
import fcntl
import os
from pathlib import Path
import pwd
import secrets
import stat
import subprocess
import sys
import shutil

NAME="bookside-us-v1"
BASE=Path("/etc")/NAME
DATA=Path("/home")/("."+NAME)
UNITS=Path("/etc/systemd/system")
SOCKET=UNITS/(NAME+".socket")
SERVICE=UNITS/(NAME+"@.service")
ENV=dict(PATH="/usr/bin:/bin",LC_ALL="C",SYSTEMD_COLORS="0")
HASH="0aca3a754fa151640aa2d2908cb72c5d15a0033e91cafd5f5a2ac1cb4df76a79"
LEGACY_HASH="7595618faa175f52365cd7405be317679553acc586d01b21a5f1c9e19d4ffc7b"
V30_WORKER="0ec683dc63f061416384bfdf16a88acd9b837bffb82c51e9394b47a5a4dede30"
V30_HELPER="03cc14a51263fcd0af39d6a6c14311ce0c11d97541e959edf8347acb4755ae84"
V31_WORKER="def5cf9463947ce7458c1d06ab625d587122090e5990470dff9febd0de828abb"
V31_HELPER="087366514dd0c34d3df3097c474a72ac8524fd64e63b1c57a026669b0f246eca"
V36_WORKER="476f77b158d49d083bfcca00f6e89a5bea3b02c4b29056447f876385997ac5d9"
V37_WORKER="b85c65c043dd77e31f634ad36c0b23ece05df03dab1afa7e5532258befb271da"
V39_WORKER="d3b5857313ae9342edadd7abc727198ac37f3d4c8ccf9eddc352eec259e6c7ea"
V41_WORKER="0509c3a93f4dd7ea7dba888290e7c52c01a0aa30a5f20223287e50baabeb924d"
V42_WORKER="60bf30c49222073c4a8fb816cb03496041ba26087219fd6a0a6ea4fbffe41649"
V43_WORKER="763aa6fa30db85854f3abbb9bee6b0e9844694b857f8c9e23744caba15007028"
V44_WORKER="9301ad3476fe5f4fc3864c1e03d36df50ff2d96a478cdb80a9ce0d90df7e2204"
V45_WORKER="7fc9217c726915382e45d32f8dd17369b37e0c2c93c7ab604dd242125d030ece"
V46_WORKER="d35e64ee3d688cf8afb7fbfc18df6102cec1319eb2c1ebe5f582d8b298382b62"
V47_WORKER="9f1071fe9d07bd978f4ea9aa84ddd10598331106f9cff32534dd295f5f5f8c72"
V48_WORKER="d10e692b8cf01ad1cc5276ab0f2db85fbd7919cc6635cfa57b6e87ff1799dea8"
V49_WORKER="45e02f0158433733bad62cf3b1a109dcd16cf4bead49cf55d6d7f2b24a2551d2"
V50_WORKER="5788cbc81d5abe95d00407774878f05fdad1cea34189e8f27c1156deae969197"
V51_WORKER="4afc4c103e117f7c3b827d3b2e30f322d1be23fe629cd45ab6dc2fb81f9048ec"
V52_WORKER="95f54b13a59fc5360f2f0d62ce36c76dcddfa1fb79f9276d2707b8ea881ea5a7"
V64_WORKER="757d48c34a162284ce81455f2fc67c098deddb8ec35f54bc72a135c27b732034"
BETA3_WORKER="7e61f9e464a80ef10aa0021d3eddc11edc58f8784c65e8f7c9ce133e5bf1f4e9"
BETA4_WORKER="d7dc7ae0b682753b093ea42c6d7650913df1a13ea7dbf3a0a8e088eb0a09675c"
WORKER_HASH="c9852904c6824ab2a782555a3ac93a964e36eea919f6cc2088252c8941e76723"
HELPER_HASH="35a09971cd8e50e077b095fc365ec4f159267ecbf0b9178e859bce0e3c3be4da"
PROPERTIES=[
    "DynamicUser=yes","User="+NAME,"StateDirectory="+NAME,"StateDirectoryMode=0700",
    "LoadCredentialEncrypted="+NAME+":"+str(BASE/"key.cred"),
    "PrivateDevices=yes","ProtectHome=tmpfs","BindReadOnlyPaths="+str(DATA),
    "ProtectSystem=strict","ProtectKernelTunables=yes","ProtectControlGroups=yes",
    "ProtectKernelModules=yes","NoNewPrivileges=yes","CapabilityBoundingSet=",
    "UMask=0077","LimitCORE=0","MemoryMax=8192M","TasksMax=128","PrivateTmp=yes",
    "TemporaryFileSystem=/run/bookside-session:rw,nosuid,nodev,exec,size=7680M,mode=1777",
    "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK","TimeoutStopSec=5s",
]


def check(ok):
    if not ok:
        raise ValueError()


def write(path,data,mode,created):
    with path.open("xb") as f:
        created.append(path)
        f.write(data)
        f.flush()
        os.fchmod(f.fileno(),mode)
        os.fsync(f.fileno())


def call(args,data=None):
    return subprocess.run(args,env=ENV,timeout=50,check=True,input=data or b"",
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout


def ctl(*args):
    return call(["/usr/bin/systemctl",*args])


def trusted(folder):
    info=folder.lstat()
    check(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and not info.st_mode & 0o022)


def worker(uid):
    return ["/usr/bin/python3","-I","-S","-B",str(BASE/"worker.py"),str(uid)]


def units(uid):
    sock=f"""[Unit]
Description=Bookside US on-demand library
[Socket]
ListenStream=/run/{NAME}.sock
SocketUser={uid}
SocketMode=0600
Accept=yes
MaxConnections=2
RemoveOnStop=yes
[Install]
WantedBy=sockets.target
"""
    service="""[Unit]
Description=Bookside US metadata refresh
CollectMode=inactive-or-failed
PartOf=bookside-us-v1.socket
[Service]
Type=exec
StandardInput=socket
StandardOutput=socket
StandardError=null
RuntimeMaxSec=3600s
"""+"\n".join(PROPERTIES)+"\nExecStart="+" ".join(worker(uid))+"\n"
    return [(SOCKET,sock.encode()),(SERVICE,service.encode())]


def install(uid,program,archive):
    check(hashlib.sha256(program).hexdigest()==WORKER_HASH and hashlib.sha256(archive).hexdigest()==HASH)
    for path in (BASE,DATA,SOCKET,SERVICE,Path("/var/lib")/NAME,Path("/var/lib/private")/NAME,
                 UNITS/"sockets.target.wants"/SOCKET.name):
        check(not os.path.lexists(path))
    try:
        pwd.getpwnam(NAME)
    except KeyError:
        pass
    else:
        raise ValueError()
    sample=secrets.token_bytes(32)
    cmd=["/usr/bin/systemd-creds","--no-ask-password","--name="+NAME]
    blob=call(cmd+["--with-key=host+tpm2","encrypt","-","-"],sample)
    check(blob and secrets.compare_digest(call(cmd+["decrypt","-","-"],blob),sample))
    created=[]
    try:
        for folder in (BASE,DATA):
            folder.mkdir(mode=0o755)
            created.append(folder)
            folder.chmod(0o755)
        for path,value,mode in [(BASE/"owner",str(uid).encode(),0o644),(BASE/"key.cred",blob,0o600),
                (BASE/"worker.py",program,0o644),(DATA/"data.tar.xz",archive,0o644),
                *((p,v,0o644) for p,v in units(uid))]:
            write(path,value,mode,created)
        ctl("daemon-reload")
    except Exception:
        for path in reversed(created):
            if path in (BASE,DATA):
                path.rmdir()
            else:
                path.unlink(missing_ok=True)
        raise


def verify(uid, strict=True):
    trusted(BASE)
    trusted(DATA)
    check((BASE/"owner").read_bytes()==str(uid).encode())
    check(not (BASE/"worker.py").is_symlink())
    check(hashlib.sha256((BASE/"worker.py").read_bytes()).hexdigest() in (LEGACY_HASH,V30_WORKER,V31_WORKER,V36_WORKER,V37_WORKER,V39_WORKER,V41_WORKER,V42_WORKER,V43_WORKER,V44_WORKER,V45_WORKER,V46_WORKER,V47_WORKER,V48_WORKER,V49_WORKER,V50_WORKER,V51_WORKER,V52_WORKER,V64_WORKER,BETA3_WORKER,BETA4_WORKER,WORKER_HASH))
    if not strict:
        return
    for path,data in units(uid):
        check(not path.is_symlink() and path.read_bytes()==data)


def read_program():
    return sys.stdin.buffer.read(18463)


def progress(uid, enable):
    verify(uid)
    target = BASE/"progress.dll"
    if not enable:
        target.unlink(missing_ok=True)
        return
    program = read_program()
    helper = sys.stdin.buffer.read(65537)
    check(hashlib.sha256(program).hexdigest() == WORKER_HASH)
    check(hashlib.sha256(helper).hexdigest() == HELPER_HASH)
    if os.path.lexists(target):
        check(not target.is_symlink() and target.is_file())
        check(hashlib.sha256(target.read_bytes()).hexdigest() in (V30_HELPER, V31_HELPER, HELPER_HASH))
    # Both hashes must match before replacement. A partial upgrade fails closed.
    for name, data in (("worker.py",program),("progress.dll",helper)):
        staged = BASE/(name+".new")
        staged.unlink(missing_ok=True)
        try:
            write(staged,data,0o644,[])
            staged.replace(BASE/name)
        finally:
            staged.unlink(missing_ok=True)


def login(uid):
    verify(uid)
    if (Path("/var/lib/private")/NAME/"session").is_file():
        ctl("enable","--now",SOCKET.name)
        return 0
    args=["/usr/bin/systemd-run","--quiet","--wait","--collect","--pty","--service-type=exec",
          "--property=RuntimeMaxSec=720s",*["--property="+p for p in PROPERTIES],*worker(uid),"login"]
    with open("/dev/tty","r+b",buffering=0) as tty:
        result=subprocess.run(args,env=ENV,stdin=tty,stdout=tty,stderr=tty,timeout=750)
    if result.returncode:
        return 32
    ctl("enable","--now",SOCKET.name)
    return 0


def remove(uid):
    # A unit update must not trap an older install: allow removal without it.
    verify(uid, strict=False)
    ctl("disable","--now",SOCKET.name)
    # Only this dedicated directory is owned by these units. Never follow user symlinks.
    private=Path("/var/lib/private")/NAME
    link=Path("/var/lib")/NAME
    if private.exists():
        check(private.is_dir() and not private.is_symlink())
        check(link.is_symlink() and link.resolve()==private.resolve())
        check(all(p.name in ("session","session.new","busy","progress","last-run","staging") for p in private.iterdir()))
        for p in private.iterdir():
            if p.name=="staging":
                check(p.is_dir() and not p.is_symlink())
                shutil.rmtree(p)
            else:
                p.unlink()
        link.unlink()
        private.rmdir()
    (BASE/"progress.dll").unlink(missing_ok=True)
    for path in (BASE/"key.cred",BASE/"worker.py",BASE/"owner",DATA/"data.tar.xz",SOCKET,SERVICE):
        path.unlink()
    DATA.rmdir()
    BASE.rmdir()
    ctl("daemon-reload")


def update(uid):
    """Replace the worker, helper and unit files in place, keeping the key and session."""
    verify(uid, strict=False)
    program = read_program()
    helper = sys.stdin.buffer.read(65537)
    check(hashlib.sha256(program).hexdigest() == WORKER_HASH)
    check(hashlib.sha256(helper).hexdigest() == HELPER_HASH)
    busy = call(["/usr/bin/systemctl","list-units",NAME+"@*.service","--state=running",
                 "--no-legend","--plain","--no-pager"]).decode()
    check(not busy.strip())
    # Both hashes verified above; a partial upgrade fails closed.
    files = [(BASE/"worker.py",program)]+units(uid)
    if (BASE/"progress.dll").is_file():
        files.append((BASE/"progress.dll",helper))
    for path,data in files:
        staged = Path(str(path)+".new")
        staged.unlink(missing_ok=True)
        try:
            write(staged,data,0o644,[])
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
    ctl("daemon-reload")
    ctl("restart",SOCKET.name)


def worker_record():
    """The worker's breadcrumb file, wherever this systemd release keeps state."""
    for path in (Path("/var/lib/private")/NAME/"last-run", Path("/var/lib")/NAME/"last-run"):
        try:
            return path.read_text(errors="replace").splitlines()
        except OSError:
            continue
    return None


def diagnose(uid):
    """Show the service's own lifecycle records as root, for the panel-free case."""
    verify(uid, strict=False)
    result = subprocess.run(["/usr/bin/journalctl","--no-pager","-o","cat","-n","24",
                             "-u",NAME+"@*.service","-u",NAME+".socket"],
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=30,env=ENV)
    lines = [line.strip() for line in result.stdout.decode(errors="replace").splitlines()
             if line.strip()]
    print("\n".join(lines[-12:]) if lines else "No service records in this boot. The service never ran, or the journal is empty.")
    record = worker_record()
    if record:
        print("\nWorker's own record, newest last:\n" + "\n".join(record[-20:]))
    return 0


def main():
    uid=int(os.environ["SUDO_UID"])
    check(os.getuid()==0 and uid>0 and len(sys.argv)==2)
    os.umask(0o077)
    lock=os.open("/run/bookside-us-v1-setup.lock",os.O_CREAT|os.O_NOFOLLOW|os.O_RDWR,0o600)
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    trusted(Path("/home"))
    trusted(UNITS)
    action=sys.argv[1]
    if action=="install":
        program=read_program()
        archive=sys.stdin.buffer.read(64208077)
        install(uid,program,archive)
    elif action in ("sync","nosync"):
        progress(uid,action=="sync")
        return 0
    elif action=="update":
        update(uid)
        return 0
    elif action=="diagnose":
        return diagnose(uid)
    elif action=="remove":
        remove(uid)
        return 0
    elif action!="login":
        return 31
    return login(uid)


if __name__=="__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(33)
