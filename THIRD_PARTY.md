# Bookside credits and redistribution

Bookside's original code uses the BSD 3-Clause license. The [source and build instructions](https://github.com/marcusj3/Bookside) are available for each public release under its version tag. Each dependency retains its own license.

| Component | Use and attribution |
|---|---|
| [Steam Deck Homebrew](https://github.com/SteamDeckHomebrew/decky-plugin-template) | Plugin template, BSD 3-Clause. Original Copyright (c) 2022-2024, Steam Deck Homebrew. All rights reserved. See LICENSE for terms. |
| [Decky API](https://github.com/SteamDeckHomebrew/loader-api) and [Decky UI](https://github.com/SteamDeckHomebrew/decky-frontend-lib) | SteamDeckHomebrew Team, LGPL-2.1. API code is bundled and the Decky loader provides UI components. See licenses/LGPL-2.1.txt. |
| [React Icons](https://github.com/react-icons/react-icons) | MIT, kamijin_fanta and contributors. See licenses/React-Icons.txt. |
| [Font Awesome Free 5](https://fontawesome.com/) | Icons by Fonticons, Inc., [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). SVGs adapted for React by React Icons, rendered at custom colors and sizes. |
| [React](https://github.com/facebook/react) and [tslib](https://github.com/microsoft/tslib) | React is provided by the host. See licenses/React.txt and licenses/tslib.txt. |

The lockfile identifies exact dependency versions and integrity hashes. Rebuild with the steps in CONTRIBUTING.md. To substitute a modified Decky library, install the local replacement after npm ci and rebuild the frontend. Do not present modified builds as official signed releases.

## Optional Audible US integration

The installer retrieves [Libation 14.3.4](https://github.com/LibationOrg/Libation/releases/tag/v14.3.4) separately. Libation is distributed by its authors under GPL-3.0. Its runtime and third-party assemblies are not bundled in the Bookside ZIP. The corresponding [Libation source](https://github.com/LibationOrg/Libation/tree/v14.3.4) and licenses/GPL-3.0.txt are available for reference.

The position helper is built from progress/Program.cs using the assemblies listed in progress/Bookside.Progress.csproj. See progress/README.md for the build instructions. Its interface follows the [Unabridged position interface](https://github.com/hk-vk/unabridged/blob/main/crates/audible/src/api/position.rs). The optional integration is unofficial. Audiobooks, book covers, names and trademarks remain with their respective owners.
