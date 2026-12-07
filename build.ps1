param(
    [switch]$DebugBuild,
    [switch]$TestHooks,
    [string]$OutputDirectory,
    [ValidatePattern('^[a-fA-F0-9]{40}$')][string]$SigningThumbprint,
    [string]$TimestampUrl = 'http://timestamp.digicert.com'
)

$ErrorActionPreference = 'Stop'
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
if (!(Test-Path -LiteralPath $vswhere)) { throw 'Install Visual Studio 2022 Build Tools with Desktop development with C++.' }
$msbuild = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -find 'MSBuild\Current\Bin\MSBuild.exe' | Select-Object -First 1
if (!$msbuild) { throw 'MSBuild or the MSVC x64 compiler is missing.' }
$configuration = if ($DebugBuild) { 'Debug' } else { 'Release' }
$buildFolder = if ($TestHooks) { "$configuration-test" } else { $configuration }
$launcherOutputPath = if ([IO.Path]::IsPathRooted($OutputDirectory)) { $OutputDirectory } elseif ($OutputDirectory) {
    [IO.Path]::GetFullPath((Join-Path $PSScriptRoot $OutputDirectory))
} else {
    Join-Path $PSScriptRoot "artifacts\$buildFolder"
}
$testHooksEnabled = $TestHooks.IsPresent.ToString().ToLowerInvariant()
& $msbuild (Join-Path $PSScriptRoot 'Launcher.vcxproj') /nologo /m ("/p:Configuration=$configuration;Platform=x64;LauncherTestHooks=$testHooksEnabled") "/p:OutDir=$launcherOutputPath/"
if ($LASTEXITCODE -ne 0) { throw "Launcher build failed ($LASTEXITCODE)." }
$launcher = Join-Path $launcherOutputPath 'OFLauncher.exe'
if ($SigningThumbprint) {
    $sdkBin = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
    $signTool = Get-ChildItem -LiteralPath $sdkBin -Directory | Where-Object { $_.Name -match '^\d+\.\d+\.\d+\.\d+$' } |
        Sort-Object { [version]$_.Name } -Descending | ForEach-Object { Join-Path $_.FullName 'x64\signtool.exe' } |
        Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (!$signTool) { throw 'Install the Windows SDK Signing Tools.' }
    & $signTool sign /sha1 $SigningThumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $launcher
    if ($LASTEXITCODE -ne 0) { throw "Launcher signing failed ($LASTEXITCODE)." }
    & $signTool verify /pa $launcher
    if ($LASTEXITCODE -ne 0) { throw "Launcher signature verification failed ($LASTEXITCODE)." }
}
Get-Item -LiteralPath $launcher
