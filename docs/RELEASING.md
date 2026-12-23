# Releasing the CafresoHQ desktop app

Installers are built by `.github/workflows/desktop-installers.yml` from
`electron/` (see [electron/README.md](../electron/README.md) for what is in
them). Each carries its own Python, so members install nothing first.

| System | File on the release |
|---|---|
| Mac, Apple silicon | `CafresoHQ-<ver>-mac-arm64.dmg` |
| Mac, Intel | `CafresoHQ-<ver>-mac-x64.dmg` |
| Windows | `CafresoHQ-<ver>-win-x64.exe` |
| Linux | `CafresoHQ-<ver>-linux-x86_64.AppImage` |
| Cafreso Linux, Ubuntu, Debian | `cafresohq_<ver>_all.deb` ([LINUX_PACKAGE.md](LINUX_PACKAGE.md)) |

The `.zip`, `.blockmap` and `latest*.yml` files on the release are for the
in-app updater. Leave them there.

## Try a build without releasing

GitHub, Actions tab, **desktop installers**, **Run workflow** (or push a
`desktop-v*` tag). The installers are under Artifacts on the run page.
Nothing is published.

## Make a release

1. Tag trunk with the version and push the tag:
   `git tag v1.2.0 && git push origin v1.2.0`
2. The workflow builds them all, checks each bundled office starts, and makes
   a **draft** release called `v1.2.0`.
3. Open the draft on GitHub, read the notes, and press **Publish**.

Only a published release reaches members. Installed apps check for one when
they open and every six hours. Setting `CAFRESOHQ_NO_AUTO_UPDATE=1` turns that
off.

| Installed version | What the member sees |
|---|---|
| Windows and Linux, 1.0.0 and later | It downloads in the background, then "Restart now" or "Later" (installed on the next quit) |
| Mac, 1.0.0 and 1.0.1 | "Ready to install", but **Restart now** does nothing: macOS refuses the update. They have to download the new version once from cafreso.com/download |
| Mac, 1.1.0 and later, not signed | A question to download it, then they drag it into Applications |
| Mac, signed with a Developer ID | Same as Windows and Linux |
| `.deb` | Nothing. Install the new `.deb` |

A signed Mac app only updates by itself from a version that was signed too, so
the first signed release is still one drag.

Tags with a dash (`v1.2.0-beta.1`) become pre-releases. The workflow refuses
to overwrite a release that is already published; tag a new version instead.

## Signing (add when ready)

Without signing the installers still work, but Mac and Windows show an
"unknown developer" step on first open, and a Mac member drags each update into
Applications by hand.
Each system starts signing by itself once its secrets are added in GitHub:
Settings, Secrets and variables, Actions. The workflow only reads them.

### Mac: Apple Developer ID and notarization

Needs a paid Apple Developer account.

| Secret | What it is |
|---|---|
| `MAC_CERT_P12_BASE64` | The "Developer ID Application" certificate exported from Keychain as `.p12`, then base64 encoded (`base64 -i cert.p12 \| pbcopy`) |
| `MAC_CERT_PASSWORD` | The password given to the `.p12` when exporting |
| `APPLE_ID` | Apple ID email of the developer account |
| `APPLE_APP_SPECIFIC_PASSWORD` | An app-specific password made at account.apple.com |
| `APPLE_TEAM_ID` | The 10-character team id (developer.apple.com, Membership) |

### Windows: pick one

**Azure Artifact Signing** (formerly Trusted Signing). This is usually the
cheapest route, and new certificates can no longer be exported as files.

| Kind | Name | What it is |
|---|---|---|
| secret | `AZURE_TENANT_ID` | Tenant of the app registration allowed to sign |
| secret | `AZURE_CLIENT_ID` | That app registration's client id |
| secret | `AZURE_CLIENT_SECRET` | A client secret for it |
| variable | `AZURE_SIGN_ENDPOINT` | Region endpoint, e.g. `https://eus.codesigning.azure.net` |
| variable | `AZURE_SIGN_ACCOUNT` | Signing account name |
| variable | `AZURE_SIGN_PROFILE` | Certificate profile name |
| variable | `AZURE_SIGN_PUBLISHER` | Publisher name exactly as on the certificate |

**Or a certificate file** you can export as `.pfx`: `WIN_CERT_PFX_BASE64`
(base64 of the `.pfx`) and `WIN_CERT_PASSWORD`.

### Linux

Not signed. The updater checks each download against the sha512 in
`latest-linux.yml`.
