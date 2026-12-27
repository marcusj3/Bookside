"""Unprivileged launcher. Only the official CLI receives the interactive browser response."""
import hashlib
import os
from pathlib import Path
import platform
import subprocess
import sys
import urllib.request

ROOT=Path(__file__).resolve().parent
ADMIN="7fd33132948f5f8f2aeb00418300035d2f16ddd84eec6ca80d23297b67060423"
WORKER="c9852904c6824ab2a782555a3ac93a964e36eea919f6cc2088252c8941e76723"
URL="https://github.com/LibationOrg/Libation/releases/download/v14.3.4/Libation.14.3.4-linux-chardonnay-amd64.deb"
DIGEST="e1d02c1f1eb90951b83bc657636421229e42d2596857de0ca5d3a9ff9cdd0568"
GUARD="""import hashlib,sys
data=sys.stdin.buffer.read(%d)
if hashlib.sha256(data).hexdigest()!=%r: sys.exit(31)
exec(compile(data,'bookside-us-admin','exec'))
"""


def dialog(kind,message):
    return subprocess.run(["/usr/bin/kdialog","--title","Bookside · Audible US",kind,message]).returncode==0


def choose():
    base=Path("/etc/bookside-us-v1")
    if base.exists():
        options=["/usr/bin/kdialog","--title","Bookside · Audible US","--menu","Manage Libation"]
        if not Path("/run/bookside-us-v1.sock").exists():
            options.extend(["login","Retry sign-in"])
        if (base/"progress.dll").exists():
            options.extend(["sync","Update Audible progress sync","nosync","Turn off Audible progress sync"])
        else:
            options.extend(["sync","Enable automatic Audible progress sync"])
        options.extend(["diagnose","Diagnose last service runs",
                        "update","Update service in place, keep sign-in",
                        "remove","Remove service, sealed key and local account"])
        choice=subprocess.run(options,stdout=subprocess.PIPE,text=True)
        if choice.returncode or choice.stdout.strip() not in ("login","remove","sync","nosync","diagnose","update"):
            return
        if choice.stdout.strip()=="nosync":
            return "nosync"
        if choice.stdout.strip()=="sync":
            if dialog("--yesno","Enable two-way sync? On opening a matched book the newer position wins, including rewinds. Pausing or stopping can update Audible US. Other apps under your SteamOS user can request position reads and writes. No new sign-in. Reopen this shortcut to disable."):
                return "sync"
            return
        if choice.stdout.strip()=="remove":
            if dialog("--yesno","Remove Bookside's Libation service, sealed key, session and runtime? Local books stay in place. This does not revoke the device with Amazon."):
                return "remove"
            return
        if choice.stdout.strip()=="diagnose":
            return "diagnose"
        if choice.stdout.strip()=="update":
            if dialog("--yesno","Update Bookside's Libation service in place? Keeps your sign-in, sealed key and settings. No new download. Close Bookside's library view first; a running task is refused."):
                return "update"
            return
        action="login"
    else:
        action="install"
        if not dialog("--yesno","Install Libation 14.3.4 for Audible US? Downloads 64 MB from GitHub. Adds a separate on-demand system service and stores the session under its own identity with a TPM-sealed encryption key. Bookside can request library listings and download books you choose into Music/Libation/Books, one at a time. Already installed? Use Update service in place to keep your sign-in. Reopen this shortcut to remove it."):
            return
    if not dialog("--yesno","Before proceeding, disable clipboard history, clipboard sync and screen sharing. Use a private browser window. Your email can appear in the local process list. The final URL may be visible in the terminal. Paste it only into Libation, then clear the clipboard. Never share it.\n\nIs clipboard history off and are you ready?"):
        return
    return action


def run():
    if (sys.platform!="linux" or platform.machine()!="x86_64" or os.getuid()==0
            or not sys.stdin.isatty() or sys.argv[1:]!=["audible"]):
        return
    action=choose()
    if not action:
        return
    source=(ROOT/"us_admin.py").read_bytes()
    worker=(ROOT/"us_worker.py").read_bytes()
    if hashlib.sha256(source).hexdigest()!=ADMIN or hashlib.sha256(worker).hexdigest()!=WORKER:
        raise ValueError()
    payload=source
    if action in ("sync","update"):
        payload+=worker+(ROOT/"progress.dll").read_bytes()
    if action=="diagnose":
        print("Use your SteamOS sudo password at the sudo prompt. Never type an Amazon password here.",flush=True)
        try:
            result=subprocess.run(["/usr/bin/sudo","-k","--","/usr/bin/python3","-I","-S","-B","-c",
                GUARD % (len(source),ADMIN),action],input=source,cwd="/",stdout=subprocess.PIPE,
                timeout=300)
        finally:
            print("\033[2J\033[3J\033[H",end="",flush=True)
        report=result.stdout.decode(errors="replace").strip()
        if result.returncode:
            dialog("--error","Diagnosis did not run [US"+str(result.returncode)+"]. Share only the error code.")
        else:
            dialog("--msgbox",report or "No service records in this boot.")
        return
    if action=="install":
        print("Downloading and verifying the official Linux package…",flush=True)
        with urllib.request.urlopen(URL,timeout=90) as reply:
            data=reply.read(64209021)
            if not reply.geturl().startswith("https://") or hashlib.sha256(data).hexdigest()!=DIGEST:
                raise ValueError()
        payload+=worker+data[-64208076:]
    print("Use your SteamOS sudo password at the sudo prompt. Never type an Amazon password here.",flush=True)
    try:
        code=subprocess.run(["/usr/bin/sudo","-k","--","/usr/bin/python3","-I","-S","-B","-c",
            GUARD % (len(source),ADMIN),action],input=payload,cwd="/").returncode
    finally:
        print("\033[2J\033[3J\033[H",end="",flush=True)
    if action=="update":
        if code==0:
            dialog("--msgbox","Service updated. Your sign-in, key and library stay in place. Reopen My Library and select Refresh Audible to load series and cache covers.")
        else:
            dialog("--error","Update incomplete [US"+str(code)+"]. Reopen this shortcut to retry, or remove and reinstall fully. Share only the error code.")
        return
    if action in ("sync","nosync"):
        if code==0:
            dialog("--msgbox","Audible progress sync "+("enabled. Restart local playback in Bookside." if action=="sync" else "disabled."))
        else:
            dialog("--error","Could not update progress sync. Leave the service installed and check the signed plugin version.")
        return
    if action=="remove" and code==0:
        dialog("--msgbox","Removed. Reopen My Library to clear the previous view.")
        return
    note="Clear the clipboard and close the private browser window before restoring clipboard history."
    if code==0:
        dialog("--msgbox",note+"\n\nIn Decky open Bookside → My Library → Refresh Audible.")
    else:
        dialog("--error",note+"\n\nSetup incomplete [US"+str(code)+"]. Reopen this shortcut to retry or remove. Share only the error code.")


if __name__=="__main__":
    try:
        run()
    except Exception:
        dialog("--error","Could not complete setup. Check the network and signed beta. Clear the clipboard and close the private browser window.")
