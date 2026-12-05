"""Resolve the latest tablet APK: GitHub Releases first, local releases/ fallback.

Env:
  DATASET_HUB_APK_GITHUB_REPO  owner/name (default: berkhangulerci-ux/chromatex-lab-mobile)
  GITHUB_TOKEN / GH_TOKEN      optional; required for private repos / higher rate limits
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
RELEASES = ROOT / "releases"
APK_FILE = RELEASES / "chromatex-lab-latest.apk"
VERSION_FILE = RELEASES / "version.json"

_CACHE_TTL_SEC = float(os.environ.get("DATASET_HUB_APK_CACHE_TTL", "300"))
_LAST_RESOLVE: tuple[float, "ApkResolve"] | None = None

DEFAULT_REPO = "berkhangulerci-ux/chromatex-lab-mobile"
ASSET_NAME_PREFS = (
    "chromatex-lab-latest.apk",
    "chromatex-lab.apk",
    "app-release.apk",
)
UA = "dataset-hub-apk-release/1.0"


def _load_dotenv() -> None:
    """Optional KEY=VALUE from hub `.env` (not committed). Does not override existing env."""
    path = ROOT / ".env"
    if not path.exists():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


_load_dotenv()


@dataclass
class ApkResolve:
    ok: bool
    source: str  # github | local | none
    version_name: str
    version_code: int
    tag: str | None
    notes: str
    apk_path: str | None
    apk_size: int
    download_path: str
    github_asset_url: str | None
    github_repo: str
    message: str
    published_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def version_payload(self) -> dict[str, Any]:
        return {
            "version_code": self.version_code,
            "version_name": self.version_name,
            "notes": self.notes,
            "download_path": self.download_path,
            "published_at": self.published_at,
            "source": self.source,
            "tag": self.tag,
            "github_repo": self.github_repo,
            "message": self.message,
        }


def github_repo() -> str:
    return (os.environ.get("DATASET_HUB_APK_GITHUB_REPO") or DEFAULT_REPO).strip()


def github_token() -> str | None:
    for key in ("GITHUB_TOKEN", "GH_TOKEN", "DATASET_HUB_GITHUB_TOKEN"):
        val = (os.environ.get(key) or "").strip()
        if val:
            return val
    return None


def _api_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": UA,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = github_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _http_json(url: str, timeout: float = 12.0) -> Any:
    req = urllib.request.Request(url, headers=_api_headers())
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _pick_apk_asset(assets: list[dict[str, Any]]) -> dict[str, Any] | None:
    apks = [a for a in assets if str(a.get("name") or "").lower().endswith(".apk")]
    if not apks:
        return None
    by_name = {str(a.get("name") or "").lower(): a for a in apks}
    for pref in ASSET_NAME_PREFS:
        if pref.lower() in by_name:
            return by_name[pref.lower()]
    # Prefer names that look like the tablet capture app
    for a in apks:
        name = str(a.get("name") or "").lower()
        if "chromatex" in name or "capture" in name or "tablet" in name:
            return a
    return apks[0]


def _parse_version_code(tag: str, version_name: str, body: str) -> int:
    for text in (body or "", version_name or "", tag or ""):
        m = re.search(r"version_code\s*[=:]\s*(\d+)", text, re.I)
        if m:
            return int(m.group(1))
        m = re.search(r"\((\d{2,})\)", text)
        if m:
            return int(m.group(1))
    digits = re.sub(r"[^0-9]", "", version_name or "")
    if digits:
        try:
            return int(digits[:6])
        except ValueError:
            pass
    return 0


def _local_meta() -> dict[str, Any] | None:
    if not VERSION_FILE.exists():
        return None
    try:
        return json.loads(VERSION_FILE.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def fetch_github_latest() -> dict[str, Any] | None:
    """Return latest release APK metadata from GitHub, or None if unavailable."""
    repo = github_repo()
    if "/" not in repo:
        return None
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        data = _http_json(url)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        return {
            "_error": True,
            "status": exc.code,
            "message": f"GitHub HTTP {exc.code}: {body or exc.reason}",
            "repo": repo,
        }
    except Exception as exc:
        return {"_error": True, "status": 0, "message": f"GitHub unreachable: {exc}", "repo": repo}

    asset = _pick_apk_asset(list(data.get("assets") or []))
    if not asset:
        return {
            "_error": True,
            "status": 404,
            "message": f"Latest release on {repo} has no .apk asset",
            "repo": repo,
            "tag": data.get("tag_name"),
        }

    tag = str(data.get("tag_name") or "")
    version_name = tag.lstrip("v") or str(asset.get("name") or "unknown")
    # Prefer release name if it looks like semver
    rel_name = str(data.get("name") or "")
    m = re.search(r"\d+\.\d+(?:\.\d+)?", rel_name)
    if m:
        version_name = m.group(0)

    return {
        "_error": False,
        "repo": repo,
        "tag": tag,
        "version_name": version_name,
        "version_code": _parse_version_code(tag, version_name, str(data.get("body") or "")),
        "notes": (str(data.get("body") or "").strip() or rel_name or tag)[:500],
        "asset_name": asset.get("name"),
        "asset_id": asset.get("id"),
        "size": int(asset.get("size") or 0),
        "browser_download_url": asset.get("browser_download_url"),
        "api_download_url": asset.get("url"),
        "published_at": data.get("published_at"),
    }


def _download_asset(meta: dict[str, Any], dest: Path) -> None:
    """Download release asset; use API URL + Accept octet-stream when token present (private)."""
    token = github_token()
    api_url = meta.get("api_download_url")
    browser_url = meta.get("browser_download_url")
    if token and api_url:
        headers = _api_headers()
        headers["Accept"] = "application/octet-stream"
        url = str(api_url)
    else:
        headers = {"User-Agent": UA}
        url = str(browser_url or api_url)
        if not url:
            raise RuntimeError("No GitHub asset download URL")
    req = urllib.request.Request(url, headers=headers)
    RELEASES.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".partial")
    with urllib.request.urlopen(req, timeout=180) as resp, tmp.open("wb") as out:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)
    tmp.replace(dest)


def _write_version(meta: dict[str, Any], *, source: str) -> None:
    payload = {
        "version_code": int(meta.get("version_code") or 0),
        "version_name": str(meta.get("version_name") or "?"),
        "notes": str(meta.get("notes") or ""),
        "download_path": "/app/download",
        "published_at": meta.get("published_at")
        or datetime.now(timezone.utc).isoformat(),
        "source": source,
        "tag": meta.get("tag"),
        "github_repo": meta.get("repo") or github_repo(),
    }
    RELEASES.mkdir(parents=True, exist_ok=True)
    VERSION_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def invalidate_apk_cache() -> None:
    global _LAST_RESOLVE
    _LAST_RESOLVE = None


def resolve_latest_apk(*, refresh: bool = True, force_refresh: bool = False) -> ApkResolve:
    """Prefer GitHub latest APK (cache into releases/ with TTL), else local releases/ copy."""
    global _LAST_RESOLVE
    now = time.monotonic()
    if (
        refresh
        and not force_refresh
        and _LAST_RESOLVE is not None
        and (now - _LAST_RESOLVE[0]) < _CACHE_TTL_SEC
    ):
        cached = _LAST_RESOLVE[1]
        if not cached.apk_path or Path(cached.apk_path).exists():
            return cached

    res = _resolve_latest_apk_uncached(refresh=refresh)
    if refresh:
        _LAST_RESOLVE = (now, res)
    return res


def _ensure_canonical_apk_file() -> None:
    """Keep the canonical APK name when an operator drops a file in releases/."""
    return


def _resolve_latest_apk_uncached(*, refresh: bool = True) -> ApkResolve:
    repo = github_repo()
    local = _local_meta() or {}
    _ensure_canonical_apk_file()
    local_ok = APK_FILE.exists()

    if not refresh and local_ok:
        size = APK_FILE.stat().st_size
        src = str(local.get("source") or "local")
        return ApkResolve(
            ok=True,
            source=src if src in ("github", "local") else "local",
            version_name=str(local.get("version_name") or "?"),
            version_code=int(local.get("version_code") or 0),
            tag=local.get("tag"),
            notes=str(local.get("notes") or ""),
            apk_path=str(APK_FILE),
            apk_size=size,
            download_path="/app/download",
            github_asset_url=None,
            github_repo=repo,
            message="Cached releases/ metadata (refresh=false)",
            published_at=local.get("published_at"),
        )

    gh = fetch_github_latest() if refresh else None
    if gh and not gh.get("_error"):
        need_download = True
        if local_ok and local:
            same_tag = (local.get("tag") or "") == (gh.get("tag") or "")
            same_ver = str(local.get("version_name") or "") == str(gh.get("version_name") or "")
            same_code = int(local.get("version_code") or 0) == int(gh.get("version_code") or 0)
            if same_tag and (same_ver or same_code) and APK_FILE.stat().st_size > 0:
                need_download = False
        try:
            if need_download:
                _download_asset(gh, APK_FILE)
                _write_version(gh, source="github")
            elif not local.get("source"):
                _write_version({**local, **{k: gh.get(k) for k in ("tag", "repo")}}, source="github")
            size = APK_FILE.stat().st_size if APK_FILE.exists() else int(gh.get("size") or 0)
            ver = _local_meta() or gh
            return ApkResolve(
                ok=True,
                source="github",
                version_name=str(ver.get("version_name") or gh["version_name"]),
                version_code=int(ver.get("version_code") or gh["version_code"] or 0),
                tag=str(gh.get("tag") or ver.get("tag") or "") or None,
                notes=str(ver.get("notes") or gh.get("notes") or ""),
                apk_path=str(APK_FILE) if APK_FILE.exists() else None,
                apk_size=size,
                download_path="/app/download",
                github_asset_url=gh.get("browser_download_url"),
                github_repo=repo,
                message="GitHub Releases latest APK"
                + (" (cached)" if not need_download else " (downloaded)"),
                published_at=ver.get("published_at") or gh.get("published_at"),
            )
        except Exception as exc:
            # Fall through to local if download fails
            gh_err = f"GitHub asset download failed: {exc}"
    else:
        gh_err = (gh or {}).get("message") if gh else "GitHub not queried"

    if local_ok:
        size = APK_FILE.stat().st_size
        return ApkResolve(
            ok=True,
            source="local",
            version_name=str(local.get("version_name") or "?"),
            version_code=int(local.get("version_code") or 0),
            tag=local.get("tag"),
            notes=str(local.get("notes") or ""),
            apk_path=str(APK_FILE),
            apk_size=size,
            download_path="/app/download",
            github_asset_url=None,
            github_repo=repo,
            message=f"Local releases/ fallback — {gh_err}",
            published_at=local.get("published_at"),
        )

    return ApkResolve(
        ok=False,
        source="none",
        version_name="?",
        version_code=0,
        tag=None,
        notes="",
        apk_path=None,
        apk_size=0,
        download_path="/app/download",
        github_asset_url=None,
        github_repo=repo,
        message=str(gh_err or "APK yok"),
        published_at=None,
    )


def lan_download_url(host: str | None = None, api_port: int = 8787) -> str:
    h = (host or "").strip() or "127.0.0.1"
    return f"http://{h}:{api_port}/app/download"
