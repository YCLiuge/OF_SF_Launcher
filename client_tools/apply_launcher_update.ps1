param([Parameter(Mandatory = $true)][string]$PlanPath)

$ErrorActionPreference = 'Stop'
$Plan = Get-Content -LiteralPath $PlanPath -Raw -Encoding utf8 | ConvertFrom-Json
$RootDir = [IO.Path]::GetFullPath($Plan.root)
$StageDir = [IO.Path]::GetFullPath($PSScriptRoot)
$Package = Join-Path $StageDir 'package'
$ExeName = 'OF_SF 登陆器.exe'
$Exe = Join-Path $RootDir $ExeName
$Journal = New-Object 'System.Collections.Generic.List[object]'
$Completed = $false
$Mutex = $null
$Locked = $false

function Assert-OrdinaryPath([string]$Path) {
    $attributes = [IO.FileInfo]::new($Path).Attributes
    if ([int]$attributes -ne -1 -and ($attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw '更新路径包含文件链接，请重新安装登陆器。'
    }
}

function Update-Target([string]$Relative) {
    $path = $RootDir
    foreach ($part in ($Relative -split '/')) {
        $path = [IO.Path]::Combine($path, $part)
        Assert-OrdinaryPath $path
    }
    $path = [IO.Path]::GetFullPath($path)
    if (-not $path.StartsWith($RootDir.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw '更新文件路径超出安装目录。'
    }
    return $path
}

function Get-LauncherDigest([string]$Path) {
    $sha = [Security.Cryptography.SHA256Cng]::new()
    try {
        $stream = [IO.File]::OpenRead($Path)
        try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
        finally { $stream.Dispose() }
    } finally { $sha.Dispose() }
}

function Set-LauncherFile([string]$Source, [string]$Target, [string]$Expected = '') {
    if ([IO.File]::Exists($Target)) {
        $sourceHash = if ($Expected) { $Expected } else { Get-LauncherDigest $Source }
        if ($sourceHash -eq (Get-LauncherDigest $Target)) {
            return
        }
    }
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Target)) | Out-Null
    $suffix = '.of-update-' + [Guid]::NewGuid().ToString('N')
    $pending = $Target + $suffix
    $backup = $pending + '.bak'
    try {
        [IO.File]::Copy($Source, $pending)
        if ($Expected -and (Get-LauncherDigest $pending) -ne $Expected) {
            throw '暂存的更新文件校验失败，已中止更新。'
        }
        $existed = [IO.File]::Exists($Target)
        if ($existed) {
            [IO.File]::Replace($pending, $Target, $backup)
        } else {
            [IO.File]::Move($pending, $Target)
        }
        $Journal.Add([pscustomobject]@{ Target = $Target; Backup = $backup; Existed = $existed })
    } finally {
        [IO.File]::Delete($pending)
    }
}

try {
    Assert-OrdinaryPath $RootDir
    $stamp = Get-Content -LiteralPath (Update-Target '.of-player-patch.json') -Raw | ConvertFrom-Json
    if ($stamp.product -ne 'OF_SF-Player-1.1.12') { throw '无法确认当前登陆器安装目录。' }
    $index = Get-Content -LiteralPath (Join-Path $Package 'player-files.json') -Raw -Encoding utf8 | ConvertFrom-Json
    foreach ($file in $index.files.PSObject.Properties) { Update-Target $file.Name | Out-Null }
    $wrapper = [string]$Plan.wrapper
    if ($wrapper) {
        $wrapper = [IO.Path]::GetFullPath($wrapper)
        if (-not [string]::Equals([IO.Path]::GetDirectoryName($wrapper), [IO.Path]::GetDirectoryName($RootDir), [StringComparison]::OrdinalIgnoreCase)) {
            throw '启动用的 EXE 与当前登陆器安装目录不匹配。'
        }
        Assert-OrdinaryPath $wrapper
    }

    $launcher = Get-Process -Id ([int]$Plan.pid) -ErrorAction SilentlyContinue
    [IO.File]::WriteAllText((Join-Path $StageDir 'ready'), 'ready')
    if ($launcher -and -not $launcher.WaitForExit(30000)) { throw '旧登陆器尚未关闭，请退出后重新更新。' }

    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $key = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($RootDir.ToUpperInvariant()))).Replace('-', '').ToLowerInvariant()
    } finally { $sha.Dispose() }
    $Mutex = [Threading.Mutex]::new($false, "Local\OF_SF_Install_$key")
    try { $Locked = $Mutex.WaitOne(30000) } catch [Threading.AbandonedMutexException] { $Locked = $true }
    if (-not $Locked) { throw '另一份登陆器正在准备文件，请稍后再更新。' }

    foreach ($file in $index.files.PSObject.Properties) {
        Set-LauncherFile ([IO.Path]::Combine($Package, $file.Name)) (Update-Target $file.Name) $file.Value
    }
    Set-LauncherFile (Join-Path $Package '.of-player-patch.json') (Update-Target '.of-player-patch.json')
    Set-LauncherFile (Join-Path $Package 'player-files.json') (Update-Target 'player-files.json')
    if ($wrapper -and $Plan.wrapperPayload) {
        Set-LauncherFile (Join-Path $StageDir ([string]$Plan.wrapperPayload)) $wrapper
    }
    $env:OF_SF_PORTABLE_EXE = $wrapper
    if ($Plan.checkUi) {
        $probe = Start-Process -FilePath $Exe -WorkingDirectory $RootDir -ArgumentList '--check-ui' -WindowStyle Hidden -Wait -PassThru
        if ($probe.ExitCode -ne 0) { throw '新版登陆器启动检查失败。' }
    } else {
        Start-Process -FilePath $Exe -WorkingDirectory $RootDir
    }
    $Completed = $true
} catch {
    $message = $_.Exception.Message
    for ($i = $Journal.Count - 1; $i -ge 0; $i--) {
        $file = $Journal[$i]
        try {
            if ($file.Existed) {
                [IO.File]::Replace($file.Backup, $file.Target, [NullString]::Value)
            } else {
                [IO.File]::Delete($file.Target)
            }
        } catch {
            $message += "`n恢复 $($file.Target) 失败。备份位于 $($file.Backup)"
        }
    }
    if (-not $Plan.checkUi -and (Test-Path -LiteralPath (Join-Path $StageDir 'ready'))) {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show($message, 'OF_SF 登陆器更新失败') | Out-Null
    }
    throw $message
} finally {
    if ($Locked) { $Mutex.ReleaseMutex() }
    if ($Mutex) { $Mutex.Dispose() }
    if ($Completed) {
        foreach ($file in $Journal) { [IO.File]::Delete($file.Backup) }
        Set-Location -LiteralPath $RootDir
        $tempRoot = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).ProviderPath.TrimEnd('\')
        $stageParent = (Resolve-Path -LiteralPath (Split-Path -Parent $StageDir)).ProviderPath.TrimEnd('\')
        if ($stageParent -eq $tempRoot -and (Split-Path -Leaf $StageDir) -like 'ofsf-update-*') {
            Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
