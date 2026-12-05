"""Verify a selected realm and keep its trust material in this player's profile."""
from concurrent.futures import Future, wait
from contextlib import closing
import hashlib
import http.client
from inspect import signature
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import sys
import tempfile
from threading import Thread
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"OverField-Server"/"app"))
sys.path.insert(0, str(ROOT/"client_tools"))
from player_tls_channels import PIN_FILE, PlayerTlsChannels, entered_address, player_address

UNKNOWN_CA = (18, 19, 20, 21)
INVITE_FRAGMENT = re.compile(r"ofsf=([0-9a-fA-F]{64})")
LAN_NETWORKS = tuple(ipaddress.ip_network(prefix) for prefix in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
))


def parse_address(value):
    address, separator, fragment = value.strip().partition("#")
    if not separator:
        return entered_address(address), ""
    match = INVITE_FRAGMENT.fullmatch(fragment)
    if not match or not address.lower().startswith("https://"):
        raise ValueError("联机地址格式不正确，请粘贴服主发来的完整地址。")
    return entered_address(address), match.group(1).lower()


def is_lan_ip(address):
    """Limit first-use trust to explicitly entered private IP literals."""
    try:
        url = urlsplit(address)
        if url.scheme != "https":
            return False
        host = ipaddress.ip_address(url.hostname)
    except ValueError:
        return False
    return host.is_loopback or any(host in network for network in LAN_NETWORKS)


def fingerprint(der):
    return hashlib.sha256(der).hexdigest()


def settings(root):
    path = root/"player-settings.json"
    stored = json.loads(path.read_bytes()) if path.is_file() else {}
    if not isinstance(stored, dict) or not isinstance(stored.get("servers", []), list):
        raise ValueError("原有连接设置格式无效。")
    return stored


def saved_invite_fingerprint(stored, address, ca):
    cert = Path(ca) if ca else None
    pinned = PIN_FILE.fullmatch(cert.name) if cert else None
    if pinned is None:
        return ""
    digest = pinned.group(1)
    for row in (stored, *stored.get("servers", [])):
        if not isinstance(row, dict) or row.get("publicTls") != address or row.get("inviteFingerprint") != digest:
            continue
        saved_ca = row.get("caFile")
        if not isinstance(saved_ca, str) or not saved_ca:
            continue
        if saved_ca == ca:
            return digest
        try:
            if cert.samefile(saved_ca):
                return digest
        except (OSError, ValueError):
            pass
    return ""


def remember(root, address, ca, line=None, *, invite_pin="", verified_leaf=""):
    from prepare_client import save
    previous = settings(root)
    saved = previous.copy()
    entry = {"publicTls":address, "caFile":ca}
    former = [row for row in saved.get("servers", []) if isinstance(row, dict) and row.get("publicTls") != address]
    invite_pin = invite_pin or saved_invite_fingerprint(previous, address, ca)
    if invite_pin and invite_pin == verified_leaf:
        entry["inviteFingerprint"] = invite_pin
    else:
        saved.pop("inviteFingerprint", None)
    if line is None:
        saved.pop("lineProof", None)
    else:
        entry["lineProof"] = line
    saved.update(entry, servers=[entry, *former[:23]])
    if saved != previous:
        save(root/"player-settings.json", saved)
    return entry.get("inviteFingerprint", "")


def observed_leaf(channels):
    # This socket reads the public certificate only. No realm route, account data or HTTP is sent.
    inspect = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    inspect.minimum_version = ssl.TLSVersion.TLSv1_2
    inspect.check_hostname = False
    inspect.verify_mode = ssl.CERT_NONE
    with socket.create_connection((channels.host, channels.port), timeout=SEED_PROBE_SECONDS) as tcp:
        with inspect.wrap_socket(tcp, server_hostname=channels.host) as tls:
            return tls.getpeercert(binary_form=True)


def temporary_leaf(der, folder):
    name = folder/("of-leaf-"+fingerprint(der)+".pem")
    name.write_text(ssl.DER_cert_to_PEM_cert(der), encoding="ascii")
    return str(name)


PUBLIC_ROOT = Path(__file__).with_name("certificates")/"sectigo-public-server-r46.crt"
PUBLIC_ROOT_SHA256 = "7bb647a62aeeac88bf257aa522d01ffea395e0ab45c73f93f65654ec38f25a06"

def public_root_path():
    # The SHA-256 is published in Microsoft's CCADB inclusion report.
    data = PUBLIC_ROOT.read_text(encoding="ascii")
    if fingerprint(ssl.PEM_cert_to_DER_cert(data)) != PUBLIC_ROOT_SHA256:
        raise ValueError("登陆器公有根证书摘要不匹配，请重新下载发行包。")
    return PUBLIC_ROOT.resolve()

def configured_public_root(ca):
    if not ca:
        return False
    # Recognize our own saved path when a portable directory has been moved.
    path = Path(ca)
    return (path.name == PUBLIC_ROOT.name and path.parent.name == "certificates"
            and path.parent.parent.name == "client_tools")


def cached_public_root(ca):
    if not configured_public_root(ca):
        return False
    limit = 64 * 1024
    try:
        with Path(ca).open("rb") as certificate:
            pem = certificate.read(limit + 1)
        return len(pem) <= limit and fingerprint(ssl.PEM_cert_to_DER_cert(pem.decode("ascii"))) == PUBLIC_ROOT_SHA256
    except (OSError, ValueError):
        return False

def read_catalog_page(channels, path, limit):
    with channels.verified_socket() as stream:
        with closing(http.client.HTTPConnection(channels.host, channels.port)) as client:
            client.sock = stream
            client.request("GET", path, headers={"Accept": "application/json", "Connection": "close"})
            with client.getresponse() as response:
                if response.status != 200:
                    raise ValueError("Catalog endpoint unavailable")
                raw = response.read(limit + 1)
                if len(raw) > limit:
                    raise ValueError("Catalog response exceeds limit")
                return raw


def inspect_catalog(address, ca):
    import of_contracts as contracts
    channels = PlayerTlsChannels(address, ca)
    try:
        for _ in range(2):  # A hot publication can land between the two reads.
            meta = json.loads(read_catalog_page(channels, contracts.REALM_PATH, 16384).decode("utf-8"),
                              object_pairs_hook=contracts.unique_keys)
            if not isinstance(meta, dict) or meta.get("contract_id") != "ofsf.extensions.v1":
                return None
            if (meta.get("contract_version") != contracts.VERSION or meta.get("baseline") != "ofsf.native"
                    or meta.get("client_profile") != "ofsf.pc.native.v1"
                    or not isinstance(meta.get("capabilities"), list)
                    or "content.catalog.v1" not in meta["capabilities"]
                    or not isinstance(meta.get("content_manifest"), str)
                    or not re.fullmatch(r"[0-9a-f]{64}", meta["content_manifest"])):
                return None
            raw = read_catalog_page(channels, contracts.CONTENT_PATH, contracts.MAX_BYTES)
            if fingerprint(raw) == meta["content_manifest"]:
                catalog = json.loads(raw.decode("utf-8"), object_pairs_hook=contracts.unique_keys)
                contracts.validate(catalog)
                return len(catalog["items"])
    except (ValueError, OSError, http.client.HTTPException, RecursionError):
        pass
    return None


def selected_ca(root, address, override):
    stored = settings(root)
    matches = [row for row in [stored, *stored.get("servers", [])] if isinstance(row,dict) and row.get("publicTls") == address]
    ca = override or (str(matches[0].get("caFile") or "") if matches else "")
    return str(public_root_path()) if configured_public_root(ca) and not Path(ca).exists() else ca


SEED_PROBE_SECONDS = 30
LINE_PROBE_SECONDS = 3
MAX_PUBLIC_PORTS = 8


def _start_probe(work, *args, **kwargs):
    result = Future()

    def run():
        try:
            result.set_result(work(*args, **kwargs))
        except Exception as error:
            result.set_exception(error)

    # Probe is a short-lived CLI. A stalled TLS or DNS operation must not delay its exit.
    Thread(target=run, daemon=True).start()
    return result


def _probe_region(address, ca, expected_leaf="", *, timeout=SEED_PROBE_SECONDS):
    start = time.perf_counter()
    channels = PlayerTlsChannels(address, ca)
    # Raw older server checkouts use the original transport signature.
    options = {"timeout": timeout} if "timeout" in signature(channels.open).parameters else {}
    with channels.open(18881, **options) as stream:
        stream.settimeout(timeout)
        der = stream.getpeercert(binary_form=True)
        if expected_leaf and fingerprint(der) != expected_leaf:
            raise ssl.SSLCertVerificationError("线路证书与已核对的入口不一致")
        with closing(http.client.HTTPConnection("127.0.0.1", 18881)) as client:
            client.sock = stream
            client.request("GET", "/local/v1/region", headers={"Connection": "close"})
            response = client.getresponse()
            raw = response.read(32769)
            if len(raw) > 32768:
                raise http.client.HTTPException("区服探测响应过大")
            try:
                region = json.loads(raw)
            except (ValueError, RecursionError) as error:
                raise http.client.HTTPException("区服探测响应无效") from error
            if not isinstance(region, dict):
                raise http.client.HTTPException("区服探测响应无效")
            return response.status, region, max(1, round((time.perf_counter() - start) * 1000)), der


def region_with_pin(address, invite_pin=""):
    der = observed_leaf(PlayerTlsChannels(address, ""))
    leaf = fingerprint(der)
    if invite_pin and invite_pin != leaf:
        raise ssl.SSLCertVerificationError("此联机地址与区服当前身份不一致。")
    with tempfile.TemporaryDirectory(prefix="ofsf-cert-") as tmp:
        return _probe_region(address, temporary_leaf(der, Path(tmp)), leaf)


def has_invite_pin(ca, invite_pin):
    return bool(ca and Path(ca).name == f"of-leaf-{invite_pin}.pem" and Path(ca).is_file())


def _verified_region(address, ca, expected_leaf):
    leaf = (expected_leaf,) if expected_leaf else ()
    try:
        return ca, _probe_region(address, ca, *leaf)
    except ssl.SSLCertVerificationError as error:
        if expected_leaf and getattr(error, "verify_code", None) is None:
            raise
        if cached_public_root(ca):
            return "", _probe_region(address, "", *leaf)
        if ca or expected_leaf or getattr(error, "verify_code", None) not in UNKNOWN_CA:
            raise
    anchor = str(public_root_path())
    return anchor, _probe_region(address, anchor)


def _seed_region(address, ca, invite_pin, expected_leaf="", *, allow_lan=False):
    if invite_pin:
        if has_invite_pin(ca, invite_pin):
            return ca, False, _probe_region(address, ca, invite_pin)
        return "", True, region_with_pin(address, invite_pin)
    try:
        anchor, result = _verified_region(address, ca, expected_leaf)
    except ssl.SSLCertVerificationError as error:
        if (not allow_lan or ca or expected_leaf or not is_lan_ip(address)
                or getattr(error, "verify_code", None) not in UNKNOWN_CA):
            raise
        return "", True, region_with_pin(address)
    return anchor, False, result


def _verified_seed(address, ca, invite_pin, expected_leaf="", *, allow_lan=False):
    def read():
        try:
            return _seed_region(address, ca, invite_pin, expected_leaf, allow_lan=allow_lan)
        except socket.gaierror:
            time.sleep(0.35)
            return _seed_region(address, ca, invite_pin, expected_leaf, allow_lan=allow_lan)

    return _start_probe(read).result(timeout=SEED_PROBE_SECONDS)


def _connection_failure(error):
    if isinstance(error, socket.gaierror):
        code, message = "dns_failed", "无法解析区服域名，请核对服主提供的地址。"
    elif isinstance(error, TimeoutError):
        code, message = "connection_timeout", f"等待区服响应超过 {SEED_PROBE_SECONDS} 秒，请稍后重试。"
    elif isinstance(error, ConnectionRefusedError):
        code, message = "connection_refused", "区服拒绝连接，请核对服务是否在线及端口是否正确。"
    elif isinstance(error, (ConnectionError, ssl.SSLEOFError, ssl.SSLZeroReturnError)):
        code, message = "connection_reset", "连接被区服或中转线路提前关闭。"
    elif isinstance(error, (http.client.HTTPException, ssl.SSLError)):
        code, message = "incompatible_endpoint", "此地址或端口未提供兼容的 OF_SF 玩家服务。"
    else:
        code, message = "connection_failed", "连接失败。请核对区服地址、端口及服务是否在线。"
    return {"ok": False, "code": code, "message": message}


def _port_group(ports):
    if not isinstance(ports, list) or not 1 <= len(ports) <= MAX_PUBLIC_PORTS:
        return frozenset()
    if any(type(port) is not int or not 1 <= port <= 65535 for port in ports) or len(set(ports)) != len(ports):
        return frozenset()
    return frozenset(ports)


def _line_group(region):
    ports = _port_group(region.get("public_ports", []))
    endpoints = region.get("public_endpoints", [])
    realm_id = region.get("realm_id", "")
    if ("public_ports" in region and not ports) or not isinstance(endpoints, list):
        return None
    if (ports and endpoints) or not 1 <= len(ports) + len(endpoints) <= MAX_PUBLIC_PORTS or not isinstance(realm_id, str):
        return None
    if (realm_id or endpoints) and not re.fullmatch(r"[a-f0-9]{32}", realm_id):
        return None
    origins = []
    for value in endpoints:
        if not isinstance(value, str) or len(value) > 512 or not value.startswith("https://"):
            return None
        try:
            origins.append(player_address(value))
        except ValueError:
            return None
    if len(set(origins)) != len(origins):
        return None
    return {"realmId": realm_id, "ports": sorted(ports), "endpoints": sorted(origins)}


def _discover_lines(address, ca, group, latency, leaf):
    from private_account_api import PRIVATE_REALM

    hostname = urlsplit(address).hostname
    authority = f"[{hostname}]" if ":" in hostname else hostname
    alternatives = set(group["endpoints"])
    alternatives.update(player_address(f"https://{authority}:{port}") for port in group["ports"])
    alternatives.discard(address)
    if is_lan_ip(address) and PIN_FILE.fullmatch(Path(ca).name):
        # First-use trust from a LAN address cannot authorize a public alternative.
        alternatives = {target for target in alternatives if is_lan_ip(target)}
    lines = {address: {"publicTls": address, "port": urlsplit(address).port or 443, "latencyMs": latency, "status": "online"}}
    probes = {}
    for target in alternatives:
        lines[target] = {"publicTls": target, "port": urlsplit(target).port or 443, "latencyMs": None, "status": "unavailable"}
        probes[_start_probe(_probe_region, target, ca, leaf, timeout=LINE_PROBE_SECONDS)] = target
    complete, _ = wait(probes, timeout=LINE_PROBE_SECONDS)
    for result in complete:
        try:
            status, alternate, elapsed, _ = result.result()
        except (ValueError, OSError, TypeError, http.client.HTTPException, RecursionError):
            continue
        if status == 200 and alternate.get("realm") == PRIVATE_REALM and _line_group(alternate) == group:
            lines[probes[result]].update(latencyMs=elapsed, status="online")
    return sorted(lines.values(), key=lambda row: (row["port"], row["publicTls"]))


def probe(root, form):
    from private_account_api import PRIVATE_REALM

    address, invite_pin = parse_address(form["address"])
    ca = selected_ca(root, address, form.get("caFile"))

    try:
        anchor, _, (status, region, elapsed, der) = _verified_seed(address, ca, invite_pin)
    except ssl.SSLCertVerificationError as error:
        if invite_pin:
            return {"ok": False, "code": "invite_mismatch"}
        if ca:
            return {"ok": False, "code": "trust_changed"}
        if is_lan_ip(address) and getattr(error, "verify_code", None) in UNKNOWN_CA:
            return {"ok": False, "code": "lan_unseen"}
        return {"ok": False, "code": "invite_required"}
    except (OSError, http.client.HTTPException) as error:
        return _connection_failure(error)
    if status != 200 or region.get("realm") != PRIVATE_REALM:
        return {"ok": False, "code": "wrong_realm"}
    features = region.get("account_features") or []
    temporary_invite = bool(invite_pin and not anchor)
    result = {"ok": True, "latencyMs": elapsed, "publicTls": address, "caFile": anchor,
              "nicknameCheck": not temporary_invite and "nickname_check_v1" in features}
    group = _line_group(region)
    leaf = fingerprint(der)
    lines = _discover_lines(address, anchor, group, elapsed, leaf) if group and not temporary_invite else []
    if lines and (len(lines) > 1 or group["realmId"]):
        result["lines"] = lines
        result["publicPorts"] = group["ports"]
        result["lineProof"] = {**group, "leaf": leaf}
    return result


def save_verified_leaf(der):
    folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "OF_SF" / "Certificates"
    folder.mkdir(parents=True, exist_ok=True)
    chosen = folder / ("of-leaf-" + fingerprint(der) + ".pem")
    with tempfile.NamedTemporaryFile("w", encoding="ascii", dir=folder, delete=False) as out:
        pending = Path(out.name)
        out.write(ssl.DER_cert_to_PEM_cert(der))
    try:
        os.replace(pending, chosen)
    finally:
        pending.unlink(missing_ok=True)
    return str(chosen)


def connect(root, form):
    from private_account_api import PRIVATE_REALM

    address, invite_pin = parse_address(form["address"])
    expected = form.get("expectedLine")
    expected_leaf = expected.get("leaf") if isinstance(expected, dict) else ""
    line_changed = {"ok": False, "code": "line_group_changed", "message": "所选线路的连接信息已变化，请使用服主提供的最新联机地址。"}
    if expected is not None and (not isinstance(expected_leaf, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_leaf)
                                 or (invite_pin and invite_pin != expected_leaf)):
        return line_changed
    ca = selected_ca(root, address, form.get("caFile"))
    lan_ip = is_lan_ip(address)
    try:
        ca, learned, (status, region, _, der) = _verified_seed(address, ca, invite_pin, expected_leaf, allow_lan=True)
    except ssl.SSLCertVerificationError as error:
        if invite_pin:
            return {"ok": False, "code": "invite_mismatch", "message": "联机地址已失效或与此区服不符，请向服主索取最新邀请。"}
        if expected is not None:
            return line_changed
        if ca:
            return {"ok": False, "code": "trust_changed", "message": "此区服的连接信息已变化，请粘贴服主发来的最新联机地址。"}
        if not lan_ip and getattr(error, "verify_code", None) in UNKNOWN_CA:
            return {"ok": False, "code": "invite_required", "message": "请粘贴服主发来的完整联机地址。"}
        raise
    except (OSError, http.client.HTTPException) as error:
        return _connection_failure(error)
    if status != 200 or region.get("realm") != PRIVATE_REALM:
        return {"ok":False,"code":"wrong_realm","message":"此端口未提供兼容的 OF_SF 玩家区服。"}
    group = _line_group(region)
    selected_line = None
    if expected is not None:
        if not group:
            return line_changed
        selected_line = {**group, "leaf": expected_leaf}
        if group["realmId"]:
            if group["realmId"] != expected.get("realmId"):
                return line_changed
        elif selected_line != expected:
            return line_changed
    # Bind the actual account and gameplay TLS streams to the verified line certificate as well.
    if learned:
        ca = save_verified_leaf(der)
    connection_ca = save_verified_leaf(der) if expected is not None else ca
    saved_invite = remember(root, address, ca, selected_line, invite_pin=invite_pin, verified_leaf=fingerprint(der))
    features=region.get("account_features") or []
    detail = {}
    if saved_invite:
        detail["inviteFingerprint"] = saved_invite
    if invite_pin and learned:
        detail["trustReplaced"] = True
    if lan_ip and PIN_FILE.fullmatch(Path(connection_ca).name):
        detail["lanCertificate"] = True
    if selected_line is not None:
        detail["lineProof"] = selected_line
    if form.get("inspectCatalog") is True:
        count = inspect_catalog(address, connection_ca)
        if count is not None:
            detail["catalogItems"] = count
    return {"ok":True, **detail, "publicTls":address, "caFile":ca, "connectionCaFile":connection_ca, "bundledPublicCa":configured_public_root(ca), "lookup":"captcha_lookup_v1" in features, "passwordChange":"password_change_v1" in features, "nicknameCheck":"nickname_check_v1" in features}


def main():
    form = json.loads(sys.stdin.buffer.read(16385))
    if not isinstance(form,dict) or not isinstance(form.get("address"),str) or len(form["address"])>2048:
        raise ValueError("请输入有效的区服地址。")
    return probe(ROOT, form) if form.get("probe") is True else connect(ROOT, form)


if __name__ == "__main__":
    try:
        result = main()
    except ssl.SSLCertVerificationError:
        result = {"ok": False, "message": "区服连接信息校验失败，请向服主获取最新联机地址。"}
    except (ValueError, OSError, KeyError, TypeError, http.client.HTTPException, RecursionError):
        result = {"ok":False,"message":"连接失败。请核对 IP 或域名、端口及服务是否在线。"}
    print(json.dumps(result, ensure_ascii=True))
