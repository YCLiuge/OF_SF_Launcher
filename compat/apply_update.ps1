$ErrorActionPreference = 'Stop'
$target = $env:OF_UPDATE_TARGET
$stage = $env:OF_UPDATE_STAGE
$backup = "$stage.previous"
$expected = $env:OF_UPDATE_SHA256
$arguments = $env:OF_UPDATE_ARGS
$parent = $null
$replacement = $null
$lock = $null
$ready = $null
$confirm = $null
$exited = $false
$swapped = $false

function Start-Launcher([string]$confirmName, [bool]$rolledBack) {
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $target
    $start.Arguments = $arguments
    $start.WorkingDirectory = [Environment]::CurrentDirectory
    $start.UseShellExecute = $false
    foreach ($key in @($start.EnvironmentVariables.Keys)) {
        if ($key.StartsWith('OF_UPDATE_', [StringComparison]::OrdinalIgnoreCase)) {
            $start.EnvironmentVariables.Remove($key)
        }
    }
    if ($confirmName) { $start.EnvironmentVariables['OF_UPDATE_CONFIRM'] = $confirmName }
    if ($rolledBack) { $start.EnvironmentVariables['OF_UPDATE_ROLLED_BACK'] = '1' }
    return [Diagnostics.Process]::Start($start)
}

function Verify-Launcher([IO.FileStream]$stream) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try {
        $hash = [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '')
        if ($hash -ine $expected) { throw '更新文件已改变。' }
    } finally { $algorithm.Dispose() }
}

try {
    $parent = [Diagnostics.Process]::GetProcessById([int]$env:OF_UPDATE_PARENT)
    $null = $parent.Handle
    $lock = [IO.FileStream]::new("$target.update-lock", [IO.FileMode]::OpenOrCreate,
        [IO.FileAccess]::ReadWrite, [IO.FileShare]::None, 4096, [IO.FileOptions]::DeleteOnClose)
    $confirmName = 'Local\OFLauncher.Confirm.' + [Guid]::NewGuid().ToString('D')
    $confirm = [Threading.EventWaitHandle]::new($false, [Threading.EventResetMode]::ManualReset, $confirmName)
    $ready = [Threading.EventWaitHandle]::OpenExisting($env:OF_UPDATE_READY)
    $null = $ready.Set()
    if (-not $parent.WaitForExit(120000)) { throw '原启动器还在运行。' }
    $exited = $true
    # Replace keeps the installed file intact until the candidate is fully on disk.
    [IO.File]::Replace($stage, $target, $backup)
    $swapped = $true
    $installed = [IO.File]::Open($target, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        Verify-Launcher $installed
        $replacement = Start-Launcher $confirmName $false
    } finally { $installed.Dispose() }

    $deadline = [Diagnostics.Stopwatch]::StartNew()
    while (-not $confirm.WaitOne(150)) {
        if ($replacement.HasExited -or $deadline.ElapsedMilliseconds -gt 45000) {
            throw '新版启动器未能打开主窗口。'
        }
    }
    $swapped = $false
    try { [IO.File]::Delete($backup) } catch {}
} catch {
    if ($exited) {
        try {
            if ($replacement -and -not $replacement.HasExited) {
                $replacement.Kill()
                if (-not $replacement.WaitForExit(5000)) { throw '新版进程仍然占用文件。' }
            }
            if ($swapped) {
                [IO.File]::Replace($backup, $target, "$stage.failed")
                try { [IO.File]::Delete("$stage.failed") } catch {}
            }
            $restored = Start-Launcher '' $true
            $restored.Dispose()
        } catch {
            Add-Type -AssemblyName System.Windows.Forms
            $null = [Windows.Forms.MessageBox]::Show("请重新打开启动器。如果替换未完成，原版本位于 $backup", 'OF Launcher')
        }
    }
    exit 1
} finally {
    if ($ready) { $ready.Dispose() }
    if ($confirm) { $confirm.Dispose() }
    if ($parent) { $parent.Dispose() }
    if ($replacement) { $replacement.Dispose() }
    if ($lock) { $lock.Dispose() }
    try { [IO.File]::Delete($stage) } catch {}
}
