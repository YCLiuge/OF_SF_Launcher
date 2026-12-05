"""Verify a selected realm and keep its trust material in this player's profile."""
from concurrent.futures import Future, wait
from contextlib import closing
import hashlib
import http.client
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


def remember(root, address, ca, line=None):
    from prepare_client import save
    previous = settings(root)
    saved = previous.copy()
    entry = {"publicTls":address, "caFile":ca}
    former = [row for row in saved.get("servers", []) if isinstance(row, dict) and row.get("publicTls") != address]
    if line is None:
        saved.pop("lineProof", None)
    else:
        entry["lineProof"] = line
    saved.update(entry, servers=[entry, *former[:23]])
    if saved != previous:
        save(root/"player-settings.json", saved)


def observed_leaf(channels):
    # This socket reads the public certificate only. No realm route, account data or HTTP is sent.
    inspect = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    inspect.minimum_version = ssl.TLSVersion.TLSv1_2
    inspect.check_hostname = False
    inspect.verify_mode = ssl.CERT_NONE
    with socket.create_connection((channels.host, channels.port), timeout=12) as tcp:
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


SEED_PROBE_SECONDS = 7
LINE_PROBE_SECONDS = 3
MAX_PUBLIC_PORTS = 8


def _start_probe(work, *args):
    result = Future()

    def run():
        try:
            result.set_result(work(*args))
        except Exception as error:
            result.set_exception(error)

    # Probe is a short-lived CLI. A stalled TLS or DNS operation must not delay its exit.
    Thread(target=run, daemon=True).start()
    return result


def _probe_region(address, ca, expected_leaf=""):
    start = time.perf_counter()
    with PlayerTlsChannels(address, ca).open(18881) as stream:
        der = stream.getpeercert(binary_form=True)
        if expected_leaf and fingerprint(der) != expected_leaf:
            raise ssl.SSLCertVerificationError("线路证书与已核对的入口不一致")
        with closing(http.client.HTTPConnection("127.0.0.1", 18881)) as client:
            client.sock = stream
            client.request("GET", "/local/v1/region", headers={"Connection": "close"})
            response = client.getresponse()
            raw = response.read(32769)
            if len(raw) > 32768:
                raise ValueError("区服探测响应过大")
            region = json.loads(raw)
            if not isinstance(region, dict):
                raise ValueError("区服探测响应无效")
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
        probes[_start_probe(_probe_region, target, ca, leaf)] = target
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

    def read_seed():
        if invite_pin:
            if has_invite_pin(ca, invite_pin):
                return ca, _probe_region(address, ca, invite_pin)
            return "", region_with_pin(address, invite_pin)
        try:
            return ca, _probe_region(address, ca)
        except ssl.SSLCertVerificationError as error:
            if ca or getattr(error, "verify_code", None) not in UNKNOWN_CA:
                raise
        anchor = str(public_root_path())
        return anchor, _probe_region(address, anchor)

    try:
        anchor, (status, region, elapsed, der) = _start_probe(read_seed).result(timeout=SEED_PROBE_SECONDS)
    except ssl.SSLCertVerificationError as error:
        if invite_pin:
            return {"ok": False, "code": "invite_mismatch"}
        if ca:
            return {"ok": False, "code": "trust_changed"}
        if is_lan_ip(address) and getattr(error, "verify_code", None) in UNKNOWN_CA:
            return {"ok": False, "code": "lan_unseen"}
        return {"ok": False, "code": "invite_required"}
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
    learned = False
    if invite_pin:
        learned = not has_invite_pin(ca, invite_pin)
        try:
            region_response = region_with_pin(address, invite_pin) if learned else _probe_region(address, ca, invite_pin)
        except ssl.SSLCertVerificationError:
            return {"ok": False, "code": "invite_mismatch", "message": "联机地址已失效或与此区服不符，请向服主索取最新邀请。"}
    else:
        try:
            region_response = _probe_region(address, ca, expected_leaf)
        except ssl.SSLCertVerificationError as error:
            if expected is not None:
                return line_changed
            if ca:
                return {"ok": False, "code": "trust_changed", "message": "此区服的连接信息已变化，请粘贴服主发来的最新联机地址。"}
            if getattr(error, "verify_code", None) not in UNKNOWN_CA:
                raise
            ca = str(public_root_path())
            try:
                region_response = _probe_region(address, ca)
            except ssl.SSLCertVerificationError as public_error:
                if getattr(public_error, "verify_code", None) not in UNKNOWN_CA:
                    raise
                if not lan_ip:
                    return {"ok": False, "code": "invite_required", "message": "请粘贴服主发来的完整联机地址。"}
                region_response = region_with_pin(address)
                learned = True
    status, region, _, der = region_response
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
    remember(root,address,ca,selected_line)
    features=region.get("account_features") or []
    detail = {}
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
