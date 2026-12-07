"""Standalone scene client for the loopback realm login demo."""

import argparse
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import socket
import ssl
import sys
from time import monotonic


class DemoError(Exception):
    """A message suitable for display, containing no credentials."""


def enter(args, emit):
    origin = os.environ.get("OF_SF_REALM", "")
    address = re.fullmatch(r"https://127\.0\.0\.1:([0-9]{1,5})", origin)
    slot = os.environ.pop("OF_SF_SLOT", "")
    ticket = os.environ.pop("OF_SF_TICKET", "")
    os.environ.pop("OF_SF_RESUME", None)
    pin = os.environ.get("OF_SF_CERT_SHA256", "").lower()
    if not address or not 0 < int(address[1]) < 65536:
        raise DemoError("演示游戏只连接本机的实验区服。")
    if not slot or not re.fullmatch(r"oft_[A-Za-z0-9_-]{43}", ticket) or not re.fullmatch(r"[0-9a-f]{64}", pin):
        raise DemoError("启动器交接信息不完整。请重新开始实验。")
    emit("handoff", "实验客户端已收到一次性游戏票。")

    kit = args.runtime.resolve(strict=True)
    sys.path[:0] = [str(kit / path) for path in ("app", "app/upstream", "vendor/win64", "vendor/common")]
    from local_game_wire import encode, receive
    from network.msg_id import MsgId
    from proto import net_pb2 as pb

    # Only trust the certificate of this run's local realm. Also verify the
    # launcher's independently supplied certificate pin before sending a ticket.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=str(args.ca))
    with socket.create_connection(("127.0.0.1", int(address[1])), timeout=12) as tcp:
        with context.wrap_socket(tcp, server_hostname="127.0.0.1") as stream:
            if not hmac.compare_digest(sha256(stream.getpeercert(binary_form=True)).hexdigest(), pin):
                raise DemoError("区服证书指纹与启动器邀请不符。")
            stream.sendall(b"OF-SF/1 GAME\n")

            def response(expected, kind, packet_id):
                deadline = monotonic() + 12
                while (remaining := deadline - monotonic()) > 0:
                    stream.settimeout(remaining)
                    header, body = receive(stream)
                    if header.msg_id == expected and header.packet_id == packet_id:
                        return kind.FromString(body)
                raise DemoError("等待区服响应超时。")

            def send(command, message, packet_id):
                stream.sendall(encode(command, message.SerializeToString(), packet_id))

            if args.invalid_ticket:
                # Change only this child process's local copy, keeping the ordinary protocol.
                ticket = ticket[:4] + ("A" if ticket[4] != "A" else "B") + ticket[5:]
            send(MsgId.VerifyLoginTokenReq, pb.VerifyLoginTokenReq(sdk_uid=slot, login_token=ticket), 1)
            auth = response(MsgId.VerifyLoginTokenRsp, pb.VerifyLoginTokenRsp, 1)
            if auth.status != pb.StatusCode_OK:
                if args.invalid_ticket:
                    emit("rejected", "区服已拒绝无效票据。", status=auth.status)
                    return
                raise DemoError("区服拒绝了游戏票，请重新登录。")
            if args.invalid_ticket or auth.sdk_uid != slot or not auth.user_id:
                raise DemoError("区服验票结果与本次实验不符。")
            emit("verified", "区服已验证游戏票。")

            send(MsgId.PlayerLoginReq, pb.PlayerLoginReq(client_version="realm-demo", resource_version="demo"), 2)
            login = response(MsgId.PlayerLoginRsp, pb.PlayerLoginRsp, 2)
            if login.status != pb.StatusCode_OK:
                raise DemoError("区服未批准角色登录。")
            send(MsgId.PlayerMainDataReq, pb.PlayerMainDataReq(), 3)
            character = response(MsgId.PlayerMainDataRsp, pb.PlayerMainDataRsp, 3)
            if (character.status != pb.StatusCode_OK or character.player_id != auth.user_id
                    or not character.player_name.strip()):
                raise DemoError("区服返回的角色资料与本次登录不符。")
            emit("character", "已收到角色资料。", nickname=character.player_name)
            scene = response(MsgId.SceneDataNotice, pb.SceneDataNotice, 0)
            if (scene.status != pb.StatusCode_OK or not scene.HasField("data")
                    or scene.data.scene_id <= 0 or scene.data.scene_id != character.scene_id):
                raise DemoError("区服返回的首场景与角色资料不符。")
            data = scene.data
            details = {"players": len(data.players)}
            weather = {pb.WeatherType_SUNNY: "晴", pb.WeatherType_RAINY: "雨"}.get(data.weather_type)
            if weather:
                details["weather"] = weather
            player = next((p for p in data.players if p.player_id == auth.user_id), None)
            if player is not None and player.team.char1.HasField("pos"):
                pos = player.team.char1.pos
                if pos.decimal_places <= 9:
                    scale = 10 ** pos.decimal_places
                    details.update(x=pos.x / scale, z=pos.z / scale)
            emit("scene", "已收到区服首场景。", nickname=character.player_name,
                 scene=data.scene_id, channel=data.channel_id, **details)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--ca", required=True, type=Path)
    parser.add_argument("--events", required=True, type=Path)
    parser.add_argument("--invalid-ticket", action="store_true")
    args = parser.parse_args()

    def emit(stage, message, **fields):
        line = json.dumps(dict(stage=stage, message=message, **fields), ensure_ascii=False)
        with args.events.open("a", encoding="utf-8", newline="\n") as events:
            events.write(line + "\n")

    try:
        enter(args, emit)
        return 0
    except DemoError as exc:
        message = str(exc)
    except ssl.SSLCertVerificationError:
        message = "实验区服的 TLS 证书验证失败。"
    except (OSError, EOFError):
        message = "实验客户端未能完成与本机区服的连接。"
    except Exception as exc:
        message = f"实验客户端无法读取协议或运行组件（{type(exc).__name__}）。"
    emit("error", message)
    return 1


if __name__ == "__main__":
    sys.exit(main())
