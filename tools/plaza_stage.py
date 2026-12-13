"""Compile per-edition stage variants without shipping copies of the config bundle."""
from datetime import datetime, timedelta
import hashlib
import json
import struct
import zlib


def _varint(data, pos, end):
    number = 0
    for shift in range(0, 70, 7):
        if pos >= end:
            break
        byte = data[pos]
        number |= (byte & 127) << shift
        pos += 1
        if byte < 128:
            return number, pos
    raise ValueError("Truncated Scene field")


def _fields(data, pos, end):
    while pos < end:
        tag, pos = _varint(data, pos, end)
        n, pos = _varint(data, pos, end)
        if tag & 7 == 0:
            yield tag >> 3, n, None
        elif tag & 7 == 2 and pos + n <= end:
            yield tag >> 3, pos, pos + n
            pos += n
        else:
            raise ValueError("Unexpected Scene wire field")


def stage_rows(node):
    # Scene.scene_theme.datas. Steam recipes predate the national slot table.
    marker = b"\x05\0\0\0Scene\0\0\0"
    if node.count(marker) != 1:
        raise ValueError("Missing or duplicate Scene TextAsset")
    pos = node.index(marker) + len(marker)
    length, = struct.unpack_from("<I", node, pos)
    if length > len(node) - pos - 4:
        raise ValueError("Invalid Scene size")
    rows = {}
    for group, left, right in _fields(node, pos + 4, pos + 4 + length):
        if group != 4:
            continue
        for _, a, b in _fields(node, left, right):
            fields = {tag: (i, j) for tag, i, j in _fields(node, a, b)}
            if 3 not in fields and 4 not in fields:
                continue
            ident = fields[1][0]
            if ident in rows or any(fields[i][1] - fields[i][0] != 19 for i in (3, 4)):
                raise ValueError("Unexpected Scene theme date slots")
            path = node[slice(*fields[2])].decode("utf-8")
            if not path.startswith("Assets/Scenes/HomeStage/"):
                raise ValueError("Unexpected Scene theme path")
            rows[ident] = (path, fields[3][0], fields[4][0])
    if not rows:
        raise ValueError("No dated stage rows")
    return rows


def compile_stages(recipe, config, node, manifest, catalog):
    """One header and raw chunk span, all slots off, plus two offsets per variant."""
    template = recipe["normal"]
    rows = stage_rows(node)
    slots = [pos for _, start, stop in rows.values() for pos in (start, stop)]
    chunks = [(i, chunk) for i, chunk in enumerate(template["chunks"])
              if chunk[0] < max(slots) + 19 and chunk[0] + chunk[1] > min(slots)]
    start, _, at, _ = chunks[0][1]
    last, size, packed, stored = chunks[-1][1]
    end, after = last + size, packed + stored
    if not (start <= min(slots) and max(slots) + 19 <= end <= len(node)
            and template["data"] <= at < after <= len(config)):
        raise ValueError("Scene is not inside its recipe blocks")
    header = bytearray(config[:template["data"]])
    for i, (_, count, _, _) in chunks:
        struct.pack_into(">IH", header, template["info"] + 20 + 10 * i + 4, count, 0)
    struct.pack_into(">Q", header, template["header"], len(config) - after + at + end - start)
    block = bytearray(node[start:end])
    for _, opened, closed in rows.values():
        block[opened-start:opened-start+19] = b"2000-01-01 00:00:00"
        block[closed-start:closed-start+19] = b"2000-01-01 00:00:01"

    meta = dict(base=hashlib.md5(config).hexdigest() + ".bundle", span=[len(header), at, after],
                record=recipe["record"], stamp=recipe["stamp"], stages={}, variants={})
    record, stamp = recipe["record"], recipe["stamp"]
    labels = {}
    for logical in catalog:
        # Reused prefabs share a single variant. Missing assets use the native default.
        path = logical["asset_path"]
        slot = next(((a-start, b-start) for asset, a, b in rows.values() if asset == path), None)
        if slot not in labels:
            edited = block.copy()
            if slot:
                a, b = slot
                edited[a:a+19] = b"2020-01-01 00:00:00"
                edited[b:b+19] = b"2099-12-31 23:59:59"
            crc = zlib.crc32(node[end:], zlib.crc32(edited, zlib.crc32(node[:start])))
            bundle = b"".join((header, config[len(header):at], edited, config[after:]))
            entry = (struct.pack("<IH", crc, 32) + hashlib.md5(bundle).hexdigest().encode() + b"\x08\x00"
                     + struct.pack("<I", zlib.crc32(bundle)).hex().encode() + struct.pack("<Q", len(bundle)))
            patched = bytearray(manifest)
            patched[record:record+56] = entry
            patched[stamp:stamp+19] = recipe["patch"].encode()
            seconds = int.from_bytes(hashlib.sha256(patched).digest()[:4], "big")
            label = (datetime(recipe["year"], 1, 1) + timedelta(seconds=seconds)).strftime("%Y-%m-%d-%H-%M-%S")
            if label in meta["variants"]:
                raise ValueError("Stage version collision")
            patched[stamp:stamp+19] = label.encode()
            meta["variants"][label] = [hashlib.sha256(patched).hexdigest(), entry.hex(), slot]
            labels[slot] = label
        meta["stages"][logical["i_d"]] = labels[slot]
    data = json.dumps(meta, separators=(",", ":")).encode()
    payload = struct.pack("<I", len(data)) + data + header + block
    if len(payload) > 1 << 20:
        raise ValueError("Stage overlay exceeds gateway limit")
    return payload
