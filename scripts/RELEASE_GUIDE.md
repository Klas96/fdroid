# F-Droid release guide

The public site is deployed by `.github/workflows/deploy-pages.yml`
(GitHub Actions Pages). Clients stay on `https://klas96.github.io/fdroid/repo`.

## Apps under 100 MB

KeyMatch, mooves, NumBlocks, and First Words keep publishing through git
(same pattern as mooves):

1. Build a signed APK in the app repo.
2. Check out `Klas96/fdroid` with the deploy key.
3. Copy the APK into `repo/<packageId>_<versionCode>.apk`.
4. Ensure `metadata/<packageId>.yml` exists (copied from the app’s
   `fdroid/metadata.yml` on first publish).
5. Run `fdroid update` with the repo keystore secrets.
6. Commit and push `repo/` and `metadata/`.

The push to `master` starts Deploy F-Droid Pages, which republishes the
newest versions (including anything listed in `external-releases.yml`).

## Apps over 100 MB

Do not commit the APK. GitHub rejects files over 100 MB. Publish it as a
GitHub Release asset instead and list the repo in `external-releases.yml`.
Echoes of Elysium is the first entry. Its release file is
`echoes-of-elysium-<version>.apk`; the Pages workflow renames it to
`se.klasholmgren.echoesofelysium_<versionCode>.apk`. Echoes keeps the two
newest version codes (`keep_versions: 2` on that source). Other apps keep
the default of three.

After the Release exists, start the Pages deploy with `workflow_dispatch`
or `repository_dispatch` (`event_type: publish-fdroid`). See the README
for the token and the `gh api` call. A later push to `fdroid` `master`
from any other app also picks up the new release.

## Legacy scripts

The old ContentCreator-oriented scripts (`release-to-fdroid.sh`,
`build-and-upload-apk.sh`, `simple-build-upload.sh`) were removed when
ContentCreator (`com.contentcreator.app`) was retired from this repo.

`release-helper.sh` remains as a KeyMatch troubleshooting helper for local
monorepo layouts; prefer the CI workflows above for production publishes.
