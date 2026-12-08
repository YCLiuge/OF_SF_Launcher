"""Read bounded local save formats and send normalized progress to the launcher."""
import json
import mmap
import re
import struct
import sys
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

SNAPSHOT_BYTES = 64 * 1024 * 1024
ARCHIVE_BYTES = 128 * 1024 * 1024
PACKET_BYTES = 8 * 1024 * 1024
ARCHIVE_ENTRIES = 100_000
PROGRESS_LIMITS = {"gear": 24_000, "stacks": 32_000, "quests": 6000, "achievements": 32_000}
CAPTURE_ENTRY = re.compile(r"(raw|json)/([0-9]{1,12})_s([0-9]{1,8})_s2c_[0-9]+_([A-Za-z]\w*)\.(bin|json)")
PROGRESS_PACKETS = frozenset((
    "PlayerMainDataRsp", "PlayerLoginRsp", "PackNotice", "GetAllCharacterEquipRsp",
    "GetWeaponRsp", "GetArmorRsp", "GetPosterRsp", "GetPetRsp", "PetWarehouseLimitNotice",
    "AbilityBadgeListRsp", "SceneDataNotice", "AreaAchieveListRsp", "GetCharacterAchievementListRsp",
    "GetAchieveOneGroupRsp", "GetAchieveGroupListRsp", "AchieveFinishNotice", "SceneProcessListRsp",
    "GetCollectItemIdsRsp", "WorldLevelAchieveListRsp",
))


class InputError(ValueError):
    pass


def read_limited(stream, limit):
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise InputError("备份的解压数据超过安全上限。")
    return data


def number64(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        return int(value)
    return value


def capture_snapshot(archive, members, kit):
    # The capture archive also contains credentials and social traffic. Select
    # only the server-to-client progress messages consumed by the projector.
    records = {}
    for member in members:
        match = CAPTURE_ENTRY.fullmatch(member.filename)
        if not match or match[4] not in PROGRESS_PACKETS:
            continue
        folder, seq, channel, name, extension = match.groups()
        if (folder, extension) not in (("raw", "bin"), ("json", "json")):
            continue
        variants = records.setdefault((int(seq), int(channel), name), {})
        if extension in variants:
            raise InputError("备份中有重复的采集记录。")
        variants[extension] = member
    if not any(key[2] == "PlayerMainDataRsp" for key in records):
        raise InputError("备份中缺少 snapshot.json 或个人主存档报文。")

    for folder in ("app/upstream", "vendor/common", "vendor/win64"):
        sys.path.insert(0, str(kit / folder))
    from google.protobuf.json_format import MessageToDict, Parse, ParseError
    from google.protobuf.message import DecodeError
    from proto import net_pb2

    remaining = SNAPSHOT_BYTES

    def read_packet(key):
        nonlocal remaining
        variants = records[key]
        entry = variants.get("bin") or variants["json"]
        if entry.flag_bits & 1 or entry.file_size > min(PACKET_BYTES, remaining):
            raise InputError("采集报文已加密或超过大小上限。")
        with archive.open(entry) as stream:
            body = read_limited(stream, min(PACKET_BYTES, remaining))
        remaining -= len(body)
        message = getattr(net_pb2, key[2])()
        try:
            if entry is variants.get("bin"):
                message.ParseFromString(body)
            else:
                Parse(body, message, ignore_unknown_fields=True)
        except (DecodeError, ParseError) as error:
            raise InputError("备份中的存档报文无法解码。") from error
        if message.status != 1:
            return None
        if key[2] == "PlayerLoginRsp":
            return {"status": 1, "server_time_ms": message.server_time_ms}
        value = MessageToDict(message, preserving_proto_field_name=True, use_integers_for_enums=True)
        if key[2] == "PackNotice":
            for item in value.get("items", ()):
                base = item.get("main_item", {}).get("base_item")
                if base and "num" in base:
                    base["num"] = number64(base["num"])
        return value

    mains = {key: data for key in sorted(records) if key[2] == "PlayerMainDataRsp"
             if (data := read_packet(key)) is not None}
    owners = {data.get("player_id") for data in mains.values()}
    if len(owners) != 1 or not next(iter(owners), None):
        raise InputError("采集记录须包含同一角色的个人主存档。")
    latest = max(mains)
    login = [key[0] for key in records if key[2] == "PlayerLoginRsp" and key[1] == latest[1]]
    start = max((seq for seq in login if seq <= latest[0]), default=0)
    end = min((seq for seq in login if seq > latest[0]), default=None)
    decoded = {}
    for key in sorted(records):
        seq, _, name = key
        if seq < start or (end is not None and seq >= end):
            continue
        if name == "PlayerMainDataRsp":
            if key != latest:
                continue
            value = mains[latest]
        else:
            if name == "PlayerLoginRsp" and (seq != start or key[1] != latest[1]):
                continue
            value = read_packet(key)
        if value is not None:
            decoded.setdefault(name, {"name": name, "frames": []})["frames"].append(
                {"ok": True, "decoded": value})
    return {"format": "overfield-snapshot/1", "decoded": decoded}


def load_snapshot(path, kit):
    if path.is_dir():
        snapshot = path / "snapshot.json"
        if not snapshot.is_file():
            matches = list(path.glob("*/snapshot.json"))
            if len(matches) != 1:
                raise InputError("请选择仅含一份 snapshot.json 的备份目录。")
            snapshot = matches[0]
        path = snapshot
    if path.name.casefold() == "private-server-import.json":
        path = path.with_name("snapshot.json")
    if path.suffix.casefold() == ".zip":
        if path.stat().st_size > ARCHIVE_BYTES:
            raise InputError("备份 ZIP 超过 128 MiB。")
        with ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > ARCHIVE_ENTRIES:
                raise InputError("备份 ZIP 条目超过支持上限。")
            choices = [entry for entry in members if not entry.is_dir()
                       and PurePosixPath(entry.filename.replace("\\", "/")).name.casefold() == "snapshot.json"]
            if not choices:
                return capture_snapshot(archive, members, kit)
            if len(choices) != 1 or choices[0].flag_bits & 1 or choices[0].file_size > SNAPSHOT_BYTES:
                raise InputError("备份 ZIP 须包含一份未加密、大小不超过 64 MiB 的 snapshot.json。")
            with archive.open(choices[0]) as stream:
                return json.loads(read_limited(stream, SNAPSHOT_BYTES))
    if path.name.casefold() != "snapshot.json":
        raise InputError("请选择备份 ZIP、snapshot.json 或备份目录。")
    if path.stat().st_size > SNAPSHOT_BYTES:
        raise InputError("snapshot.json 超过 64 MiB。")
    with path.open("rb") as stream:
        return json.loads(read_limited(stream, SNAPSHOT_BYTES))


def project(kit, source):
    sys.path.insert(0, str(kit / "app"))
    try:
        import save_import_data
    except ImportError:
        return {"error": "所选客户端工具缺少个人存档读取组件。请选择完整的兼容工具包。"}
    try:
        # Older compatibility packs provide the same projection schema with
        # smaller limits. This process handles exactly one import.
        save_import_data.ARRAY_LIMITS.update(PROGRESS_LIMITS)
        data = save_import_data.project(load_snapshot(source, kit))
        identity = data.get("identity", {})
        if "uid" in identity:
            identity["public_label"] = identity.pop("uid")
        return {"data": data}
    except (InputError, save_import_data.BackupFormatError) as error:
        return {"error": str(error)}
    except ImportError:
        return {"error": "读取组件不完整，请重新选择客户端兼容工具包。"}
    except (ValueError, OSError, RuntimeError, TypeError, KeyError, AttributeError, BadZipFile):
        return {"error": "无法读取个人备份，请选择有效的 ZIP、snapshot.json 或备份目录。"}


if __name__ == "__main__":
    kit, source, mapping, capacity = sys.argv[1:]
    capacity = int(capacity)
    body = project(Path(kit), Path(source))
    raw = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > capacity - 4:
        raw = json.dumps({"error": "可迁移进度超过区服的 8 MiB 上限。"}).encode("ascii")
    with mmap.mmap(-1, capacity, tagname=mapping) as output:
        output.write(struct.pack("<I", len(raw)))
        output.write(raw)
