"""Loopback only. Run the PC-adapted arcade runtime against the author's server."""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("relay_adapter", HERE.parent / "build_relay.py")
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)

TRANSPORT = {
    "Chat.Client": "5b912b13b15e03f4e8ffcc12ea1e436f5346f79da04bdd068ff2008332d88e91",
    "Chat.Protocol": "a4876d9052d0c61979f566e4df6f5f78979f9aa4884b0a2d3cb50a6531baf4a6",
    "Chat.Server": "f24faad9f8df6fb75049152933429a2677f8981d7ebb74787b0c7579b57e8d6a",
}


def check(author, work, newtonsoft):
    dotnet = Path(shutil.which("dotnet"))
    sdk = subprocess.check_output([dotnet, "--version"], text=True).strip()
    csc = dotnet.parent / "sdk" / sdk / "Roslyn/bincore/csc.dll"
    runtime = max((dotnet.parent / "shared/Microsoft.NETCore.App").glob("9.0.*"),
                  key=lambda p: int(p.name.split(".")[-1]))
    sources = []

    def include(name, content):
        path = work / name
        path.write_text(content, encoding="utf-8", newline="\n")
        sources.append(path)

    def reviewed(module):
        folder, _, _, digest = next(x for x in relay.authors.MODULES if x[1] == module)
        return relay.authors.reviewed(author / folder, digest)

    for folder, digest in TRANSPORT.items():
        for name, content in relay.authors.reviewed(author / "服务器" / folder, digest).items():
            if name.endswith(".cs") and name != "Program.cs":
                include(folder + "." + name, content)

    runtime_cs = reviewed("arcade")["ArcadeRuntime.cs"]
    include("ArcadeSelection.cs", relay.authors.arcade_selection(relay.MOBILE))
    include("ArcadeRuntime.cs", relay.authors.adapt("arcade", "ArcadeRuntime.cs", runtime_cs, relay.replace))
    for module, files in (("local_home", ["Layout.cs", "Geometry.cs", "Mechanisms.cs", "HomeMechanismEvents.cs"]),
                          ("chat_guard", ["GuardPolicy.cs", "SpellGuardPolicy.cs"]),
                          ("game_optimizer", ["OptimizerPolicy.cs"])):
        code = reviewed(module)
        for name in files:
            include(name, code[name])
    # The shared editor fixture uses the same player-position adapter as HomeMotion.targets.
    motion = reviewed("local_home")["HomeMechanisms.cs"]
    include("HomeMechanisms.cs", relay.replace(motion, "TipMsgCore.i.mainplayer?.transform.position", "PlayerPosition"))

    # The desktop compatibility host uses these names for the same raw JSON
    # callback and request. Only the host facade is substituted in this test.
    include("DesktopFacade.cs", """
global using System;
global using System.Collections.Generic;
global using System.IO;
global using System.Linq;
global using System.Threading;
global using System.Threading.Tasks;
namespace Chat.Client
{
    public sealed partial class ChatClient
    {
        public event Action<string,string> JsonNotification
        { add => RawNotification += value; remove => RawNotification -= value; }
        public Task<string> RequestJsonAsync(string command, string data, CancellationToken token = default) =>
            RequestRawAsync(command, data, token);
    }
}
""")
    test = relay.MOBILE.parent / "tests/AuthorTests"
    sources += [test / "HomeUiHost.cs", test / "HomeUiTests.cs"]
    host = (test / "TestHost.cs").read_text(encoding="utf-8-sig")
    include("TestHost.cs", relay.replace(host, 'public string mainplayername => "Android";',
        'public string mainplayername => "PC";\n        public static Action<string,string> Tip_actions;'))
    program = (test / "Program.cs").read_text(encoding="utf-8-sig")
    pos = program.index('    var room = await pc.ArcadeAsync(')
    # Invert the seats for arcade. The PC host opens and leaves the room,
    # while the opposing guest uses the native author's typed client API.
    program = program[:pos] + re.sub(r"\b(phone|pc)\b", lambda m: "pc" if m[0] == "phone" else "phone", program[pos:])
    program = relay.replace(program, "Android home, guard, performance and author arcade checks",
                            "shared layout, guard, performance and PC author arcade checks")
    include("Program.cs", program)
    sources += [relay.MOBILE / (name + ".cs") for name in
                ("MobileChatGuard", "MobileProfiles", "MobileHomeSync", "MobileBoardConnection",
                 "MobileHomeRuntime", "MobileEffectGuard", "MobileHomeEditor", "MobileHomeCamera",
                 "MobileHomeLayouts", "MobileHomeProps", "MobileCommandConsole")]
    references = list(relay.base.assemblies(runtime))
    references.append(shutil.copyfile(newtonsoft, work / "Newtonsoft.Json.dll"))
    target = work / "AuthorCheck.dll"
    options = ["-nologo", "-nostdlib+", "-nullable:annotations", "-langversion:latest", "-target:exe", f'-out:"{target}"']
    options += ["-define:OFSF_HOME_MOTION"]
    options.extend(f'-r:"{path}"' for path in references)
    options.extend(f'"{path}"' for path in sources)
    rsp = work / "AuthorCheck.rsp"
    rsp.write_text("\n".join(options), encoding="utf-8")
    subprocess.run([dotnet, csc, "@" + str(rsp)], check=True)
    target.with_suffix(".runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {
        "tfm": "net9.0", "framework": {"name": "Microsoft.NETCore.App", "version": runtime.name}}}), encoding="ascii")
    subprocess.run([dotnet, target], cwd=work, check=True, timeout=40)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--author-source", type=Path, default=relay.AUTHOR)
    parser.add_argument("--newtonsoft", type=Path, default=relay.MELOADER / "net6/Newtonsoft.Json.dll")
    args = parser.parse_args()
    (relay.LAUNCHER / "Temporary").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pc-arcade-", dir=relay.LAUNCHER / "Temporary") as folder:
        check(args.author_source, Path(folder), args.newtonsoft)
