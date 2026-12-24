#!/usr/bin/env python3
"""Build the GitHub Pages site for this F-Droid repository.

The git checkout keeps every historical APK. Pages only receives the newest
few versions per app, plus APKs downloaded from GitHub Releases (see
external-releases.yml). Secrets never enter the directory that
actions/upload-pages-artifact publishes.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REQUIRED_APPS = (
    "com.firstwords.app",
    "com.keymatch.app",
    "com.mooves.app",
    "com.tectonic.tectonic",
    "se.klasholmgren.echoesofelysium",
)

# Once mis-indexed from repo/icons/icon.png. Must never come back as an app.
FAKE_ICON_PACKAGE = "9deaf458823a105e790c34aade49ffcabaaec000a2da43633be5c5b6a7cb205a"

FORBIDDEN_FILE_NAMES = {
    ".env",
    ".git",
    ".github",
    "config.yml",
    "config.yaml",
    "keystore.jks",
    "keystore.p12",
}
FORBIDDEN_SUFFIXES = (".p12", ".jks", ".keystore", ".pem", ".key")
APK_NAME_RE = re.compile(r"^(.+)_(\d+)\.apk$")
PIN_RE = re.compile(r"repo/([A-Za-z0-9._+-]+\.apk)")
REPO_URL = "https://klas96.github.io/fdroid/repo"


@dataclass
class GitApk:
    package: str
    version_code: int
    git_path: str
    size: int


@dataclass
class DownloadedApk:
    package: str
    version_code: int
    version_name: str
    size: int
    path: Path
    source: str


@dataclass
class ChosenApk:
    package: str
    version_code: int
    size: int
    source: str
    version_name: str | None = None
    git_path: str | None = None
    local_path: Path | None = None


@dataclass
class SourceConfig:
    repo: str
    package: str
    asset_glob: str = "*.apk"
    min_version_code: int | None = None
    git_fallback: bool = True
    include_prereleases: bool = False
    keep_versions: int | None = None


@dataclass
class DeployConfig:
    keep_versions: int = 3
    max_site_mib: int = 950
    sources: list[SourceConfig] = field(default_factory=list)

    @property
    def max_site_bytes(self) -> int:
        return self.max_site_mib * 1024 * 1024


def eprint(message: str) -> None:
    print(message, file=sys.stderr)


def fail(message: str) -> None:
    eprint(f"error: {message}")
    raise SystemExit(1)


def load_config(path: Path) -> DeployConfig:
    try:
        import yaml
    except ImportError:
        from ruamel.yaml import YAML

        def yaml_load(text: str):
            return YAML(typ="safe").load(text)
    else:
        yaml_load = yaml.safe_load

    raw = yaml_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        fail(f"{path} must be a mapping")
    keep = int(raw.get("keep_versions", 3))
    if keep < 1:
        fail("keep_versions must be at least 1")
    max_site = int(raw.get("max_site_mib", 950))
    sources: list[SourceConfig] = []
    for item in raw.get("sources") or []:
        if not isinstance(item, dict):
            fail(f"bad source entry in {path}")
        repo = str(item.get("repo") or "").strip()
        package = str(item.get("package") or "").strip()
        if repo.count("/") != 1 or not package or ".." in package:
            fail(f"source needs repo: owner/name and a package id, got {item!r}")
        min_code = item.get("min_version_code")
        source_keep = item.get("keep_versions")
        keep_override = int(source_keep) if source_keep is not None else None
        if keep_override is not None and keep_override < 1:
            fail("keep_versions must be at least 1")
        sources.append(
            SourceConfig(
                repo=repo,
                package=package,
                asset_glob=str(item.get("asset_glob") or "*.apk"),
                min_version_code=int(min_code) if min_code is not None else None,
                git_fallback=bool(item.get("git_fallback", True)),
                include_prereleases=bool(item.get("include_prereleases", False)),
                keep_versions=keep_override,
            )
        )
    return DeployConfig(keep_versions=keep, max_site_mib=max_site, sources=sources)


def is_apk_asset_name(name: str, pattern: str = "*.apk") -> bool:
    """True for release APKs. Checksum and signature sidecars are not APKs."""
    lowered = name.lower()
    if not lowered.endswith(".apk"):
        return False
    if lowered.endswith(".apk.sha256") or lowered.endswith(".apk.asc") or lowered.endswith(".apk.idsig"):
        return False
    return fnmatch.fnmatch(name, pattern)


def parse_apk_filename(name: str) -> tuple[str, int] | None:
    match = APK_NAME_RE.match(name)
    if not match:
        return None
    return match.group(1), int(match.group(2))


def list_git_apks(repo_root: Path) -> list[GitApk]:
    out = subprocess.check_output(
        ["git", "-C", str(repo_root), "ls-tree", "-r", "-l", "HEAD", "repo"],
        text=True,
    )
    found: list[GitApk] = []
    for line in out.splitlines():
        if "\t" not in line:
            continue
        meta, git_path = line.split("\t", 1)
        parts = meta.split()
        if len(parts) < 4 or parts[1] != "blob":
            continue
        if not git_path.startswith("repo/") or "/" in git_path[len("repo/") :]:
            continue
        name = git_path.split("/", 1)[1]
        parsed = parse_apk_filename(name)
        if not parsed:
            continue
        package, version_code = parsed
        found.append(GitApk(package, version_code, git_path, int(parts[3])))
    return found


def pinned_apk_names(*texts: str) -> set[str]:
    """APK filenames linked from static HTML, so those URLs keep working."""
    names: set[str] = set()
    for text in texts:
        names.update(PIN_RE.findall(text))
    return names


def pinned_from_repo(repo_root: Path) -> set[str]:
    names: set[str] = set()
    for relative in ("download.html", "index.html", "README.md"):
        path = repo_root / relative
        if path.is_file():
            names.update(pinned_apk_names(path.read_text(encoding="utf-8", errors="replace")))
    return names


def select_apks(
    git_apks: list[GitApk],
    downloaded: dict[str, list[DownloadedApk]],
    sources: list[SourceConfig],
    keep: int,
    pins: set[str],
) -> list[ChosenApk]:
    """Pick the APKs that will be copied into the Pages repo directory."""
    by_package: dict[str, list[GitApk]] = {}
    git_by_name: dict[str, GitApk] = {}
    for apk in git_apks:
        by_package.setdefault(apk.package, []).append(apk)
        git_by_name[Path(apk.git_path).name] = apk

    source_by_package = {source.package: source for source in sources}
    chosen: dict[tuple[str, int], ChosenApk] = {}

    def keep_for(package: str) -> int:
        source = source_by_package.get(package)
        if source is not None and source.keep_versions is not None:
            return source.keep_versions
        return keep

    def add_git(apk: GitApk, source: str) -> None:
        key = (apk.package, apk.version_code)
        if key not in chosen:
            chosen[key] = ChosenApk(
                package=apk.package,
                version_code=apk.version_code,
                size=apk.size,
                source=source,
                git_path=apk.git_path,
            )

    def add_download(apk: DownloadedApk) -> None:
        chosen[(apk.package, apk.version_code)] = ChosenApk(
            package=apk.package,
            version_code=apk.version_code,
            size=apk.size,
            source=apk.source,
            version_name=apk.version_name,
            local_path=apk.path,
        )

    for package, apks in by_package.items():
        if package in source_by_package:
            continue
        ranked = sorted(apks, key=lambda item: item.version_code, reverse=True)
        for apk in ranked[:keep]:
            add_git(apk, "git")

    for package, apks in downloaded.items():
        keep_n = keep_for(package)
        kept = sorted(apks, key=lambda item: item.version_code, reverse=True)[:keep_n]
        for apk in kept:
            add_download(apk)
        source = source_by_package.get(package)
        have = {apk.version_code for apk in kept}
        if source and source.git_fallback and len(have) < keep_n:
            ranked = sorted(by_package.get(package, []), key=lambda item: item.version_code, reverse=True)
            for apk in ranked:
                if len(have) >= keep_n:
                    break
                if apk.version_code in have:
                    continue
                add_git(apk, "git-fallback")
                have.add(apk.version_code)

    for name in sorted(pins):
        apk = git_by_name.get(name)
        if apk is None:
            fail(f"{name} is linked from the site but is not in git at repo/{name}")
        add_git(apk, "pinned-link")

    return sorted(chosen.values(), key=lambda item: (item.package, -item.version_code))


def github_token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None


def github_json(url: str) -> object:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "klas96-fdroid-pages",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    token = github_token()
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        fail(f"GitHub API {exc.code} for {url}: {body}")
    return None


def download_file(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".partial")
    if tmp.exists():
        tmp.unlink()
    subprocess.check_call(
        ["curl", "-fsSL", "--retry", "3", "--retry-delay", "2", "-o", str(tmp), url],
    )
    tmp.replace(dest)


def read_apk_identity(path: Path) -> tuple[str, int, str]:
    try:
        from loguru import logger

        logger.disable("androguard")
    except Exception:
        pass
    import logging

    logging.getLogger("androguard").setLevel(logging.ERROR)
    from androguard.core.apk import APK

    apk = APK(str(path))
    package = apk.get_package()
    version_code = apk.get_androidversion_code()
    version_name = apk.get_androidversion_name()
    if not package or version_code is None:
        fail(f"could not read package/versionCode from {path}")
    return str(package), int(version_code), str(version_name or "")


def verify_sha256_sidecar(apk_path: Path, sidecar_text: str) -> None:
    import hashlib

    expected = sidecar_text.strip().split()[0].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        fail(f"unreadable sha256 sidecar for {apk_path.name}")
    digest = hashlib.sha256(apk_path.read_bytes()).hexdigest()
    if digest != expected:
        fail(f"sha256 mismatch for {apk_path.name}: got {digest}, release says {expected}")


def fetch_release_apks(source: SourceConfig, keep: int, dest_dir: Path) -> list[DownloadedApk]:
    eprint(f"releases: {source.repo} for {source.package} (newest {keep})")
    payload = github_json(
        f"https://api.github.com/repos/{source.repo}/releases?per_page=30"
    )
    if not isinstance(payload, list):
        fail(f"unexpected releases payload for {source.repo}")
    releases = []
    for release in payload:
        if not isinstance(release, dict):
            continue
        if release.get("draft"):
            continue
        if release.get("prerelease") and not source.include_prereleases:
            continue
        releases.append(release)
    releases.sort(key=lambda item: str(item.get("published_at") or ""), reverse=True)

    downloaded: list[DownloadedApk] = []
    seen_codes: set[int] = set()
    for index, release in enumerate(releases):
        if len(downloaded) >= keep:
            break
        tag = str(release.get("tag_name") or release.get("name") or "")
        assets = [asset for asset in release.get("assets") or [] if isinstance(asset, dict)]
        apk_assets = [
            asset
            for asset in assets
            if is_apk_asset_name(str(asset.get("name") or ""), source.asset_glob)
        ]
        apk_assets.sort(key=lambda asset: int(asset.get("size") or 0), reverse=True)
        if not apk_assets:
            message = f"{source.repo} {tag} has no APK asset matching {source.asset_glob}"
            if index == 0:
                fail(message)
            eprint(f"warning: {message}")
            continue
        asset = apk_assets[0]
        asset_name = str(asset["name"])
        url = str(asset.get("browser_download_url") or "")
        if not url:
            fail(f"{source.repo} {tag} asset {asset_name} has no download URL")
        raw_path = dest_dir / f"{source.package}-{tag}-{asset_name}"
        eprint(f"download {tag} {asset_name} ({asset.get('size')} bytes)")
        download_file(url, raw_path)
        sidecar = next(
            (
                item
                for item in assets
                if str(item.get("name") or "") == asset_name + ".sha256"
            ),
            None,
        )
        if sidecar and sidecar.get("browser_download_url"):
            sidecar_path = raw_path.with_suffix(raw_path.suffix + ".sha256")
            download_file(str(sidecar["browser_download_url"]), sidecar_path)
            verify_sha256_sidecar(raw_path, sidecar_path.read_text(encoding="utf-8", errors="replace"))
            sidecar_path.unlink()
        package, version_code, version_name = read_apk_identity(raw_path)
        if package != source.package:
            fail(
                f"{source.repo} {tag} asset {asset_name} is {package}, expected {source.package}"
            )
        if version_code in seen_codes:
            raw_path.unlink()
            continue
        seen_codes.add(version_code)
        final_name = f"{package}_{version_code}.apk"
        final_path = dest_dir / final_name
        if final_path.exists():
            final_path.unlink()
        raw_path.replace(final_path)
        downloaded.append(
            DownloadedApk(
                package=package,
                version_code=version_code,
                version_name=version_name,
                size=final_path.stat().st_size,
                path=final_path,
                source=f"release:{source.repo}@{tag}",
            )
        )
        eprint(f"  -> {final_name} versionName={version_name}")

    if not downloaded:
        fail(f"no APKs downloaded from {source.repo}")
    newest = max(downloaded, key=lambda item: item.version_code)
    if source.min_version_code is not None and newest.version_code < source.min_version_code:
        fail(
            f"{source.package} newest release is versionCode {newest.version_code}, "
            f"below min_version_code {source.min_version_code}"
        )
    return downloaded


def materialize_git_blob(repo_root: Path, git_path: str, dest: Path, expected_size: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    source = repo_root / git_path
    if source.is_file() and not source.is_symlink() and source.stat().st_size == expected_size:
        shutil.copy2(source, dest)
    else:
        with dest.open("wb") as handle:
            subprocess.check_call(
                ["git", "-C", str(repo_root), "cat-file", "blob", f"HEAD:{git_path}"],
                stdout=handle,
            )
    actual = dest.stat().st_size
    if actual != expected_size:
        fail(f"{git_path} is {actual} bytes, git tree says {expected_size}")


def copy_tree(src: Path, dest: Path) -> None:
    if not src.is_dir():
        fail(f"missing directory {src}")
    shutil.copytree(src, dest, symlinks=False, ignore=shutil.ignore_patterns(".git", ".github"))


def disable_current_version_symlinks(config_path: Path) -> None:
    """Current-version symlinks would be unpacked as full extra APK copies."""
    text = config_path.read_text(encoding="utf-8")
    replacement = "make_current_version_link: false"
    if re.search(r"(?m)^make_current_version_link:", text):
        text = re.sub(r"(?m)^make_current_version_link:.*$", replacement, text)
    else:
        text = text.rstrip() + "\n\n" + replacement + "\n"
    config_path.write_text(text, encoding="utf-8")


def git_blob_to_file(repo_root: Path, git_path: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as handle:
        subprocess.check_call(
            ["git", "-C", str(repo_root), "cat-file", "blob", f"HEAD:{git_path}"],
            stdout=handle,
        )


def stage(repo_root: Path, work: Path) -> None:
    config_file = repo_root / "external-releases.yml"
    if not config_file.is_file():
        fail(f"missing {config_file}")
    if work.exists() and any(work.iterdir()):
        fail(f"{work} already exists and is not empty")
    work.mkdir(parents=True, exist_ok=True)
    deploy = load_config(config_file)

    shutil.copy2(repo_root / "config.yml", work / "config.yml")
    disable_current_version_symlinks(work / "config.yml")
    copy_tree(repo_root / "metadata", work / "metadata")
    copy_tree(repo_root / "icons", work / "icons")
    # fdroid looks for repo_icon (icon.png) in the project root, not icons/.
    icon = work / "icons" / "icon.png"
    if icon.is_file():
        shutil.copy2(icon, work / "icon.png")

    repo_dir = work / "repo"
    repo_dir.mkdir()
    # Previous index gives fdroid the original "added" dates for APKs we keep,
    # and tmp snapshots let entry.json carry a diff from the live index.
    git_blob_to_file(repo_root, "repo/index-v2.json", repo_dir / "index-v2.json")
    tmp_dir = work / "tmp"
    tmp_dir.mkdir()
    listing = subprocess.check_output(
        ["git", "-C", str(repo_root), "ls-tree", "-r", "--name-only", "HEAD", "tmp"],
        text=True,
    )
    for git_path in listing.splitlines():
        name = Path(git_path).name
        if name.startswith("repo_") and name.endswith(".json"):
            git_blob_to_file(repo_root, git_path, tmp_dir / name)

    incoming = work / "incoming"
    incoming.mkdir()
    downloaded: dict[str, list[DownloadedApk]] = {}
    for source in deploy.sources:
        keep_n = source.keep_versions if source.keep_versions is not None else deploy.keep_versions
        downloaded[source.package] = fetch_release_apks(source, keep_n, incoming)

    git_apks = list_git_apks(repo_root)
    chosen = select_apks(
        git_apks,
        downloaded,
        deploy.sources,
        deploy.keep_versions,
        pinned_from_repo(repo_root),
    )
    if not chosen:
        fail("no APKs selected")

    manifest_apks = []
    for apk in chosen:
        dest = repo_dir / f"{apk.package}_{apk.version_code}.apk"
        if dest.exists():
            fail(f"duplicate selection {dest.name}")
        if apk.local_path is not None:
            shutil.move(str(apk.local_path), dest)
        elif apk.git_path is not None:
            eprint(f"git {apk.git_path} ({apk.size} bytes, {apk.source})")
            materialize_git_blob(repo_root, apk.git_path, dest, apk.size)
        else:
            fail(f"no source for {apk.package} {apk.version_code}")
        manifest_apks.append(
            {
                "package": apk.package,
                "versionCode": apk.version_code,
                "versionName": apk.version_name,
                "apkName": dest.name,
                "bytes": dest.stat().st_size,
                "source": apk.source,
            }
        )

    packages = {item["package"] for item in manifest_apks}
    missing = [package for package in REQUIRED_APPS if package not in packages]
    if missing:
        fail(f"staged repo is missing {', '.join(missing)}")

    manifest = {
        "keep_versions": deploy.keep_versions,
        "max_site_bytes": deploy.max_site_bytes,
        "repo_url": REPO_URL,
        "sources": [
            {
                "repo": source.repo,
                "package": source.package,
                "min_version_code": source.min_version_code,
                "keep_versions": (
                    source.keep_versions
                    if source.keep_versions is not None
                    else deploy.keep_versions
                ),
            }
            for source in deploy.sources
        ],
        "apks": manifest_apks,
    }
    (work / "staged-versions.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    total = sum(item["bytes"] for item in manifest_apks)
    eprint(f"staged {len(manifest_apks)} APKs, {total} bytes")


def directory_size(path: Path) -> int:
    seen: set[tuple[int, int]] = set()
    total = 0
    for file_path in path.rglob("*"):
        if file_path.is_symlink() or not file_path.is_file():
            continue
        stat = file_path.stat()
        key = (stat.st_dev, stat.st_ino)
        if key in seen:
            continue
        seen.add(key)
        total += stat.st_size
    return total


def secret_hits(site: Path) -> list[str]:
    hits: list[str] = []
    for file_path in site.rglob("*"):
        name = file_path.name
        if name in FORBIDDEN_FILE_NAMES or name.lower().endswith(FORBIDDEN_SUFFIXES):
            hits.append(str(file_path))
        elif file_path.is_symlink() and ".git" in file_path.parts:
            hits.append(str(file_path))
    return hits


def publish(repo_root: Path, work: Path, site: Path) -> None:
    repo_dir = work / "repo"
    if not repo_dir.is_dir():
        fail(f"missing {repo_dir}; run stage and fdroid update first")
    if site.exists():
        fail(f"{site} already exists")
    for file_path in repo_dir.rglob("*"):
        if file_path.is_symlink():
            fail(
                f"refusing to publish symlink {file_path} "
                "(upload-pages-artifact stores the target and would duplicate APK bytes)"
            )
    site.mkdir(parents=True)
    shutil.copytree(repo_dir, site / "repo", symlinks=False)
    for name in ("index.html", "download.html", "README.md"):
        source = repo_root / name
        if source.is_file():
            shutil.copy2(source, site / name)
    icons = repo_root / "icons"
    if icons.is_dir():
        shutil.copytree(icons, site / "icons", symlinks=False)
    (site / ".nojekyll").write_text("", encoding="utf-8")
    # metadata is part of the fdroid project, not the client site. Icons and
    # screenshots are copied into repo/<package>/ by fdroid update.
    hits = secret_hits(site)
    if hits:
        fail("staged site contains secret or private paths:\n  " + "\n  ".join(hits))


def load_json(path: Path) -> dict:
    if not path.is_file():
        fail(f"missing {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        fail(f"{path} is not a JSON object")
    return data


def jar_json(path: Path, member: str) -> dict:
    import zipfile

    if not path.is_file():
        fail(f"missing {path}")
    with zipfile.ZipFile(path) as bundle:
        names = bundle.namelist()
        signed = any(
            name.startswith("META-INF/") and name.upper().endswith((".SF", ".RSA", ".DSA", ".EC"))
            for name in names
        )
        if not signed:
            fail(f"{path} is not a signed jar")
        if member not in names:
            fail(f"{path} does not contain {member}")
        data = json.loads(bundle.read(member))
    if not isinstance(data, dict):
        fail(f"{member} in {path} is not a JSON object")
    return data


def current_version_codes(metadata_dir: Path) -> dict[str, int | None]:
    codes: dict[str, int | None] = {}
    for package in REQUIRED_APPS:
        text = (metadata_dir / f"{package}.yml").read_text(encoding="utf-8")
        match = re.search(r"(?m)^CurrentVersionCode:\s*(\d+)\s*$", text)
        codes[package] = int(match.group(1)) if match else None
    return codes


def localized_name(app: dict) -> str | None:
    name = app.get("name")
    if isinstance(name, str) and name:
        return name
    if isinstance(name, dict) and name.get("en-US"):
        return str(name["en-US"])
    localized = (app.get("localized") or {}).get("en-US") or {}
    if isinstance(localized, dict) and localized.get("name"):
        return str(localized["name"])
    return None


def has_icon(app: dict) -> bool:
    if app.get("icon"):
        return True
    localized = (app.get("localized") or {}).get("en-US") or {}
    if isinstance(localized, dict) and localized.get("icon"):
        return True
    icon = app.get("icon")
    return bool(icon)


def v2_has_icon(metadata: dict) -> bool:
    icon = metadata.get("icon")
    if isinstance(icon, dict):
        return bool(icon.get("en-US") or icon.get("name"))
    return bool(icon)


def verify(work: Path, site: Path, allow_unsigned: bool) -> None:
    hits = secret_hits(site)
    if hits:
        fail("Pages output contains secret or private paths:\n  " + "\n  ".join(hits))
    for relative in ("index.html", "download.html", "README.md", ".nojekyll", "repo/index.html"):
        if not (site / relative).is_file():
            fail(f"Pages output is missing {relative}")
    repo_html = (site / "repo" / "index.html").read_text(encoding="utf-8", errors="replace")
    if REPO_URL not in repo_html:
        fail(f"repo/index.html does not advertise {REPO_URL}")
    root_html = (site / "index.html").read_text(encoding="utf-8", errors="replace")
    if REPO_URL not in root_html:
        fail(f"index.html does not advertise {REPO_URL}")

    manifest = load_json(work / "staged-versions.json")
    max_site_bytes = int(manifest["max_site_bytes"])
    site_bytes = directory_size(site)
    eprint(f"site size {site_bytes} bytes (limit {max_site_bytes})")
    if site_bytes > max_site_bytes:
        fail(
            f"staged site is {site_bytes} bytes, over the {max_site_bytes} byte Pages budget. "
            "Lower keep_versions in external-releases.yml."
        )

    index_path = site / "repo" / "index-v1.json"
    v1 = load_json(index_path)
    if not allow_unsigned:
        signed_v1 = jar_json(site / "repo" / "index-v1.jar", "index-v1.json")
        jar_json(site / "repo" / "entry.jar", "entry.json")
        if sorted(signed_v1.get("packages") or {}) != sorted((v1.get("packages") or {})):
            fail("signed index-v1.jar packages do not match index-v1.json")
        v1 = signed_v1

    apps = {app.get("packageName"): app for app in v1.get("apps") or []}
    packages = v1.get("packages") or {}
    if "com.contentcreator.app" in apps or "com.contentcreator.app" in packages:
        fail("ContentCreator is still in the index")
    if FAKE_ICON_PACKAGE in apps or FAKE_ICON_PACKAGE in packages:
        fail("repo icon.png is listed as an app")
    if any((app.get("name") or "").lower() == "icon" for app in apps.values() if isinstance(app, dict)):
        fail("an app named icon is still listed")

    v2 = load_json(site / "repo" / "index-v2.json")
    v2_packages = v2.get("packages") or {}
    currents = current_version_codes(work / "metadata")
    source_limits = {
        item["package"]: item.get("min_version_code")
        for item in manifest.get("sources") or []
        if isinstance(item, dict)
    }

    for package in REQUIRED_APPS:
        app = apps.get(package)
        if not isinstance(app, dict):
            fail(f"{package} missing from index-v1 apps")
        if not has_icon(app):
            fail(f"{package} missing an icon in index-v1")
        versions = packages.get(package) or []
        if not versions:
            fail(f"{package} has no versions in index-v1")
        codes = [int(version["versionCode"]) for version in versions]
        names = {str(version.get("versionName") or "") for version in versions}
        for version in versions:
            apk_name = version.get("apkName")
            apk_path = site / "repo" / str(apk_name)
            if not apk_path.is_file():
                fail(f"index lists {apk_name} but the file is not in the Pages repo")
        v2_app = v2_packages.get(package) or {}
        v2_meta = v2_app.get("metadata") or {}
        if not v2_has_icon(v2_meta):
            fail(f"{package} missing an icon in index-v2")
        v2_versions = list((v2_app.get("versions") or {}).values())
        if not v2_versions:
            fail(f"{package} has no versions in index-v2")
        suggested = int(app.get("suggestedVersionCode"))
        current = currents[package]
        if current is None:
            if suggested != max(codes):
                fail(f"{package} suggestedVersionCode {suggested} is not the newest {max(codes)}")
        else:
            if suggested != current:
                fail(
                    f"{package} suggestedVersionCode {suggested} != metadata CurrentVersionCode {current}"
                )
            for version in v2_versions:
                version_manifest = version.get("manifest") or {}
                version_code = int(version_manifest.get("versionCode"))
                channels = version.get("releaseChannels") or []
                if version_code > current and channels != ["Beta"]:
                    fail(f"{package} {version_code} is above CurrentVersionCode but not marked Beta")
                if version_code <= current and channels:
                    fail(f"{package} {version_code} is current or older but has release channels {channels}")
        minimum = source_limits.get(package)
        if minimum is not None and max(codes) < int(minimum):
            fail(f"{package} newest versionCode {max(codes)} is below {minimum}")
        if package == "se.klasholmgren.echoesofelysium":
            newest_code = max(codes)
            newest = next(version for version in versions if int(version["versionCode"]) == newest_code)
            if newest_code == 409 and newest.get("versionName") != "0.4.9":
                fail(f"Echoes versionCode 409 has versionName {newest.get('versionName')!r}, expected 0.4.9")
            if newest_code < 409 and "0.4.9" not in names:
                fail("Echoes index does not include 0.4.9 or a newer version")
            eprint(
                f"Echoes newest {newest.get('versionName')} ({newest_code}) "
                f"via {newest.get('apkName')}"
            )
        if package == "com.tectonic.tectonic":
            v2_name = v2_meta.get("name")
            if isinstance(v2_name, dict):
                v2_name = v2_name.get("en-US")
            name = localized_name(app) or v2_name
            if name != "NumBlocks":
                fail(f"tectonic name={name!r}")

    if (v2.get("repo") or {}).get("address") != REPO_URL:
        fail("index-v2 repo address is not the existing repository URL")
    eprint("OK: " + ", ".join(sorted(packages)))


def repo_root_from(args: argparse.Namespace) -> Path:
    root = Path(args.repo_root).resolve()
    if not (root / ".git").exists() and not (root / "config.yml").is_file():
        fail(f"{root} does not look like the fdroid checkout")
    return root


def build_parser() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--repo-root", default=".")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    stage_parser = sub.add_parser("stage", parents=[parent], help="create the fdroid work directory")
    stage_parser.add_argument("--work", required=True, type=Path)

    publish_parser = sub.add_parser(
        "publish", parents=[parent], help="copy the public site out of the work directory"
    )
    publish_parser.add_argument("--work", required=True, type=Path)
    publish_parser.add_argument("--site", required=True, type=Path)

    verify_parser = sub.add_parser("verify", parents=[parent], help="check the Pages directory and the index")
    verify_parser.add_argument("--work", required=True, type=Path)
    verify_parser.add_argument("--site", required=True, type=Path)
    verify_parser.add_argument(
        "--allow-unsigned",
        action="store_true",
        help="accept index JSON without signed jars (local fdroid update --nosign only)",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    root = repo_root_from(args)
    if args.command == "stage":
        stage(root, args.work.resolve())
    elif args.command == "publish":
        publish(root, args.work.resolve(), args.site.resolve())
    elif args.command == "verify":
        verify(args.work.resolve(), args.site.resolve(), args.allow_unsigned)
    else:
        fail(f"unknown command {args.command}")


if __name__ == "__main__":
    main()
