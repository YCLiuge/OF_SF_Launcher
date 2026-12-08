"""A branch client fixture. Consume the launcher's one-time ticket on the real Rust game port."""

import argparse
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import ssl
import sys
from urllib.parse import urlsplit


@contextmanager
def game_socket(ca, bridge_port):
    if bridge_port:
        with socket.create_connection(("127.0.0.1", bridge_port), timeout=12) as stream:
            yield stream
        return
    realm = urlsplit(os.environ["OF_SF_REALM"])
    if realm.scheme == "http":
        assert realm.hostname == os.environ["OF_SF_GAME_HOST"]
        assert "OF_SF_CERT_SHA256" not in os.environ
        with socket.create_connection((realm.hostname, int(os.environ["OF_SF_GAME_PORT"])), timeout=12) as stream:
            yield stream
        return
    assert realm.scheme == "https"
    context = ssl.create_default_context(cafile=str(ca))
    with socket.create_connection((realm.hostname, realm.port), timeout=12) as tcp:
        with context.wrap_socket(tcp, server_hostname=realm.hostname) as tls:
            fingerprint = hashlib.sha256(tls.getpeercert(True)).hexdigest()
            assert fingerprint == os.environ["OF_SF_CERT_SHA256"]
            assert os.environ["OF_SF_RESUME"].startswith("ofr_")
            tls.sendall(b"OF-SF/1 GAME\n")
            yield tls


def enter(legacy, ca, bridge_port):
    spec = importlib.util.spec_from_file_location("ofsf_game_fixture", legacy / "of.py")
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    sys.path.insert(0, str(legacy / "tests"))
    from test_game_realm import MsgId, encode, join, next_msg, pb

    assert all(name not in os.environ for name in (
        "OFSF_DATABASE_URL", "OFSF_OPERATOR_DATABASE_URL", "OFSF_ADMIN_INITIAL_PASSWORD", "OF_ADMIN_TOKEN",
    ))
    with game_socket(ca, bridge_port) as stream:
        slot = os.environ["OF_SF_SLOT"]
        verify = pb.VerifyLoginTokenReq(sdk_uid=slot, login_token=os.environ["OF_SF_TICKET"])
        stream.sendall(encode(MsgId.VerifyLoginTokenReq, verify.SerializeToString(), 1))
        authenticated = next_msg(stream, MsgId.VerifyLoginTokenRsp, pb.VerifyLoginTokenRsp)
        assert authenticated.status == pb.StatusCode_OK and authenticated.sdk_uid == slot
        login = pb.PlayerLoginReq(client_version="community-branch", resource_version="custom-assets")
        stream.sendall(encode(MsgId.PlayerLoginReq, login.SerializeToString(), 2))
        assert next_msg(stream, MsgId.PlayerLoginRsp, pb.PlayerLoginRsp).status == pb.StatusCode_OK
        character, scene = join(stream)
        return {"entered": True, "scene": scene.data.scene_id, "nickname": character.player_name}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("legacy", type=Path)
    parser.add_argument("ca", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--bridge-port", type=int)
    args = parser.parse_args()
    try:
        receipt = enter(args.legacy, args.ca, args.bridge_port)
    except Exception as exc:
        receipt = {"entered": False, "error": type(exc).__name__ + ": " + str(exc)}
    args.destination.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
    sys.exit(0 if receipt["entered"] else 1)
