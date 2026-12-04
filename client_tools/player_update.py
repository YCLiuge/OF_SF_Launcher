"""Check and apply verified GitHub Release updates for OF_SF_Launcher."""
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "client_tools"))

REPO_SLUG = "YCLiuge/OF_SF_Launcher"
DEFAULT_API_URL = f"https://api.github.com/repos/{REPO_SLUG}/releases/latest"
ZIP_ASSET = "OF_SF-Launcher-1.1.12-Windows-x64.zip"
EXE_ASSET = "OF_SF-Launcher-Windows-x64.exe"
SUMS_ASSET = "SHA256SUMS.txt"
EXE_NAME = "OF_SF 登陆器.exe"
STAMP = ".of-player-patch.json"
INDEX = "player-files.json"
PRODUCT = "OF_SF-Player-1.1.12"
PORTABLE_ENTRY = "OF_SF_PORTABLE_EXE"
MAX_DOWNLOAD_BYTES = 180 * 1024 * 1024
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-.]r?(\d+))?$", re.IGNORECASE)
SUM_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+)$")


def parse_version(text):
    if not isinstance(text, str):
        return None
    match = VERSION_RE.fullmatch(text.strip())
    if not match:
        return None
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    rev = int(match.group(4)) if match.group(4) is not None else 0
    return (major, minor, patch, rev)


def is_newer(candidate, current):
    cand = parse_version(candidate)
    curr = parse_version(current)
    if cand is None or curr is None:
        return False
    return cand > curr


def _allowed_url(url, allow_loopback=False):
    if not isinstance(url, str) or not url:
        return False
    if url.startswith("https://"):
        return True
    if allow_loopback and (url.startswith("http://127.0.0.1:") or url.startswith("http://localhost:")):
        return True
    return False


@contextmanager
def _http_open(url, *, timeout, allow_loopback):
    if not _allowed_url(url, allow_loopback=allow_loopback):
        raise ValueError("更新下载地址必须使用 HTTPS。")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "OF-SF-Launcher-Updater",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        if not _allowed_url(final_url, allow_loopback=allow_loopback):
            raise ValueError("更新重定向地址不安全（非 HTTPS）。")
        yield resp


def _http_get(url, *, timeout=15, limit=2 * 1024 * 1024, allow_loopback=False):
    with _http_open(url, timeout=timeout, allow_loopback=allow_loopback) as resp:
        data = resp.read(limit + 1)
        if len(data) > limit:
            raise ValueError("下载的更新文件超过允许大小限制。")
        return data


def _copy_hashed(source, target=None, limit=None):
    digest = hashlib.sha256()
    total = 0
    while True:
        chunk = source.read(262144)
        if not chunk:
            return digest.hexdigest()
        total += len(chunk)
        if limit is not None and total > limit:
            raise ValueError("下载的更新文件超过允许大小限制。")
        if target is not None:
            target.write(chunk)
        digest.update(chunk)


def parse_sha256sums(raw_text):
    table = {}
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        match = SUM_LINE_RE.match(line)
        if match:
            table[match.group(2).strip()] = match.group(1).lower()
    return table


def _api_url(form=None):
    override = (form or {}).get("apiUrl") or os.environ.get("OF_UPDATE_API_URL", "")
    override = override.strip()
    if override:
        return override, True
    return DEFAULT_API_URL, False


def _is_wrapper(path, parent):
    if not path.is_absolute() or path.suffix.lower() != ".exe" or path.parent.resolve() != parent:
        return False
    try:
        attrs = path.lstat()
        if not stat.S_ISREG(attrs.st_mode) or attrs.st_size > MAX_DOWNLOAD_BYTES:
            return False
        if getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
        with path.open("rb") as file:
            if file.read(2) != b"MZ":
                return False
            with zipfile.ZipFile(file) as package:
                if package.getinfo(STAMP).file_size > 1024:
                    return False
                return json.loads(package.read(STAMP)).get("product") == PRODUCT and INDEX in package.namelist()
    except (OSError, ValueError, KeyError, AttributeError, zipfile.BadZipFile):
        return False


def _wrapper_exe(root):
    """Use the actual portable entry, or recognize an unambiguous legacy installation."""
    root = Path(root).resolve()
    parent = root.parent
    if parent == root:
        return None
    if (parent / STAMP).is_file():
        return None
    started_by = os.environ.get(PORTABLE_ENTRY)
    if started_by:
        path = Path(started_by)
        return path if _is_wrapper(path, parent) else None
    if root.name.casefold() != Path(EXE_NAME).stem.casefold():
        return None
    candidates = [path for path in parent.glob("*.exe") if _is_wrapper(path, parent)]
    return candidates[0] if len(candidates) == 1 else None


def check_update(current_version, form=None):
    url, allow_loopback = _api_url(form)
    try:
        raw = _http_get(url, timeout=12, limit=512 * 1024, allow_loopback=allow_loopback)
    except urllib.error.HTTPError as err:
        if err.code == 403:
            raise ValueError("GitHub 接口访问受限（频率限制），请稍后再试。") from err
        raise ValueError(f"无法检查 GitHub 更新（HTTP {err.code}）。") from err
    except OSError as err:
        raise ValueError("无法连接 GitHub 检查更新，请检查网络环境。") from err

    release = json.loads(raw.decode("utf-8"))
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return {
            "ok": True,
            "currentVersion": current_version,
            "latestVersion": current_version,
            "updateAvailable": False,
        }
    tag = str(release.get("tag_name") or "").strip()
    assets = {}
    for item in release.get("assets") or []:
        if isinstance(item, dict) and item.get("name") and item.get("browser_download_url"):
            assets[str(item["name"])] = {
                "url": str(item["browser_download_url"]),
                "size": int(item.get("size") or 0),
            }
    has_payload = SUMS_ASSET in assets and (ZIP_ASSET in assets or EXE_ASSET in assets)
    available = has_payload and is_newer(tag, current_version)
    notes = str(release.get("body") or "").strip()
    if len(notes) > 1200:
        notes = notes[:1200].rstrip() + "…"
    return {
        "ok": True,
        "currentVersion": current_version,
        "latestVersion": tag or current_version,
        "updateAvailable": available,
        "releaseUrl": str(release.get("html_url") or f"https://github.com/{REPO_SLUG}/releases"),
        "publishedAt": str(release.get("published_at") or ""),
        "notes": notes,
        "assets": {k: assets[k] for k in (ZIP_ASSET, EXE_ASSET, SUMS_ASSET) if k in assets},
    }


def _verify_zip_manifest(source, extraction=None):
    if isinstance(source, bytes):
        source = io.BytesIO(source)
    with zipfile.ZipFile(source, "r") as zf:
        names = zf.namelist()
        if not {INDEX, STAMP, EXE_NAME}.issubset(names):
            raise ValueError("更新 ZIP 缺少必要文件清单或主程序。")
        stamp_doc = json.loads(zf.read(STAMP).decode("utf-8"))
        if stamp_doc.get("product") != PRODUCT:
            raise ValueError("更新 ZIP 产品标识不匹配。")
        index_doc = json.loads(zf.read(INDEX).decode("utf-8"))
        files = index_doc.get("files") if isinstance(index_doc, dict) else None
        if index_doc.get("version") != 1 or not isinstance(files, dict) or EXE_NAME not in files:
            raise ValueError("更新 ZIP 文件清单无效。")
        if set(names) != {*files, STAMP, INDEX} or len({name.casefold() for name in names}) != len(names):
            raise ValueError("更新 ZIP 含重复或未列入清单的文件。")
        for key, expected in files.items():
            rel = PurePosixPath(key)
            if (key != rel.as_posix() or rel.is_absolute() or ".." in rel.parts
                    or any(ord(c) < 32 or c in '\\:<>|?*"' for c in key)
                    or any(part.endswith((".", " ")) or PureWindowsPath(part).is_reserved() for part in rel.parts)):
                raise ValueError("更新 ZIP 含非法路径：" + key)
            with zf.open(key) as member:
                if extraction is None:
                    actual = _copy_hashed(member)
                else:
                    target = extraction.joinpath(*rel.parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("wb") as output:
                        actual = _copy_hashed(member, output)
            if actual != expected:
                raise ValueError("更新 ZIP 内部文件校验失败：" + key)
        if extraction is not None:
            for name in (STAMP, INDEX):
                (extraction / name).write_bytes(zf.read(name))


def _spawn_updater_ps(root, parent_pid, staged_file, wrapper_path=None, *, check_ui=False):
    """Start the update worker and wait for it to confirm that it can apply the update."""
    stage_dir = Path(staged_file).resolve().parent
    script = stage_dir / "apply_launcher_update.ps1"
    worker = Path(__file__).with_name(script.name)
    script.write_text(worker.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
    plan = stage_dir / "plan.json"
    plan.write_text(json.dumps({
        "root": str(Path(root).resolve()),
        "pid": int(parent_pid),
        "wrapper": str(wrapper_path) if wrapper_path else "",
        "wrapperPayload": staged_file.name if wrapper_path and staged_file.name == EXE_ASSET else "",
        "checkUi": check_ui,
    }), encoding="utf-8")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    log_path = stage_dir.with_suffix(".log")
    log = log_path.open("wb")
    try:
        process = subprocess.Popen(
            [str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(script), "-PlanPath", str(plan)],
            cwd=str(stage_dir),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            close_fds=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    finally:
        log.close()
    ready = stage_dir / "ready"
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if ready.is_file():
            return process
        if process.poll() is not None:
            break
        time.sleep(0.05)
    if process.poll() is None:
        process.terminate()
    raise ValueError(f"后台更新未就绪，当前登陆器仍可使用。详情见 {log_path}。")


def apply_update(root, current_version, parent_pid, form=None, *, spawn=True):
    root = Path(root).resolve()
    info = check_update(current_version, form)
    if not info.get("updateAvailable"):
        return {"ok": True, "updated": False, "message": "当前已是最新版本。"}

    # Ensure no game client from this workspace is currently running.
    try:
        from native_launch import is_running
        import player_patch
        prefs = player_patch.read(root / player_patch.PREFS, {})
        home = Path(prefs.get("home", str(root))).resolve()
        if home.is_dir() and is_running(home):
            raise ValueError("游戏客户端正在运行，请先退出游戏后再更新登陆器。")
    except ImportError:
        pass

    _, allow_loopback = _api_url(form)
    assets = info["assets"]
    sums_raw = _http_get(assets[SUMS_ASSET]["url"], timeout=20, limit=65536, allow_loopback=allow_loopback)
    sums = parse_sha256sums(sums_raw.decode("utf-8", errors="replace"))

    wrapper = _wrapper_exe(root)
    use_wrapper = wrapper is not None and EXE_ASSET in assets and EXE_ASSET in sums
    asset_name = EXE_ASSET if use_wrapper else ZIP_ASSET
    if asset_name not in assets or asset_name not in sums:
        raise ValueError(f"发布页缺少 {asset_name} 或其 SHA-256 校验记录，已中止更新。")

    expected_sha = sums[asset_name]
    stage_dir = Path(tempfile.mkdtemp(prefix="ofsf-update-"))
    staged_file = stage_dir / asset_name
    try:
        with _http_open(assets[asset_name]["url"], timeout=180, allow_loopback=allow_loopback) as response:
            with staged_file.open("xb") as output:
                actual_sha = _copy_hashed(response, output, MAX_DOWNLOAD_BYTES)
        if actual_sha != expected_sha:
            raise ValueError("下载的更新包 SHA-256 校验不匹配，已中止更新。")
        package_dir = stage_dir / "package" if spawn else None
        if package_dir is not None:
            package_dir.mkdir()
        _verify_zip_manifest(staged_file, package_dir)
    except Exception:
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise

    if spawn:
        _spawn_updater_ps(root, parent_pid, staged_file, wrapper)

    return {
        "ok": True,
        "updated": True,
        "mode": "wrapper" if use_wrapper else "zip",
        "version": info["latestVersion"],
        "sha256": actual_sha,
        "stagedFile": str(staged_file),
    }


def main():
    raw = sys.stdin.buffer.read(32769)
    form = json.loads(raw) if raw.strip() else {}
    action = form.get("action", "check")
    current = str(form.get("currentVersion") or "1.1.12-r0")
    if action == "check":
        return check_update(current, form)
    if action == "apply":
        pid = int(form.get("pid") or os.getppid())
        return apply_update(ROOT, current, pid, form, spawn=bool(form.get("spawn", True)))
    raise ValueError("不支持的更新操作。")


if __name__ == "__main__":
    try:
        out = main()
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        out = {"ok": False, "message": str(exc)}
    print(json.dumps(out, ensure_ascii=True))
