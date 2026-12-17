"""Run the actual staged PC board controllers against the Android controllers on loopback."""
import argparse
import json
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys

from author_check import TRANSPORT, relay

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
MOBILE = ROOT / "OF_SF_Launcher/android/game_mod"


def check(work, author):
    dotnet = Path(shutil.which("dotnet"))
    sdk = subprocess.check_output([dotnet, "--version"], text=True).strip()
    csc = dotnet.parent / "sdk" / sdk / "Roslyn/bincore/csc.dll"
    runtime = max((dotnet.parent / "shared/Microsoft.NETCore.App").glob("9.0.*"),
                  key=lambda p: int(p.name.split(".")[-1]))
    src = work / "src"
    chess = MOBILE / "tests/ChessTests"
    host = (chess / "Host.cs").read_text(encoding="utf-8-sig")
    host = host.replace("internal string DesiredChannel", "internal readonly SemaphoreSlim ChannelGate = new(1, 1);\n        internal string DesiredChannel")
    host = host.replace("internal static bool Failed;", "internal static bool Failed;\n        internal static void Msg(string line) { }")
    (work / "BoardHost.cs").write_text(
        "global using System; global using System.Linq; global using System.Collections.Generic; global using System.IO;\n"
        "global using System.Threading; global using System.Threading.Tasks;\n" + host, encoding="utf-8")
    # Reuse Android's tests for both seating directions and spectator isolation.
    # Also exercise stale guest cleanup and both draw/guess roles on the same connection.
    program = (chess / "Program.cs").read_text(encoding="utf-8-sig")
    site = "    desktop.Place();"
    if program.count(site) != 1:
        raise ValueError("Unexpected Android chess fixture")
    program = program.replace(site, """    await BoardCheck.Run(pc, phone, token);
    desktop.Place();""")
    site = '    desktop.Leave();\n    await Until(() => mobile.Tables.Count == 0'
    if program.count(site) != 1:
        raise ValueError("Unexpected chess guest handoff")
    program = program.replace(site, """    using (var spare = await Connect("Spare", "123"))
    using (var guest = new MobileChessRoom(new MobileBoardConnection(spare, "123", token)))
    {
        await Until(() => { guest.Tick(clock.Elapsed.TotalSeconds); return guest.Tables.Count == 1; }, "PC rediscovered");
        guest.Select(guest.Tables[0]);
        guest.Join();
        await Until(() => { guest.Tick(clock.Elapsed.TotalSeconds); return desktop.Current.Black == spare.SessionId; }, "PC accepts black");
        await spare.QuitAsync();
        await Until(() => desktop.Current.Black == "", "PC clears departed black without waiting for timeout");
    }
""" + site)
    (work / "BoardProgram.cs").write_text(program, encoding="utf-8")
    sources = [work / "BoardProgram.cs", work / "BoardHost.cs", HERE / "BoardCheck.cs",
               ROOT / "OF_SF_Rebuild/tests/pc_relay/PaintingSystem.cs",
               src / "ChineseChessModule/ChessRuntime.cs", src / "ChineseChessModule/Core/ChessGame.cs"]
    sources += [src / "DrawGuessModule" / (name + ".cs") for name in
                ("MainLogic", "ChannelSync", "BoardRuntime", "FreePaintingRuntime")]
    sources += sorted((src / "DrawGuessModule/Core").glob("*.cs"))
    sources += [MOBILE / "mod_edition" / (name + ".cs") for name in
                ("MobileBoardConnection", "MobileChessRoom", "PaintingSession", "PaintingRoom")]
    # Keep the staged PC client under test. The newer server requires its
    # matching protocol declarations, including in a standalone handoff.
    sources += sorted((src / "服务器/Chat.Client").glob("*.cs"))
    for project in ("Chat.Protocol", "Chat.Server"):
        folder = author / "服务器" / project
        reviewed = relay.authors.reviewed(folder, TRANSPORT[project])
        sources += [folder / path for path in reviewed if path.endswith(".cs") and path != "Program.cs"]
    spec = importlib.util.spec_from_file_location("managed_builder", ROOT / "OF_SF_Rebuild/compat/managed-mod/build.py")
    base = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)
    refs = list(base.assemblies(runtime))
    refs.append(work / "Newtonsoft.Json.dll")
    output = work / "BoardCheck.dll"
    options = ["-nologo", "-nostdlib+", "-langversion:latest", "-nullable:annotations", "-target:exe", f'-out:"{output}"']
    options.extend(f'-r:"{p}"' for p in refs)
    options.extend(f'"{p}"' for p in sources)
    rsp = work / "BoardCheck.rsp"
    rsp.write_text("\n".join(options), encoding="utf-8")
    subprocess.run([dotnet, csc, "@" + str(rsp)], check=True)
    output.with_suffix(".runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {
        "tfm": "net9.0", "framework": {"name": "Microsoft.NETCore.App", "version": runtime.name}}}), encoding="ascii")
    subprocess.run([dotnet, output], check=True, timeout=40)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--author-source", type=Path, default=relay.AUTHOR)
    args = parser.parse_args()
    check(args.work.resolve(strict=True), args.author_source.resolve(strict=True))
