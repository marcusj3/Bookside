"""Verify a signed release with the previous version's actual updater code.

Run from anywhere with the mode and the feed directory:

  python3 tools/verify_release.py local /path/to/feed
  python3 tools/verify_release.py live  /path/to/feed

local checks the signed local feed. live fetches the GitHub
feed the installed plugin uses. Both verify the signature, digest and staged
ZIP with the updater code from the previous release commit (PREVIOUS=commit
to override HEAD~1). Exits nonzero when the feed does not offer the version
in package.json yet, so a shell loop can retry.
"""
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FILES = ["py_modules/bookside_library.py", "py_modules/bookside_embedded.py",
         "main.py", "package.json", "update-public.pem"]


def previous_commit():
    return os.environ.get("PREVIOUS") or subprocess.check_output(
        ["git", "-C", str(REPO), "rev-parse", "HEAD~1"], text=True).strip()


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("local", "live"):
        raise SystemExit(__doc__)
    mode, releases = sys.argv[1], Path(sys.argv[2]).resolve()
    version = json.loads((REPO/"package.json").read_text())["version"]
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root/"py_modules").mkdir()
        sys.path.insert(0, str(root/"py_modules"))
        source = previous_commit()
        files = list(FILES)
        if subprocess.check_output(["git","-C",str(REPO),"ls-tree","--name-only",source,"py_modules/bookside_covers.py"]):
            files.append("py_modules/bookside_covers.py")
        for name in files:
            (root/name).write_bytes(subprocess.check_output(
                ["git", "-C", str(REPO), "show", source+":"+name]))
        check = runpy.run_path(str(root/"main.py"))["verified_beta"]
        if mode == "local":
            check.__globals__["beta_file"] = lambda ext, limit, query="", stable=False: (
                releases/(("stable" if stable else "beta")+ext)).read_bytes()
        elif any(key in os.environ for key in ("https_proxy", "HTTPS_PROXY")):
            # Publishing inside a sandbox that only allows proxied egress: the
            # updater's direct no-proxy connection is a SteamOS property, so
            # route the same live URL through the proxy. The signature, digest
            # and byte-compare checks still run the real updater code.
            beta = check.__globals__["BETA"]
            def via_proxy(ext, limit, query="", stable=False):
                import urllib.request
                url = beta.rsplit("/",1)[0]+"/stable" if stable else beta
                with urllib.request.urlopen(url+ext+query, timeout=20) as response:
                    data = response.read(limit+1)
                if response.status != 200 or not 0 < len(data) <= limit:
                    raise check.__globals__["UpdateError"]("Beta file was empty or oversized.")
                return data
            check.__globals__["beta_file"] = via_proxy
        preview = check(root, root, shutil.which("openssl"), preview=True)
        print(preview["message"])
        if preview.get("version") != version or "file" in preview:
            raise SystemExit(f"feed does not offer {version} yet")
        result = check(root, root, shutil.which("openssl"),
                       expected=(preview["version"], preview["hash"]))
        print(result["message"])
        if result.get("version") != version:
            raise SystemExit(f"verification failed for {version}")
        feed = "stable" if "-" not in json.loads((root/"package.json").read_text())["version"] else "beta"
        if next(root.glob("*.zip")).read_bytes() != (releases/(feed+".zip")).read_bytes():
            raise SystemExit("downloaded ZIP differs from the local build")


if __name__ == "__main__":
    main()
