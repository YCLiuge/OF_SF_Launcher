# Private PostgreSQL belongs to this world. Access is serialized by the realm lock.
function New-LocalPassword {
    $bytes = New-Object byte[] 24
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
}

function Protect-LocalPassword([string]$password) {
    ConvertFrom-SecureString (ConvertTo-SecureString $password -AsPlainText -Force)
}

function Unprotect-LocalPassword([string]$protected) {
    (New-Object Net.NetworkCredential('', (ConvertTo-SecureString $protected))).Password
}

function Invoke-PgTool($tool, [string[]]$parameters, [string]$password) {
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = Join-Path $pgBin "$tool.exe"
    $start.WorkingDirectory = $pgBin
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    # These arguments are paths, fixed SQL and loopback options, never credentials.
    $start.Arguments = ($parameters | ForEach-Object { '"' + $_ + '"' }) -join ' '
    foreach ($name in @($start.EnvironmentVariables.Keys)) {
        if ($name -like 'PG*' -or $name -like 'OF_*' -or $name -like 'OFSF_*') {
            $start.EnvironmentVariables.Remove($name)
        }
    }
    $start.EnvironmentVariables['PGCONNECT_TIMEOUT'] = '3'
    if ($password) { $start.EnvironmentVariables['PGPASSWORD'] = $password }
    $proc = [Diagnostics.Process]::Start($start)
    try {
        $stdout = $proc.StandardOutput.ReadToEndAsync()
        $stderr = $proc.StandardError.ReadToEndAsync()
        if (!$proc.WaitForExit(60000)) { $proc.Kill(); throw "PostgreSQL $tool 操作超时。" }
        # Windows postgres can retain inherited pipe handles after pg_ctl has exited.
        if ($proc.ExitCode) {
            $details = if ($stderr.Wait(500)) { $stderr.Result.Trim() } else { "请查看 $pgFolder\postgres.log" }
            if (!$details) { $details = "退出码 $($proc.ExitCode)，请检查 PostgreSQL 组件和当前账户的目录权限。" }
            throw "PostgreSQL $tool 失败。$details"
        }
        if ($tool -eq 'psql') { return $stdout.Result.Trim() }
    } finally { $proc.Dispose() }
}

function Initialize-PrivateDatabase {
    if (![IO.Directory]::Exists($pgFolder)) {
        $stage = Join-Path $world ('.pg-init-' + [Guid]::NewGuid().ToString('N'))
        $acl = New-Object Security.AccessControl.DirectorySecurity
        $user = [Security.Principal.WindowsIdentity]::GetCurrent().User
        $acl.SetAccessRuleProtection($true, $false)
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($user, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
        $null = [IO.Directory]::CreateDirectory($stage, $acl)
        $pwFile = Join-Path $stage 'init-password'
        try {
            $password = New-LocalPassword
            [IO.File]::WriteAllText($pwFile, $password + [Environment]::NewLine, $utf8)
            $null = Invoke-PgTool initdb @('-D', (Join-Path $stage 'data'), '-U', 'of_launcher', '--locale=C', '--encoding=UTF8', '--auth=scram-sha-256', "--pwfile=$pwFile")
            [IO.File]::Delete($pwFile)
            $profile = @{ databasePassword=(Protect-LocalPassword $password); rootPassword=(Protect-LocalPassword (New-LocalPassword)) }
            [IO.File]::WriteAllText((Join-Path $stage 'profile.json'), ($profile | ConvertTo-Json -Compress), $utf8)
            [IO.Directory]::Move($stage, $pgFolder)
        } finally {
            if ([IO.File]::Exists($pwFile)) { [IO.File]::Delete($pwFile) }
            # Only this invocation's newly created staging directory is disposable.
            if ([IO.Directory]::Exists($stage) -and [IO.Path]::GetDirectoryName($stage) -eq $world -and [IO.Path]::GetFileName($stage) -match '^\.pg-init-[0-9a-f]{32}$') {
                [IO.Directory]::Delete($stage, $true)
            }
        }
    }
    if (![IO.File]::Exists((Join-Path $pgData 'PG_VERSION')) -or ![IO.File]::Exists((Join-Path $pgFolder 'profile.json'))) {
        throw "本地数据库目录不完整，已有文件已保留，请检查 $pgFolder"
    }
    [IO.File]::ReadAllText((Join-Path $pgFolder 'profile.json')) | ConvertFrom-Json
}

function Get-PrivatePostmaster {
    $file = Join-Path $pgData 'postmaster.pid'
    if (![IO.File]::Exists($file)) { return }
    $lines = [IO.File]::ReadAllLines($file)
    if ($lines.Count -lt 4 -or $lines[0] -notmatch '^[1-9][0-9]*$') { throw '本地数据库的进程记录不完整。' }
    $proc = Get-Process -Id ([int]$lines[0]) -ErrorAction SilentlyContinue
    if (!$proc) { return }
    # PostgreSQL records its data directory and its postmaster_start_time (Unix seconds).
    $started = ([DateTimeOffset]$proc.StartTime).ToUnixTimeSeconds()
    $ownerBin = Get-HostPath ([IO.Path]::GetDirectoryName($proc.Path))
    # Some external PostgreSQL builds write native ANSI paths; the bundled one uses UTF-8.
    $actual = [IO.Path]::GetFullPath($lines[1])
    if ($actual -ne $pgData) {
        $native = [IO.File]::ReadAllLines($file, [Text.Encoding]::Default)
        if ($native.Count -ge 2) { $actual = [IO.Path]::GetFullPath($native[1]) }
    }
    if ($actual -ne $pgData -or [Math]::Abs($started - [long]$lines[2]) -gt 5 -or
        [IO.Path]::GetFileName($proc.Path) -ne 'postgres.exe' -or $ownerBin -notin @($pgBin, (Get-HostPath $record.pgBin))) {
        throw '数据库进程记录与当前进程不符，请检查 postmaster.pid 和 PostgreSQL 组件目录。'
    }
    @{ port=[int]$lines[3]; bin=$ownerBin }
}

function Start-PrivateDatabase($reserved) {
    $profile = Initialize-PrivateDatabase
    $password = Unprotect-LocalPassword $profile.databasePassword
    $postmaster = Get-PrivatePostmaster
    if ($postmaster) {
        $pgPort = $postmaster.port
    } else {
        $pgPort = Get-LoopbackPort $reserved
        $null = Invoke-PgTool pg_ctl @('-D', $pgData, '-w', '-t', '30', '-l', (Join-Path $pgFolder 'postgres.log'), '-o', "-h 127.0.0.1 -p $pgPort", 'start')
    }
    $connection = "postgresql://of_launcher:${password}@127.0.0.1:$pgPort"
    if (!$env:OFSF_PG_BIN) { $env:OFSF_PG_BIN = $pgBin }
    if (!$env:OFSF_OPERATOR_DATABASE_URL) {
        $client = @('-X', '-w', '-v', 'ON_ERROR_STOP=1', '-At', '-U', 'of_launcher', '-h', '127.0.0.1', '-p', "$pgPort", '-d', 'postgres', '-c')
        $exists = Invoke-PgTool psql ($client + "SELECT 1 FROM pg_database WHERE datname='of_launcher_admin'") $password
        if ($exists -ne '1') { $null = Invoke-PgTool psql ($client + 'CREATE DATABASE of_launcher_admin') $password }
        $env:OFSF_OPERATOR_DATABASE_URL = "$connection/of_launcher_admin"
        $env:OFSF_ADMIN_INITIAL_PASSWORD = Unprotect-LocalPassword $profile.rootPassword
    }
    if (!$env:OFSF_DATABASE_URL) { $env:OFSF_DATABASE_URL = "$connection/postgres" }
}

function Stop-PrivateDatabase {
    $postmaster = Get-PrivatePostmaster
    if ($postmaster) {
        $pgBin = $postmaster.bin
        $null = Invoke-PgTool pg_ctl @('-D', $pgData, '-w', '-t', '30', '-m', 'fast', 'stop')
    }
}
