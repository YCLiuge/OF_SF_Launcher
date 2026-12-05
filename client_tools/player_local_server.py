"""One-click local OF_SF server deployment, TLS certificate provisioning, and lifecycle control."""
import base64
from contextlib import closing
import datetime
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "OverField-Server"
PYTHON_EXE = SERVER_DIR / "runtime-win64" / "python.exe"
OF_PY = SERVER_DIR / "of.py"
DEFAULT_BASE = ROOT / "LocalServer"
DEFAULT_PORT = 18443
DEFAULT_HTTP_PORT = 18881
DEFAULT_GAME_PORT = 11033
DEFAULT_ADMIN_PORT = 18991
STATE_FILE = "local-server.json"
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


def _der_len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _der_int(raw):
    raw = raw.lstrip(b"\x00") or b"\x00"
    if raw[0] & 0x80:
        raw = b"\x00" + raw
    return b"\x02" + _der_len(len(raw)) + raw


def _der_seq(items):
    body = b"".join(items)
    return b"\x30" + _der_len(len(body)) + body


def _to_pem(label, der):
    b64 = base64.b64encode(der).decode("ascii")
    lines = [b64[i : i + 64] for i in range(0, len(b64), 64)]
    return f"-----BEGIN {label}-----\n" + "\n".join(lines) + f"\n-----END {label}-----\n"


def detect_lan_ipv4s():
    """Return sorted non-loopback, non-link-local IPv4 addresses on this host."""
    found = set()
    # 1. Primary outbound interface IP (doesn't transmit any packet on UDP connect)
    for probe_ip in ("223.5.5.5", "8.8.8.8", "10.255.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe_ip, 80))
                ip = s.getsockname()[0]
                addr = ipaddress.IPv4Address(ip)
                if not addr.is_loopback and not addr.is_link_local and not addr.is_unspecified:
                    found.add(ip)
        except OSError:
            pass
    # 2. All local interface addresses via getaddrinfo
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            try:
                addr = ipaddress.IPv4Address(ip)
                if not addr.is_loopback and not addr.is_link_local and not addr.is_unspecified:
                    found.add(ip)
            except ValueError:
                pass
    except OSError:
        pass

    def _sort_key(ip_str):
        addr = ipaddress.IPv4Address(ip_str)
        # Prefer typical home/LAN subnets (192.168.x.x, 10.x.x.x, 172.16-31.x.x) first.
        if ip_str.startswith("192.168."):
            rank = 0
        elif ip_str.startswith("10."):
            rank = 1
        elif addr.is_private:
            rank = 2
        else:
            rank = 3
        return (rank, ip_str)

    return sorted(found, key=_sort_key)


def parse_extra_hosts(raw):
    """Parse optional comma/space-separated custom domains or IPv4 addresses."""
    ips, dns = [], []
    if not raw:
        return ips, dns
    for token in re.split(r"[\s,;]+", str(raw).strip()):
        token = token.strip()
        if not token:
            continue
        if "://" in token:
            token = token.split("://", 1)[1]
        token = token.split("/", 1)[0]
        if ":" in token and token.count(":") == 1:
            token = token.split(":", 1)[0]
        try:
            addr = ipaddress.ip_address(token)
            if addr.version == 4 and str(addr) not in ips:
                ips.append(str(addr))
            continue
        except ValueError:
            pass
        try:
            ascii_host = token.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError(f"自定义域名无效：{token}") from exc
        if not HOST_RE.fullmatch(ascii_host):
            raise ValueError(f"自定义域名或 IP 格式无效：{token}")
        if ascii_host not in dns:
            dns.append(ascii_host)
    return ips, dns


def generate_tls_bundle(certs_dir, ips, dns_names):
    """Generate a CA + server leaf certificate pair with strict X.509 v3 SANs using .NET 4.7.2+."""
    certs_dir = Path(certs_dir)
    certs_dir.mkdir(parents=True, exist_ok=True)
    all_ips = sorted(set(["127.0.0.1", *ips]))
    all_dns = sorted(set(["localhost", *dns_names]))

    san_lines = []
    for ip in all_ips:
        san_lines.append(f"$san.AddIpAddress([System.Net.IPAddress]::Parse('{ip}'))")
    for host in all_dns:
        safe = host.replace("'", "")
        san_lines.append(f"$san.AddDnsName('{safe}')")
    san_block = "\n".join(san_lines)

    ps = f"""$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Core
$now = [DateTimeOffset]::UtcNow

$caKey = [System.Security.Cryptography.RSA]::Create(2048)
$caReq = New-Object System.Security.Cryptography.X509Certificates.CertificateRequest(
    'CN=OF_SF Local Realm Root CA', $caKey,
    [System.Security.Cryptography.HashAlgorithmName]::SHA256,
    [System.Security.Cryptography.RSASignaturePadding]::Pkcs1
)
$caReq.CertificateExtensions.Add((New-Object System.Security.Cryptography.X509Certificates.X509BasicConstraintsExtension($true, $false, 0, $true)))
$caReq.CertificateExtensions.Add((New-Object System.Security.Cryptography.X509Certificates.X509KeyUsageExtension(([System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::KeyCertSign -bor [System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::CrlSign), $true)))
$caSki = New-Object System.Security.Cryptography.X509Certificates.X509SubjectKeyIdentifierExtension($caReq.PublicKey, $false)
$caReq.CertificateExtensions.Add($caSki)
$skiBytes = [byte[]]($caSki.RawData | Select-Object -Skip 2)
$akiDer = [byte[]](0x30, ($skiBytes.Length + 2), 0x80, $skiBytes.Length) + $skiBytes
$caReq.CertificateExtensions.Add((New-Object System.Security.Cryptography.X509Certificates.X509Extension('2.5.29.35', $akiDer, $false)))
$caCert = $caReq.CreateSelfSigned($now.AddMinutes(-5), $now.AddYears(5))

$leafKey = [System.Security.Cryptography.RSA]::Create(2048)
$leafReq = New-Object System.Security.Cryptography.X509Certificates.CertificateRequest(
    'CN=OF_SF Local Realm', $leafKey,
    [System.Security.Cryptography.HashAlgorithmName]::SHA256,
    [System.Security.Cryptography.RSASignaturePadding]::Pkcs1
)
$san = New-Object System.Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder
{san_block}
$leafReq.CertificateExtensions.Add($san.Build())
$leafReq.CertificateExtensions.Add((New-Object System.Security.Cryptography.X509Certificates.X509BasicConstraintsExtension($false, $false, 0, $true)))
$leafReq.CertificateExtensions.Add((New-Object System.Security.Cryptography.X509Certificates.X509KeyUsageExtension(([System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::DigitalSignature -bor [System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::KeyEncipherment), $true)))
$oids = New-Object System.Security.Cryptography.OidCollection
[void]$oids.Add((New-Object System.Security.Cryptography.Oid('1.3.6.1.5.5.7.3.1')))
$leafReq.CertificateExtensions.Add((New-Object System.Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension($oids, $false)))
$leafReq.CertificateExtensions.Add((New-Object System.Security.Cryptography.X509Certificates.X509SubjectKeyIdentifierExtension($leafReq.PublicKey, $false)))
$leafReq.CertificateExtensions.Add((New-Object System.Security.Cryptography.X509Certificates.X509Extension('2.5.29.35', $akiDer, $false)))

$serial = New-Object byte[] 12
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($serial)
$serial[0] = $serial[0] -band 0x7F
if ($serial[0] -eq 0) {{ $serial[0] = 1 }}
$leafCert = $leafReq.Create($caCert, $now.AddMinutes(-5), $now.AddYears(3), $serial)

$caDer = $caCert.Export([System.Security.Cryptography.X509Certificates.X509ContentType]::Cert)
$leafDer = $leafCert.Export([System.Security.Cryptography.X509Certificates.X509ContentType]::Cert)
$p = $leafKey.ExportParameters($true)
$obj = [ordered]@{{
    ca   = [Convert]::ToBase64String($caDer)
    leaf = [Convert]::ToBase64String($leafDer)
    n    = [Convert]::ToBase64String($p.Modulus)
    e    = [Convert]::ToBase64String($p.Exponent)
    d    = [Convert]::ToBase64String($p.D)
    p    = [Convert]::ToBase64String($p.P)
    q    = [Convert]::ToBase64String($p.Q)
    dp   = [Convert]::ToBase64String($p.DP)
    dq   = [Convert]::ToBase64String($p.DQ)
    iq   = [Convert]::ToBase64String($p.InverseQ)
}}
$leafCert.Dispose(); $leafKey.Dispose(); $caCert.Dispose(); $caKey.Dispose()
Write-Output ($obj | ConvertTo-Json -Compress)
"""
    enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    res = subprocess.run(
        ["powershell", "-NoProfile", "-EncodedCommand", enc],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=flags,
    )
    if res.returncode != 0:
        raise RuntimeError("生成本机 TLS 证书失败：" + (res.stderr or res.stdout).strip())
    data = json.loads(res.stdout.strip())
    ca_der = base64.b64decode(data["ca"])
    leaf_der = base64.b64decode(data["leaf"])
    key_der = _der_seq(
        [
            _der_int(b"\x00"),
            _der_int(base64.b64decode(data["n"])),
            _der_int(base64.b64decode(data["e"])),
            _der_int(base64.b64decode(data["d"])),
            _der_int(base64.b64decode(data["p"])),
            _der_int(base64.b64decode(data["q"])),
            _der_int(base64.b64decode(data["dp"])),
            _der_int(base64.b64decode(data["dq"])),
            _der_int(base64.b64decode(data["iq"])),
        ]
    )

    ca_path = certs_dir / "ca.pem"
    cert_path = certs_dir / "server.pem"
    key_path = certs_dir / "server-key.pem"
    ca_path.write_text(_to_pem("CERTIFICATE", ca_der), encoding="ascii")
    cert_path.write_text(_to_pem("CERTIFICATE", leaf_der), encoding="ascii")
    key_path.write_text(_to_pem("RSA PRIVATE KEY", key_der), encoding="ascii")

    # Sanity-check generated PEM pair with Python's ssl module.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert_path), str(key_path))

    fingerprint = hashlib.sha256(leaf_der).hexdigest()
    meta = {
        "ips": all_ips,
        "dns": all_dns,
        "leafSha256": fingerprint,
        "caSha256": hashlib.sha256(ca_der).hexdigest(),
    }
    (certs_dir / "cert-meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return ca_path, cert_path, key_path, meta


def _ensure_tls_bundle(certs_dir, ips, dns_names, force=False):
    ca_path = certs_dir / "ca.pem"
    cert_path = certs_dir / "server.pem"
    key_path = certs_dir / "server-key.pem"
    meta_path = certs_dir / "cert-meta.json"
    all_ips = sorted(set(["127.0.0.1", *ips]))
    all_dns = sorted(set(["localhost", *dns_names]))
    if not force and all(p.is_file() for p in (ca_path, cert_path, key_path, meta_path)):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("ips") == all_ips and meta.get("dns") == all_dns and len(meta.get("leafSha256", "")) == 64:
                return ca_path, cert_path, key_path, meta
        except (OSError, ValueError):
            pass
    return generate_tls_bundle(certs_dir, all_ips, all_dns)


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        SYNCHRONIZE = 0x00100000
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _port_free(host, port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def _pick_loopback_port(preferred, exclude):
    if preferred not in exclude and _port_free("127.0.0.1", preferred):
        return preferred
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            cand = s.getsockname()[1]
            if cand not in exclude:
                return cand
    raise RuntimeError("无法分配空闲的本机回环端口。")


def _read_state(base_dir):
    path = Path(base_dir) / STATE_FILE
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(base_dir, doc):
    path = Path(base_dir) / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _probe_loopback_region(http_port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{http_port}/local/v1/region", timeout=1.5) as r:
            return r.status == 200 and json.loads(r.read().decode("utf-8")).get("realm") == "overfield-local-v1"
    except Exception:
        return False


def _probe_tcp(host, port):
    try:
        with socket.create_connection((host, port), timeout=1.2):
            return True
    except OSError:
        return False


def _resolve_base(form=None):
    raw = (form or {}).get("stateDir", "").strip()
    if raw:
        return Path(raw).resolve()
    return DEFAULT_BASE.resolve()


def build_invite_links(urls, leaf_sha256):
    if not isinstance(leaf_sha256, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", leaf_sha256):
        return []
    pin = leaf_sha256.lower()
    return [f"{url}#ofsf={pin}" for url in urls]


def build_share_text(status):
    urls = status.get("friendUrls") or []
    links = status.get("friendInviteLinks")
    if links is None:
        links = build_invite_links(urls, status.get("certFingerprint"))
    if links:
        return "\n".join(["【OF_SF 联机区服邀请】", "在 OF_SF 登陆器中粘贴一条完整联机地址。", *links])
    if urls:
        return "当前还无法生成联机地址，请完成区服启动。"
    return f"当前只有本机测试地址 https://127.0.0.1:{status['port']}，可在开服设置中填写朋友可访问的地址。"


def get_status(form=None):
    base = _resolve_base(form)
    saved = _read_state(base)
    lan_ips = detect_lan_ipv4s()
    port = int(saved.get("port") or DEFAULT_PORT)
    http_port = int(saved.get("httpPort") or DEFAULT_HTTP_PORT)
    game_port = int(saved.get("gamePort") or DEFAULT_GAME_PORT)
    admin_port = int(saved.get("adminPort") or DEFAULT_ADMIN_PORT)
    realm_pid = saved.get("realmPid")
    gw_pid = saved.get("gatewayPid")
    realm_running = _pid_alive(realm_pid) and _probe_loopback_region(http_port)
    gw_running = _pid_alive(gw_pid) and _probe_tcp("127.0.0.1", port)
    running = realm_running and gw_running

    certs_dir = base / "certs"
    ca_path = certs_dir / "ca.pem"
    cert_path = certs_dir / "server.pem"
    fp = ""
    if (certs_dir / "cert-meta.json").is_file():
        try:
            fp = json.loads((certs_dir / "cert-meta.json").read_text(encoding="utf-8")).get("leafSha256", "")
        except (OSError, ValueError):
            pass

    custom_host = str(saved.get("customHost") or "")
    extra_ips, extra_dns = parse_extra_hosts(custom_host) if custom_host else ([], [])
    friend_urls = []
    for h in [*extra_dns, *extra_ips, *lan_ips]:
        u = f"https://{h}:{port}"
        if u not in friend_urls:
            friend_urls.append(u)

    manager_ready = (SERVER_DIR / "OF_SF_Manager" / "web" / "index.html").is_file()
    out = {
        "ok": True,
        "running": running,
        "realmRunning": realm_running,
        "gatewayRunning": gw_running,
        "port": port,
        "httpPort": http_port,
        "gamePort": game_port,
        "adminPort": admin_port,
        "registration": str(saved.get("registration") or "open"),
        "customHost": custom_host,
        "stateDir": str(base),
        "realmDir": str(base / "realm"),
        "certsDir": str(certs_dir),
        "caPath": str(ca_path) if ca_path.is_file() else "",
        "certPath": str(cert_path) if cert_path.is_file() else "",
        "certFingerprint": fp,
        "lanIps": lan_ips,
        "localUrl": f"https://127.0.0.1:{port}",
        "friendUrls": friend_urls,
        "friendInviteLinks": build_invite_links(friend_urls, fp),
        "adminUrl": f"http://127.0.0.1:{admin_port}/admin/",
        "managerAvailable": manager_ready,
    }
    if fp:
        out["shareText"] = build_share_text(out)
    return out


def _terminate_pid(pid):
    if not _pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def stop_server(form=None):
    base = _resolve_base(form)
    saved = _read_state(base)
    realm_dir = base / "realm"
    gw_pid = saved.get("gatewayPid")
    realm_pid = saved.get("realmPid")

    if _pid_alive(gw_pid):
        _terminate_pid(gw_pid)

    if _pid_alive(realm_pid):
        if PYTHON_EXE.is_file() and OF_PY.is_file():
            subprocess.run(
                [str(PYTHON_EXE), "-B", str(OF_PY), "--state", str(realm_dir), "stop"],
                cwd=str(SERVER_DIR),
                capture_output=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline and _pid_alive(realm_pid):
            time.sleep(0.25)
        if _pid_alive(realm_pid):
            _terminate_pid(realm_pid)

    saved["realmPid"] = 0
    saved["gatewayPid"] = 0
    if saved:
        _save_state(base, saved)
    return get_status(form)


def start_server(form=None):
    form = form or {}
    if not PYTHON_EXE.is_file() or not OF_PY.is_file():
        raise ValueError("登陆器目录缺少内置服务端组件，请重新解压完整登陆器。")

    base = _resolve_base(form)
    current = get_status({"stateDir": str(base)})
    if current["running"]:
        return current
    # Clean up any partial half-started process from an earlier run.
    if current["realmRunning"] or current["gatewayRunning"]:
        stop_server({"stateDir": str(base)})

    port = int(form.get("port") or current["port"] or DEFAULT_PORT)
    if not 1024 <= port <= 65535:
        raise ValueError("对外端口需在 1024–65535 之间（默认 18443）。")
    if not _port_free("0.0.0.0", port):
        raise ValueError(f"端口 {port} 已被其他程序占用，请更换对外端口后重试。")

    registration = str(form.get("registration") or current["registration"] or "open").strip().lower()
    if registration not in ("open", "closed"):
        registration = "open"

    custom_host = str(form.get("customHost") if "customHost" in form else current["customHost"]).strip()
    extra_ips, extra_dns = parse_extra_hosts(custom_host)
    lan_ips = detect_lan_ipv4s()

    realm_dir = base / "realm"
    certs_dir = base / "certs"
    logs_dir = base / "logs"
    realm_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    ca_path, cert_path, key_path, meta = _ensure_tls_bundle(
        certs_dir,
        [*lan_ips, *extra_ips],
        extra_dns,
        force=bool(form.get("regenCert")),
    )

    used = {port}
    http_port = _pick_loopback_port(DEFAULT_HTTP_PORT, used)
    used.add(http_port)
    game_port = _pick_loopback_port(DEFAULT_GAME_PORT, used)
    used.add(game_port)
    admin_port = _pick_loopback_port(DEFAULT_ADMIN_PORT, used)

    env = dict(os.environ)
    for k in (
        "OF_HTTP_HOSTS",
        "OF_PLAYER_PUBLIC_PORTS",
        "OF_PLAYER_PUBLIC_ENDPOINTS",
        "OF_ADMIN_TOKEN",
        "OF_DISPATCH_URL",
        "OF_QUICKSDK_VERIFY_URL",
        "OF_TLS_CERT",
        "OF_TLS_KEY",
        "OF_CLIENT_ROOT",
        "OF_REMOTE_SSH_TARGET",
        "OF_REMOTE_PROFILE",
    ):
        env.pop(k, None)
    env.update(
        PYTHONUTF8="1",
        OF_BIND="127.0.0.1",
        OF_GAME_HOST="127.0.0.1",
        OF_HTTP_PORT=str(http_port),
        OF_GAME_PORT=str(game_port),
        OF_ADMIN_PORT=str(admin_port),
        OF_REGISTRATION="closed",
        OF_ACCOUNT_REGISTRATION=registration,
        OF_QUICKSDK_CREATE_PLAYERS="0",
    )

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    realm_log = (logs_dir / "realm.log").open("ab")
    gw_log = (logs_dir / "gateway.log").open("ab")
    realm_proc = None
    gw_proc = None
    try:
        realm_proc = subprocess.Popen(
            [str(PYTHON_EXE), "-B", str(OF_PY), "--state", str(realm_dir), "--owner-panel", "start"],
            cwd=str(SERVER_DIR),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=realm_log,
            stderr=subprocess.STDOUT,
            close_fds=True,
            creationflags=flags,
        )
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            if not _pid_alive(realm_proc.pid):
                raise RuntimeError("本地区服主进程提前退出，请查看 LocalServer\\logs\\realm.log。")
            if _probe_loopback_region(http_port) and _probe_tcp("127.0.0.1", game_port):
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("本地区服主进程启动超时，请查看 LocalServer\\logs\\realm.log。")

        gw_proc = subprocess.Popen(
            [
                str(PYTHON_EXE),
                "-B",
                str(OF_PY),
                "--state",
                str(realm_dir),
                "player-gateway",
                "--listen",
                "0.0.0.0",
                "--port",
                str(port),
                "--cert",
                str(cert_path),
                "--key",
                str(key_path),
            ],
            cwd=str(SERVER_DIR),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=gw_log,
            stderr=subprocess.STDOUT,
            close_fds=True,
            creationflags=flags,
        )
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if not _pid_alive(gw_proc.pid):
                raise RuntimeError("本机 TLS 网关启动失败，请查看 LocalServer\\logs\\gateway.log。")
            if _probe_tcp("127.0.0.1", port):
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("本机 TLS 网关监听超时，请查看 LocalServer\\logs\\gateway.log。")
    except Exception:
        if gw_proc is not None:
            _terminate_pid(gw_proc.pid)
        if realm_proc is not None:
            _terminate_pid(realm_proc.pid)
        raise
    finally:
        realm_log.close()
        gw_log.close()

    _save_state(
        base,
        {
            "port": port,
            "httpPort": http_port,
            "gamePort": game_port,
            "adminPort": admin_port,
            "registration": registration,
            "customHost": custom_host,
            "realmPid": realm_proc.pid,
            "gatewayPid": gw_proc.pid,
            "leafSha256": meta["leafSha256"],
            "updatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
        },
    )
    return get_status({"stateDir": str(base)})


def backup_server(form=None):
    base = _resolve_base(form)
    status = get_status({"stateDir": str(base)})
    realm_dir = base / "realm"
    if not (realm_dir / "identity.sqlite3").is_file() and not (realm_dir / "game.sqlite").is_file():
        raise ValueError("本地服务器尚未生成存档数据，请先启动一次服务器。")
    was_running = status["running"]
    if was_running:
        stop_server({"stateDir": str(base)})
    backups = base / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_zip = backups / f"realm-backup-{ts}.zip"
    try:
        res = subprocess.run(
            [str(PYTHON_EXE), "-B", str(OF_PY), "--state", str(realm_dir), "backup", str(out_zip)],
            cwd=str(SERVER_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode != 0 or not out_zip.is_file():
            raise RuntimeError("备份失败：" + (res.stderr or res.stdout).strip())
        sha = hashlib.sha256(out_zip.read_bytes()).hexdigest()
    finally:
        if was_running:
            start_server({"stateDir": str(base)})
    return {
        "ok": True,
        "backupPath": str(out_zip),
        "sha256": sha,
        "restarted": was_running,
    }


def open_firewall(form=None):
    form = form or {}
    port = int(form.get("port") or DEFAULT_PORT)
    if not 1024 <= port <= 65535:
        raise ValueError("端口无效。")
    if os.name != "nt":
        raise ValueError("仅支持 Windows 防火墙配置。")
    rule_name = f"OF_SF Local Server TCP {port}"
    ps_cmd = (
        f"Remove-NetFirewallRule -DisplayName '{rule_name}' -ErrorAction SilentlyContinue; "
        f"New-NetFirewallRule -DisplayName '{rule_name}' -Direction Inbound -Protocol TCP "
        f"-LocalPort {port} -Action Allow -Profile Private,Domain,Public | Out-Null"
    )
    import ctypes
    ret = ctypes.windll.shell32.ShellExecuteW(
        None,
        "runas",
        "powershell.exe",
        f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"',
        None,
        0,
    )
    if ret <= 32:
        raise ValueError("已取消或未能获取管理员权限，请手动在 Windows 防火墙放行 TCP 端口 " + str(port) + "。")
    return {"ok": True, "port": port, "rule": rule_name}


def main():
    raw = sys.stdin.buffer.read(32769)
    form = json.loads(raw) if raw.strip() else {}
    action = form.get("action", "status")
    if action == "status":
        return get_status(form)
    if action == "start":
        return start_server(form)
    if action == "stop":
        return stop_server(form)
    if action == "backup":
        return backup_server(form)
    if action == "firewall":
        return open_firewall(form)
    raise ValueError("不支持的本地服务器操作。")


if __name__ == "__main__":
    try:
        out = main()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        out = {"ok": False, "message": str(exc)}
    print(json.dumps(out, ensure_ascii=True))
