# Releasing the CafresoHQ desktop app

The installers are built by `.github/workflows/release.yml` from the `electron/`
app. Each one is a normal desktop app that starts `serve.py` and opens the
office in its own window.

| System  | Files on the release                                   |
|---------|--------------------------------------------------------|
| Mac     | `CafresoHQ-<ver>-mac-arm64.dmg`, `CafresoHQ-<ver>-mac-x64.dmg` (plus `.zip` copies the updater uses) |
| Windows | `CafresoHQ-<ver>-windows-setup.exe`                    |
| Linux   | `CafresoHQ-<ver>-linux-x86_64.AppImage`, `CafresoHQ-<ver>-linux-amd64.deb` |

The `latest*.yml` and `.blockmap` files on the release are for the in-app
updater. Leave them there.

## Try a build without releasing

GitHub, Actions tab, **release-installers**, **Run workflow**. When it finishes,
the installers are at the bottom of the run page under Artifacts. Nothing is
published.

## Make a release

1. Tag trunk with the version and push the tag:
   `git tag v1.2.0 && git push origin v1.2.0`
2. The workflow builds all three, checks each packaged app can start its
   server, and makes a **draft** release called `v1.2.0`.
3. Open the draft on GitHub, read the notes, and press **Publish**.

Only a published release reaches members. Installed apps check for a new
published release every six hours, download it in the background, and offer
"Restart now" or install it on the next quit.

Tags with a dash (`v1.2.0-beta.1`) become pre-releases. The workflow refuses to
overwrite a release that is already published; tag a new version instead.

## Signing (optional, add when ready)

Without signing the installers still work, but Mac shows "unidentified
developer" and Windows SmartScreen shows a warning. Each system starts signing
by itself as soon as its secrets are added in GitHub: Settings, Secrets and
variables, Actions. The workflow only reads them.

### Mac: Apple Developer ID and notarization

Needs a paid Apple Developer account.

| Secret                         | What it is |
|--------------------------------|------------|
| `MAC_CERT_P12_BASE64`          | Your "Developer ID Application" certificate, exported from Keychain as a `.p12`, then base64 encoded (`base64 -i cert.p12 \| pbcopy`) |
| `MAC_CERT_PASSWORD`            | The password you gave the `.p12` when exporting |
| `APPLE_ID`                     | The Apple ID email of the developer account |
| `APPLE_APP_SPECIFIC_PASSWORD`  | An app-specific password made at account.apple.com for that Apple ID |
| `APPLE_TEAM_ID`                | The 10-character team id from developer.apple.com, Membership |

Mac auto-update only works on signed builds.

### Windows: pick one

**Azure Artifact Signing** (formerly Trusted Signing; the cheapest route today,
and new certificates can no longer be exported as files):

| Kind     | Name                   | What it is |
|----------|------------------------|------------|
| secret   | `AZURE_TENANT_ID`      | Tenant of the app registration allowed to sign |
| secret   | `AZURE_CLIENT_ID`      | That app registration's client id |
| secret   | `AZURE_CLIENT_SECRET`  | A client secret for it |
| variable | `AZURE_SIGN_ENDPOINT`  | The region endpoint, e.g. `https://eus.codesigning.azure.net` |
| variable | `AZURE_SIGN_ACCOUNT`   | The signing account name |
| variable | `AZURE_SIGN_PROFILE`   | The certificate profile name |
| variable | `AZURE_SIGN_PUBLISHER` | Publisher name exactly as on the certificate |

**Or a certificate file**, if you hold one that can be exported as `.pfx`:
`WIN_CERT_PFX_BASE64` (base64 of the `.pfx`) and `WIN_CERT_PASSWORD`.

### Linux

Not signed. The updater checks each download against the sha512 in
`latest-linux.yml`.

## Build locally

```sh
npm ci && npm --prefix electron ci
cd electron
npm run build:linux   # or build:mac, or build (Windows)
```

Output lands in `dist/`. Local builds never publish.

## Known gaps

- The app still needs Python 3.9+ on the member's machine. It offers a link to
  python.org if Python is missing. The Linux `.deb` installs `python3` for you.
- Native Windows: `serve.py` imports a Unix-only module (`fcntl`, via
  `pty_server.py`), so the server does not start there yet. The workflow builds
  the Windows installer anyway and shows a warning on the run until this is
  fixed.
- The app does not start the Hermes gateway.
