<p align="center">
  <img src="artwork/wide.png" width="920" alt="Bookside — a gamer in headphones reading a book">
</p>

# Bookside for Decky Loader

Listen to audiobooks while you play on SteamOS. Browse your library, control playback and balance game and book audio without leaving Quick Access. Designed for x86-64 SteamOS handhelds and developed on a Legion Go S.

[Latest release](https://github.com/marcusj3/Bookside/releases/latest) · [Steam artwork](artwork/) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Install or update

Already using Bookside? Select **Bookside → Check for updates**. Finish transfers and stop playback before confirming installation. Version 1.2.1 moves future update checks to this repository. Existing users keep their library, settings and service. No new sign-in is required for this update.

For a new installation, open **Decky Settings → Developer → Install Plugin from URL** and enter

```text
https://github.com/marcusj3/Bookside/raw/main/stable.zip
```

Alternatively, install the versioned plugin ZIP from the [latest release](https://github.com/marcusj3/Bookside/releases/latest). The automatic source archives are for development.

## Listen offline

Place playable M4B, M4A or MP3 files in `~/Audiobooks`, `~/Music/Libation/Books` or `~/Libation/Books`. Open **My Library** and choose **Refresh → Scan device**. Without an Audible service, Refresh scans local files directly. Local playback requires no account.

- Browse by recent listening, title, author or series. Filter to downloaded books and resume by percentage.
- Play, pause and skip 30 seconds in either direction. Chapter display depends on the book's metadata. Speed ranges from 0.5× to 2× on supported systems. Remaining time follows your speed.
- Choose a game audio source. Reset balance restores a 50/50 mix and both individual levels to 100%. Hardware volume controls master output.
- Open **Performance & settings** for resource readings and headphone options. Bluetooth media commands depend on SteamOS routing.
- To remove a local copy, select its trash icon and confirm the title. The file moves to system Trash. Saved progress stays intact.

## Optional Audible US service

Bookside is independent of Amazon and Audible. The unofficial integration uses Libation and a separate local service. Only use content you are authorized to access. Availability depends on the service and your account.

1. Open **My Library → Create Audible US shortcut** if the shortcut is missing. Open **Bookside Audible US** in Desktop Mode. Review the administrator prompts for the separate service, TPM-backed storage and verified Libation package.
2. Disable clipboard history, clipboard sync and screen sharing before login. Use a private browser window. The account email can briefly appear in the process list. The return URL is sensitive. Paste it only into the local login prompt, clear the clipboard and close the private window.
3. Choose **My Library → Refresh → Refresh Audible**. Refresh requests missing covers from Amazon by image ID. Turn off **Downloaded only** to see titles without local files.
4. Stop playback and select the download arrow for an eligible book. Keep the plugin loaded until the transfer finishes. Bookside handles one download at a time. Select **Play offline** or **Resume**.
5. To enable optional two-way progress sync, reopen the Desktop shortcut and choose **Enable automatic Audible progress sync**. For verified matches, the newer position wins, including rewinds. Use **Sync now** after reconnecting or waking the handheld.

Other applications running under your Steam user can request supported service operations. Read [Security](SECURITY.md) before connecting an account. The Desktop shortcut also manages service updates and removal.

## Project

The public source history starts with 1.2.1. The earlier signed releases and transition feed remain available in [Bookside-Releases](https://github.com/marcusj3/Bookside-Releases). Bookside uses the [BSD 3-Clause license](LICENSE). See [third-party notices](THIRD_PARTY.md) for component licenses and attribution.
