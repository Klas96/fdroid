# F-Droid Repository

Custom F-Droid repository for Klas Holmgren’s Android apps (KeyMatch, mooves,
NumBlocks, Echoes of Elysium). Repository URL:
`https://klas96.github.io/fdroid/repo`.

---

## KeyMatch

KeyMatch is a match making app for connections through intelligent matching and detailed profiles.

## 📱 About KeyMatch

KeyMatch is a match making app focused on connections through intelligent matching and detailed profiles.

### Features:
- Create detailed profiles with multiple photos
- Intelligent matching algorithm
- Real-time messaging
- Location-based matching
- Premium features for enhanced experience

### Premium Features (available through Stripe or Bitcoin payments):
- Unlimited likes
- Advanced filters
- Priority support
- Profile boost

**Privacy-focused with no tracking or data selling.**

## 🔗 Repository Information

- **Repository URL**: `https://klas96.github.io/fdroid/repo`
- **Latest Version**: 134.5.3 (180)
- **License**: MIT
- **Source Code**: https://github.com/Klas96/key-match
- **Website**: https://keymatch.app

## 📲 How to Install

### Method 1: Add to F-Droid
1. Open **F-Droid** on your device
2. Go to **Settings** → **Repositories**
3. Tap the **+** button to add a new repository
4. Enter the repository URL: `https://klas96.github.io/fdroid/repo`
5. Tap **Add**
6. Go back to the main screen and search for "KeyMatch"
7. Install the app

### Method 2: Direct APK Download
You can also download the APK directly:
- **📥 Download Page**: [Beautiful Download Page](https://klas96.github.io/fdroid/download.html)
- **Latest Version**: [com.keymatch.app_180.apk](https://klas96.github.io/fdroid/repo/com.keymatch.app_180.apk) (25MB)
- **Direct Link**: [Direct APK Download](https://klas96.github.io/fdroid/repo/com.keymatch.app_180.apk)

## 🔄 Updates

This repository is automatically updated when new versions are released. To get updates:

1. In F-Droid, go to **Settings** → **Repositories**
2. Tap the **refresh** button next to this repository
3. Or pull down to refresh the main F-Droid screen

## 🛡️ Security

- All APKs are properly signed with a release certificate
- Repository index is cryptographically signed
- No tracking or data collection
- Open source and auditable

## 🐛 Issues & Support

- **App Issues**: https://github.com/Klas96/key-match/issues
- **Repository Issues**: https://github.com/Klas96/fdroid/issues
- **Website**: https://keymatch.app

## Publishing the repository (GitHub Actions Pages)

F-Droid clients keep using `https://klas96.github.io/fdroid/repo`. Nothing
about that URL changes. The site is no longer the `master` branch itself.
[`.github/workflows/deploy-pages.yml`](.github/workflows/deploy-pages.yml)
builds a clean directory and deploys it with `actions/deploy-pages`. That
avoids GitHub’s 100 MB git file limit. GitHub Releases allows APKs up to 2 GB.

What still happens on a push to `master`:

- KeyMatch, mooves, NumBlocks, and First Words keep committing their APKs
  (they are under 100 MB) and their metadata to this repo, exactly as before.
- That push starts Deploy F-Droid Pages. The workflow keeps the newest 3
  version codes of each git-hosted app, re-signs the index, and publishes.

Echoes of Elysium (and any later app that outgrows git) is listed in
[`external-releases.yml`](external-releases.yml). The workflow downloads the
newest release APKs from that GitHub repo, checks the `.apk.sha256` sidecar
when one is published, and renames the file to
`<packageName>_<versionCode>.apk` before `fdroid update`. Historical APKs
stay in git. They are just not all copied into the Pages site. Git-hosted apps
keep three versions. Echoes keeps the two newest, which is enough for an
update plus a rollback and keeps the site under GitHub Pages’ 1 GB limit.

### Secrets

On **Klas96/fdroid** → Settings → Secrets and variables → Actions, set the
same values used by the app repos that already sign this index:

| Secret | Purpose |
| --- | --- |
| `FDROID_KEYSTORE_BASE64` | Base64 of `keystore.p12` (the repo signing key, not an app upload key) |
| `FDROID_KEYSTORE_PASS` | Password for that keystore and key |

`config.yml` reads the password from the environment (`{env: FDROID_KEYSTORE_PASS}`).
The workflow deletes `keystore.p12` and `config.yml` before it uploads the
Pages artifact, and the verify step fails if either file, `.git`, or another
private key file is in the upload directory.

### Turn on Actions as the Pages source

After this workflow is on `master`:

1. Open **Settings → Pages → Build and deployment**.
2. Set **Source** to **GitHub Actions** (leave the branch source only until this is merged, or the current site will go blank before the first deploy).
3. If the merge push did not deploy (the first run can fail while Source is still “Deploy from a branch”), open **Actions → Deploy F-Droid Pages → Run workflow**.

The client URL does not change. Confirm `https://klas96.github.io/fdroid/repo` still loads and that Echoes of Elysium shows 0.4.9 or newer.

### Publish Echoes (or another Releases-hosted app) immediately

Any push to `master` already refreshes external releases. To publish a release
without waiting for another app’s push, either run the workflow by hand
(`workflow_dispatch`) or send `repository_dispatch` from the app repo.

`GITHUB_TOKEN` inside `Klas96/echoes-of-elysium` cannot dispatch into this
repo. Create a fine-grained personal access token that can write **Contents**
on `Klas96/fdroid`, store it as `FDROID_DISPATCH_TOKEN` in the app repo, and
call this after the GitHub Release exists:

```yaml
- name: Publish to F-Droid Pages
  env:
    GH_TOKEN: ${{ secrets.FDROID_DISPATCH_TOKEN }}
  run: |
    gh api repos/Klas96/fdroid/dispatches \
      -f event_type=publish-fdroid \
      -f client_payload[repo]="${GITHUB_REPOSITORY}" \
      -f client_payload[tag]="${GITHUB_REF_NAME}"
```

The payload is recorded for the run log. The workflow always publishes every
app in `external-releases.yml`, not only the repo named in the payload. Stop
copying the Echoes APK into this git repo: `v0.4.9` is 113 MB and the push
is rejected. The release asset `echoes-of-elysium-<version>.apk` is enough.

To move another app off git later, add a `sources:` entry in
`external-releases.yml` and push. No workflow edit is required.

## 🔐 Maintainer notes: signing password

The repo signing keystore (`keystore.p12`, gitignored) is unlocked with a
password that is **not** stored in `config.yml`. `config.yml` reads it from the
environment:

```yaml
keystorepass: {env: FDROID_KEYSTORE_PASS}
keypass: {env: FDROID_KEYSTORE_PASS}
```

For local runs, either `export FDROID_KEYSTORE_PASS=...` or put
`FDROID_KEYSTORE_PASS=...` in a gitignored `.env` file in the repo root;
`update-fdroid-repo.sh` loads `.env` automatically (and prompts if it is
still unset).

Echoes of Elysium is published automatically from the
`Klas96/echoes-of-elysium` release workflow (GitHub Actions, using a deploy key
and the `FDROID_KEYSTORE_*` secrets), so always `git pull` before running
`fdroid update` locally.

## 📄 License

This repository and the KeyMatch app are licensed under the MIT License.

---

**Note**: This is a custom F-Droid repository. It's not part of the official F-Droid repository but follows the same standards and security practices. # Updated tis  8 jul 2025 16:12:03 CEST
# Force GitHub Pages update
