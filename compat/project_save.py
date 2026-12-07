"""Project a user-selected personal backup locally using the player's compatibility tools."""
import json
import mmap
import struct
import sys
from pathlib import Path
from zipfile import BadZipFile

kit, source, mapping, capacity = sys.argv[1:]
sys.path.insert(0, str(Path(kit) / "app"))
with mmap.mmap(-1, int(capacity), tagname=mapping) as output:
    try:
        from save_import_data import BackupFormatError, project_file
    except ImportError:
        body = {"error": "所选客户端工具缺少个人存档读取组件。请选择完整的兼容工具包。"}
    else:
        try:
            data = project_file(Path(source))
            identity = data.get("identity", {})
            if "uid" in identity:
                identity["public_label"] = identity.pop("uid")
            body = {"data": data}
        except BackupFormatError as error:
            body = {"error": str(error)}
        except ImportError:
            body = {"error": "读取组件不完整，请重新选择客户端兼容工具包。"}
        except (ValueError, OSError, RuntimeError, TypeError, KeyError, AttributeError, BadZipFile):
            body = {"error": "无法读取个人备份，请选择有效的 ZIP、snapshot.json 或结果目录。"}
    raw = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > len(output) - 4:
        raw = json.dumps({"error": "可迁移的进度超过区服的 2 MiB 上限。"}).encode("ascii")
    output.write(struct.pack("<I", len(raw)))
    output.write(raw)
