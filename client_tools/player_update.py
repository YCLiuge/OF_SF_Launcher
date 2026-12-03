"""Check and apply signed GitHub Release updates for OF_SF_Launcher."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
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


def _http_get(url, *, timeout=15, limit=2 * 1024 * 1024, allow_loopback=False):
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
        chunks = []
        total = 0
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError("下载的更新文件超过允许大小限制。")
            chunks.append(chunk)
        return b"".join(chunks)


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


def _wrapper_exe(root):
    """Return outer single-file wrapper EXE path if this install lives inside a standard child folder."""
    root = Path(root).resolve()
    parent = root.parent
    if parent == root:
        return None
    if (parent / STAMP).is_file():
        return None
    candidate = parent / EXE_NAME
    if candidate.is_file() and candidate.stat().st_size > 10 * 1024 * 1024:
        return candidate
    return None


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


def _verify_zip_manifest(zip_bytes):
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        if INDEX not in zf.namelist() or STAMP not in zf.namelist() or EXE_NAME not in zf.namelist():
            raise ValueError("更新 ZIP 缺少必要文件清单或主程序。")
        stamp_doc = json.loads(zf.read(STAMP).decode("utf-8"))
        if stamp_doc.get("product") != "OF_SF-Player-1.1.12":
            raise ValueError("更新 ZIP 产品标识不匹配。")
        index_doc = json.loads(zf.read(INDEX).decode("utf-8"))
        files = index_doc.get("files") if isinstance(index_doc, dict) else None
        if index_doc.get("version") != 1 or not isinstance(files, dict) or EXE_NAME not in files:
            raise ValueError("更新 ZIP 文件清单无效。")
        for key, expected in files.items():
            rel = PurePosixPath(key)
            if key != rel.as_posix() or rel.is_absolute() or ".." in rel.parts or "\\" in key or ":" in key:
                raise ValueError("更新 ZIP 含非法路径：" + key)
            data = zf.read(key)
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError("更新 ZIP 内部文件校验失败：" + key)


def _spawn_updater_ps(root, parent_pid, staged_file, mode, wrapper_path=None):
    """Launch a detached PowerShell updater that waits for current PID to exit, swaps files, and restarts."""
    stage_dir = Path(staged_file).resolve().parent
    ps_path = stage_dir / "apply_update.ps1"
    # Use literal paths embedded via UTF-8 BOM script to safely support Chinese paths.
    script = f"""$ErrorActionPreference = 'Stop'
$ParentPid = {int(parent_pid)}
$RootDir = '{str(Path(root).resolve()).replace("'", "''")}'
$Staged = '{str(Path(staged_file).resolve()).replace("'", "''")}'
$Mode = '{mode}'
$Wrapper = '{str(Path(wrapper_path).resolve()).replace("'", "''") if wrapper_path else ""}'
$StageDir = '{str(stage_dir).replace("'", "''")}'

for ($i = 0; $i -lt 80; $i++) {{
    if (-not (Get-Process -Id $ParentPid -ErrorAction SilentlyContinue)) {{ break }}
    Start-Sleep -Milliseconds 250
}}
Start-Sleep -Milliseconds 350

try {{
    if ($Mode -eq 'wrapper' -and $Wrapper) {{
        $tmpDest = $Wrapper + '.new'
        Copy-Item -LiteralPath $Staged -Destination $tmpDest -Force
        for ($r = 0; $r -lt 20; $r++) {{
            try {{
                [System.IO.File]::Replace($tmpDest, $Wrapper, $null)
                break
            }} catch {{
                Start-Sleep -Milliseconds 300
            }}
        }}
        if (Test-Path -LiteralPath $tmpDest) {{
            Move-Item -LiteralPath $tmpDest -Destination $Wrapper -Force
        }}
        Start-Process -FilePath $Wrapper -WorkingDirectory (Split-Path -Parent $Wrapper)
    }} else {{
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $zip = [System.IO.Compression.ZipFile]::OpenRead($Staged)
        try {{
            foreach ($entry in $zip.Entries) {{
                if (-not $entry.Name) {{ continue }}
                $rel = $entry.FullName -replace '/', '\\'
                $dest = Join-Path $RootDir $rel
                $dir = Split-Path -Parent $dest
                if (-not (Test-Path -LiteralPath $dir)) {{
                    New-Item -ItemType Directory -Path $dir -Force | Out-Null
                }}
                $tmp = $dest + '.of-upd'
                $inStream = $entry.Open()
                try {{
                    $outStream = [System.IO.File]::Create($tmp)
                    try {{ $inStream.CopyTo($outStream) }} finally {{ $outStream.Dispose() }}
                }} finally {{ $inStream.Dispose() }}
                for ($r = 0; $r -lt 15; $r++) {{
                    try {{
                        if (Test-Path -LiteralPath $dest) {{
                            [System.IO.File]::Replace($tmp, $dest, $null)
                        }} else {{
                            [System.IO.File]::Move($tmp, $dest)
                        }}
                        break
                    }} catch {{
                        Start-Sleep -Milliseconds 250
                    }}
                }}
            }}
        }} finally {{ $zip.Dispose() }}
        $exe = Join-Path $RootDir '{EXE_NAME}'
        Start-Process -FilePath $exe -WorkingDirectory $RootDir
    }}
}} finally {{
    Start-Sleep -Milliseconds 500
    Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction SilentlyContinue
}}
"""
    ps_path.write_text(script, encoding="utf-8-sig")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(ps_path)],
        cwd=str(stage_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=flags,
    )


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
    payload = _http_get(assets[asset_name]["url"], timeout=180, limit=MAX_DOWNLOAD_BYTES, allow_loopback=allow_loopback)
    actual_sha = hashlib.sha256(payload).hexdigest()
    if actual_sha != expected_sha:
        raise ValueError("下载的更新包 SHA-256 校验不匹配，已中止更新。")

    if not use_wrapper:
        _verify_zip_manifest(payload)

    stage_dir = Path(tempfile.mkdtemp(prefix="ofsf-update-"))
    staged_file = stage_dir / asset_name
    staged_file.write_bytes(payload)

    if spawn:
        _spawn_updater_ps(root, parent_pid, staged_file, "wrapper" if use_wrapper else "zip", wrapper)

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
