"""Offline PC/Android acceptance check. Does not load any release DLL or open a socket."""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("relay_adapter", HERE.parent / "build_relay.py")
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


def check_native(work, author, csc, dotnet):
    native = work / "Native"
    relay.stage_emoji(author, native)
    # Lift complete methods out of the same staged source that goes into
    # mod.dll. Only Unity/Il2Cpp data and view objects are substituted.
    source = (native / "NativeChatIntegration.cs").read_text(encoding="utf-8")
    cell = source[source.index("    private CellState CreateCell("):source.index("    public void Append(")]
    if "LabelName" in source or "state.Label" in source or "AddComponent<Text>" in cell:
        raise AssertionError("Sticker names must not overlay the native choice")
    for statement in ("rect.SetParent(cell.transform, false)", "hit.color = Color.white",
                      "iconRect.anchorMin = Vector2.zero; iconRect.anchorMax = Vector2.one;",
                      "iconRect.offsetMin = Vector2.zero; iconRect.offsetMax = Vector2.zero;",
                      "state.Icon.preserveAspect = true", "state.Button.onClick.AddListener(state.Click)",
                      "item.SetMessageType(UI_Chat_Define.eMessageType.Expression)", "item.SetMessageExpression(sprite)"):
        if statement not in source:
            raise AssertionError("Missing native presentation step: " + statement)
    print("PASS native sticker square, white backing, no caption, click binding and native Expression row")
    marker = next(line for line in source.splitlines() if "private const string Marker" in line)
    methods = source[source.index("    public void Append("):source.index("    public void Dispose()")]
    model = work / "NativeChatModel.cs"
    model.write_text("namespace EmojiModule;\ninternal sealed partial class NativeChatIntegration\n{\n"
                     + marker + "\n" + methods + "}\n", encoding="utf-8")
    runtime = dotnet.parent / "shared/Microsoft.NETCore.App/6.0.36"
    target = work / "NativeChatCheck.dll"
    options = ["-nologo", "-nostdlib+", "-langversion:latest", "-nullable:enable", "-target:exe", f'-out:"{target}"']
    options.extend(f'-r:"{path}"' for path in relay.base.assemblies(runtime))
    options.extend(f'"{path}"' for path in (model, native / "NativeEmojiIdentity.cs",
                                          native / "EmojiTransport.cs", HERE / "NativeChatCheck.cs"))
    rsp = work / "NativeChatCheck.rsp"
    rsp.write_text("\n".join(options), encoding="utf-8")
    subprocess.run([dotnet, csc, "@" + str(rsp)], check=True)
    target.with_suffix(".runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {
        "tfm": "net6.0", "framework": {"name": "Microsoft.NETCore.App", "version": runtime.name}}}), encoding="ascii")
    subprocess.run([dotnet, target], check=True, timeout=20)


def check(work, package, author):
    dotnet = Path(shutil.which("dotnet"))
    sdk = subprocess.check_output([dotnet, "--version"], text=True).strip()
    csc = dotnet.parent / "sdk" / sdk / "Roslyn/bincore/csc.dll"
    check_native(work, author, csc, dotnet)
    runtime = max((dotnet.parent / "shared/Microsoft.NETCore.App").glob("8.0.*"),
                  key=lambda path: int(path.name.split(".")[-1]))
    pc = relay.MANAGED
    mobile = relay.WORKSPACE / "OF_SF_Launcher/android/game_mod/mod_edition"
    validation = relay.REBUILD / ".local/managed-mod/exact-source/服务器/Chat.Protocol/EmojiValidation.cs"
    # Compile the PC release reader with its original media selection method.
    # No release assembly or archive member is ever loaded into the runtime.
    source = (pc / "ManagedRelease.cs").read_text(encoding="utf-8-sig")
    (work / "ManagedRelease.cs").write_text(relay.release(source), encoding="utf-8")
    selection = (HERE.parent / "RelayEmoji.cs").read_text(encoding="utf-8")
    messages = selection[selection.index("internal enum EmojiTab"):selection.index("internal readonly record struct EmojiDestination")]
    selection = selection[selection.index("    internal static bool IsImage("):selection.index("    internal RelayEmoji(")]
    (work / "RelayEmoji.cs").write_text(
        "using Chat.Protocol; namespace Ofsf.ManagedMod;\n" + messages +
        "internal static class RelayEmoji {\n" + selection + "}\n",
        encoding="utf-8")
    sources = [HERE / "EmojiCatalogCheck.cs", HERE / "EmojiTextureCheck.cs", HERE.parent / "RelayEmojiImages.cs",
               HERE / "EmojiBubbleCheck.cs", HERE.parent / "RelayEmojiBubble.cs", work / "Native/NativeEmojiBubble.cs",
               work / "ManagedRelease.cs", work / "RelayEmoji.cs",
               pc / "PlayerProtocol.cs", mobile / "SignedEmojiCatalog.cs", mobile / "EmojiResources.cs", validation]
    refs = list(relay.base.assemblies(runtime))
    refs.append(shutil.copyfile(relay.MELOADER / "net6/Newtonsoft.Json.dll", work / "Newtonsoft.Json.dll"))
    target = work / "EmojiCheck.dll"
    options = ["-nologo", "-nostdlib+", "-langversion:latest", "-nullable:annotations", "-target:exe", f'-out:"{target}"']
    options.extend(f'-r:"{p}"' for p in refs)
    options.extend(f'"{p}"' for p in sources)
    rsp = work / "EmojiCheck.rsp"
    rsp.write_text("\n".join(options), encoding="utf-8")
    subprocess.run([dotnet, csc, "@" + str(rsp)], check=True)
    target.with_suffix(".runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {
        "tfm": "net8.0", "framework": {"name": "Microsoft.NETCore.App", "version": runtime.name}}}), encoding="ascii")
    base_root = work / "previous"
    relay.include_media(relay.WORKSPACE / "overfiled-mod/server.zip", base_root / "source")
    subprocess.run([dotnet, target, package.resolve(strict=True), work, base_root], check=True, timeout=30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="Complete unsigned PC candidate (spec.json and source/)")
    parser.add_argument("--author-source", type=Path, default=relay.AUTHOR)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="emoji-check-", dir=relay.LAUNCHER / "Temporary") as folder:
        check(Path(folder), args.package, args.author_source)
