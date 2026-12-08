"""Run the launcher's personal backup workflow against two accounts on the disposable Rust realm."""
import json
from pathlib import Path
import subprocess
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZipFile


def verify_save_roundtrip(exe, temporary, invite, internal_http_port, gateway_kit):
    root = Path(temporary) / "personal-save-test"
    root.mkdir()
    endpoint = f"http://127.0.0.1:{internal_http_port}/local/v1/accounts/register"
    for username, nickname in (("save_fixture", "当前角色"), ("save_fixture_other", "对照角色")):
        body = {"username": username, "password": "synthetic save fixture password", "nickname": nickname}
        req = Request(endpoint, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urlopen(req, timeout=20) as response:
            assert response.status == 201

    progress = {"status": {"v": 1}, "player_id": 3040022, "player_label": 9078321,
                "player_name": "原存档角色", "level": 20, "exp": 44, "world_level": 1}
    snapshot = {"format": "overfield-snapshot/1", "account": {"session": "private-session-marker"},
                "decoded": {"main": {"name": "PlayerMainDataRsp", "frames": [{"ok": True, "decoded": progress}]}}}
    source = root / "snapshot.json"
    source.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    archive = root / "个人存档.zip"
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as out:
        out.write(source, "导出结果/snapshot.json")
    large = root / "大型个人存档.zip"
    posters = [{"poster_id": 10010, "instance_id": i, "star": 1} for i in range(1, 6001)]
    frames = [{"ok": True, "decoded": {"status": 1, "posters": posters}}]
    big_snapshot = {**snapshot, "decoded": {**snapshot["decoded"],
                                          "posters": {"name": "GetPosterRsp", "frames": frames}},
                    "unimported_export_metadata": " " * (17 * 1024 * 1024)}
    with ZipFile(large, "w", compression=ZIP_DEFLATED) as out:
        out.writestr("导出结果/snapshot.json", json.dumps(big_snapshot), compress_type=ZIP_DEFLATED)
    config, output = root / "input.json", root / "result.json"
    for path in [source, archive, root, large]:
        config.write_text(json.dumps({"realm": invite, "kit": str(gateway_kit), "source": str(path)}), encoding="utf-8")
        call = subprocess.run([str(exe), "--test-save", str(config), str(output)], timeout=90)
        received = json.loads(output.read_text(encoding="utf-8"))
        assert call.returncode == 0 and received["ok"], received
        assert received["applied"] == {"uid": 9078321, "nickname": "原存档角色"}, received
        assert received["restored"]["nickname"] == "当前角色" and received["restored"]["uid"] != 9078321, received
        if path == large:
            assert received["counts"]["装备"] == len(posters), received
    return True
