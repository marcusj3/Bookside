# Reporting a security issue

Report sensitive issues through [GitHub private vulnerability reporting](https://github.com/marcusj3/Bookside/security/advisories/new). Include the Bookside version, SteamOS version, expected behavior and reproduction steps using fictional data. Keep sensitive details out of public issues.

Never attach sign-in URLs, account files, tokens, cookies, wallet or TPM data, your library, or unredacted logs. Report suspected account compromise directly to your account provider.

## Trust boundaries

The Decky plugin can read local audiobook files and control audio in your Steam session. The optional Audible US helper uses a separate service identity, protected account storage and a TPM-backed key. Other software running as your Steam user can request supported operations on the service socket. Only install plugins you trust.

A first install depends on the download source. Later in-panel updates check signed version metadata, the ZIP digest and the requested version before installation. Signing takes place outside GitHub. Never use the release signing environment to execute code from untrusted pull requests.
