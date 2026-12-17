"""Offline Windows integration: synthetic H.264/AAC -> FLV -> live adapter -> Media Foundation."""

import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def synthetic_flv(directory, count=3):
    """Repackage WatchMedia.cpp's two single-chunk movies, without third-party codecs."""
    def u32(data, pos):
        return struct.unpack_from(">I", data, pos)[0]

    def samples(data):
        stco = data.index(b"stco")
        assert u32(data, stco + 8) == 1
        pos = u32(data, stco + 12)
        stsz = data.index(b"stsz")
        size = u32(data, stsz + 8)
        for i in range(u32(data, stsz + 12)):
            length = size or u32(data, stsz + 16 + i * 4)
            yield data[pos:pos + length]
            pos += length

    def tag(kind, ms, body):
        # Exercise wraparound inside the first GOP.
        ts = ((ms + 0xfffffc00) & 0xffffffff).to_bytes(4, "big")
        return (bytes([kind]) + len(body).to_bytes(3, "big") + ts[1:] + ts[:1] +
                bytes(3) + body + (11 + len(body)).to_bytes(4, "big"))

    video = (directory / "v.mp4").read_bytes()
    audio = (directory / "a.mp4").read_bytes()
    i = video.index(b"avcC")
    avc = video[i + 4:i - 4 + u32(video, i - 4)]
    assert b"\x11\x90" in audio[audio.index(b"esds"):audio.index(b"stts")]
    frames = list(samples(video))
    assert len(frames) == 50
    header = b"FLV\x01\x05\x00\x00\x00\x09" + bytes(4)
    config = tag(9, 0, b"\x17\x00\x00\x00\x00" + avc) + tag(8, 0, b"\xaf\x00\x11\x90")
    # The first bogus "keyframe" is a P slice. Discard it until an actual IDR.
    stream = bytearray(header + config + tag(9, 0, b"\x17\x01\x00\x00\x00" + frames[1]))
    for start in range(0, count * 2000, 2000):
        stream += config
        events = [(n * 40, 9, bytes([0x27 if n else 0x17, 1, 0, 0, 0]) + frame)
                  for n, frame in enumerate(frames)]
        events += [(round(n * 1024 / 48), 8, b"\xaf\x01" + frame)
                   for n, frame in enumerate(samples(audio)) if n * 1024 < 96000]
        for ms, kind, body in sorted(events, key=lambda e: (e[0], -e[1])):
            stream += tag(kind, start + ms, body)
    return bytes(stream)


def compiler_env():
    if shutil.which("cl.exe"):
        return os.environ.copy()
    vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    root = subprocess.check_output([vswhere, "-latest", "-products", "*", "-requires",
                                    "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property",
                                    "installationPath"], text=True).strip()
    vcvars = Path(root) / "VC/Auxiliary/Build/vcvars64.bat"
    setup = subprocess.check_output(f'call "{vcvars}" >nul && set', shell=True, text=True, errors="replace")
    return dict(line.split("=", 1) for line in setup.splitlines() if "=" in line and not line.startswith("="))


def compile_adapter(work, test="LiveCheck", args=()):
    dotnet = Path(shutil.which("dotnet"))
    sdk = subprocess.check_output([dotnet, "--version"], text=True).strip()
    csc = dotnet.parent / "sdk" / sdk / "Roslyn/bincore/csc.dll"
    runtime = dotnet.parent / "shared/Microsoft.NETCore.App/6.0.36"
    dll = work / f"{test}.dll"
    lines = ["-nologo", "-target:exe", "-nostdlib+", "-nullable:enable", "-langversion:latest", "-warnaserror+",
             "-debug:portable", f'-out:"{dll}"', f'"{HERE / (test + ".cs")}"']
    lines.extend(f'"{p}"' for p in sorted((HERE.parents[1] / "Live").glob("*.cs")))
    lines.extend(f'-r:"{p}"' for p in sorted(runtime.glob("System.*.dll")) if ".Native." not in p.name)
    lines.append(f'-r:"{runtime / "Microsoft.Win32.Primitives.dll"}"')
    rsp = work / "compile.rsp"
    rsp.write_text("\n".join(lines), encoding="utf-8")
    subprocess.run([dotnet, csc, "@" + str(rsp)], cwd=work, check=True, timeout=60)
    dll.with_suffix(".runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {
        "tfm": "net6.0", "framework": {"name": "Microsoft.NETCore.App", "version": runtime.name}}}), encoding="ascii")
    subprocess.run([dotnet, dll, *args], cwd=work, check=True, timeout=60)


def build_native(work):
    env = compiler_env()
    cl = shutil.which("cl.exe", path=next(v for k, v in env.items() if k.upper() == "PATH"))
    for source in ([HERE.parent / "WatchMedia.cpp"], ["/LD", HERE / "LiveDecode.cpp", "shlwapi.lib"]):
        subprocess.run([cl, "/nologo", "/std:c++17", "/EHsc", *source,
                        "ole32.lib", "mf.lib", "mfuuid.lib", "mfplat.lib", "mfreadwrite.lib"],
                       cwd=work, env=env, check=True, timeout=60)


def test_live():
    with tempfile.TemporaryDirectory(prefix="live-check-") as scratch:
        work = Path(scratch)
        build_native(work)
        reader = work / "WatchMedia.exe"
        subprocess.run([reader], cwd=work, check=True, timeout=45)
        (work / "input.flv").write_bytes(synthetic_flv(work))
        (work / "long.flv").write_bytes(synthetic_flv(work, count=5))
        compile_adapter(work)


if __name__ == "__main__":
    test_live()
