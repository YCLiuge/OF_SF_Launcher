# The launcher calls this helper on demand. Only server processes survive it.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
# Windows PowerShell's .NET Framework resolves 8.3 aliases (e.g. ADMINI~1).
# Normalize both sides of persisted process ownership checks before comparing them.
function Get-HostPath([string]$path) {
    if ($path) { [IO.Path]::GetFullPath($path) }
}
$world = Get-HostPath $env:OF_LAUNCH_WORLD
$recordPath = Join-Path $world 'rust-host.json'
$pgFolder = Join-Path $world 'private-postgres'
$pgData = Join-Path $pgFolder 'data'
$pgBin = Get-HostPath $env:OF_LAUNCH_PG_BIN
$utf8 = New-Object Text.UTF8Encoding($false)

function Save-Record($record) {
    $pending = "$recordPath.new"
    [IO.File]::WriteAllText($pending, ($record | ConvertTo-Json -Compress), $utf8)
    if ([IO.File]::Exists($recordPath)) {
        [IO.File]::Replace($pending, $recordPath, [Management.Automation.Language.NullString]::Value)
    } else {
        [IO.File]::Move($pending, $recordPath)
    }
}

function Get-Addresses {
    foreach ($adapter in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($adapter.OperationalStatus -ne 'Up') { continue }
        foreach ($entry in $adapter.GetIPProperties().UnicastAddresses) {
            $ip = $entry.Address
            if ($ip.AddressFamily -ne 'InterNetwork') { continue }
            $b = $ip.GetAddressBytes()
            if ($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or
                ($b[0] -eq 192 -and $b[1] -eq 168) -or ($b[0] -eq 169 -and $b[1] -eq 254)) {
                $ip.ToString()
            }
        }
    }
    '127.0.0.1'
}

function Get-OwnedProcess($record) {
    if (!$record.pid) { return }
    $p = Get-Process -Id $record.pid -ErrorAction SilentlyContinue
    if ($p -and $p.StartTime.ToFileTimeUtc().ToString() -eq $record.created -and
        (Get-HostPath $p.Path) -eq (Get-HostPath $record.binary)) { $p }
}

function Get-LoopbackPort($reserved) {
    do {
        $socket = New-Object Net.Sockets.TcpListener([Net.IPAddress]::Loopback, 0)
        try { $socket.Start(); $port = $socket.LocalEndpoint.Port } finally { $socket.Stop() }
    } while ($port -in $reserved)
    return $port
}

function Invoke-LocalApi($port, $path, $token) {
    $request = [Net.HttpWebRequest]::CreateHttp("http://127.0.0.1:$port/$path")
    $request.Proxy = $null
    $request.AllowAutoRedirect = $false
    $request.Timeout = 1500
    $request.ReadWriteTimeout = 1500
    if ($token) {
        $request.Method = 'POST'
        $request.Headers['Authorization'] = "Bearer $token"
        $request.ContentType = 'application/json'
        $body = [Text.Encoding]::ASCII.GetBytes('{}')
        $request.ContentLength = $body.Length
        $stream = $request.GetRequestStream()
        try { $stream.Write($body, 0, $body.Length) } finally { $stream.Dispose() }
    }
    $response = $request.GetResponse()
    try {
        $reader = New-Object IO.StreamReader($response.GetResponseStream())
        try { $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
    } finally { $response.Dispose() }
}

function Get-Status($record) {
    $active = [bool](Get-OwnedProcess $record)
    $running = $false
    $invite = ''
    if ($active -and $record.listen -in $addresses) {
        try {
            $health = Invoke-LocalApi $record.dispatchPort 'healthz'
            $running = $health.engine -eq 'rust' -and $health.nativeSession -ceq $record.session
        } catch [Net.WebException] { }
        if ($running) { $invite = "https://$($record.listen):$($record.port)#ofsf=$($record.pin)" }
    }
    $port = if ($record.port) { $record.port } else { 18443 }
    $adminPort = if ($running -and $record.operatorLogin) { $record.adminPort } else { 0 }
    $privateActive = !$active -and $record.privateDatabase -and (Get-PrivatePostmaster)
    return @{ ok=$true; running=$running; active=($active -or $privateActive); invite=$invite; port=$port; listen=[string]$record.listen;
        addresses=$addresses; adminPort=$adminPort; hasAdminPassword=($adminPort -ne 0 -and [bool]$record.privateOperator) }
}

function Write-Pem($name, $kind, $bytes) {
    $encoded = [Convert]::ToBase64String($bytes, 'InsertLineBreaks')
    [IO.File]::WriteAllText($name, "-----BEGIN $kind-----`n$encoded`n-----END $kind-----`n", [Text.Encoding]::ASCII)
}

function Get-Certificate($address) {
    $folder = Join-Path $world 'certs'
    $null = [IO.Directory]::CreateDirectory($folder)
    $certificate = Join-Path $folder "$address.crt"
    $privateKey = Join-Path $folder "$address.key"
    $cert = $null
    if ([IO.File]::Exists($certificate) -and [IO.File]::Exists($privateKey)) {
        $cert = New-Object Security.Cryptography.X509Certificates.X509Certificate2($certificate)
    }
    if (!$cert -or $cert.NotAfter -lt (Get-Date).AddDays(1)) {
        if ($cert) { $cert.Dispose() }
        $options = New-Object Security.Cryptography.CngKeyCreationParameters
        $options.ExportPolicy = 'AllowPlaintextExport'
        $key = [Security.Cryptography.CngKey]::Create([Security.Cryptography.CngAlgorithm]::ECDsaP256, [Management.Automation.Language.NullString]::Value, $options)
        $ecdsa = New-Object Security.Cryptography.ECDsaCng($key)
        try {
            $name = New-Object Security.Cryptography.X509Certificates.X500DistinguishedName('CN=OF Launcher LAN')
            $req = New-Object Security.Cryptography.X509Certificates.CertificateRequest($name, $ecdsa, [Security.Cryptography.HashAlgorithmName]::SHA256)
            $san = New-Object Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder
            $san.AddIpAddress([Net.IPAddress]::Parse($address))
            $req.CertificateExtensions.Add($san.Build())
            $usages = New-Object Security.Cryptography.OidCollection
            $null = $usages.Add((New-Object Security.Cryptography.Oid('1.3.6.1.5.5.7.3.1')))
            $req.CertificateExtensions.Add((New-Object Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension($usages, $false)))
            $cert = $req.CreateSelfSigned([DateTimeOffset]::Now.AddDays(-1), [DateTimeOffset]::Now.AddYears(2))
            Write-Pem $privateKey 'PRIVATE KEY' ($key.Export([Security.Cryptography.CngKeyBlobFormat]::Pkcs8PrivateBlob))
            Write-Pem $certificate 'CERTIFICATE' $cert.RawData
        } finally { $ecdsa.Dispose(); $key.Dispose() }
    }
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $pin = [BitConverter]::ToString($hash.ComputeHash($cert.RawData)).Replace('-', '').ToLowerInvariant() }
    finally { $hash.Dispose(); $cert.Dispose() }
    return @{ cert=$certificate; key=$privateKey; pin=$pin }
}

function Start-Realm($record) {
    $current = Get-Status $record
    if (Get-OwnedProcess $record) {
        if ($current.running) { return $current }
        throw '已有主服进程尚未就绪，请检查服务日志或先停服。'
    }
    $address = $env:OF_LAUNCH_ADDRESS
    if (!$address) { $address = $addresses[0] }
    $port = [int]$env:OF_LAUNCH_PORT
    if ($address -notin $addresses -or $port -lt 1024 -or $port -gt 65535) { throw '请选择当前局域网地址和有效端口。' }
    $external = [bool]$env:OFSF_DATABASE_URL
    if (!$external -and $record -and $record.databaseMode -ne 'private') {
        throw '此区服以前使用外部数据库。请在本地服设置中填写原 PostgreSQL 连接串，或恢复 OFSF_DATABASE_URL 后再启动。'
    }
    $privateOperator = !$env:OFSF_OPERATOR_DATABASE_URL -and [bool]$pgBin
    $privateDatabase = !$external -or $privateOperator
    if ($privateDatabase -and !$pgBin) { throw '未找到随服 PostgreSQL，请使用包含 host/postgres 的完整启动器包。' }
    $tls = Get-Certificate $address
    $dispatch = Get-LoopbackPort @(18881, 11033, $port)
    $admin = Get-LoopbackPort @(18881, 11033, $port, $dispatch)
    if ($privateDatabase) { Start-PrivateDatabase @($port, $dispatch, $admin) }
    $env:OF_NATIVE_SESSION = [Guid]::NewGuid().ToString('N')
    $env:OF_ADMIN_PORT = [string]$admin
    $env:OF_ADMIN_TOKEN = [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
    $protectedToken = ConvertFrom-SecureString (ConvertTo-SecureString $env:OF_ADMIN_TOKEN -AsPlainText -Force)
    $arguments = @('--resources', ('"' + $env:OF_LAUNCH_RESOURCES + '"'), '--tls-listen', "${address}:$port",
        '--cert', ('"' + $tls.cert + '"'), '--key', ('"' + $tls.key + '"'),
        '--game', '127.0.0.1:0', '--http', "127.0.0.1:$dispatch")
    $log = Join-Path $world 'rust-stderr.log'
    $spawnEvent = $env:OF_LAUNCH_SPAWN_EVENT
    $env:OF_LAUNCH_SPAWN_EVENT = $null
    $p = Start-Process -FilePath $env:OF_LAUNCH_BINARY -WorkingDirectory (Split-Path $env:OF_LAUNCH_BINARY) -PassThru -WindowStyle Hidden -ArgumentList $arguments -RedirectStandardError $log -RedirectStandardOutput (Join-Path $world 'rust-stdout.log')
    if ($p.HasExited) { throw "Rust 主服提前退出，请查看 $log" }
    $record = @{ pid=$p.Id; created=$p.StartTime.ToFileTimeUtc().ToString(); binary=$env:OF_LAUNCH_BINARY; port=$port;
        listen=$address; pin=$tls.pin; dispatchPort=$dispatch; adminPort=$admin; session=$env:OF_NATIVE_SESSION; token=$protectedToken;
        databaseMode=$(if ($external) { 'external' } else { 'private' }); privateDatabase=$privateDatabase;
        pgBin=$pgBin; privateOperator=$privateOperator; operatorLogin=[bool]$env:OFSF_OPERATOR_DATABASE_URL }
    try { Save-Record $record } catch { if (!$p.HasExited) { $p.Kill() }; throw }
    if ($spawnEvent) {
        try {
            $signal = [Threading.EventWaitHandle]::OpenExisting($spawnEvent)
            try { $null = $signal.Set() } finally { $signal.Dispose() }
        } catch [Threading.WaitHandleCannotBeOpenedException] { }
    }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (!$p.HasExited -and $timer.Elapsed.TotalSeconds -lt 50) {
        $status = Get-Status $record
        if ($status.running) { return $status }
        Start-Sleep -Milliseconds 120
    }
    if ($p.HasExited) { throw "Rust 主服退出，请检查 PostgreSQL、端口和日志 $log" }
    throw "Rust 主服仍在启动，请稍后刷新并查看 $log"
}

function Stop-Realm($record) {
    $p = Get-OwnedProcess $record
    if ($p) {
        $secret = ConvertTo-SecureString $record.token
        $token = (New-Object Net.NetworkCredential('', $secret)).Password
        $null = Invoke-LocalApi $record.adminPort 'admin/v1/operations/realm.stop' $token
        if (!$p.WaitForExit(20000)) { throw '主服正在保存，请稍后刷新。' }
    }
    if ($record.privateDatabase) { Stop-PrivateDatabase }
    if ($record.pid) { Save-Record @{ port=$record.port; listen=$record.listen; databaseMode=$record.databaseMode; privateDatabase=$record.privateDatabase } }
    return Get-Status $record
}

try {
    $lock = [IO.File]::Open((Join-Path $world 'rust-host.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    $addresses = @(Get-Addresses | Select-Object -Unique)
    $record = if ([IO.File]::Exists($recordPath)) { [IO.File]::ReadAllText($recordPath) | ConvertFrom-Json }
    $result = switch ($env:OF_LAUNCH_ACTION) {
        'start' {
            try { Start-Realm $record } catch {
                $failure = $_
                # A server still saving or starting owns its database. A failed spawn does not.
                $latest = if ([IO.File]::Exists($recordPath)) { [IO.File]::ReadAllText($recordPath) | ConvertFrom-Json }
                if ($pgBin -and !(Get-OwnedProcess $latest)) { Stop-PrivateDatabase }
                throw $failure
            }
        }
        'stop' { Stop-Realm $record }
        default { Get-Status $record }
    }
} catch {
    $result = @{ ok=$false; message=$_.Exception.Message }
} finally {
    if ($lock) { $lock.Dispose() }
}
[IO.File]::WriteAllText($env:OF_LAUNCH_RESULT, ($result | ConvertTo-Json -Compress), $utf8)
