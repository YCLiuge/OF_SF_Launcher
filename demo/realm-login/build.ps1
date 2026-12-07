$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$output = Join-Path $root 'artifacts\realm-login-demo'
$null = New-Item -ItemType Directory -Force -Path $output
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$target = Join-Path $output 'RealmLoginDemo.exe'
$options = @(
    '/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001', "/out:$target",
    '/reference:System.Drawing.dll', '/reference:System.Windows.Forms.dll', '/reference:System.Web.Extensions.dll',
    "/win32icon:$root\assets\launcher.ico", "/resource:$root\assets\glade.jpg,glade.jpg",
    "/resource:$PSScriptRoot\session.py,session.py", "/resource:$PSScriptRoot\game_client.py,game_client.py",
    (Join-Path $PSScriptRoot 'RealmLoginDemo.cs')
)
& $compiler @options
if ($LASTEXITCODE -ne 0) { throw "Demo build failed ($LASTEXITCODE)." }
Get-Item -LiteralPath $target | Select-Object FullName, Length
