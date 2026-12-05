"""Build the portable Windows player patch from a hydrated OF_SF source checkout."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

REPO = Path(__file__).resolve().parents[1]
PLAYER_MODULES = {"player_patch.py", "player_connection.py", "player_mod.py", "channel_login.py", "player_update.py", "apply_launcher_update.ps1", "player_local_server.py", "windows_paths.py"}


def server_inputs(checkout):
    path = checkout/"tools/hydrate.py"
    if not path.is_file():
        path = Path(__file__).with_name("hydrate.py")
    if not path.is_file():
        raise ValueError("Choose the hydrated OF_SF server checkout with tools/hydrate.py")
    spec = importlib.util.spec_from_file_location("of_server_hydrate",path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compiler_arguments():
    dotnet = shutil.which("dotnet")
    if not dotnet:
        raise ValueError("Install .NET SDK 9.0.306 to build the launcher")
    sdk_lines = subprocess.check_output([dotnet,"--list-sdks"], text=True).splitlines()
    sdk = next((Path(line.split("[",1)[1].rstrip("]"))/"9.0.306" for line in sdk_lines if line.startswith("9.0.306 [")), None)
    refs = Path(os.environ["ProgramFiles(x86)"])/"Reference Assemblies/Microsoft/Framework/.NETFramework/v4.8"
    if not sdk or not (refs/"PresentationFramework.dll").is_file():
        raise ValueError("Install .NET SDK 9.0.306 and .NET Framework 4.8 Developer Pack to build")
    libraries = ("mscorlib","System","System.Core","System.Security","System.Drawing","System.Windows.Forms","System.Web.Extensions",
                 "System.Xaml","WindowsBase","PresentationCore","PresentationFramework","System.Xml",
                 "System.IO.Compression","System.IO.Compression.FileSystem")
    return [dotnet,str(sdk/"Roslyn/bincore/csc.dll"),"/nologo","/noconfig","/nostdlib+","/deterministic+",
            "/langversion:7.3","/utf8output","/target:winexe","/platform:x64","/optimize+",
            *("/r:"+str(refs/(name+".dll")) for name in libraries)]


TITLE="OF_SF 登陆器.exe"
OUTPUT="OF_SF-Launcher-1.1.12-Windows-x64.zip"
MARKER=".of-player-patch.json"
INDEX="player-files.json"
DOTNET_RUNTIME = "client_tools/channel_login/dotnet-runtime-6.0.36-win-x64.zip"
DOTNET_RUNTIME_SHA512 = "935db5c6cee19f2c016e67168bfae7b491044735de76c673abb3b125dd325fd5e779d7efe12ba80178d46689ae70a25e558a3fa846417d44c5f4ca256e7f4bf2"
CLIENT=("native_endpoint.py","client_media.py","native_launch.py","prepare_client.py","realm_addresses.py",
        "private_account_api.py","private_channel_privacy.py","player_patch.py","player_connection.py","player_mod.py",
        "channel_login.py","player_update.py","apply_launcher_update.ps1","player_local_server.py","windows_paths.py")
BUNDLED_GATEWAY_MODULES=("game_dispatch.py","local_game_service.py","player_tls_channels.py","private_profiles.py",
                         "realm_maintenance.py","realm_resource_versions.py","remote_password.py","stage_diagnostics.py")


def bundled_gateway_entries(repo, checkout, server_name, temp):
    """Apply the launcher-only gateway changes to staged copies of the server sources."""
    relative_app = Path(server_name) / "app"
    staged = temp / "gateway-overlay"
    (staged / relative_app).mkdir(parents=True)
    for name in BUNDLED_GATEWAY_MODULES:
        source = checkout / relative_app / name
        (staged / relative_app / name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    # Git otherwise discovers the launcher repository and silently skips paths outside its cwd prefix.
    git_env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(temp.resolve()))
    apply = ["git", "apply", "--no-index", "--whitespace=error"]
    for name in ("public-lines.patch", "launcher-gateway.patch", "realm-ticket-auth.patch"):
        patch = repo / "server_patch" / name
        already_applied = subprocess.run(
            [*apply, "--reverse", "--check", str(patch)], cwd=staged, env=git_env, capture_output=True
        ).returncode == 0
        if not already_applied:
            subprocess.run([*apply, str(patch)], cwd=staged, env=git_env, check=True)
    entries = {(relative_app / name).as_posix(): (staged / relative_app / name, None) for name in BUNDLED_GATEWAY_MODULES}
    helper = relative_app / "launcher_transport.py"
    entries[helper.as_posix()] = (repo / "server_patch" / helper, None)
    return entries


def build(repo, output, *, artwork, server_checkout=None, experimental=False, dotnet_runtime=None):
    repo=repo.resolve()
    checkout=(server_checkout or repo).resolve()
    inputs=server_inputs(checkout)
    SERVER, TEMPLATE = inputs.SERVER, inputs.TEMPLATE
    SERVER_TEMPLATE=inputs.SERVER_TEMPLATE
    output=output.resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    artwork=Path(artwork).resolve()
    if hashlib.sha256(artwork.read_bytes()).hexdigest()!="8dafb3280119a0d4e4613f360c6f3ab86f8fc43e89470d2c19e5dcbb6e25a4b0":
        raise ValueError("Expected poster112_绿荫小憩.png from the original artwork set")
    records=inputs.input_records(checkout)
    with tempfile.TemporaryDirectory(prefix=".of-player-",dir=output.parent) as work:
        temp=Path(work)
        exe=temp/TITLE
        version_source=str(repo/"client_tools/sources/ReleaseVersion.cs")
        compiler=compiler_arguments()
        if experimental:
            compiler.append("/define:OF_SF_EXPERIMENTAL")
        subprocess.run([*compiler,version_source,"/out:"+str(exe),
                        "/resource:"+str(artwork)+",Illustration.png",
                        "/resource:"+str(repo/"client_tools/sources/LauncherWindow.xaml")+",LauncherWindow.xaml",
                        str(repo/"client_tools/sources/PlayerPatch.cs"),str(repo/"client_tools/sources/RealmAccounts.cs"),
                        str(checkout/"client_tools/sources/ImportWindow.cs"),str(repo/"client_tools/sources/LauncherAccount.cs")],check=True)
        entries={TITLE:(exe,None),"玩家说明.md":(repo/"client_tools/PLAYER_PATCH.md",None)}
        entries.update({"client_tools/"+n:((repo if n in PLAYER_MODULES else checkout)/"client_tools"/n,None) for n in CLIENT})
        # Launcher-owned copies of the three-channel client policy and the two
        # modules that consume it override the server checkout.
        for name in ("prepare_client.py","native_launch.py","channel_policy.py"):
            local=repo/"client_tools"/name
            if local.is_file():entries["client_tools/"+name]=(local,None)
        entries["client_tools/channel_login/OFChannelLogin.dll"]=(
            repo/"client_tools/channel_login/OFChannelLogin.dll",
            "fa67eaaad383ee0623e52938c55516ec22c33a030b61a34372c1bb2cd1f04ec5",
        )
        entries["client_tools/channel_login/ChannelLoginMod.cs"]=(repo/"client_tools/channel_login/ChannelLoginMod.cs",None)
        entries["client_tools/channel_login/OFChannelLogin.csproj"]=(repo/"client_tools/channel_login/OFChannelLogin.csproj",None)
        entries["client_tools/channel_login/MelonLoader.x64.zip"]=(repo/"client_tools/channel_login/MelonLoader.x64.zip",None)
        entries["client_tools/channel_login/Il2CppGeneratorOffline.zip"]=(
            repo/"client_tools/channel_login/Il2CppGeneratorOffline.zip",
            "627009ed3746f11289e8f0c845d6c4b1a319cadcf185b1c96666473de8145de4",
        )
        if dotnet_runtime is not None:
            entries[DOTNET_RUNTIME] = (dotnet_runtime.absolute(), None)
        entries["client_tools/interop_gen/OFInteropGen.cs"]=(repo/"client_tools/interop_gen/OFInteropGen.cs",None)
        entries["client_tools/interop_gen/OFInteropGen.csproj"]=(repo/"client_tools/interop_gen/OFInteropGen.csproj",None)
        root_cert = "client_tools/certificates/sectigo-public-server-r46.crt"
        entries[root_cert]=(repo/root_cert,None)
        entries["client_tools/native_endpoint_templates.json.bz2"]=(checkout/"client_tools/native_endpoint_templates.json.bz2",None)
        entries[TEMPLATE]=(checkout/TEMPLATE,inputs.TEMPLATE_SHA256)
        server=checkout/SERVER
        for key in ("of.py","LICENSE-of-ps.txt"):
            entries[SERVER+"/"+key]=(server/key,None)
        # Server data tables beside the modules (for example steam_recruit_catalog.json) are runtime inputs.
        for path in [*(server/"app").rglob("*.py"), *(server/"app").glob("*.json"),
                     *(server/"app/client_builds").glob("*.json"), server/"app/notice_jpeg.ps1"]:
            if "__pycache__" not in path.parts:
                entries[path.relative_to(checkout).as_posix()]=(path,None)
        entries.update(bundled_gateway_entries(repo, checkout, SERVER, temp))
        entries[SERVER+"/app/channel_policy.py"]=entries["client_tools/channel_policy.py"]
        manager_dir = server / "OF_SF_Manager"
        if manager_dir.is_dir():
            for path in manager_dir.rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts:
                    entries[path.relative_to(checkout).as_posix()] = (path, None)
        for name, record in records.items():
            if name.startswith(("resources/","runtime-win64/","vendor/common/","vendor/win64/")) or name==SERVER_TEMPLATE:
                entries[SERVER+"/"+name]=(inputs.local_path(server,name),record["sha256"])
        target=temp/"player.zip"
        per_file={}
        with zipfile.ZipFile(target,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
            def add(key, data):
                info=zipfile.ZipInfo(key)
                info.compress_type=zipfile.ZIP_DEFLATED
                archive.writestr(info,data)
            for key,(path,expected) in sorted(entries.items()):
                if not path.is_file() or path.is_symlink():
                    raise ValueError("Expected plain input: "+key)
                if key==DOTNET_RUNTIME:
                    with path.open("rb") as runtime:
                        data=runtime.read(64*1024*1024+1)
                    if len(data)>64*1024*1024 or hashlib.sha512(data).hexdigest()!=DOTNET_RUNTIME_SHA512:
                        raise ValueError("The bundled .NET ZIP must match Microsoft's .NET 6.0.36 Windows x64 SHA-512.")
                else:
                    data=path.read_bytes()
                digest=hashlib.sha256(data).hexdigest()
                if expected is not None and digest!=expected:
                    raise ValueError("Unexpected player build input: "+key)
                add(key,data)
                per_file[key]=digest
            settings_command = '@echo off\r\nchcp 65001 >nul\r\nstart "" "%~dp0OF_SF 登陆器.exe" --realm-picker\r\n'.encode("utf8")
            add("区服设置.cmd", settings_command)
            per_file["区服设置.cmd"] = hashlib.sha256(settings_command).hexdigest()
            marker={"product":"OF_SF-Player-1.1.12"}
            if experimental:
                marker["channel"]="experimental"
            add(MARKER,(json.dumps(marker,separators=(",",":"))+"\n").encode("utf8"))
            add(INDEX,json.dumps({"version":1,"files":per_file},ensure_ascii=False,sort_keys=True).encode())
        standalone=temp/"portable"/TITLE
        standalone.parent.mkdir()
        subprocess.run([*compiler,version_source,"/out:"+str(standalone),"/resource:"+str(target)+",OF_SF.zip",
                        str(repo/"client_tools/sources/PortableEntry.cs")],check=True)
        executable=output.parent/TITLE
        digest_exe=hashlib.sha256(standalone.read_bytes()).hexdigest()
        exe_side=temp/"exe.sha256"
        exe_side.write_text(digest_exe+"  "+TITLE+"\n",encoding="utf8")
        digest=hashlib.sha256(target.read_bytes()).hexdigest()
        side=temp/"sha256"
        side.write_text(digest+"  "+output.name+"\n",encoding="utf8")
        os.replace(standalone,executable)
        os.replace(exe_side,executable.with_name(TITLE+".sha256"))
        os.replace(target,output)
        os.replace(side,output.with_name(output.name+".sha256"))
    return output


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path,default=REPO,help="Launcher source checkout")
    parser.add_argument("--server-checkout",type=Path,required=True,help="Hydrated OF_SF source checkout")
    parser.add_argument("--output",type=Path,default=REPO/"release"/OUTPUT)
    parser.add_argument("--artwork",type=Path,required=True)
    parser.add_argument("--experimental",action="store_true",help="Build the isolated launcher preview")
    parser.add_argument("--dotnet-runtime",type=Path,help="Bundle the original Microsoft .NET 6.0.36 Windows x64 ZIP for offline setup")
    options=parser.parse_args()
    print(build(options.repo, options.output, artwork=options.artwork, server_checkout=options.server_checkout,
                experimental=options.experimental, dotnet_runtime=options.dotnet_runtime))
