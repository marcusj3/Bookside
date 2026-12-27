# Developing Bookside

Use a current Node.js LTS release, npm, Python 3.11 or newer and OpenSSL. Work on a branch and use synthetic data. Never commit a user profile, credentials, diagnostic dumps, local audio or personal library metadata.

```sh
npm ci --ignore-scripts
npm run build -- --forceExit
node smoke.mjs
python3 -m unittest
```

The frontend smoke suite runs against simulated Decky components. The Python tests use temporary files and local sockets. Test controller navigation, long labels, playback and suspend on a handheld before releasing layout changes.

The checked-in progress.dll is the pinned position helper. See [its source and build](progress/README.md) before changing the service. A signing key is unnecessary to build or test the frontend.

## Maintainer releases

Use a reviewed clean checkout on the signing machine. Update the package, lockfile, panel and helper versions together. Run the checks above. Only the designated maintainer should run the packaging tool with the existing Keychain key. Do not initialize a replacement key. Set BOOKSIDE_DENYLIST to an optional local file containing one additional forbidden pattern per line.

```sh
python3 tools/package_beta.py .
PREVIOUS=v1.2.1 python3 tools/verify_release.py local .
```

For future releases set PREVIOUS to the appropriate prior installed tag. Stable versions write both feeds. A prerelease writes only the beta feed, so test it with a previous prerelease. Review the staged source, notices, ZIP manifest and signatures. Use a fresh version and tag. Publish the versioned ZIP as a GitHub release asset. After pushing the feed files to main, repeat verification in live mode. The updater selects the channel from the installed version.
