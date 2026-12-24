#!/usr/bin/env python3
"""Unit tests for Pages staging choices. No network and no fdroid update."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy_pages as dp


def git_apk(package: str, code: int, size: int = 10) -> dp.GitApk:
    return dp.GitApk(package, code, f"repo/{package}_{code}.apk", size)


def downloaded(package: str, code: int, name: str = "1.0") -> dp.DownloadedApk:
    return dp.DownloadedApk(
        package=package,
        version_code=code,
        version_name=name,
        size=20,
        path=Path(f"/tmp/{package}_{code}.apk"),
        source=f"release:example/app@v{name}",
    )


class SelectTests(unittest.TestCase):
    def test_keeps_newest_git_versions_and_pins_linked_apk(self) -> None:
        git = [
            git_apk("com.example.app", code)
            for code in (1, 2, 3, 4)
        ]
        chosen = dp.select_apks(git, {}, [], keep=3, pins={"com.example.app_1.apk"})
        codes = [item.version_code for item in chosen]
        self.assertEqual(codes, [4, 3, 2, 1])
        pinned = next(item for item in chosen if item.version_code == 1)
        self.assertEqual(pinned.source, "pinned-link")

    def test_release_apks_replace_git_and_fallback_fills_gaps(self) -> None:
        git = [git_apk("se.klasholmgren.echoesofelysium", code) for code in (406, 407, 408)]
        source = dp.SourceConfig(repo="Klas96/echoes-of-elysium", package="se.klasholmgren.echoesofelysium")
        got = [downloaded("se.klasholmgren.echoesofelysium", 409, "0.4.9")]
        chosen = dp.select_apks(
            git,
            {"se.klasholmgren.echoesofelysium": got},
            [source],
            keep=3,
            pins=set(),
        )
        codes = [item.version_code for item in chosen]
        self.assertEqual(codes, [409, 408, 407])
        self.assertEqual(chosen[0].source, "release:example/app@v0.4.9")
        self.assertTrue(all(item.source == "git-fallback" for item in chosen[1:]))

    def test_source_keep_versions_limits_echoes_fallback(self) -> None:
        git = [git_apk("se.klasholmgren.echoesofelysium", code) for code in (406, 407, 408)]
        source = dp.SourceConfig(
            repo="Klas96/echoes-of-elysium",
            package="se.klasholmgren.echoesofelysium",
            keep_versions=2,
        )
        got = [downloaded("se.klasholmgren.echoesofelysium", 411, "0.4.11")]
        chosen = dp.select_apks(
            git,
            {"se.klasholmgren.echoesofelysium": got},
            [source],
            keep=3,
            pins=set(),
        )
        self.assertEqual([item.version_code for item in chosen], [411, 408])

    def test_git_apps_still_keep_the_default_window(self) -> None:
        git = [git_apk("com.example.app", code) for code in (1, 2, 3, 4)]
        git += [git_apk("se.klasholmgren.echoesofelysium", code) for code in (408, 409)]
        source = dp.SourceConfig(
            repo="Klas96/echoes-of-elysium",
            package="se.klasholmgren.echoesofelysium",
            keep_versions=2,
        )
        got = [
            downloaded("se.klasholmgren.echoesofelysium", 411, "0.4.11"),
            downloaded("se.klasholmgren.echoesofelysium", 410, "0.4.10"),
        ]
        chosen = dp.select_apks(
            git,
            {"se.klasholmgren.echoesofelysium": got},
            [source],
            keep=3,
            pins=set(),
        )
        by_package: dict[str, list[int]] = {}
        for item in chosen:
            by_package.setdefault(item.package, []).append(item.version_code)
        self.assertEqual(by_package["com.example.app"], [4, 3, 2])
        self.assertEqual(by_package["se.klasholmgren.echoesofelysium"], [411, 410])

    def test_full_release_window_does_not_read_older_git_apks(self) -> None:
        git = [git_apk("se.klasholmgren.echoesofelysium", code) for code in (100, 407, 408)]
        source = dp.SourceConfig(
            repo="Klas96/echoes-of-elysium",
            package="se.klasholmgren.echoesofelysium",
            git_fallback=True,
        )
        got = [
            downloaded("se.klasholmgren.echoesofelysium", code, name)
            for code, name in ((409, "0.4.9"), (408, "0.4.8"), (407, "0.4.7"))
        ]
        chosen = dp.select_apks(
            git,
            {"se.klasholmgren.echoesofelysium": got},
            [source],
            keep=3,
            pins=set(),
        )
        self.assertEqual([item.version_code for item in chosen], [409, 408, 407])
        self.assertTrue(all(item.source.startswith("release:") for item in chosen))

    def test_missing_pin_is_an_error(self) -> None:
        with self.assertRaises(SystemExit):
            dp.select_apks([], {}, [], keep=3, pins={"com.missing.app_1.apk"})


class AssetNameTests(unittest.TestCase):
    def test_apk_names(self) -> None:
        self.assertTrue(dp.is_apk_asset_name("echoes-of-elysium-0.4.9.apk"))
        self.assertTrue(dp.is_apk_asset_name("se.klasholmgren.echoesofelysium_409.apk"))
        self.assertFalse(dp.is_apk_asset_name("echoes-of-elysium-0.4.9.apk.sha256"))
        self.assertFalse(dp.is_apk_asset_name("echoes-of-elysium-0.4.9-web.zip"))
        self.assertFalse(dp.is_apk_asset_name("debug.apk", "echoes-*.apk"))


class HtmlPinTests(unittest.TestCase):
    def test_download_page_pins_keymatch_180(self) -> None:
        text = (Path(__file__).resolve().parents[1] / "download.html").read_text(encoding="utf-8")
        self.assertIn("com.keymatch.app_180.apk", dp.pinned_apk_names(text))


class PublishTests(unittest.TestCase):
    def test_publish_omits_secrets_and_rejects_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo-root"
            work = Path(tmp) / "work"
            site = Path(tmp) / "site"
            (root).mkdir()
            (work / "repo").mkdir(parents=True)
            (work / "repo" / "index.html").write_text(dp.REPO_URL, encoding="utf-8")
            (work / "config.yml").write_text("keystorepass: secret\n", encoding="utf-8")
            (work / "keystore.p12").write_bytes(b"not-a-real-key")
            (root / "index.html").write_text(f"<p>{dp.REPO_URL}</p>", encoding="utf-8")
            (root / "download.html").write_text("download", encoding="utf-8")
            (root / "README.md").write_text("readme", encoding="utf-8")
            (root / "icons").mkdir()
            (root / "icons" / "icon.png").write_bytes(b"png")
            dp.publish(root, work, site)
            self.assertTrue((site / "repo" / "index.html").is_file())
            self.assertTrue((site / ".nojekyll").is_file())
            self.assertEqual(dp.secret_hits(site), [])
            self.assertFalse((site / "config.yml").exists())
            self.assertFalse((site / "keystore.p12").exists())

            linked = work / "repo" / "current.apk"
            target = work / "repo" / "index.html"
            linked.symlink_to(target.name)
            other = Path(tmp) / "site2"
            with self.assertRaises(SystemExit):
                dp.publish(root, work, other)

    def test_secret_scan_flags_config_and_git(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            (site / "config.yml").write_text("x: 1\n", encoding="utf-8")
            (site / ".git").mkdir()
            hits = dp.secret_hits(site)
            self.assertTrue(any(hit.endswith("config.yml") for hit in hits))
            self.assertTrue(any(hit.endswith(".git") for hit in hits))


class ConfigTests(unittest.TestCase):
    def test_real_config_lists_echoes_and_two_versions(self) -> None:
        root = Path(__file__).resolve().parents[1]
        config = dp.load_config(root / "external-releases.yml")
        self.assertEqual(config.keep_versions, 3)
        self.assertEqual(config.max_site_mib, 950)
        self.assertEqual(len(config.sources), 1)
        source = config.sources[0]
        self.assertEqual(source.repo, "Klas96/echoes-of-elysium")
        self.assertEqual(source.package, "se.klasholmgren.echoesofelysium")
        self.assertEqual(source.min_version_code, 409)
        self.assertEqual(source.keep_versions, 2)
        self.assertTrue(source.git_fallback)

    def test_disable_symlink_option_is_uncommented(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yml"
            path.write_text("# make_current_version_link: false\nrepo_url: x\n", encoding="utf-8")
            dp.disable_current_version_symlinks(path)
            text = path.read_text(encoding="utf-8")
            self.assertIn("\nmake_current_version_link: false\n", text)
            self.assertIn("# make_current_version_link: false", text)


class ManifestShapeTests(unittest.TestCase):
    def test_staged_manifest_roundtrip_fields(self) -> None:
        sample = {
            "keep_versions": 3,
            "max_site_bytes": 950 * 1024 * 1024,
            "sources": [{"package": "se.klasholmgren.echoesofelysium", "min_version_code": 409}],
            "apks": [{"package": "se.klasholmgren.echoesofelysium", "versionCode": 409}],
        }
        self.assertEqual(json.loads(json.dumps(sample))["apks"][0]["versionCode"], 409)


if __name__ == "__main__":
    unittest.main()
